# STATE — profiles, cookies, storage, auth handoff

**Status:** implemented through M3-S4 (state/profile/secret tools, export/import, clone/
rotation, handoff FSM/tokens, egress guard, auth epoch, durable dispatch); native console
pixels are M7. **Tier:** PRIME+
· **SSOT for:** profile model, cookies, localStorage/sessionStorage/IndexedDB/CacheStorage,
encrypted state, portable bundles, auth handoff.
Lifecycle stability (§12) is summarised in `STABILITY.md`; the full model is here.

The agent must be able to log in once, keep the session, inspect/import/export cookies,
read app storage, and hand off MFA/SSO/CAPTCHA without the server ever handling
credentials.

---

## 1. Profile model

```json
{
  "id": "p_2",
  "name": "moodle-student",
  "origins": ["https://moodle.example.edu"],
  "cookie_domains": ["moodle.example.edu", ".example.edu"],
  "engine": "chromium",
  "state_path": "runtime/browser/p_2/storage.bin",
  "status": "created|active|deleted",
  "created_at": "…",
  "updated_at": "…",
  "last_used_at": "…"
}
```

- `name` is unique per server; `page_profile(action=ensure, name, origins[], …)` upserts.
- `origins[]` is the navigation allowlist for the profile; `cookie_domains[]` is the cookie
  allowlist.
- Public suffixes rejected; domain must be a suffix of an allowed origin host.
- `status` is derived: `active` iff a live session exists; DB stores `created|deleted`.
- One live session per profile by default. This is explicit policy: **one profile = one
  workflow**. Parallel workflows on the same account use `page_profile(action=clone)` (encrypted copy
  into a new profile) or the explicit `attach`/`force` session options.
- `page_profile(action=clone, source, name)` copies `storage_state` (cookies/localStorage) into a new
  profile/key; IDB/caches are **not** cloned from an ephemeral profile
  (`IDB_EXPORT_UNSUPPORTED`); persistent dir copy only while closed; rotating-OAuth
  profiles refuse clone (`AUTH_CONFLICT`). Source may be live only after a checkpoint.
- `page_profile(action=get, name | id)`, `page_profile(action=list)`, `page_profile(action=reset)`, `page_profile(action=delete)`.

### 1.1 Multi-origin

Real auth flows cross origins (app → IdP → app, CDN assets). A profile may allow multiple
origins:

- `origins[]` non-empty = allowlist; navigation outside it → `ORIGIN_NOT_ALLOWED`.
- `origins[]` empty = open profile (subject to server navigation policy); `profile.open=true`
  makes that explicit and is warned at create. Choose one; never silent.
- `sso_allowlist[]` names identity providers allowed for redirects (`accounts.*`,
  `login.*`); a redirect outside SSO + origins → `ORIGIN_NOT_ALLOWED`.
- **Cookie scope is derived from SSO allowlist + origins + popup origins**, not just the
  profile origin; wildcards and eTLD+1 are explicit. A cookie set outside the derived
  scope is rejected/audited.
- `registrable_domain` is derived from the origin host (eTLD+1); cookie domains must be
  within an allowed origin or a configured registrable domain.
- Partitioned/CHIPS cookies persist `partitionKey`; if the engine cannot preserve it, the
  profile reports `PARTITIONING_UNSUPPORTED` instead of silently dropping auth.
- cross-origin subresources receive no profile auth header (`A02`).
- cookies are set only for allowed domains.
- third-party cookies: `same_site=none` requires `secure`; CHIPS/partitioned cookies are
  supported via `partitioned=true` when the engine allows; `partitioned` is explicit.
- the agent sees the current `final_url` and origin in every response.

---

## 2. Cookies

`page_storage(action=cookie_set|cookie_list|cookie_delete|cookie_clear|cookie_import|cookie_export)`.

Record: `name`, `value`, `domain`, `path`, `expires`, `http_only`, `secure`, `same_site`.

- Values are returned by default through explicit tool output; logs/audit/trace never
  contain them.
- Domain/path validated against profile allowlist.
- `page_storage(action=cookie_import)` accepts JSON cookies or Playwright `storage_state`; `page_storage(action=cookie_export)`
  returns JSON (sensitive).
- While a session is open, a profile-scoped **read** defaults to the live context; a
  profile-scoped **write** is refused with `PROFILE_BUSY` unless `allow_persisted=true`
  (the live context stays authoritative). `live=true` forces the live context.
- Session close merges live cookies into encrypted state.

---

## 3. Web storage

### 3.1 localStorage / sessionStorage

`page_storage(action=storage_list, origin?, keys?)`, `page_storage(action=storage_get, key)`,
`page_storage(action=storage_set, key, value)`, `page_storage(action=storage_delete, key)`,
`page_storage(action=storage_clear, origin?)`.

- Values returned by default; bounded (default 256 KB per value, cap 1 MB; 2000 keys).
- Session storage is per tab and disappears on close; **sessionStorage is never persisted**
  (T-214) and is never restored from a checkpoint. localStorage persists with the profile.
- Write/delete are explicit actions, audited, and never logged with values.
- `page_storage` implements these actions (M3-S3); live session operations use the page
  adapter, persisted operations checkpoint a new `seq`.

### 3.2 IndexedDB

`page_storage(action=idb_list, origin)` → databases with version/stores;
`page_storage(action=idb_store_list, db)`; `page_storage(action=idb_keys, db, store, limit, cursor)`;
`page_storage(action=idb_get, db, store, key)`; `page_storage(action=idb_put, db, store, value)`;
`page_storage(action=idb_delete, db, store, key)`.

- Read is bounded (default 100 records, cap 1000; value ≤256 KB).
- Binary values returned as base64 with `truncated`.
- Writes are explicit and audited; no automatic export of all DBs.
- Schema/version changes by the app may invalidate cached cursors → `IDB_CHANGED`.
- **Carrier truth:** IndexedDB/CacheStorage are only natively carried by
  `context_mode=persistent` (`RUNTIME.md` §4.4). `storage_state` does not contain them; the
  S2 checkpoint records `carrier:"persistent"|"unsupported"` and only persistent contexts
  report database/cache names.
- Ephemeral profiles: IDB/cache are **unsupported** in the checkpoint (`carrier=unsupported`
  with a reason); export is `IDB_EXPORT_UNSUPPORTED` (S5). Never claim portability that
  Playwright does not provide.
- Optional Chromium-only lossy CDP export may be added later with explicit
  `lossy=true`; not a default and not a clone primitive.

### 3.3 CacheStorage / service worker caches

`page_storage(action=cache_list, origin)` → cache names;
`page_storage(action=cache_keys, name, limit)`; `page_storage(action=cache_delete, name)`.

- Service worker registration state is reported (`service_workers: allowed|blocked`).
- Cache reads are bounded; no execution of cached scripts.

### 3.4 Export / import

`page_storage(action=state_export, profile_id, include={cookies,local_storage,indexed_db,caches}, passphrase_ref)` writes an
encrypted bundle under `runtime/state/<bundle>.bin`; `page_storage(action=state_import, bundle, mode=merge|replace, passphrase_ref)`
validates the bundle and writes one checkpoint. `page_profile(action=export|import)` uses the
same owner for a portable profile shell (profile name + state + checkpoint metadata).
No plaintext export; `plaintext=true` is not implemented. Bundle format, KDF and AAD are
owned by `domain/bundle.py` and `application/bundles.py`; the manifest contains counts only.

---

## 4. Encryption, key backends, secrets

- M3-S2 stores the checkpoint in `profile_state` (SQLite): AES-256-GCM, 12-byte random
  nonce, `aad="pagehand:state:v1:<profile_id>"`; columns are `version · nonce · ciphertext ·
  aad · updated_ms` only. There is no plaintext state column/file.
- Payload: compressed (`PHZ1`/zlib) versioned envelope
  `{checkpoint:{seq,last_url,tabs,consistent,version}, state:{cookies,origins,idb,caches}}`.
  sessionStorage is never encoded.
- Atomic write: one `BEGIN IMMEDIATE` transaction; a failed write keeps the previous row/seq.
- Tamper/AAD mismatch → `STATE_CORRUPT`; unsupported version → `STATE_VERSION_UNSUPPORTED`;
  the previous checkpoint remains.

### 4.1 Key backends (pluggable)

Keyring-only fails on headless/CI/Docker. `SecretStore` has backends:

| Backend | When | Key source |
|---|---|---|
| `keyring` (default desktop) | local OS keyring available | OS keyring service `pagehand-browser` |
| `encrypted_file` | headless/CI/Docker | master key from `PAGEHAND_MASTER_KEY` env or a file written through `SecureFile` (POSIX `0600` / Windows protected DACL); Argon2id-derived |
| `kms` (future) | cloud | KMS key id; envelope encryption |
| `env` (dev only) | tests | explicit `PAGEHAND_DEV_KEY`; warned and audited |

- No backend available → `KEY_BACKEND_UNAVAILABLE`; no plaintext fallback.
- Each profile's data key is wrapped by the master key; `page_profile(action=rotate_key)` **rewraps
  the DEK only** (envelope), not re-encrypts all state. `key_id` is **excluded** from the AAD
  (ADR 0044), so rotation keeps every payload valid; every write uses a fresh random 12-byte
  nonce. Rotation covers the profile key row atomically and is audited.
- Master key never logged/exported; `encrypted_file` file is POSIX `0600` / Windows protected DACL, verified.
- Keyring failure is still `KEYRING_UNAVAILABLE` for the keyring backend; the backend
  error is explicit, not a generic storage error.

### 4.2 Ephemeral secret handles

For a one-shot password provided by a human/agent without persisting it:

- `page_secret(action=add, source=env|file, name, allowed_origins[], allowed_fields[]?, ttl_ms?)` →
  `secret_handle` (opaque id), **never a plaintext value in tool arguments** (would land in
  the transcript). `prompt` is refused (`HANDOFF_UNAVAILABLE`) until native handoff lands.
- `page_secret(action=status, handle)` returns metadata only (label/expiry/origin/field
  scope); `page_secret(action=revoke, handle)` zeroizes. `page_secret(action=fill, handle,
  session_id, element_id, field?)` performs the one-shot fill.
- `fill`/`select` accept `secret_handle` as well as `secret_ref` (the reserved action fields
  stay rejected until S4 wires them into the action DSL; `page_secret(action=fill)` is the
  supported path in S3).
- **Secrets are origin-bound:** each secret has `allowed_origins[]` and optional
  `allowed_fields[]`; fill on a different origin → `SECRET_ORIGIN_MISMATCH` + audit. A
  lookalike origin cannot replay a keyring credential.
- Handles live in memory only, TTL ≤1 h, single-use by default; never written to disk,
  logs, trace or snapshots.
- `secret_handle` is not a profile secret and cannot be exported.

### 4.3 Live vs persisted state (merge policy)

- While a session is open, the **live context is authoritative**.
- State tools accept `live=true|false` and `allow_persisted=true|false`:
  - `session_id` → live context (the response includes `live_source="live"`);
  - a profile-scoped read while live defaults to the live context; a profile-scoped
    write is refused with `PROFILE_BUSY` unless `allow_persisted=true`;
  - `allow_persisted=true` selects the persisted view explicitly;
  - `live=false` reads/writes persisted state;
  - `live=true` with no open session → `SESSION_NOT_FOUND`.
- With `allow_persisted=true` while live, the response includes
  `live_source="persisted"`; the live context remains authoritative on the next
  checkpoint (no silent downgrade).
- `page_session(action=reload_state)` is the only explicit persisted→live direction;
  it refuses a stale/absent checkpoint and never re-stamps a rotated epoch.
- On checkpoint/close, merge live → disk (`domain/state.merge_state`):
  - cookies are keyed by `(name, domain, path)`: live wins; a cookie absent from the live
    context is a deletion; a positive expiry is the later of the two (a session cookie stays
    `-1`), so the disk cannot shorten a refreshed cookie.
  - localStorage: an origin captured live is authoritative for that origin — live-absent keys
    are deletions; origins not visited live are kept. sessionStorage is live-only.
  - IndexedDB/caches: persistent context owns them; ephemeral profiles report
    `carrier=unsupported`. No silent loss claim.
  - checkpoint barrier: no new dispatch; await in-flight settle; `consistent=true|false`
    (`RUNTIME.md` §4.3). S2 passes `consistent = in_flight == 0`.
- Disk → live only via explicit `page_session(action=recover|resume)`; never implicit.
- Merge is atomic and idempotent by `checkpoint_seq`: apply only if `seq > last`, otherwise
  `STALE_CHECKPOINT`; a failed write keeps `n-1`.
- One seq allocator per profile: a profile-scoped storage write and a live checkpoint both
  allocate `max(stored, session) + 1`, so a persisted write can never regress the sequence.
  A profile-scoped write while live is refused unless `allow_persisted=true`.
- `expire_due` skips busy sessions (in-flight action, lease or task/job work) and re-checks
  after the forced checkpoint, so a lifetime cap cannot expire work under itself.

### 4.3a Checkpoints, idle suspend and leases (M3-S2)
- Autosave is a pure policy (10 actions / 60 000 ms) applied by an explicit tick; there is no
  background thread or sleep. Close/suspend/handoff force a checkpoint.
- `page_session(action=checkpoint)` returns `{checkpoint_seq, bytes, at, consistent,
  last_url}`; `recover` returns the latest valid seq with `last_url/tabs/lag_ms/warnings`.
- 30 min idle → checkpoint then `suspended` and the page context is released; `resume`
  reopens a page and restores the checkpoint. `pin` (default 24 h, cap 7 d) disables idle
  suspension and is audited.
- `max_lifetime_ms=0` by default. A configured cap checkpoints and returns
  `SESSION_EXPIRED{recoverable:true, checkpoint_seq, last_url, tabs}`.
- Leases: many read leases, one write lease per session; TTL 60 s read / 30 s write (cap
  5 min), heartbeat renews, expiry is reclaimable. A second writer gets
  `SESSION_LEASED{owner, expires_at}`; `force` is audited and returns `SESSION_BUSY` while an
  action/handoff is in flight (pinned, never interleaved). A handoff pins the write lease for
  its whole duration (including a 20 min human pause), so TTL expiry cannot free it.

### 4.4 Storage budget and compression

- Default state budget 5 MB; cap 64 MB (`PAGEHAND_STATE_BUDGET_BYTES`).
- zlib compression before encryption; the budget measures the compressed envelope.
- Over budget: `STORAGE_TOO_LARGE` with a `breakdown` of cookies/local_storage/indexed_db/
  caches and `stored_bytes` vs `budget_bytes`; `StateService.prune` removes only explicitly
  named origins/carriers. Never silently drop state.
- Large SPA state should use `context_mode=persistent` (`RUNTIME.md` §4.4) or raise the
  budget explicitly.

### 4.5 Portable profiles

- `page_profile(action=export, profile_id, path?, passphrase_ref?)` → encrypted bundle of
  `storage_state` + profile meta; IDB/caches only for persistent profiles and only via a
  lossy CDP export if explicitly enabled; never claims full fidelity.
- `page_profile(action=import, bundle, name?, passphrase_ref?)` validates and merges; no overwrite
  without `mode=replace`. A live target is `PROFILE_BUSY` unless `allow_persisted=true`.
- `page_profile(action=archive, profile_id)` moves a profile to archive (encrypted, no active session).
- Archived and inactive profiles are **not** auto-deleted. `allow_auto_purge=true`
  (default **false**) is the only opt-in for TTL cleanup and is audited; otherwise only
  explicit `page_profile(action=delete)` removes a profile. “Unused” is never a deletion
  reason.
- OIDC/OAuth rotating refresh tokens: `auth_providers[].rotation=rotating|static`; a
  restored/cloned pre-rotation snapshot is `AUTH_STALE` and requires reauth, never silent
  reuse (`AUTH_CONFLICT`). The profile `auth_epoch` is persisted; a checkpoint records the
  epoch it was written under. `page_profile(action=rotate_auth)` advances it and is
  audited; it refuses a profile with an open session (`PROFILE_BUSY`, close/hand off
  first) because a live context still holds revoked credentials. After the refusal check it
  destroys the persistent `user_data_dir` (persistent cookies/IDB/caches) **before** the epoch
  moves; if the wipe fails the rotation aborts with `STATE_WRITE_FAILED`. Replaying the
  rejected epoch is `AUTH_CONFLICT`; a rotating profile refuses clone.
- Bundle is POSIX `0600` / Windows protected DACL, passphrase-protected, never contains plaintext secrets; importing on
  another machine uses the target key backend.

---

## 5. Auth handoff (one pause owner)

Interactive login can require OAuth/SSO, MFA or CAPTCHA. The server does not automate
credentials or bypass provider controls.

**SSOT for pause:** `SESSION_PAUSED` has exactly **one owner — `HandoffCoordinator`**
(`application/handoff.py`). Auth walls are a *reason* of the same pause, not a second state
machine.

```json
{"state":"paused","pause_owner":"handoff","pause_reason":"auth|mfa|captcha|reauth",
 "handoff_id":"h_…","url":"…","resume_token":"…","expires_at":"…"}
```

- `page_session(action=pause, reason=auth|mfa|captcha)` is a thin alias that creates a handoff
  request with that reason (wait=false); it does not pause independently.
- All pause/resume transitions, timeouts and tokens are handled by `HANDOFF.md` §4–§5.
- `request(wait=true)` blocks on one future and returns only `completed|timeout|aborted|
  cancelled|failed`; `wait=false` returns `handoff_id+console_url`, and `attach` re-enters
  the blocking wait. The return order is token → atomic checkpoint → snapshot/diff/note →
  resumed → stored result for `result_ttl`.
- `handoff_token` is 256-bit in the URL fragment; `resume_token` is console-only,
  single-use and never in a tool result. Duplicate request is `HANDOFF_BUSY{handoff_id,
  attachable}`; attach joins. Timeout/abort/cancel leave the session paused and
  recoverable (`resume`/`close`/new handoff, no stale busy).
- M3 transport is loopback `url_fallback`; `remote_display` requires explicit TLS + an
  operator allowlist, else `HANDOFF_DENIED`. Native console pixels are M7 (T-316
  structural: page DOM cannot resolve a handoff).
- While paused, all session tools except handoff `attach/status/cancel` and
  `page_session(resume|close|pause)` return `SESSION_PAUSED`. The write lease is pinned for
  the whole handoff; a second writer gets `SESSION_LEASED{owner,expires_at}` and `force`
  returns `SESSION_BUSY` while pinned.

### 5.1 Egress and URL redaction (S4)

- `page_nav goto`, action navigate, extract actions and link invoke share one egress guard:
  http/https only, no userinfo, every resolved address checked; loopback, private,
  link-local, ULA and metadata (`169.254.169.254`, `fd00:ec2::254`) are `POLICY_BLOCKED`.
  DNS failure fails closed. `PAGEHAND_EGRESS_ALLOW_PRIVATE=true` is the only audited
  opt-in and is never a tool argument.
- OAuth/SAML values (`code`, `state`, `SAMLResponse`, `access_token`, `id_token`,
  `refresh_token`, `assertion`, `ticket`) are masked in query and fragment in trace,
  events, nav/observe payloads, errors and handoff snapshots. Idempotency and the durable
  dispatch log store a keyed hash/digest/status only, never payload values.
- No credential storage; `secret_ref` may fill an allowlisted login form, never an MFA
  challenge.
- OAuth provider allowlist per profile (`providers[]`); unknown provider → `AUTH_REQUIRED`.
- CAPTCHA/MFA is never solved or bypassed; only human/agent handoff.
- A second pause while one is active → `HANDOFF_BUSY`; no duplicate state.

---

## 6. State lifecycle

- `page_profile(action=reset)` clears cookies, localStorage, sessionStorage, IndexedDB, caches; keeps
  profile id/name/key.
- `page_profile(action=delete)` removes state file, keyring key and DB row; refuses while a
  live session is active; a suspended session must be closed first (or `force=true`,
  audited).
- Session close/suspend checkpoints first; crash loss is **bounded by the last checkpoint
  interval** (`RUNTIME.md` §4.3), not "best effort". Recovery restores the last checkpoint's
  cookies/localStorage + last URL/tabs; form/JS heap state is not durable (`AC-046`).
- Profile delete cascades `profile_state`/`session_manifests` and removes the persistent
  context directory; archived profiles are never auto-purged. State/profile export/import
  bundles are S3 and never contain the master key.
- No plaintext cookies/localStorage in SQLite, logs, audit, trace or evidence metadata.
- Values returned through tool output are sensitive; screenshots/cookies may contain PII.

---

## 7. Limits

| Item | Default | Cap |
|---|---|---|
| profiles | 50 | 200 |
| origins per profile | 10 | 50 |
| cookie domains | 20 | 100 |
| storage keys | 2000 | 10000 |
| value size | 256 KB | 1 MB |
| IndexedDB records | 100 | 1000 |
| state bundle | 5 MB | 64 MB |
| state budget per profile | 5 MB | 64 MB |
| secret handle TTL | 5 min | 1 h |
| auth handoff | 10 min | 30 min |
| archived profile TTL | off (manual purge) | config (operator only) |

---

## 8. Tests

- `page_profile(action=ensure)` idempotent; `page_profile(action=get, name)`; derived status;
- multi-origin allowed/rejected; cross-origin header absent;
- cookie set/list/import/export; domain scope; public suffix rejected;
- localStorage/sessionStorage read/write/delete; session storage cleared on close;
- IndexedDB list/keys/get/put bounded; binary truncation;
- CacheStorage names/keys;
- state export/import encrypted; tamper fails;
- key backends: keyring, encrypted_file, env dev; no backend → fail closed; rotation;
- live default: state tools use live when a session is open; explicit persisted warns;
- live↔disk merge: live wins, live-absent = deletion, later expiry wins, stale checkpoint
  rejected; sessionStorage never persisted/restored; carrier truth;
- checkpoint: 10 actions/60 s policy, failed write keeps previous seq, recover last URL/tabs
  with lag warning, consistent barrier, 24 h rebuild with cookies + persistent IDB carrier;
- leases: many readers/one writer, TTL via FakeClock, heartbeat, audited force, pinned action;
- page_profile(action=clone): independent id/key/state; source unchanged;
- pause owner: auth and handoff share one `SESSION_PAUSED` owner;
- SSO redirect allowlist; SameSite=None requires Secure; partitioned cookie flag;
- state budget + compression; over-budget breakdown; prune;
- portable profile export/import/archive/manual purge; no master key in bundle;
  wrong pass/tamper/version -> `KEY_MISMATCH`/`STATE_CORRUPT`/`STATE_VERSION_UNSUPPORTED`;
  merge unions keys, replace is authoritative; POSIX `0600` / Windows protected DACL jailed bundle;
- toolset split: core stays 16, state adds profile/storage/secret (19); disabled tool ->
  `TOOL_DISABLED{group,hint}`;
- secret_handle add/fill/status/revoke; single-use; TTL; origin/field binding; never on
  disk/log/trace/snapshot; value never in tool arguments;
- state tools: cookies, localStorage (persisted) + sessionStorage (live-only), IDB/cache
  (persistent-only, bounded), budget breakdown, explicit prune.
- auth handoff pause/resume; refused action while paused; timeout; duplicate busy/attach;
  detach/attach result TTL; token single-use/fragment; terminal recoverable; lease pin;
  no note/token in audit or SQLite; egress/metadata deny; OAuth URL redaction; auth epoch
  stale/conflict; durable dispatch replay after restart;
- no plaintext in DB/logs/audit; keyring/backend failure fail-closed.

---

## 9. Anti-patterns

- Storing plaintext cookies/localStorage in SQLite.
- One-origin-only profile for a multi-origin app.
- Automating MFA/CAPTCHA or storing credentials.
- Exporting all IndexedDB by default.
- Writing storage without audit.
- Treating `profile.status` as a stored flag.
- Keyring-only with a plaintext fallback.
- Sharing a persistent `user_data_dir` between profiles.
- Auto-deleting profiles by TTL, age, or “unused” heuristics.
- Disk overwriting live state without merge.
- Exporting a profile bundle with the master key.
- Persisting ephemeral secret handles.

---

*End of STATE.*

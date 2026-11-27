# API / MCP — M3 state toolset (`page_profile`, `page_storage`, `page_secret`)

**Status:** M3-S4 implementation contract · **Tier:** PRIME+ · **Adoption:** greenfield
**Machine-readable twin:** [`../openapi/mcp-tools.yaml`](../openapi/mcp-tools.yaml).
**Exposure:** `PAGEHAND_TOOLSET=state` (19 tools = core 16 + these 3). Under `core` each
name is `TOOL_DISABLED{group,hint}` and never executes.

The core surface remains 16 tools (`docs/API-M2.md`). Nothing below adds a 20th tool.

---

## 1. `page_profile`

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `ensure\|get\|list\|archive\|delete\|clone\|export\|import\|rotate_key\|rotate_auth` | yes | operation |
| `name` | string | ensure/clone/import | profile name, 1–64 safe characters |
| `profile_id` / `profile_name` | string | get/archive/delete/export | resource selector |
| `source` | string | clone | source profile id (alias `source_profile_id`) |
| `force` | boolean | delete | required to delete a live profile; audited |
| `limit` / `offset` | integer | list | default 50, max 200; offset ≥ 0 |
| `include` | array | export | `cookies`, `local_storage`, `indexed_db`, `caches` |
| `bundle` / `path` | string | export/import | safe leaf ending in `.bin` under the bundle root |
| `mode` | `merge\|replace` | import | default `merge` |
| `passphrase_ref` | string | export/import | env var name; the passphrase is never an argument |
| `allow_persisted` | boolean | import | default `false`; import into a live profile is `PROFILE_BUSY` unless true |

Behaviour:
- `ensure` is idempotent by name; an archived name is `PROFILE_ARCHIVED`, a deleted name is
  `PROFILE_CONFLICT`. `status` is derived (`created|active|suspended`); it is never a column.
- `list` is bounded and paginated; deleted profiles are hidden, archived profiles remain.
- `delete` refuses a live profile (`PROFILE_BUSY{session_id,force_required}`); `force=true`
  audits and closes the session first. Archived profiles are never auto-deleted.
- `rotate_auth` refuses a profile with an open session (`PROFILE_BUSY{recoverable}`); close
  or hand off first, then rotate and re-authenticate. Rotation destroys the persistent
  `user_data_dir` (the response carries `persistent_home_cleared`) before the epoch moves,
  so a persistent cookie cannot survive a rotate+restart. `clone` copies persisted
  cookies/localStorage into a new profile and key. A live source must
  be checkpointed first (`PROFILE_BUSY{reason:"checkpoint_required"}`). Persistent
  IndexedDB/CacheStorage is copied only while closed and only into a persistent profile;
  otherwise `IDB_EXPORT_UNSUPPORTED`.
- `import` rejects a live target with `PROFILE_BUSY{recoverable}` unless
  `allow_persisted=true`; the imported checkpoint allocates the profile's one monotonic
  sequence `max(stored, live) + 1`.
- `rotate_key` rewraps the profile DEK only (AAD excludes `key_id`), is serialized with the
  store, and audits metadata. No plaintext key material is returned.
- `export/import` use the encrypted bundle in §4. A profile bundle is a portable shell;
  IDB/cache fidelity is reported honestly, never claimed.

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `PROFILE_NOT_FOUND`, `PROFILE_ARCHIVED`,
`PROFILE_CONFLICT`, `PROFILE_BUSY`, `KEY_BACKEND_UNAVAILABLE`, `IDB_EXPORT_UNSUPPORTED`,
`STATE_CORRUPT`, `STATE_VERSION_UNSUPPORTED`, `KEY_MISMATCH`, `STORAGE_TOO_LARGE`,
`STATE_WRITE_FAILED`, `ARTIFACT_PERMISSION_UNVERIFIED`, `CONFIG_INVALID`. The export
writes one protected bundle leaf; a mode/DACL that cannot be verified is
`ARTIFACT_PERMISSION_UNVERIFIED` and no bundle path is returned.

---

## 2. `page_storage`

Target selector: `session_id` (live) or `profile_id` / `profile_name` (persisted).
A live session answers `live_source:"live"`; a closed profile answers
`live_source:"persisted"`. A profile-scoped read while the profile is live defaults to
the live context. A profile-scoped write is refused with `PROFILE_BUSY{recoverable,
hint}` unless `allow_persisted=true`; `live=true` forces the live context. Writes to a
closed profile checkpoint a new profile-wide `seq = max(stored, session)+1`.

| Action | Arguments | Result |
|---|---|---|
| `cookie_set` | `cookie{name,value,domain,path,expires,httpOnly,secure,sameSite}` | one cookie |
| `cookie_list` / `cookie_export` | — | `cookies[]`, `count` |
| `cookie_delete` | `name`, optional `domain`,`path` | `deleted` count |
| `cookie_clear` | — | `deleted` count |
| `cookie_import` | `cookies[]` or a `storage_state` object | `imported` count |
| `storage_list` | `storage=local\|session`, optional `origin` | `items`, or `origins[]` |
| `storage_get` | `key` | `found`, `value` |
| `storage_set` | `key`, `value` | `oversized` flag |
| `storage_delete` / `storage_clear` | `key` / — | `deleted` / `cleared` |
| `idb_list` | optional `origin` | `databases[]` (persistent only) |
| `idb_store_list` | `db` | `stores[]` |
| `idb_keys` | `db`, `store`, `limit` | `keys[]` (default 100, cap 1000) |
| `idb_get` / `idb_put` / `idb_delete` | `db`, `store`, `key`, `value?` | value / written / deleted |
| `cache_list` | optional `origin` | `caches[]` |
| `cache_keys` | `name`, `limit` | `keys[]` (bounded) |
| `cache_delete` | `name` | `deleted` |
| `state_export` | `include`, `bundle`, `passphrase_ref` | manifest + path + bytes |
| `state_import` | `bundle`, `mode`, `passphrase_ref`, `allow_persisted` | profile + checkpoint seq |
| `state_prune` | `origins[]`, `carriers[]` | checkpoint + bytes |

Common optional arguments: `live: boolean` (force live) and `allow_persisted: boolean`
(explicit persisted access while a session is open). Unknown arguments are rejected with
`TOOL_ACTION_INVALID`.

Rules:
- `sessionStorage` is live-only: a persisted read/write is `TOOL_ACTION_INVALID{reason:
  "live_only"}` and it is never restored from a checkpoint.
- IndexedDB and CacheStorage require `context_mode=persistent` and a live session; an
  ephemeral profile returns `IDB_EXPORT_UNSUPPORTED{reason:"ephemeral"}`. Carrier truth is
  never a false success.
- Values are bounded (2 000 keys, 1 MB value cap); an over-budget persisted state is
  `STORAGE_TOO_LARGE` with a `breakdown` of cookies/local_storage/indexed_db/caches.
  Nothing is silently dropped; `state_prune` removes only named origins/carriers.
- Cookie/storage values appear only in explicit results, never in audit, trace or logs.

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `SESSION_NOT_FOUND`, `PROFILE_NOT_FOUND`,
`PROFILE_BUSY`, `IDB_EXPORT_UNSUPPORTED`, `STORAGE_TOO_LARGE`, `STATE_CORRUPT`,
`STATE_VERSION_UNSUPPORTED`, `KEY_MISMATCH`, `STATE_WRITE_FAILED`,
`ARTIFACT_PERMISSION_UNVERIFIED`, `CONFIG_INVALID`, `POLICY_BLOCKED`. `state_export`
writes one protected bundle leaf through the one SecureFile owner; an unproven mode/DACL
is `ARTIFACT_PERMISSION_UNVERIFIED` and no bundle path is returned.

---

## 3. `page_secret`

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `add\|fill\|status\|revoke` | yes | operation |
| `source` | `env\|file\|prompt` | add | where the value comes from |
| `name` | string | add | env var name or jailed file leaf — **never the value** |
| `allowed_origins` | array | add | 1–10 exact `scheme://host[:port]` origins |
| `allowed_fields` | array | add | optional field-name allowlist |
| `ttl_ms` | integer | add | default 5 min, hard cap 1 h |
| `handle` | string | fill/status/revoke | opaque handle |
| `session_id`, `element_id`, `field` | string | fill | target page and field |

Rules:
- The value is memory-only, held in a zeroizable buffer, used once, and destroyed on use,
  revoke or expiry. It is never written to disk, audit, trace, snapshot or a tool result.
- `fill` compares the current page origin with `allowed_origins` **before** any dispatch. A
  lookalike host is `SECRET_ORIGIN_MISMATCH` and the audit records only the mismatch, not the
  value. A field outside `allowed_fields` is `SECRET_HANDLE_INVALID`.
- Expired, unknown and already-used handles are `SECRET_HANDLE_INVALID`.
- A `source=file` leaf is protected like every other private file: a mode/DACL that cannot
  be verified is `ARTIFACT_PERMISSION_UNVERIFIED` **before** any byte is read (the same
  fail-closed owner as exports/bundles; no second definition).
- `prompt` is not available in this process (`HANDOFF_UNAVAILABLE`); it will be wired to the
  native handoff in a later slice.

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `SECRET_HANDLE_INVALID`,
`SECRET_ORIGIN_MISMATCH`, `AUTH_REQUIRED`, `HANDOFF_UNAVAILABLE`, `CONFIG_INVALID`,
`ARTIFACT_PERMISSION_UNVERIFIED`.

---

## 4. Bundle format (encrypted, portable)

```
PHB1 | version u8 | salt[16] | manifest_len u32 | manifest_json | nonce[12] | AES-256-GCM ciphertext
```

- `manifest_json` is value-free: `format`, `version`, `kind`, `profile_id`, `name`,
  `created_ms`, `counts{cookies,local_storage,indexed_db,caches}`, `include[]`.
- The key is derived from an operator passphrase with scrypt (N=2^14, r=8, p=1); the bundle
  contains **no master key**.
- `manifest_json` is the AEAD AAD: a tampered manifest or ciphertext fails authentication.
- Errors: missing/tampered structure → `STATE_CORRUPT`; unsupported version →
  `STATE_VERSION_UNSUPPORTED`; wrong passphrase/authentication → `KEY_MISMATCH`.
- Files are written atomically and protected (POSIX `0600`/`0700`; Windows protected DACL,
  verified) under a jailed root; a failed import writes
  no state (validate → one checkpoint write). `merge` keeps the target's values where the
  bundle has no key; `replace` uses the bundle state.

---

## 5. Errors added by this surface

`SECRET_ORIGIN_MISMATCH`, `SECRET_HANDLE_INVALID`, `IDB_EXPORT_UNSUPPORTED` now have real
producers. `AUTH_STALE`/`AUTH_CONFLICT` are produced by the M3-S4 auth epoch guard (below).

---

## 6. `page_handoff` (M3-S4)

`request` is **blocking by default** and returns only a terminal state:
`completed | timeout | aborted | cancelled | failed`. It never returns a `waiting_human`
payload. While paused, every session tool except `page_handoff(attach|status|cancel)` and
`page_session(resume|close|pause)` returns `SESSION_PAUSED`.

| Action | Arguments | Result / error |
|---|---|---|
| `request` | `session_id`, `reason`, `instructions`≤2000, `checklist[]`, `timeout_ms` (default 10 min, cap 30), `result_ttl_ms` (default 10 min, cap 30), `transport`, `wait=true`, `attach` | completed payload (snapshot/diff/note/checkpoint) or a terminal error |
| `request(wait=false)` | same | `{handoff_id, console_url, state:"waiting_human", expires_ms}` |
| `attach` | `handoff_id`, `wait=true` | blocks/joins; returns the stored completed payload within `result_ttl`; terminal errors otherwise |
| `status` | `handoff_id` or `session_id` | metadata only; never a polling substitute |
| `cancel` | `handoff_id` or `session_id` | `HANDOFF_CANCELLED` for the blocked call; session paused |
| `events` | optional ids | bounded `handoff_*` metadata events |

- `handoff_token` is 256-bit and only in the URL fragment (`#token=…`); `resume_token` is
  console-only, single-use and never appears in a tool result.
- Duplicate request → `HANDOFF_BUSY{handoff_id, attachable:true}`; `attach=true` joins.
- Timeout/abort/cancel leave the session paused and recoverable via
  `page_session(action=resume|close)`; a new handoff is allowed (no stale busy).
- `url_fallback` is loopback-only. `transport=remote_display` without the explicit TLS +
  allowlist policy is `HANDOFF_DENIED`; there is no public bind.
- Errors: `HANDOFF_DISABLED` (full autonomy), `HANDOFF_BUSY`, `HANDOFF_TIMEOUT`,
  `HANDOFF_ABORTED`, `HANDOFF_CANCELLED`, `HANDOFF_TOKEN_INVALID`, `HANDOFF_DENIED`,
  `HANDOFF_FAILED`, `HANDOFF_RESULT_EXPIRED`, `SESSION_PAUSED`, `SESSION_LEASED`.

## 7. Session pause/resume and auth epoch

- `page_session(action=pause, reason=auth|mfa|captcha|reauth|…)` is a thin alias for
  `page_handoff(request, wait=false)`; it does not pause independently.
- `page_session(action=resume)` on a paused session unpauses the same page; a suspended
  session still uses the checkpoint recovery path. `close` is allowed while paused.
- `page_profile(action=rotate_auth)` advances `auth_epoch` (audited, `page_profile` only).
  A checkpoint written before the rotation is `AUTH_STALE`; presenting that rejected epoch
  again is `AUTH_CONFLICT`. A rotating profile refuses clone with `AUTH_CONFLICT`.

## 8. Egress and redaction (applies to existing tools)

- `page_nav(goto)`, `page_act(navigate)`, `page_extract(action=navigate)` and link
  `page_invoke` use one egress guard: http/https only, no userinfo, all resolved addresses
  denied for loopback/private/link-local/ULA/metadata → `POLICY_BLOCKED` before dispatch.
  `PAGEHAND_EGRESS_ALLOW_PRIVATE=true` is the only, audited opt-in.
- OAuth/SAML values (`code`, `state`, `SAMLResponse`, `access_token`, `id_token`,
  `refresh_token`, `assertion`, `ticket`) are masked in query and fragment in trace,
  events, nav/observe payloads, errors and handoff snapshots.


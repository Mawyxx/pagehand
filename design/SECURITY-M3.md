# SECURITY — M3 (profiles, keys, SQLite)

**Tier:** PRIME+ · **Status:** S1 accepted, S2/S3/S4 implemented · **Owner:** Builder/Guardian of the change set.

## Assets and data classes
| Asset | Class | Where | Protection |
|---|---|---|---|
| profile name / lifecycle | internal | `profiles` SQLite table | 0600 file, 0700 dir, local-only |
| wrapped profile DEK | secret | `profile_keys.wrapped_dek` | AES-256-GCM wrap; master from backend |
| master key | secret | keyring / sealed file / env (dev only) | never logged or persisted plaintext |
| profile state | confidential | `profile_state.ciphertext` | AES-256-GCM; ciphertext-only columns (S2 writes) |
| session manifest | confidential | `session_manifests.manifest` blob | ciphertext blob (S3 writes) |
| persistent context dir | confidential | `<persistent_root>/<profile_id>` (native browser state) | 0700, per profile, never shared |
| audit metadata | internal | process audit ring | tool/action/result only, no values |

## Trust boundaries
1. MCP stdio client → tool router: schema/allowlist at the boundary; no new tool.
2. Application → `ProfileStore`/`KeyBackend` ports: no concrete I/O in core.
3. Adapter → OS keyring / filesystem / SQLite: fail closed, private modes.
4. Key backend chain: keyring → encrypted file → dev env; the last step is forbidden in
   `production`/`staging`.

## Threats and controls (10Q summary)
| # | Threat | Control | Evidence |
|---|---|---|---|
| 1 | untrusted profile name | 1–64 safe-character allowlist | `validate_name` + T-212 |
| 2 | cross-profile access | session is bound to one profile id; attach is explicit | T-213/T-214/T-216 |
| 3 | IDOR by profile id | unknown id is `PROFILE_NOT_FOUND`; deleted/archived refuse | T-333/T-335 |
| 4 | password/token in profile rows | no secret columns; DEK is wrapped; audit is metadata-only | T-337 |
| 5 | path traversal on DB/key file | fixed `db_path`/`key_root`; no caller path concatenation | T-314/T-319 |
| 6 | DB file world-readable | 0600 file / 0700 dir requests | T-314 |
| 7 | tampered ciphertext/DEK | AES-GCM `KEY_MISMATCH` | T-301/T-608 |
| 8 | no key backend available | `KEY_BACKEND_UNAVAILABLE`, never plaintext | T-305 |
| 9 | dev key in prod | `CONFIG_INVALID` panic on start | T-306 |
| 10 | replay/double open | `PROFILE_BUSY` + attach lease; delete requires audited force | T-213/T-602 |

## Crypto design
- AES-256-GCM, 12-byte random nonce per seal, 32-byte DEK (`os.urandom`).
- Master derivation: scrypt (N=2^14, r=8, p=1, 32-byte output) when a password-like secret
  must be stretched; HKDF-SHA256 separates contexts (`dek`, `state`, `keyfile`).
- AAD = `pagehand:dek:v1:<profile_id>`; `key_id` is deliberately excluded so rotation is a
  rewrap of the DEK, not a re-encryption of profile data.
- No custom cipher, no static IV, no plaintext fallback, no key material in errors/logs.

## Authorization model
- Single local principal (`owner_id`) in S1; no multi-tenant claim. Resource-scoped rule is
  profile-id scoping: a session belongs to exactly one profile and a profile has at most one
  live session unless `attach=true`.
- `page_session` remains the only lifecycle entry; there is no listing/deletion tool in S1.
  Application-level `ProfilesService.archive/delete` is the owner of lifecycle changes.

## Retention and deletion
- Archived rows are never auto-deleted. `delete` is explicit; a live profile requires
  `force=true`, which audits and closes the session first.
- DB/key files are local runtime files; the runbook covers backup/restore and rotation.
- No PII inventory expansion in S1: profile names are operational labels, not user data.

## Supply chain
- `cryptography==50.0.2` and `keyring==25.7.0` are pinned in `pyproject.toml` and
  `requirements-check.txt`; `dependency-audit` runs `pip-audit --no-deps`.
- Standard library `sqlite3` only; no ORM, no dynamic SQL.

## Evidence
- `crypto-params-gate`, `migration-path-only`, `schema-drift`, `path-escape-gate`,
  `err-variant-gate`, `no-ddl-in-app`, `coverage-critical-100` (profiles/keys/AEAD).
- `docs/RUNBOOK-M2.md` §8/§9 records the S1 operations and deferred slices.

## Profile state inventory (S2)

| Asset | Class | Owner | Notes |
|---|---|---|---|
| cookies | confidential (auth) | `domain/state`, `adapters/playwright/state` | httpOnly/secure flags preserved; values never logged |
| localStorage | confidential (auth) | `domain/state`, `adapters/playwright/state` | per-origin bounded map; live wins per key |
| sessionStorage | confidential (tab-only) | `adapters/playwright/state` | read for the live merge only; **never persisted** (T-214) |
| IndexedDB | confidential (app state) | persistent context | carrier `persistent` or `unsupported`; never claimed portable |
| CacheStorage / service-worker caches | confidential (app state) | persistent context | carrier `persistent` or `unsupported` |
| checkpoint metadata (`seq`, `last_url`, `tabs`, `consistent`) | confidential | `domain/checkpoint` | inside the encrypted payload, not a plaintext column |

**No plaintext invariant.** `profile_state` has only `version · nonce · ciphertext · aad ·
updated_ms`; the checkpoint envelope (including URLs and storage values) is compressed and
sealed before insert. Tests read the raw ciphertext column and assert cookie/localStorage
values are absent (`tests/integration/test_m3_state_sqlite.py`).

**Bounds and no silent loss.** 2 000 keys, 256 KB default / 1 MB hard value cap, 1 000 IDB/cache
names, 5 MB default budget (64 MB cap). A breach is `STORAGE_TOO_LARGE` with a
`breakdown` by cookies/local_storage/indexed_db/caches; pruning is explicit
(`StateService.prune`), never implicit. Compression is zlib before AEAD; the stored size is
what the budget measures.

**Retention and deletion.** Profile state is retained while the profile row exists. There is
no TTL auto-purge: archived/deleted profiles are not auto-removed (`STATE.md` §6). Explicit
`page_profile(action=delete)` removes the row; `profile_state` and `session_manifests`
cascade via `ON DELETE CASCADE`, and `StateService.delete` drops the vault row. A persistent
context directory is removed only by the explicit delete path. Export/import of state
bundles is S3; S2 ships the encrypted vault primitives and does not claim a portable bundle.

## S3 assets and controls

| Asset | Class | Where | Protection |
|---|---|---|---|
| profile lifecycle/list | internal | `profiles` table | 0600 DB, derived status, bounded list |
| wrapped DEK (rotation) | secret | `profile_keys` | rewrap-only, audit metadata |
| portable bundle | confidential | `runtime/state/*.bin` | scrypt + AES-256-GCM, 0600, jailed leaf |
| bundle passphrase | secret | operator env ref | never a tool argument or bundle field |
| one-shot secret value | secret | process memory only | zeroizable bytearray, TTL ≤1 h, single use |
| secret source reference | internal | env var / jailed file leaf | no value in arguments/audit/trace |
| IndexedDB/cache records | confidential | persistent context | live + persistent only; bounded |

Trust boundaries and threats:

| # | Threat | Control | Evidence |
|---|---|---|---|
| 1 | state tool hidden by toolset | closed `TOOLSET_TOOLS` + `TOOL_DISABLED{group,hint}` before auth/route | T-618 |
| 2 | unbounded profile listing | limit ≤200, offset ≥0, derived counts | T-619 |
| 3 | plaintext/master key in a bundle | passphrase KDF, value-free manifest, AEAD | T-620 |
| 4 | wrong pass/tamper/version partial import | validate → one persist, named errors | T-621 |
| 5 | bundle merge deletes target auth | union merge; replace is explicit | T-622 |
| 6 | secret replayed on lookalike origin | exact origin normalisation before dispatch + audit | T-391/T-623 |
| 7 | secret in args/audit/trace/disk | source reference only, metadata audit, zeroize | T-623 |
| 8 | secret handle reuse | single-use; expired/used → `SECRET_HANDLE_INVALID` | T-623 |
| 9 | false IDB/cache success | carrier truth, persistent-only, `IDB_EXPORT_UNSUPPORTED` | T-624 |
| 10 | silent state loss over budget | `STORAGE_TOO_LARGE{breakdown}`, explicit prune | T-624 |
| 11 | bundle path escape | leaf regex + resolve + parent check + `POLICY_BLOCKED` | T-621 |

Crypto for bundles: scrypt (N=2^14, r=8, p=1) over an operator passphrase, a fresh 16-byte
salt per bundle, AES-256-GCM with a fresh 12-byte nonce, AAD = the value-free manifest
bytes. The bundle never contains the profile master key or the DEK. Wrong passphrase and
ciphertext tamper are `KEY_MISMATCH`; structural/manifest corruption is `STATE_CORRUPT`;
a newer version is `STATE_VERSION_UNSUPPORTED`.

Secret handles: exact `scheme://host[:port]` matching (no wildcards), optional field
allowlist, default 5 min / hard cap 1 h, single use, zeroize on use/revoke/expiry. The value
comes from `env` or a jailed `file` leaf; `prompt` is honestly unavailable until the native
handoff slice.

## S4 assets and controls (handoff, egress, auth epoch, dispatch)

| Asset | Class | Where | Protection |
|---|---|---|---|
| handoff token | secret | URL fragment only; digest in memory | 256-bit, single console connect, never in query/log |
| resume token | secret | console-only; digest in memory | single-use, session+TTL bound, never in a tool result |
| handoff note | confidential | terminal result (agent) | audit stores length only, never content |
| dispatch row | internal | `dispatch_log` (SQLite) | key/digest/status only; no payload values |
| profile auth epoch | internal | `profiles.auth_epoch` + checkpoint envelope | stale/reuse is a named refusal |

Trust boundaries and threats:

| # | Threat | Control | Evidence |
|---|---|---|---|
| 1 | a page forges the return button | no DOM path; console-only resume token; native pixels M7 | T-316/T-630 |
| 2 | reusable or query-string token | fragment-only, single-use, constant-time digest compare | T-317/T-630 |
| 3 | public console bind / remote without TLS | loopback-only `url_fallback`; remote requires TLS + allowlist | T-318/T-630 |
| 4 | second writer during a long pause | write lease pinned for the whole handoff; force audited | T-387/T-629 |
| 5 | timeout resolves twice / wedged session | synchronous claim + one `_finish`; terminal is recoverable | T-338/T-629 |
| 6 | credentials in a note/log | note returned to the caller, audit records length only | T-319/T-630 |
| 7 | SSRF to loopback/private/metadata | scheme + userinfo + all resolved addresses; explicit audited opt-in | T-393/T-631 |
| 8 | DNS rebinding | resolve-then-check every A/AAAA; unresolved fails closed | T-393/T-631 |
| 9 | OAuth/SAML URL secrets in sinks | redact query + fragment at trace/events/errors/output | T-394/T-632 |
| 10 | pre-rotation credential reuse | profile auth epoch; `AUTH_STALE` then `AUTH_CONFLICT`; rotating clone refused | T-390/T-632 |
| 11 | double POST after restart | SQLite dispatch row + partial unique index; released tombstone | T-395/T-632 |
| 12 | idempotency storing values | keyed hash + digest + status only; table inspected | T-395/T-632 |

Egress is config-only for private opt-in (`PAGEHAND_EGRESS_ALLOW_PRIVATE`) and audited. A tool
argument cannot enable it. The resolve step is the `HostResolver` port; production uses
`SystemResolver`, tests use a deterministic resolver. No public listener exists in M3:
`url_fallback` is a loopback URL, and the Web console process is M7.


# ARCH — M3 (durable profiles, keys, checker depth)

**Tier:** PRIME+ · **adoption_mode:** greenfield · **Status:** S1 accepted; S2 implemented; S3 implemented; S4 implemented (PHASE 0.5/4.7).
**Scope of this artifact:** M3-S1 + M3-S2 + M3-S3 + M3-S4. Later slices extend the same owners; they do
not add a second store, key backend, profile lifecycle or tool registry.

## Context map
- Capability slices: `profiles` · `keys` · `durable-store` · `checker-depth`.
- Layer-first Skin preserved: `domain → application → ports → adapters → interfaces`.
- `composition.py` remains the only wiring root. No SQLite/key adapter is constructed in
  application or transport code.
- The 16-tool MCP surface is unchanged for `core`. `Toolset.STATE` adds `page_profile`,
  `page_storage`, `page_secret` (19 total); `TOOLSET_TOOLS` is the closed mapping, the
  router returns `TOOL_DISABLED{group,hint}` outside the profile, and the server registers
  only enabled names (ADR 0047). Profile listing/archival/clone/rotation live here;
  `page_session(open)` still accepts `profile_name`, `profile_id` and `attach`.

## Modules and owners
| Concern | Owner | Layer |
|---|---|---|
| profile lifecycle/status | `domain.profile.Profile` | domain |
| key AAD/cipher constants | `domain.keys` | domain |
| profile delivery | `application.profiles.ProfilesService` | application |
| DEK ensure/unwrap/rotate | `application.keys.KeyService` | application |
| session/profile lease | `application.session.SessionRegistry` | application |
| profile persistence | `ports.profiles.ProfileStore` | port |
| key master | `ports.keys.KeyBackend` | port |
| SQLite connection/pragmas | `adapters.sqlite.db` | adapter |
| versioned migrations | `adapters.sqlite.migrate` + `migrations/*.sql` | adapter |
| SQLite store | `adapters.sqlite.profiles.SqliteProfileStore` | adapter |
| in-memory fallback | `adapters.memory.profiles.InMemoryProfileStore` | adapter |
| AEAD/KDF | `adapters.crypto.aead` | adapter |
| key backend chain | `adapters.crypto.keys` | adapter |
| state bounds/merge/payload | `domain.state` | domain |
| checkpoint policy/seq/phases | `domain.checkpoint` | domain |
| lease value/TTL rules | `domain.lease` | domain |
| state capture/restore | `ports.state.StateCapture` | port |
| ciphertext vault | `ports.state.StateVault` | port |
| AEAD port | `ports.crypto.Cipher` | port |
| persistent context dir | `ports.home.ProfileHome` | port |
| state orchestration | `application.state.StateService` | application |
| checkpoint autosave/recovery | `application.checkpoint.CheckpointService` | application |
| session phases/idle/pin | `application.session.SessionRegistry` | application |
| read/write leases | `application.leases.LeaseRegistry` | application |
| Playwright storage capture | `adapters.playwright.state.PlaywrightStateCapture` | adapter |
| SQLite state vault | `adapters.sqlite.state.SqliteStateVault` | adapter |
| persistent home jail | `adapters.fs.profile_home.FsProfileHome` | adapter |
| handoff FSM/policy/tokens | `domain.handoff` | domain |
| handoff coordinator | `application.handoff` + `handoff_support/return/ops/admin` | application |
| egress classification | `domain.egress` | domain |
| egress resolve-then-check | `application.egress.EgressGuard` | application |
| auth epoch stale/reuse | `domain.auth_epoch.AuthEpochGuard` | domain |
| dispatch record | `domain.dispatch.DispatchRecord` | domain |
| durable dispatch store | `ports.dispatch.DispatchStore` · `adapters.sqlite.dispatch.SqliteDispatchStore` | port/adapter |
| handoff console transport | `ports.handoff.HandoffConsole` · `adapters.handoff.loopback.LoopbackConsole` | port/adapter |
| token/timer/DNS | `ports.tokens` · `ports.timer` · `ports.net` + system adapters | port/adapter |

## Public API
- No new tool. `page_session(action=open)` resolves `profile_name` or `profile_id`; an
  existing live session is returned only with `attach=true`, otherwise `PROFILE_BUSY` carries
  `session_id` and `attachable`. `context_mode` comes from config and a mode conflict is
  `PROFILE_BUSY`.
- S2 adds `page_session` actions without adding a tool: `checkpoint`, `recover`, `resume`,
  `touch`, `pin`. `open/close/list` keep their S1 envelope and `close` checkpoints first when
  state persistence is configured.
- `page_capabilities` reports `core=16`, `state=19` (implemented) and `full=30`
  (`INVESTIGATE`/UNMET; ADR 0059 supersedes the earlier 27 target). No 20th tool exists.
- S4 keeps the same 19 tools. `page_handoff` is a real coordinator: `request` (blocking by
  default), `attach`, `status`, `cancel`, `events`. `page_session(action=pause)` is a thin
  alias; `resume|close` work while paused. `page_profile(action=rotate_auth)` bumps the
  profile auth epoch; no new tool.

## Data flow (S2)

```
checkpoint
  session.page --StorageState--> PlaywrightStateCapture
    -> domain.merge_state(disk, live)        # live wins; deletions propagate
      -> enforce_budget (compressed bytes)   # STORAGE_TOO_LARGE{breakdown}
        -> encode_checkpoint(seq,last_url,tabs,consistent,state)
          -> zlib(PHZ1) -> AES-256-GCM(state_aad(profile_id))
            -> SqliteStateVault.save (BEGIN IMMEDIATE -> profile_state)
              -> session.seq only after success   # failed write keeps n-1

recover/resume
  profile_state -> AEAD open -> decode_checkpoint -> merge barrier?
    -> Recovery{seq,last_url,tabs,lag_ms,warning}
      -> StateCapture.restore(cookies/localStorage)   # sessionStorage never restored
        -> SessionRegistry.resume (new page) + phase graph

lease
  LeaseRegistry.acquire(read|write)
    -> one write per session; SESSION_LEASED{owner,expires_at}
      -> begin_action pins in-flight -> force => SESSION_BUSY (never interleaves)
        -> end_action renews -> TTL/heartbeat reclaims after expiry

idle / lifetime
  CheckpointService.suspend_idle -> force(consistent=in_flight==0) -> sessions.suspend
  CheckpointService.expire_due   -> force -> SESSION_EXPIRED{recoverable:true}
```

## S1 data flow

```
page_session(open profile_name/profile_id)
  → ProfilesService._resolve (ensure idempotent by name)
    → Profile.ensure_openable (created only; archived/deleted refused)
      → SessionRegistry.open(profile_id, profile_name, attach)
        → PROFILE_BUSY{session_id,attachable} | live session
          → derived status = active (live) | created | suspended (archived)

profile ensure
  → ProfileStore.ensure (INSERT OR IGNORE by unique name)
    → KeyService.ensure_dek (when a backend is enabled)
      → backend.wrap(DEK, aad=profile_id; AAD excludes key_id)
        → ProfileStore.save_key (one row per profile)

migration
  composition → SQLite connect (WAL/FULL/FK/busy_timeout)
    → migrate.apply (user_version gate → *.sql in order → schema_migrations checksum)
      → SqliteProfileStore
```

## Aggregates / consistency
- Profile aggregate invariant: one lifecycle row per name; `created → archived → deleted`
  only; deleted is terminal; no `active` column exists. Status is derived from the registry.
- `profile_keys` is one wrapped DEK per profile, FK cascade from `profiles`.
- `profile_state` is ciphertext-only (`nonce`, `ciphertext`, `aad`); there is no plaintext
  column to forget to encrypt.
- Migration = one transaction per file; `schema_migrations` records checksum; a newer
  `user_version` or a checksum drift fails closed with `DB_SCHEMA_UNSUPPORTED`.
- `delete` refuses a live profile unless `force=true`; the force path writes an audit record
  and closes the session first. Nothing auto-purges archived profiles.

## Dependency rules
- Domain has no I/O, clock, environment or crypto library import.
- Application depends on `ProfileStore`/`KeyBackend` protocols only.
- Adapters do not import application/interfaces.
- SQLite DDL exists only in `adapters/sqlite/migrations/*.sql`; Python executes the path.

## Quality scenarios
| Stimulus | Source | Response | Measure |
|---|---|---|---|
| same profile name opened twice | client | second call is `PROFILE_BUSY` or same lease with `attach` | one page opened |
| process restart after 24h | crash/restart | profile still listed, status `created`/`suspended` | no lost row, no persisted `active` |
| two writers ensure one name | parallel | one row, same profile id | unique constraint |
| tampered DEK/ciphertext | disk | `KEY_MISMATCH`, no plaintext | fail closed |
| no keyring/key file/dev flag | startup | `KEY_BACKEND_UNAVAILABLE` | no plaintext fallback |
| newer schema opened by old build | rollout | `DB_SCHEMA_UNSUPPORTED` | no downgrade |

## Evolution plan
- S2 (implemented): encrypted `profile_state` checkpoint envelope, live-wins merge, carrier
  truth, pure autosave policy, idle suspend/resume, read/write leases, 24 h rebuild.
- S3 (implemented): `page_profile`/`page_storage`/`page_secret` under `Toolset.STATE`,
  encrypted passphrase bundles (profile/state), clone/rotate, cookie/web-storage/IDB/cache
  tools with carrier truth and budget, origin-bound single-use secret handles (ADR 0047/0048).
- S4 (implemented): blocking handoff FSM with exactly-once terminal resolution, loopback
  `url_fallback`, console-only resume tokens, lease pinning, detach/attach + result TTL,
  egress resolve-then-check, OAuth/SAML redaction at every sink, profile auth epoch and a
  SQLite `dispatch_log`. Origin allowlist remains M4; secret prompt remains M7.
- S5: IndexedDB export/capability-gap reporting.
No dual-write: the in-memory store is selected only when `PAGEHAND_DURABLE_PROFILES` is off;
it is never a cache in front of SQLite.

## Decisions (ADR)
- `docs/adr/0043-m3-sqlite-schema-ciphertext.md` — SQLite schema/DDL path/ciphertext-only.
- `docs/adr/0044-m3-key-backend-aad-rotation.md` — key chain, AAD, rotation.
- `docs/adr/0045-m3-state-vault-merge-carrier.md` — encrypted vault, live-wins merge, carrier truth.
- `docs/adr/0046-m3-checkpoint-lease-idle.md` — checkpoint policy/tick, phase graph, leases.
- `docs/adr/0047-m3-state-toolset-bundles.md` — state toolset, bundle format, clone/rotate.
- `docs/adr/0048-m3-secret-handles-origin.md` — memory-only handles, origin/field binding.
- `docs/adr/0049-m3-handoff-fsm-tokens.md` — handoff FSM, tokens, loopback `url_fallback`.
- `docs/adr/0050-m3-egress-redaction-auth-epoch-dispatch.md` — egress, redaction,
  auth epoch, durable dispatch.

## Deferred entries
`T-386` (handoff pause), `T-388` (origin allowlist) and `T-395` (IDB export) remain locked
and deferred to S4–S5. S4 activates `T-386`/`T-387`/`T-388` (handoff pause, lease conflict,
terminal recovery) through T-625…T-629 and `T-390`/`T-393`/`T-394`/`T-395`
(auth epoch, egress, redaction, value-free dispatch) through T-630…T-632. Origin allowlist
(`ORIGIN_NOT_ALLOWED`) and native console pixels stay deferred to M4/M7. `design/M3-ERROR-OWNERSHIP.yaml` names the producer
slice for every new error; an explicit deferral is never reported as a green test.

## S2 quality scenarios
| Stimulus | Source | Response | Measure |
|---|---|---|---|
| same cookie on disk and live | live page | live value wins; later positive expiry kept | T-213/T-214 |
| cookie/local key removed live | live page | disk key removed; unvisited origin kept | T-213 |
| state over budget | capture | `STORAGE_TOO_LARGE` + breakdown, no partial write | T-308 |
| checkpoint write fails | disk/fs | previous `seq` kept; named error | T-307/T-394 |
| stale checkpoint applied | recover | `STALE_CHECKPOINT` | T-301/T-393 |
| autosave due | 10 actions/60 s | one checkpoint via explicit tick | T-306 |
| idle 30 min | no tool call | checkpoint + suspended; resume restores last URL | T-312 |
| second writer | another agent | `SESSION_LEASED{owner,expires_at}` | T-386 |
| force during action | operator | `SESSION_BUSY`; lease pinned | T-391 |
| 24 h rebuild | process restart | cookies + persistent IDB carrier recovered; no expiry | T-404 |

## S3 data flow

```
page_profile
  list -> store.list -> slice(limit<=200,offset)          # T-619
  clone -> source state (persisted only) -> new profile+DEK -> persist seq=1
  rotate_key -> KeyService.rotate (rewrap DEK) -> audit    # ADR 0044
  export -> state_subset -> enforce_budget -> manifest(AAD) -> scrypt -> AES-GCM -> 0600 file
  import -> split -> scrypt(passphrase) -> AEAD -> parse -> merge|replace -> one persist

page_storage
  live -> StorageOps(page) -> bounds/origin check -> cookies/web/IDB/cache
  persisted -> StateService.load -> mutate -> StateService.persist(seq+1)
  state_export/import -> BundleService; state_prune -> StateService.prune

page_secret
  add -> SecretSource(env|file) -> bytearray handle (TTL<=1h, origins, fields)
  fill -> origin check -> ActionService.fill -> zeroize+consume -> audit(metadata)
```

## S3 quality scenarios
| Stimulus | Source | Response | Measure |
|---|---|---|---|
| state tool under core | client | `TOOL_DISABLED{group,hint}` | no page call, T-618 |
| 201 profile list | client | `TOOL_ACTION_INVALID` | bounded page, T-619 |
| export then import | operator | same cookies/localStorage, no master key | T-620 |
| wrong pass / tamper / newer version | disk | `KEY_MISMATCH`/`STATE_CORRUPT`/`STATE_VERSION_UNSUPPORTED` | no partial write, T-621 |
| bundle merge vs replace | operator | union vs authoritative | T-622 |
| secret on another origin | lookalike host | `SECRET_ORIGIN_MISMATCH`, no fill, audit without value | T-391/T-623 |
| ephemeral IDB read | client | `IDB_EXPORT_UNSUPPORTED` | no false empty success, T-624 |
| state over budget | write | `STORAGE_TOO_LARGE{breakdown}` | no silent drop, T-624 |

## S4 data flow

```
page_handoff(request, wait=true)
  -> HandoffCoordinator: autonomy check -> dedupe -> policy reason/transport/timeouts
    -> write lease acquire -> pin_write -> sessions.pause(handoff_id)
      -> tokens.mint (handoff 256-bit, resume console-only) -> console.open(loopback URL)
        -> Timer.schedule(timeout) -> block on one asyncio.Future
          -> terminal only: completed | timeout | aborted | cancelled | failed

return_control(resume_token)
  -> digest lookup -> claim (synchronous, exactly once) -> CheckpointService.force
    -> snapshot + diff + note -> sessions.unpause -> store result for result_ttl
      -> future.set_result(completed) -> blocked call returns once

page_nav/act navigate/extract action/invoke link
  -> NavigationSupervisor.check_egress -> EgressGuard.parse_target
    -> resolve every address -> deny loopback/private/link-local/ULA/metadata
      -> POLICY_BLOCKED before the page call (audited config opt-in only)

checkpoint
  -> StateService.checkpoint -> Checkpoint(auth_epoch=profile.auth_epoch)
recover/resume/clone/import
  -> AuthEpochGuard: blob<current -> AUTH_STALE; rejected blob reused -> AUTH_CONFLICT

invoke/act claim
  -> DispatchLedger -> SqliteDispatchStore (key/digest/status only)
    -> restart -> EXISTING (no second POST); released row -> reconcile not_applied
```

## S4 quality scenarios
| Stimulus | Source | Response | Measure |
|---|---|---|---|
| second handoff while one waits | client | `HANDOFF_BUSY{handoff_id,attachable}`; attach joins | T-339/T-629 |
| return arrives at the timeout boundary | console/timer | exactly one terminal; late return rejected | T-338/T-626 |
| client disconnects | transport | `detached`, console continues, attach replays result | T-335/T-628 |
| attach after result TTL | client | `HANDOFF_RESULT_EXPIRED`; session paused | T-337/T-628 |
| 20 min handoff + second writer | another agent | `SESSION_LEASED{owner,expires_at}`; force `SESSION_BUSY` | T-387/T-629 |
| checkpoint fails on return | disk | `HANDOFF_FAILED`; session paused | T-626 |
| page renders a fake return button | page | no route without resume token; pixels M7 | T-316/T-630 |
| URL `?code&SAMLResponse` in a reading | page | no secret in trace/events/errors/output | T-394/T-632 |
| metadata/private/rebinding target | page/agent | `POLICY_BLOCKED`, no dispatch | T-393/T-631 |
| pre-rotation checkpoint after rotate | disk | `AUTH_STALE`, then `AUTH_CONFLICT` on reuse | T-390/T-632 |
| crash after a committed claim | restart | replay is `EXISTING`; no second POST | T-395/T-632 |

## Anti-patterns avoided
Persisted `active`; second profile store; plaintext profile state; key id inside AAD;
auto-deleting archived profiles; DDL in application code; a 20th tool or a state tool in
`core`; swallowing keyring errors into a dev fallback; persisting sessionStorage; claiming
IDB portability for an ephemeral profile; assigning `seq` before the write succeeds; a
background checkpoint thread; a secret value in tool arguments/audit; a bundle with the
master key; importing a bundle before validating every byte.

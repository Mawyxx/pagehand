# M3 — implementation plan and slice acceptance

**Tier:** PRIME+ · **adoption_mode:** greenfield · **Standard:** Mawyxx Prime V7.0 (read in full)
**Status:** frozen plan; S1, S2, S3 and S4 implemented and green. Source analyses: Architecture + Logic (both PASS).

## Goal

Durable, isolated profiles and state; deterministic checkpoint/suspend/resume; a blocking,
non-spoofable-in-API auth handoff; 24 h profile survival; carry-over of M2 P2/P3.

## Invariants (must never be false)

1. `profiles.status` is derived from live sessions/checkpoints, never persisted as `active`.
2. No plaintext cookie, storage value, URL secret, secret handle, master key or keystore in DB/logs/trace.
3. One write lease per session; zero concurrent writers; handoff pins the lease.
4. Checkpoint `seq` is strictly monotonic; apply only if `seq > last`; a failed write keeps `n-1`.
5. Handoff terminal state resolves exactly once; timeout/abort/cancel never auto-resume.
6. Archived/deleted profiles are never auto-purged; delete is explicit (`force` audited if live).
7. Key backend failure is fail-closed (`KEY_BACKEND_UNAVAILABLE`), never plaintext fallback.
8. State export never contains the master key; tamper/wrong key => `STATE_CORRUPT`/`KEY_MISMATCH`.
9. Secret fill is origin-bound and single-use; lookalike origin => `SECRET_ORIGIN_MISMATCH`.
10. Egress: http/https only; loopback/private/link-local/metadata denied unless explicit audited opt-in.

## Slice acceptance

### S1 — carry-over + SQLite + profiles + keys (Builder running)
- `design/TDD-LOCK-M3.md` frozen + hash; derived T-601…T-617.
- SQLite WAL/FULL/FK/busy_timeout; migration 001; 0600/0700; no DDL in app; newer schema fails closed.
- `ProfileService.ensure` idempotent; open by name/id; `PROFILE_BUSY` with session+attachable; attach;
  derived status; archive/delete rules; 24 h fake-clock + same-DB restart.
- Key chain `keyring → encrypted_file(env) → env(dev) → fail-closed`; AES-256-GCM; per-profile DEK;
  rotate rewraps DEK only (AAD excludes `key_id`).
- Carry-over: dialog allowlist, ACTION-DSL parity, collect per-page auth, checker depth, ratchet precision.
- Gates: `migration-path-only`, `no-ddl-in-app`, `schema-drift`, `fsm-transition`, `err-variant`,
  `path-escape`, `coverage-critical-100`, FULL, `--strict`.

### S2 — state + checkpoint + lease + 24 h
- Cookies/localStorage/sessionStorage via storage_state; IDB/CacheStorage persistent-only, carrier truth.
- Encrypted vault; live-wins merge + deletion propagation; budget/compress/prune, no silent drop.
- Checkpoint autosave (10 actions / 60 s policy + explicit tick), recover, failed-write keeps previous.
- Idle suspend/resume, keepalive/pin, read/write leases, persistent-vs-ephemeral conflict.
- Tests: T-210…218, T-300…309, T-333, T-386…389, T-404; add T-602/605/606/610/612 edges.
- Gates: `fsm-transition`, `atomicity`, `tx-isolation`, `ttl`, `path-escape`, `pii-inventory`, `retention`.

### S3 — storage/profile/secret tools (implemented)
- `page_profile`, `page_storage`, `page_secret` under `Toolset.STATE` (core stays 16; derived parity).
- export/import/clone/archive/rotate; secret handles (memory-only, TTL, single-use, origin/field bound);
  state budgets; audit metadata only.
- Tests: T-329…332, T-342/343, T-389/391/392/312, T-612; no secret values in any sink.
- Gates: `session-token`, `trust-pipeline`, `mass-assign`, `path-escape`, `coverage-critical`.

### S4 — handoff + egress + rotation
- `HandoffCoordinator`: blocking request, paused session, return/cancel/timeout/attach/result TTL,
  single-use scoped tokens, duplicate busy/attach, exactly-once race, client disconnect detached.
- `url_fallback` loopback only; remote requires explicit TLS + allowlist; no public bind.
- Egress policy, OAuth URL redaction all sinks, idempotency hash-only, auth epoch (`AUTH_STALE`/`AUTH_CONFLICT`).
- Durable dispatch log behind `DispatchStore`; ADR 0041 semantics preserved after restart.
- Tests: T-312…319 (T-316 structural; pixels => M7), T-335…339, T-387/388, T-390/393/394/395, T-132.
- Gates: `session-token`, `trust-pipeline`, `ssrf`, `zta`, `decision-log`, `evidence`.

## Not M3

- M4 network (proxy/TLS/robots/429/HAR), M5 capture/retention, M6 persistent-context crash classes,
  M7 native console pixels (T-316), M8 soak (T-399) and mutation.

## Carry-over register (from M2 RUNBOOK §8)

| Item | Owner slice | Acceptance |
|---|---|---|
| dialog allowlist | S1 | invalid value => TOOL_ACTION_INVALID before claim |
| ACTION-DSL click+ready | S1 | docs and parser agree; contract test |
| checker depth | S1 | producer + return-site / oracle tokens; mutation proves red |
| collect mid-pagination auth | S1 | AUTH_REQUIRED before next click |
| ratchet precision | S1 | JSON 0.1 pp, not integer total |
| report freshness | S1 | regenerate after config freeze; hash recorded |

## Evidence

`reports/evidence.md` must state: tier, mode, 139 counters, coverage critical line+branch, rest,
taxonomy/contract/AC maps, skip reasons, ADR paths, reasoning/review paths, durability=`sqlite`,
subagents, changed files, uncovered, risks, rollback. `steps_green = registered − skipped`.

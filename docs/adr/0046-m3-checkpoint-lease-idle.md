# ADR 0046 — Checkpoint policy, session phases and read/write leases

**Status:** accepted · **Date:** 2026-11-08 · **Scope:** M3-S2 checkpoint/lease/idle.

## CONTEXT

Long agent runs have reasoning gaps and crashes. Autosave must not depend on a background
thread or a sleep (tests must be deterministic), a failed write must not advance the visible
`seq`, and a second agent must not interleave clicks on the same page. Idle suspension is a
transport for "checkpoint then release the context", not a delete timer.

## OPTIONS

1. **Background thread with a wall-clock timer and `time.Sleep`.** Rejected: non-deterministic
   tests, thread leaks, and no single point to assert the barrier/consistency rule.
2. **No autosave; persist only on close.** Rejected: a crash loses the whole session and makes
   the 24 h/continuity contract false.
3. **Pure `should_checkpoint` + explicit `tick`, monotonic `seq`, phase graph and a lease
   registry with TTL/heartbeat/pin.** Chosen: deterministic under FakeClock, one owner per
   concern, and every refusal is a named error.

## CHOICE

- `CheckpointPolicy` defaults: 10 actions, 60 000 ms, idle 30 min, no hard lifetime, pin 24 h
  (cap 7 d). `tick` evaluates the policy and persists only when due; `force` is explicit and
  used on close/suspend/handoff.
- `domain/checkpoint.py` owns `SessionPhase`/`SessionEvent` and the legal transition graph;
  illegal edges raise `SESSION_BUSY`. Terminal `closed` has no outgoing edge.
- `seq` is `n+1`; a checkpoint applies only if `seq > last` (`STALE_CHECKPOINT`). The session
  fields are updated only after a successful write, so a failed save keeps `n-1` and reports
  `STATE_WRITE_FAILED`/`STORAGE_TOO_LARGE`/`CHECKPOINT_FAILED`.
- Barrier: the caller passes `consistent = in_flight == 0`; a checkpoint during an in-flight
  action is written with `consistent=false`.
- Recovery returns `last_url`, `tabs`, `lag_ms` and a lag warning; disk → live is only the
  explicit resume/recover path.
- `LeaseRegistry`: many read leases, at most one write lease per session; TTL defaults 60 s
  read / 30 s write (cap 5 min); heartbeat renews; expiry is reclaimable; a second writer gets
  `SESSION_LEASED{owner,expires_at}`; `force` is audited; an in-flight action pins the write
  lease and force then gets `SESSION_BUSY` instead of interleaving.
- Idle sweep checkpoints then suspends and releases the page; resume reopens a page and
  restores the checkpoint. `max_lifetime_ms=0` is the default; a configured cap expires via
  `SESSION_EXPIRED{recoverable:true}` and keeps the checkpoint.

## REASON

A pure decision plus an explicit tick is testable with a fake clock and has no hidden
lifecycle. Keeping `seq` assignment after the write makes the failure contract structural,
and a lease registry is the only way to prevent two writers without putting policy in every
handler.

## TRADE-OFF

The runtime must call `tick`/`suspend_idle`/`expire_due` explicitly; there is no automatic
scheduler in S2. Leases are in-process only, so a crash relies on TTL expiry rather than a
durable lock. A pinned action can exceed its TTL, which is intentional (the action is still
in flight) and force waits rather than interleaves.

## REVISIT-IF

Revisit if autonomous background scheduling is required, if leases must span processes/
machines (durable lease table), if checkpoint writes exceed a few hundred per minute, or if a
multi-tab session changes the "one write lease per session" assumption.

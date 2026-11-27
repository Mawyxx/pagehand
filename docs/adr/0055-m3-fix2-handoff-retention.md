# ADR 0055 — Terminal handoff retention is bounded by result TTL

**Status:** accepted · **Date:** 2026-11-09 · **Scope:** `HandoffCoordinator`,
`App.sweep`.

## CONTEXT

A terminal handoff stayed in `_handoffs`, `_last_by_session`, `_handoff_tokens`
and `_resume_tokens` forever. Each request added a result payload and token
mappings that were already past `result_ttl_ms`; a long-lived server grew
without bound and `status(session_id)` could keep returning an expired record.

## OPTIONS

1. **Drop a terminal handoff immediately in `_finish`.** Rejected: attach must
   return the stored result within `result_ttl_ms`.
2. **Only evict when `attach` hits an expired row.** Rejected: an idle server
   with no attach never reclaims memory, and the bound is still absent.
3. **Evict in `expire()` at result TTL and enforce a terminal cap.** Chosen.

## CHOICE

- `HandoffOpsMixin._evict(now)` removes terminal rows whose
  `result_expires_ms` has passed, then caps retained terminal rows at
  `MAX_TERMINAL_HANDOFFS=128` (oldest `finished_ms` first). Active rows are never
  evicted.
- `_drop` clears the handoff, both token digests, `_active_by_session` and
  `_last_by_session`.
- `App.sweep` calls `await handoff.expire(now)` on every timer tick.

## REASON

The result TTL already defines the window where attach is legal; retention
after that window is pure cost. One eviction owner mirrors the checkpoint idle
sweep.

## TRADE-OFF

After eviction `status` returns `idle` and `attach` returns
`HANDOFF_RESULT_EXPIRED`; the event ring (bounded at 200) remains as the only
audit trail of the old id. A burst of more than 128 terminal results before the
TTL keeps the newest 128.

## REVISIT-IF

Operators need a longer attach window than `result_ttl_ms`; then the cap must be
derived from TTL × request rate instead of a constant.

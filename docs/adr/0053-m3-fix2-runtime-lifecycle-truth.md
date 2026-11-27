# ADR 0053 — Post-effect checkpoint warnings, busy-aware idle sweep and suspended attach

**Status:** accepted · **Date:** 2026-11-09 · **Scope:** `RuntimeAspect`,
`CheckpointService.suspend_idle`, `SessionRegistry.get/open`, `page_session ttl_ms`.

## CONTEXT

Three lifecycle truths were inverted by the runtime:

1. `RuntimeAspect.around` ticked in `finally`. A `STORAGE_TOO_LARGE` from the
   autosave replaced a successful, already-committed `page_act` result with a
   plain error, inviting the caller to retry a click that had happened.
2. `idle_candidates` ignored `in_flight` and the lease's in-flight count, so a
   timer sweep could suspend and close the page while an action was awaiting the
   browser.
3. Attaching to a `SUSPENDED` session returned the session with a closed page,
   and reads accepted the suspended phase. `ttl_ms` was accepted on every
   `page_session` action although only `pin` reads it.

## OPTIONS

1. **Keep the `finally` tick and let the newest exception win.** Rejected: the
   browser side effect is the durable fact; storage is the lagging copy.
2. **Skip autosave entirely after a mutation.** Rejected: the next checkpoint
   would be missing the action and crash recovery would lose it.
3. **Auto-resume on attach and auto-pin every task/job.** Rejected for attach:
   resuming needs checkpoint hydration and navigation policy; a silent reopen is
   not observable. Rejected for pinning: a session-wide pin outlives the task and
   hides the idle policy.
4. **Return the action result with a typed warning; exclude and re-check busy
   sessions; refuse suspended reads/attach with a recoverable error.** Chosen:
   every state change stays observable and no lifecycle edge is guessed.

## CHOICE

- `RuntimeAspect` settles the lease/in-flight state, then ticks safely. A
  checkpoint failure adds `state_write_failed`/`state_error` warnings,
  `safe_to_retry_action=false`, and keeps `dispatched`/`dispatch_id` from the
  action payload. On an action error the original `PageHandError` is preserved
  and the checkpoint truth is attached to its details.
- `SessionAdminMixin.is_busy` is the single predicate: `session.in_flight > 0`,
  lease `in_flight > 0`, or a task/job probe. `idle_candidates` filters it and
  `suspend_idle` re-checks after the `force()` await.
- Task and job stores expose `is_busy`; composition wires one probe into the
  session registry.
- `get()` rejects `SUSPENDED` like `PAUSED` unless `allow_paused=True`; attach to
  a suspended session raises `SESSION_PAUSED{recoverable:true, resumable:true}`.
- `ttl_ms` is accepted only for `action=pin`; OpenAPI documents that scope.

## REASON

Effects are explicit and ordered: the page result is never rewritten by
bookkeeping, and a timer cannot close a session that is executing. A caller sees
one recoverable error instead of a closed-page session.

## TRADE-OFF

A lease release failure is reported as a warning rather than a tool error; an
operator must read warnings. Attach requires an explicit `resume`, one extra
call compared with a silent auto-resume.

## REVISIT-IF

The transport gains an atomic background sweep that can prove no task/job can
start during suspension; then the post-force re-check can be simplified.

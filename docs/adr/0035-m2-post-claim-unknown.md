# ADR 0035 — Post-claim fatal errors commit "unknown" (no stuck CLAIMED)

## CONTEXT

M2-FIX2 requires that a task/invoke cancellation or fatal error after a dispatch claim never
leaves the idempotency key in `CLAIMED` forever (A14). The old task runner only caught
`asyncio.CancelledError`; a `RuntimeError`/`KeyboardInterrupt`/`SystemExit` escaped without a
commit, leaving a claim that blocked replay until TTL expiry. The invoke path caught
`Exception` but not `BaseException`, so `CancelledError` had the same hole.

## OPTIONS

1. **Release the claim on every fatal error.** Rejected: if the side effect already fired, a
   release lets a retry send a second POST; the ledger exists to prevent exactly that.
2. **Commit `unknown` and re-raise (chosen).** The record becomes terminal with an explicit
   "dispatched but outcome unknown" truth; callers reconcile instead of silently retrying.
3. **Do nothing (TTL janitor only).** Rejected: a long TTL means a stuck key for minutes, and
   the failure is invisible while it lasts.

## CHOICE

Option 2 for post-claim `BaseException` in `InvokeService._execute` and
`TaskRunner.run_item`; pre-dispatch named errors still release the claim (PROC. `PRE_DISPATCH`).
A crashed item is reported `failed` on resume and is not re-clicked; the crash-recovery test
asserts `dispatch.pending() == 0`.

## REASON

K5/A14: a side effect is either proven not dispatched (release → safe retry) or its outcome is
unknown (commit → reconcile). Claiming a third "still in flight forever" state is a lie.

## TRADE-OFF

- A crash that occurred before the click is also recorded as `unknown`, so a resume marks that
  item failed instead of retrying it automatically. Callers can opt into `retry_failed=true`.
- `unknown` is terminal for the dispatch key; a genuinely safe retry needs a new key.

## REVISIT-IF

- The browser adapter can prove "no request left the process" for a given claim; then such a
  crash could release instead of committing unknown.

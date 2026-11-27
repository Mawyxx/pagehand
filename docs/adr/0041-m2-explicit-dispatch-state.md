# ADR 0041 — Dispatch is explicit state, never inferred from an error code

**Status:** accepted · **Date:** 2026-11-08 · **Supersedes:** the "PRE_DISPATCH membership
decides dispatched" rule in ADR 0035

## CONTEXT

`page_act` claims a dispatch key, runs a batch of actions, then commits or releases the
claim. Whether a side effect actually reached the page was inferred from the error code:
codes outside `PRE_DISPATCH` meant "probably dispatched", and codes inside it meant "safe to
retry". Two failures came from that inference:

- A click with an unsupported `wait_for` (`bogus`, `networkidle`, `response=303`, `ms=999999`,
  non-string) executed the click and then raised `TOOL_ACTION_INVALID`, which is a
  `PRE_DISPATCH` code. The batch reported `dispatched=false`, `safe_to_retry_action=true`,
  and a retry clicked twice.
- An unexpected exception after a real click escaped the batch, released the claim and
  surfaced as `INTERNAL_ERROR` without a `dispatch_id`; the client had no way to reconcile
  and a retry duplicated the action.

The error taxonomy answers "which named failure", not "did the side effect happen". A code
can legitimately be raised both before and after the click.

## OPTIONS

1. **Keep inferring from `PRE_DISPATCH`, and move every post-click validation earlier.**
   Rejected: it fixes the known `wait_for` case only. Any future handler that raises a
   pre-dispatch code after touching the page reopens the same hole, and the ledger still
   has no direct evidence of what happened.
2. **Treat every error in a batch as unknown.** Rejected: a blocked `navigate(file://)` or an
   element that was never resolved would become `dispatched=true`; the caller loses the safe
   retry that is legitimately available, and reconcile would report unknown for work that
   provably did not happen.
3. **Track dispatch explicitly per action and validate every DSL field before the claim.**
   Chosen: each handler flips a `DispatchMark` immediately before the page call that is the
   side effect; the batch aggregates those flags. Domain `parse_action` validates type,
   length, allowlist and wait budget for every string field before `claim_batch`. Release
   only when zero actions dispatched; commit `unknown` when any action dispatched.

## CHOICE

- `application/act_exec.py` owns one `DispatchMark` per action. `ActionExecutor.execute`
  takes it as a parameter; every handler marks at the side-effect boundary (click, fill,
  select, check, navigate after the URL policy preflight, upload after the path jail, wait,
  dialog). Each page call runs through `_perform`: if the adapter raises a named error with
  the explicit statement `dispatched=False` (actionability/resolution failure that happened
  before any input event), the mark is reset. An adapter that cannot prove it did not send
  the input leaves the statement unset, and the action stays unknown. This is an adapter
  statement, not membership in `PRE_DISPATCH`.
- `ActionService._run_batch` never reads `PRE_DISPATCH` to decide dispatch. A named error is
  an error entry with `dispatched=<mark.dispatched>`; an unexpected `Exception` after a mark
  becomes an `ACTION_OUTCOME_UNKNOWN` entry and the batch returns a partial payload with the
  `dispatch_id`. An unexpected `Exception` before any mark is raised as-is. `BaseException`
  re-raises after the claim is committed unknown (mirrors `InvokeService`).
- `ActionService.act` releases the claim **before any commit** when `any_dispatched` is
  false; otherwise it commits `ok` or `unknown` with `dispatched=true`. A released claim is a
  tombstone record, so `page_reconcile` answers `not_applied` instead of `dispatch_not_found`.
- `domain/actions.parse_action` rejects unsupported `wait_for` values with
  `TOOL_ACTION_INVALID` and out-of-budget `ms=`/`timeout_ms`/`delta_y` with `LIMIT_EXCEEDED`,
  before `claim_batch` creates a key.
- A batch that stops after a dispatch (auth challenge, error, crash) returns
  `partial=true`, `dispatched=true`, `safe_to_retry_action=false`, `dispatch_id`, and the
  per-action results; it is not collapsed into a bare error. `page_extract(action)` returns
  the same partial truth instead of hiding the dispatch id behind `AUTH_REQUIRED`.
- Concurrent identical batches: `DispatchLedger.find_in_flight(session, digest)` makes the
  second caller fail with `ACTION_OUTCOME_UNKNOWN` before it can click. A sequential repeat
  after commit is a new user action and is not silently deduplicated.

## REASON

AX5/K5/A14: a side effect is either proven not dispatched (safe retry) or it happened and the
outcome is unknown (reconcile, never retry). That truth must be recorded where the side
effect is issued, not reconstructed later from an error code. Explicit state also makes the
ledger honest for reconcile: `dispatched=false` always means `not_applied`.

## TRADE-OFF

- Every handler must remember to mark; a missed mark under-reports dispatch. The executor is
  the single owner of page calls, and the post-click crash test asserts the mark, but a new
  handler added outside `act_exec.py` would need the same discipline.
- Adapters must state `dispatched=False` only when they can prove no input event was sent;
  an optimistic statement would let a real click be retried.
- Released claims keep a bounded tombstone (expired after the dispatch TTL) instead of
  disappearing; memory cost is one record per blocked batch for one TTL.
- A concurrent duplicate receives `ACTION_OUTCOME_UNKNOWN` rather than the winner's result;
  the caller reconciles by `dispatch_id`. Returning the winner's result would require
  waiting for the in-flight batch, which is a different latency contract.
- A pre-dispatch `Exception` is still a bare error (no `dispatch_id`), because there is
  nothing to reconcile; only the post-dispatch path carries the partial envelope.

## REVISIT-IF

- The adapter can prove that no request left the process for a claim (e.g. a transport-level
  event log); then post-dispatch crashes could be released instead of committed unknown.
- `page_act` grows a first-class idempotency key owned by the caller; then duplicate
  detection can cover sequential repeats within a caller-chosen window.
- A future action handler issues a side effect outside `ActionExecutor`; the mark becomes a
  required port member and the omission becomes a type error rather than a review finding.
- The adapter statement proves insufficient in practice (e.g. a transport that reports
  actionability after sending input); then the port needs a preflight call instead of an
  exception statement.

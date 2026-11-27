# ADR 0005 — Navigation-aware execution: readiness gate, read retries, write-once

## CONTEXT
The field report shows `Execution context was destroyed` on almost every navigation,
empty snapshots on AJAX pages, and `document.body === null` crashes. These are one problem:
page operations were executed against a moving execution context without a readiness
contract.

## OPTIONS
1. **Retry everything, including clicks.** Rejected: a click may submit a form; retrying
   double-submits.
2. **Let the agent wait/sleep between calls.** Rejected: slow, nondeterministic, moves the
   problem into the client.
3. **Navigation supervisor + readiness gate + class-specific retry (chosen).** Reads
   auto-retry; writes dispatch once and reconcile by reading the new page.

## CHOICE
- Per-session `NavigationEpoch` driven by Playwright events plus a history-state init
  script; monotonic `navigation_id`.
- `ensure_ready`: wait body → loaded → network quiet → DOM quiet, bounded.
- Reads retry on `EXECUTION_CONTEXT_DESTROYED` / `NAVIGATION_IN_PROGRESS` (≤3, backoff).
- Writes are never re-dispatched; a destroyed context after dispatch yields
  `ACTION_OUTCOME_UNKNOWN` with a fresh snapshot.
- Every response carries `navigation`, `ready_state`, `http_status`, `duration_ms`.

## REASON
Reads are idempotent and safe to repeat. Writes are not, and a browser action is an
external side effect; the only correct behavior after an ambiguous dispatch is to re-read
the resulting page, not to press again.

## TRADE-OFF
Writes can return `ACTION_OUTCOME_UNKNOWN`; the agent must inspect the snapshot. Read
latency grows by the quiet window (≈400–500 ms) but eliminates multi-second sleeps and lost
calls.

## REVISIT-IF
Playwright exposes a first-class navigation transaction primitive that atomically couples
dispatch and navigation completion; then replace the supervisor internals, keeping the
public contract.

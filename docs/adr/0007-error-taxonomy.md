# ADR 0007 — Error taxonomy: precise codes, retryability, context

## CONTEXT
`BROWSER_ACTION_FAILED` was used for JS exceptions, navigation races, not-ready pages and
stale refs, always with `retryable:false`. The agent could not decide whether to retry, and
errors lacked URL/readyState/snapshot context.

## OPTIONS
1. **Keep one generic error.** Rejected: retryability is unknowable, diagnostics are poor.
2. **Return raw Playwright exception strings.** Rejected: unstable, leaks internals,
   untranslatable to agent policy.
3. **Typed error envelope with code + retryable + context (chosen).** One owner maps
   adapter failures to domain codes.

## CHOICE
- Codes: `NAVIGATION_IN_PROGRESS`, `EXECUTION_CONTEXT_DESTROYED`, `PAGE_NOT_READY`,
  `TEXT_UNAVAILABLE`, `SNAPSHOT_STALE`, `ELEMENT_NOT_FOUND`, `ELEMENT_NOT_ACTIONABLE`,
  `ACTION_TIMEOUT`, `NAVIGATION_TIMEOUT`, `NAVIGATION_NOT_OBSERVED`,
  `ACTION_OUTCOME_UNKNOWN`, `EVAL_BLOCKED`, `TARGET_MISMATCH`, `WAIT_TIMEOUT`,
  `PROFILE_BUSY`, `KEYRING_UNAVAILABLE`, …
- Fields: `code`, `message`, `retryable`, `auto_retried`, `attempt`, `retry_after_ms`,
  `url`, `final_url`, `ready_state`, `navigation_id`, `snapshot_id`, `duration_ms`.
- `BROWSER_ACTION_FAILED` is reserved for unknown adapter failure.
- A single mapper in domain owns the mapping (`A10`, `A39`).

## REASON
Retryability is a policy decision the agent must be able to make. Context fields let the
agent (and the trace) reconstruct what happened without re-running the action.

## TRADE-OFF
More codes to keep stable and document. Mitigated by a contract test that every code is
listed in `STABILITY.md` §8 and provoked by a production-path test.

## REVISIT-IF
MCP standardizes error codes across tools; then map the internal codes to the standard and
keep the context fields.

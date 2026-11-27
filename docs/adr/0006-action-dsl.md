# ADR 0006 — Action DSL, batch semantics, native-first execution

## CONTEXT
`browser_act` was a black box: one sentence, `array<object>`, no examples. The agent fell
back to `browser_eval` with JS injections, which is slower, breaks on CSP/Trusted Types,
and produces unstable selectors.

## OPTIONS
1. **Keep eval-first.** Rejected: CSP, prototype overrides, no stable contract, prompt
   injection risk.
2. **Playwright primitives exposed one-to-one.** Rejected: too low-level, no batch, no
   navigation-aware waits.
3. **Typed action DSL + native-first engine (chosen).** One `page_act` batch with
   `element_id`/`ref`/coords, `wait_for`, timeouts; Playwright actions primary, CDP
   fallback; `page_eval` optional.

## CHOICE
- Actions: click, fill, type, press, select, check/uncheck, hover, scroll, upload, dialog,
  wait, navigate, back/forward/reload.
- `wait_for`: navigation, url, selector, networkidle, mutation, response, ms, none.
- Batch: ordered `actions[]`, `stop_on_navigation` (default true), `continue_on_error`
  (default false), final snapshot.
- Target precedence: `element_id` > `ref` (snapshot-scoped) > viewport `x,y`.
- Native tier 1 (Playwright) → tier 2 (CDP Input) → tier 3 (`page_eval`, opt-in only).
- `action timeout_ms` on every action, hard cap, typed `ACTION_TIMEOUT`.

## REASON
The agent's unit of work is a step, not a raw DOM call. A typed, documented batch removes
dozens of round-trips and the need for in-page JS, and it remains usable when eval is
blocked.

## TRADE-OFF
A larger schema to maintain and document. Some exotic controls may still require
`page_eval`; those are explicit, not the default.

## REVISIT-IF
A standard agent-browser action schema emerges (MCP or browser vendor). Add an adapter,
keep the server contract.

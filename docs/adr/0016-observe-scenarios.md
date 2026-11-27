# ADR 0016 — page_observe, hints, scenario record/replay

## CONTEXT
The agent loop is `observe → decide → act → observe`. If observation requires several tools
and the agent must guess the next step, every page costs many calls. Repeated flows
(login → course → attempt) cost 30–40 calls each time.

## OPTIONS
1. **Keep many low-level reads.** Rejected: slow, context-heavy, error-prone.
2. **Hide everything behind one mega-tool.** Rejected: opaque, hard to annotate/gate.
3. **One default observe + targeted find/outline/AX + optional scenario (chosen).**

## CHOICE
- `page_observe` returns revision, URL/status, forms, key elements, text summary, console/
  errors and `suggested_actions` derived from the model only.
- `page_find`/`page_outline`/`page_ax` for targeted lookup.
- Errors carry `hint` + `suggested_tool`.
- Scenario record/replay uses stable ids and placeholders; drift -> `SCENARIO_DRIFT`, no
  blind click; secrets never stored; `dry_run` available.
- Tool descriptions must include runnable examples.

## REASON
One cheap observation per step removes the "30 calls per page" problem. Suggestions reduce
decision cost without letting page text steer the agent. Scenarios remove repetition for
stable flows.

## TRADE-OFF
Suggestions can be wrong if the model is poor; they are hints, never auto-executed.
Scenarios are brittle on dynamic pages and fail closed rather than guessing.

## REVISIT-IF
Agents need multi-step planning beyond record/replay; add a planner in the client, not in
the untrusted page layer.

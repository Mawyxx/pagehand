# ADR 0004 — MCP surface: read / find / invoke / act / source

## CONTEXT
The server must be usable by an agent without a custom client. The surface must separate
cheap reads from mutating actions, support pagination for huge pages, and expose artifacts
without flooding the model context.

## OPTIONS
1. **One mega-tool with a `mode` parameter.** Rejected: opaque schemas, poor annotations,
   hard to gate and test.
2. **Mirror Playwright one-to-one.** Rejected: leaks implementation, too many low-level
   tools, no semantic level for the agent.
3. **Small semantic groups (chosen):** session/nav, read (`snapshot`, `text`, `find`,
   `form`, `diff`), act (`invoke`, `act`, `wait`, `dialog`), capture (`source`, `network`,
   `console`, `screenshot`), profile/cookie/storage.

## CHOICE
- Primary tools: `page_snapshot`, `page_text`, `page_find`, `page_form`, `page_invoke`.
- Low-level escape hatch: `page_act` (typed actions by id/ref/coords).
- Artifacts: `page_source`, `page_screenshot`, `page_network`, `page_console`.
- Every read tool is paginated and bounded; every mutating tool is annotated
  `destructiveHint=true`.
- Results use a stable envelope: `{ok, data, meta}` / `{ok:false, error:{code,…}}`.
- JSON is the source of truth; a compact text rendering is provided for context economy.

## REASON
Semantic tools map to agent intent and are testable with stable oracles. The low-level
tool remains for cases the semantic layer does not cover, without forcing every caller
through Playwright primitives.

## TRADE-OFF
More tools than a single endpoint, and a schema to maintain. Mitigated by groups, shared
envelope, and contract snapshot tests.

## REVISIT-IF
MCP clients converge on a standard browser tool schema, or agents need a single
"computer-use" action stream. Then add an adapter that maps that schema onto these tools.

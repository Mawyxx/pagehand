# ADR 0026 — Consolidated 27-tool surface with action parameters

**Status:** accepted. The count is superseded by ADR 0059 (M4): the network group is four
tools, so the canonical surface is 30 (core 16, state 19, network 23, full 30). The
consolidation rule, action validation and toolset model below still hold.

## CONTEXT
The capability set grew to ~100 tools, which taxes every turn and degrades tool choice.
The product still needs all capabilities (state, network, trace, tasks, extraction,
handoff, diagnostics).

## OPTIONS
1. **Keep ~100 flat tools.** Rejected: context cost, selection errors, alias drift.
2. **Cut capabilities to ~20.** Rejected: loses required functionality.
3. **27 canonical tools with `action`/`mode` + toolset profiles (chosen).**

## CHOICE
- Group tools: `page_session`, `page_read`, `page_network`, `page_profile`,
  `page_storage`, `page_capture`, `page_meta`, `page_trace`, etc.
- `action`/`mode` discriminator validated before dispatch; unknown → `TOOL_ACTION_INVALID`.
- `core` = 16 tools incl. task/foreach/collect/job, extract, handoff, tabs.
- `state|network|capture|trace|scenario` extend; `full` = 27.
- Descriptions ≤1 KB; examples in `pagehand://help/...` on demand.
- Aliases map to one owner; no duplicate semantics.
- Canonical names and the legacy alias registry live in `TOOLSETS.md` §1.1.
  ADR-0001…0025 may use pre-consolidation per-verb names; that is historical, not a
  second surface.

## REASON
The agent needs ~20 verbs, not 100. Action parameters keep capability while reducing
schema/tool-choice cost, and toolsets let operators expose only what a run needs.

## TRADE-OFF
Discriminated unions are larger per tool; clients must send `action`. Mitigated by strict
validation and help resources.

## REVISIT-IF
MCP adds native tool grouping/namespaces or the client supports lazy per-tool schemas;
then split only if measurement shows a benefit.

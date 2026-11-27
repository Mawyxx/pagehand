# ADR 0042 — page_read stays ungated by the auth-challenge aspect

**Status:** accepted · **Date:** 2026-11-08

## CONTEXT

`AuthGate` is applied at the MCP boundary to every tool that acts on, persists through, or
dispatches to the page: `page_act`, `page_collect`, `page_extract`, `page_foreach`,
`page_invoke`, `page_job`, `page_task`. `page_read` is deliberately absent from `GATED_TOOLS`.

That exclusion was challenged during M2-FIX4 because a challenge page could be read, which
looks like a bypass. The gate itself uses `page_read`'s observation primitive
(`SnapshotService.observe`) to detect a challenge, and T-209 requires an idle watch to do no
page work — a gated read would both recurse into the detector and turn an observation into a
page mutation.

## OPTIONS

1. **Gate `page_read` like every other tool.** Rejected: `AuthGate.check` observes through the
   same read path, so the detector would call itself; and T-209's no-work idle oracle would
   fail because every watch poll would trigger a snapshot and a signature evaluation.
2. **Gate only mutating read modes (snapshot/find) and leave text/observe open.** Rejected:
   the boundary becomes mode-dependent, so a caller can read the challenge text through an
   "open" mode anyway; it adds a second policy owner without closing anything.
3. **Leave `page_read` ungated and prove the decision with a test and a reconciliation rule.**
   Chosen: reads stay an observation primitive; every acting/extracting tool is gated and
   re-checks the challenge before dispatch. `test_read_stays_ungated_but_collect_is_gated`
   asserts both halves.

## CHOICE

Option 3. `GATED_TOOLS` keeps the seven acting/extracting tools and excludes `page_read`;
every acting tool re-checks the live challenge signature before its first side effect.

## REASON

A read cannot spend credentials, submit a form, or create a side effect; the exploit surface
the gate protects is action. Keeping the primitive ungated is what makes detection possible
without recursion, and keeps the idle-watch contract measurable. The trust boundary is the
action, and it stays closed.

## TRADE-OFF

- A caller can observe the challenge page's text and controls. That is metadata, not a
  bypass; the acting tools still refuse, and no secret is extracted because sensitive
  extraction is a separate gate (`EXTRACT_SENSITIVE_BLOCKED`).
- The exclusion is a name in `GATED_TOOLS`, so a future tool that reads and also mutates must
  be added to the gated set; the tool-surface test enumerates the gated tools to catch drift.

## REVISIT-IF

- `page_read` gains a mode that dispatches an action (e.g. auto-scroll or lazy-load click);
  that mode must be routed through the gated action service instead.
- The auth detector stops using `SnapshotService.observe` and can be evaluated without a
  read; then gating reads becomes possible without recursion.
- T-209's idle-watch no-work requirement is retired by a product decision.

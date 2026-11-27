# ADR 0011 — Revisions, watch, delta, subscriptions

## CONTEXT
Full snapshots on every step waste context and time on large pages. The agent needs cheap
"what changed?" and a way to wait for change without sleeping. MCP supports resources and
subscriptions, but the server must have a revision model first.

## OPTIONS
1. **Full snapshot every time.** Rejected: expensive, slow, context-heavy.
2. **Poll `page_text` with sleeps.** Rejected: the exact anti-pattern that made bb-stack
   slow.
3. **Monotonic revisions + cache + delta + watch (chosen).** A composite `page_revision`
   identifies state; delta returns changes; watch delivers events.

## CHOICE
- `page_revision = navigation_id:dom_revision:network_seq:console_seq:trace_seq`.
- Snapshot cache keyed by revision + viewport/scroll/policy.
- `page_snapshot(delta=true, since_revision)` returns changed ids only; stale ->
  `REVISION_EXPIRED`.
- `page_watch` buffers bounded events and delivers via MCP notifications and pull
  (`page_events`); mutations coalesce.
- `page_observe` is the default read and includes the revision + suggested actions derived
  from the model only.

## REASON
Revisions make caching and delta correct, and watch removes agent-side sleeps. The model
stays the source of truth; events are an index into it.

## TRADE-OFF
More server state (rings, cache) and a retention window; old deltas expire. Clients without
notification support use pull, which is slightly less immediate.

## REVISIT-IF
MCP standardizes a universal page-state subscription; map the revision/event contract onto
it, keep the cache/delta semantics.

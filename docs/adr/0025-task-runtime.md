# ADR 0025 — Task runtime over row-by-row agent calls

## CONTEXT
A 50-item task with per-item observe/invoke/extract costs 150+ agent calls, loses progress
on context compaction, and cannot resume after a crash. The browser primitive is good; the
task layer is missing.

## OPTIONS
1. **Keep only per-step tools.** Rejected: 150 calls, no durable progress.
2. **Offload the loop to the client.** Rejected: client context is exactly what gets
   compacted; no server ledger.
3. **Server-side task/foreach/collect/job with ledger and resume (chosen).**

## CHOICE
- `page_task` manifest (goal, status, plan, cursor, ledger, notes, checkpoint).
- `page_foreach` executes a step per item, per-item idempotency, checkpoint every N,
  resume from cursor; `page_collect` for pagination/dedupe.
- `page_job` async start/status/result/cancel for >20 items/handoff/upload.
- `page_reconcile` for unknown dispatch outcomes.
- Context budget: summaries inline, large rows to artifacts.
- One task per session; task state survives compaction and crash.

## REASON
The loop, ledger and idempotency belong where the browser and state live. This reduces a
50-item task to ~3–8 calls, makes progress durable, and avoids redoing completed work.

## TRADE-OFF
Server holds task state (SQLite + encrypted checkpoint); per-item failures need explicit
policy; artifacts add storage. The agent still decides the plan and reviews results.

## REVISIT-IF
MCP gains a standard long-running-task/job primitive; map the contract onto it.

# ADR 0031 — M2 task, dispatch, artifacts and the fixed tool surface

## CONTEXT

M2-S4 must make long work honest: a 50-item sweep, an exact resume after a
crash, one POST per item on replay, a real async job, a read-only reconcile and
an artifact path for large collections. M1 had only a memory task record, a job
stub that reported `done` immediately, and a `page_reconcile` that always said
`unknown`. The public surface is frozen at 16 tools by TOOLSETS-1/2, so every new
capability has to live behind an existing tool.

Two constraints conflict on paper: `T-375` asks for `core=16` **and**
`full=27` tools, while the accepted surface is exactly 16. The M0 job smoke test
also expected `cancel` after a completed no-op job, which contradicts the M2
terminal-immutability rule (`T-507`).

## OPTIONS

1. **Add `page_task_v2`, `page_job_v2` and a 27-tool full set.** Rejected: a
   17th tool breaks TOOLSETS-1/2 and T-375's own `core=16` half; a second
   surface would fork every policy (A08/A39).
2. **Keep the M0 job stub and report `done` from `start`.** Rejected: it cannot
   cancel at an item boundary, cannot report progress, and makes `T-372/T-507`
   untestable without lying.
3. **Keep 16 tools; put task/job/collect/reconcile behind the existing names;
   keep every store process-only; record the `full=27` half of T-375 as an
   explicit exception (chosen).**

## CHOICE

- `domain.task` owns `TaskStatus`, `TaskLedger` and `Task`; indices only, disjoint
  done/failed/skipped, monotonic cursor, explicit `retry_failed` rewind. Frozen
  entities; transitions return a new entity (immutability + B06).
- `application.task_store` owns the task registry, continuation plan and the
  per-session writer claim (`TASK_BUSY`). `application.task_sweep` owns the loop
  and checkpoints after every item; `application.task_item` owns target merge and
  the stable idempotency key template.
- `application.dispatch.DispatchLedger` owns claim/commit/release/expire. A claim
  stores a key, a digest and a status; `PRE_DISPATCH` errors release, post-dispatch
  errors commit `unknown` and surface `ACTION_OUTCOME_UNKNOWN` with
  `dispatched=true`, `safe_to_retry_action=false` and a `dispatch_id`.
- `domain.job` + `application.job_store` + `application.job` own the job FSM.
  `application.job` keeps a strong `asyncio.Task` reference, cancels only through
  a token checked at the item boundary, re-raises `CancelledError`, and pauses
  (never cancels) the task so resume still works.
- `application.collect` owns pagination: max pages 20/100, max items 1000/10000,
  first-wins `dedupe_by`, stop reason `no_next|max_pages|max_items|error`, honest
  `truncated`; the next click goes through `ActionService.click_selector`.
- `ports.artifacts` + `adapters.fs.artifacts` + `application.artifacts` own NDJSON
  artifacts: jailed under the configured root, `0600`, 8 MB cap, manifest
  `{path,bytes,sha256,rows}`, redacted rows, hard error on failure.
- `application.reconcile` is read-only: committed `ok` → `applied`; claimed and
  never dispatched → `not_applied`; otherwise `unknown` with revision/ledger
  evidence; it never re-dispatches.
- Every store is `durability=process`; this is reported in task/job/artifact
  summaries and is the accepted M2 boundary (M3 adds SQLite).

## REASON

One owner per concern keeps replay, resume and reconcile from disagreeing
(A39/K3). A digest-only dispatch ledger makes replay safe without storing page
values or secrets. A frozen task entity makes `done → cancelled` impossible by
construction. A token-checked cancel keeps the task resumable, which is the
whole point of a job in an agent context.

## TRADE-OFF

- A crash between claim and dispatch leaves an in-flight record until the TTL
  (60 s) expires; this is the price of not guessing whether the side effect
  happened. The janitor is a `Clock`-driven expiry, tested with a fake clock.
- Task and job state is lost on process restart (`durability=process`). A real
  restart requires re-supplying the item source; the ledger still prevents
  duplicate dispatches within the process.
- Artifacts are written with a full in-memory buffer to enforce the 8 MB cap
  before `replace`; a 8 MB artifact is small enough that this is acceptable.
- `T-375` cannot be satisfied honestly for `full=27`: the surface is 16 by
  design. The entry is left as `INVESTIGATE` and this ADR records the exception;
  no tool was added.
- The M0 `test_service_surface` job smoke test was updated to the M2 contract
  (no-op completes; cancel on a terminal job is `JOB_INVALID`) because the old
  expectation contradicted `T-507`. The M0 reconcile smoke test used a hardcoded
  `d_1`; with a real ledger `d_1` is now a real dispatch, so the unknown case
  uses `d_absent`.

## REVISIT-IF

- M3 introduces durable task/dispatch/schema stores: move the store adapters,
  keep the domain FSM and digest-only ledger.
- A real restart test becomes possible: replace the TTL-based crash simulation
  with a process restart and re-supplied item source.
- The product truly needs a 27-tool full surface: reopen TOOLSETS-1/2 with an
  ADR, add tools through the registry only, and update T-375 in the same change.

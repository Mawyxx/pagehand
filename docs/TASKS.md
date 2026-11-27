# TASKS — long-running task runtime, foreach, collect, jobs

**Status:** design · **Tier:** PRIME+ · **SSOT for:** task state, ledger, `page_task`,
`page_foreach`, `page_collect`, `page_job`, `page_reconcile`, context budget, resume.

The browser primitive is per-step. This file adds the **task layer** so an agent can do
50-item work in ~8–15 calls instead of 150, survive context compaction, and resume after a
crash without redoing completed items.

---

## 1. Why

- The agent’s intent (“complete 50 courses”) is larger than one page action.
- Repeating observe→invoke→extract per item is slow, expensive and fragile.
- Server-side iteration + ledger + idempotency gives:
  - fewer calls (one `page_foreach` instead of N×3),
  - progress that survives compaction,
  - exact resume after failure,
  - one place for retry/compensation.

---

## 2. Task model

```json
{
  "task_id": "task_7",
  "session_id": "s_7",
  "goal": "complete 50 courses",
  "status": "active|paused|done|failed|cancelled",
  "created_at": "…",
  "updated_at": "…",
  "plan": {
    "steps": [{"id":"login"},{"id":"collect"},{"id":"foreach"},{"id":"verify"}],
    "current": "foreach"
  },
  "cursor": {"item_index": 37, "page": 4, "next_cursor": "…"},
  "ledger": {
    "done": [1,2,3,4], "failed": [5], "skipped": [],
    "items": 50, "attempts": 52
  },
  "notes": [{"id":"n1","text":"course 5 requires manual review","at":"…"}],
  "checkpoint_ref": "runtime/tasks/task_7/checkpoint.bin",
  "context_budget": {"max_chars": 16000, "used_chars": 1200}
}
```

- One active task per session by default; read-only tasks may coexist.
- Task state is stored in SQLite + encrypted task bundle; ledger contains ids/status, not
  page values or secrets.
- `page_task` actions: `start|status|note|resume|finish|list|cancel`.
- `page_task(action=status)` returns a summary small enough for context (`ledger`, `cursor`,
  `failed[]`, `next`), not all item payloads.
- `page_task(action=note)` is a scratchpad for intent/progress; text only, bounded, no secrets.

---

## 3. `page_foreach`

```json
{
  "task_id": "task_7",
  "items": [{"row_key":"c1","title":"Math","element_id":"el_…"}, …],
  "step": {
    "invoke": {"element_id_field":"element_id","wait":"navigation"},
    "extract": {"schema_name":"course-result"},
    "observe": "compact"
  },
  "max_items": 50,
  "concurrency": 1,
  "stop_on_error": false,
  "checkpoint_every": 10,
  "idempotency_key": "task_7:{row_key}",
  "async": false
}
```

- Executes the step for each item server-side; per-item result is `ok|failed|skipped`.
- `concurrency=1` for writes; read-only extraction may use 2–4.
- `idempotency_key` template per item prevents double submit on resume.
- `checkpoint_every` writes a task checkpoint; `page_task(action=resume)` continues from the
  cursor.
- `stop_on_error=false`: failed items are recorded, loop continues; result has
  `failed[]` and `done[]`.
- `retry_failed=true` retries only failed items.
- `async=true` or `max_items > 20` returns `job_id`; use `page_job`.
- Result:
  ```json
  {"task_id":"task_7","status":"done","done":48,"failed":[5,17],
   "skipped":[],"cursor":null,"artifacts":{"rows":"runtime/tasks/task_7/rows.ndjson"},
   "context_chars":900}
  ```
- Large per-item payloads go to an artifact; inline only a summary unless
  `include_items=true` with a cap.

---

## 4. `page_collect`

For paginated/listing work:

```json
{
  "task_id": "task_7",
  "schema_name": "courses",
  "next": {"selector": "a.next", "wait_for": "navigation"},
  "max_pages": 20,
  "max_items": 1000,
  "dedupe_by": ["title"],
  "artifact": true
}
```

- Extract per page, follow `next`, accumulate, dedupe, checkpoint.
- Stop on `max_pages`/`max_items`/no-next/error; honest `truncated`.
- Returns `{pages, items, unique, artifact, next_cursor}`.
- Read-only by default; if `next` requires a click, it uses the same action engine.

---

## 5. `page_job`

Long/async work:

```json
{"action":"start","kind":"foreach|collect|handoff|upload|scenario","params":{…}}
{"action":"status","job_id":"job_3"}
{"action":"result","job_id":"job_3","artifact":true}
{"action":"cancel","job_id":"job_3"}
{"action":"list"}
```

- Job status: `queued|running|paused|done|failed|cancelled`.
- Progress: `done/total`, current item, ETA (best effort), `context_chars`.
- Result: summary inline + artifact for full rows.
- Cancellation stops before the next item; in-flight item is reported.
- `kind=collect` checks the same cancel token before each page extract and before the
  next-page click, so a cancelled collect performs no further click/navigation.
- Jobs inherit the session lease; no second writer.

---

## 6. `page_reconcile`

After `ACTION_OUTCOME_UNKNOWN`:

```json
page_reconcile(dispatch_id="d_42")
→ {"outcome":"applied|not_applied|unknown","evidence":{"url":"…","diff":{…}}}
```

- Uses post-state, idempotency ledger and dispatch record.
- Never re-dispatches; only reports.
- `unknown` is honest; the agent can inspect/compensate.

---

## 7. Context budget

- Every read/action response carries `context_chars` and `context_budget`
  (`max_chars`/`max_tokens`).
- Defaults: `page_read(mode=observe)` 4k chars/50 elements; `page_read(mode=snapshot)` 16k/300; `page_extract`
  100 rows; `page_foreach` summary only.
- `detail=minimal|normal|full`:
  - `minimal`: ids/counts/errors only;
  - `normal`: default bounded view;
  - `full`: explicit escape hatch (still capped).
- Large collections go to `artifact` (NDJSON/JSON) with a manifest and POSIX `0600` /
  Windows protected DACL (verified); inline summary. This is how 1000-row work stays cheap.
- Tool descriptions are short; examples live in the `pagehand://help/{tool}/{action}` resource.

---

## 8. Resume and compaction

- Task manifest + ledger survive context compaction; `page_task(action=status)` is the handoff to
  the next model context.
- After session recovery, `page_task(action=resume)` reattaches to the checkpoint and continues
  from `cursor`; completed items are not repeated.
- `page_task(action=note)` records intent (“course 5 requires manual review”) without page data.
- Task state persists with the profile; archived on finish; no automatic TTL deletion;
  removed only by explicit profile delete or an operator-enabled purge policy.

---

## 9. Reliability rules

- Per-item idempotency key; writes never auto-retried after dispatch.
- `stop_on_error=false` still records failures; no silent skip.
- `page_foreach` never claims `done` if `failed[]` is non-empty; status is `partial`.
- `page_collect` dedupes by explicit keys; no silent drop.
- `page_job` cancellation leaves a consistent task state; resume continues.
- Context budget is enforced server-side; no 5 MB inline responses.
- Task ledger never contains passwords/tokens/page values.

---

## 10. Tests

- 50-item foreach = 1 call + status; per-item ledger.
- resume after crash continues from cursor; completed items skipped.
- idempotency prevents double submit per item.
- failed item policy: continue/stop/retry_failed.
- collect pagination/dedupe/truncation.
- async job start/status/result/cancel.
- context budget: inline summary, artifact for large rows.
- task note/resume after compaction.
- no secrets in ledger/notes/artifacts metadata.
- 2-hour task with one crash and one handoff survives.

---

## 11. Anti-patterns

- 50 × observe/invoke/extract as 150 agent calls.
- Storing task progress only in the model context.
- Inline 1000 rows in one response.
- Retrying a whole sweep after one failed item.
- Hiding failed items.
- Task ledger with credentials or page values.

---

## 12. M2 implementation notes

- FSM: task `active|paused|done|failed|cancelled`; job
  `queued|running|paused|done|failed|cancelled`. `done`/`cancelled` tasks and all
  job terminals are immutable (`TASK_INVALID`/`JOB_INVALID`). A failed task
  resumes only with `retry_failed=true`.
- Ledger: disjoint `done`/`failed`/`skipped` indices, monotonic cursor, notes;
  no item payloads in the ledger or status summary. The continuation plan
  (items/step) lives in the process store, not the ledger.
- Writer: one writer per session (`TASK_BUSY`); a job cancel pauses the task at an
  item boundary and leaves it resumable.
- Dispatch: claim-before-dispatch with a stable per-item key, release on
  pre-dispatch errors, commit `unknown` after dispatch; replay returns the stored
  status. The ledger stores a digest and a status, never values.
- Collect: max pages 20 (cap 100), max items 1000 (cap 10000), first-wins
  `dedupe_by`, stop reason `no_next|max_pages|max_items|error`.
- Artifacts: NDJSON under `runtime/artifacts`, POSIX `0600` / Windows protected DACL
  (verified), 8 MB cap, manifest and `context_chars`; failure is a hard `ARTIFACT_*` error,
  never an inline fallback.
- Reconcile: read-only; never re-dispatches.
- Durability: process-only (`durability=process`); M3 moves stores to SQLite.
- Surface: core stays 16. The canonical design is 30 tools after ADR 0059 (network adds
  `page_net`, `page_route`, `page_ws`, `page_transport`); `T-375` `full=30` remains an
  M4–M8 target, not an M2 claim.

---

*End of TASKS.*

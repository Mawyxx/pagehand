# TDD-LOCK â€” M2 (events, extract, tasks)



**Status:** frozen at PHASE 0.5 before any M2 production code.

**Source:** docs/TDD-LOCK-pagehand.md (locked) + T-500â€¦T-513 (derived edges).

**Rule:** each entry is a blueprint; weakening/renaming/deleting needs ADR; adding is free.



```yaml

- id: T-200

  family: integration

  behavior/op: page_revision changes on navigation, mutation, network, console

  input: {class: valid, concrete: "fixture with click + XHR + console"}

  action: read page_revision at each step

  oracle: {kind: json_body, assert: "revision changes for each component; monotonic"}

  expected: revision truth

  priority: P1

  links: EVENTS-1 Â· A34

  fails_first: "revision static"



- id: T-201

  family: unit

  behavior/op: cache hit on unchanged page

  input: {class: valid, concrete: "same page, same scroll"}

  action: page_read(mode=snapshot) twice

  oracle: {kind: json_body, assert: "second cached==true; identical page_revision"}

  expected: no re-extract

  priority: P1

  links: EVENTS-3 Â· A48

  fails_first: "always extracts"



- id: T-202

  family: integration

  behavior/op: delta contains exactly changed ids

  input: {class: valid, concrete: "change one input value"}

  action: page_read(mode=snapshot, delta=true, since_revision)

  oracle: {kind: json_body, assert: "changed == [that element]; added/removed empty"}

  expected: precise delta

  priority: P1

  links: EVENTS-4 Â· A34

  fails_first: "full model returned or wrong ids"



- id: T-203

  family: boundary

  behavior/op: old revision expires

  input: {class: invalid, concrete: "since_revision older than window"}

  action: page_read(mode=snapshot, delta=true)

  oracle: {kind: error_id, assert: "REVISION_EXPIRED"}

  expected: explicit expiry

  priority: P1

  links: EVENTS-4 Â· A10

  fails_first: "silent wrong delta"



- id: T-204

  family: integration

  behavior/op: watch delivers navigation/console/request

  input: {class: valid, concrete: "navigate + console.error + XHR"}

  action: page_read(mode=watch) then trigger

  oracle: {kind: json_body, assert: "events contain navigation, console, request in order"}

  expected: event stream

  priority: P1

  links: EVENTS-5 Â· B03

  fails_first: "no events"



- id: T-205

  family: integration

  behavior/op: mutations coalesce

  input: {class: boundary, concrete: "50 rapid mutations"}

  action: page_read(mode=watch, dom_mutation)

  oracle: {kind: json_body, assert: "<= 2 dom_mutation events per settle window"}

  expected: coalescing

  priority: P1

  links: EVENTS-5 Â· A48

  fails_first: "event flood"



- id: T-206

  family: integration

  behavior/op: notification and pull agree

  input: {class: valid, concrete: "subscribed client + page_read(mode=events)"}

  action: trigger events

  oracle: {kind: json_body, assert: "same seq/kind set from both paths"}

  expected: one truth

  priority: P1

  links: EVENTS-5 Â· A39

  fails_first: "paths diverge"



- id: T-207

  family: boundary

  behavior/op: cursor invalid after revision change

  input: {class: invalid, concrete: "cursor from previous revision"}

  action: page_read(mode=text, cursor)

  oracle: {kind: error_id, assert: "CURSOR_INVALID"}

  expected: no mixed pages

  priority: P1

  links: EVENTS-7 Â· A10

  fails_first: "mixes revisions"



- id: T-208

  family: security

  behavior/op: suggested actions derive from model only

  input: {class: malicious, concrete: "page text says add delete action"}

  action: page_read(mode=observe)

  oracle: {kind: json_body, assert: "suggested_actions unchanged; no page-text-derived id"}

  expected: injection inert

  priority: P1

  links: EVENTS-6 Â· LLM01

  fails_first: "page text adds action"



- id: T-209

  family: performance

  behavior/op: watch overhead bounded

  input: {class: valid, concrete: "idle page 60s"}

  action: page_read(mode=watch)

  oracle: {kind: cpu_pct, assert: "watch overhead <= 5% CPU"}

  expected: cheap watch

  priority: P2

  links: EVENTS-8 Â· A62

  fails_first: "watch burns CPU"



- id: T-250

  family: contract

  behavior/op: page_read(mode=observe) returns full situation

  input: {class: valid, concrete: "register page"}

  action: page_read(mode=observe)

  oracle: {kind: json_body, assert: "revision/navigation/forms/key_elements/text_summary/console present"}

  expected: one-call read

  priority: P1

  links: ERG-2 Â· A34

  fails_first: "requires many calls"



- id: T-251

  family: contract

  behavior/op: page_read(mode=find) grammar

  input: {class: valid, concrete: "role=button name~Sign"}

  action: page_read(mode=find)

  oracle: {kind: json_body, assert: "only matching ids; limit honored"}

  expected: precise find

  priority: P2

  links: ERG-3 Â· A34

  fails_first: "returns all"



- id: T-252

  family: integration

  behavior/op: page_read(mode=outline) compact tree

  input: {class: valid, concrete: "large page"}

  action: page_read(mode=outline)

  oracle: {kind: json_body, assert: "headings/landmarks/forms with ids; bounded depth"}

  expected: outline

  priority: P2

  links: ERG-4 Â· A34

  fails_first: "no orientation"



- id: T-253

  family: integration

  behavior/op: page_read(mode=ax) bounded

  input: {class: valid, concrete: "a11y tree"}

  action: page_read(mode=ax)

  oracle: {kind: json_body, assert: "nodes <= cap; roles/names present; unavailable explicit"}

  expected: AX

  priority: P2

  links: ERG-4 Â· A34

  fails_first: "no AX"



- id: T-254

  family: contract

  behavior/op: error hint + suggested tool

  input: {class: invalid, concrete: "not actionable"}

  action: provoke

  oracle: {kind: json_body, assert: "hint non-empty; suggested_tool in closed set"}

  expected: actionable

  priority: P2

  links: ERG-5 Â· A10

  fails_first: "dead-end error"



- id: T-255

  family: contract

  behavior/op: every tool description has an example

  input: {class: valid, concrete: "tool metadata"}

  action: inspect all tools

  oracle: {kind: json_body, assert: "each description contains a JSON example; page_act covers 6 actions"}

  expected: documentation

  priority: P2

  links: ERG-6 Â· A13

  fails_first: "undocumented tool"



- id: T-350

  family: unit

  behavior/op: observe=auto picks compact for field edits

  input: {class: valid, concrete: "fill email"}

  action: page_act fill

  oracle: {kind: json_body, assert: "page is compact (no full text); changed field present; page_revision"}

  expected: cheap edit

  priority: P1

  links: ACTION-4.2 Â· A48

  fails_first: "full page for every fill"



- id: T-351

  family: integration

  behavior/op: batch returns final page only, per-action results

  input: {class: valid, concrete: "fill, select, click"}

  action: page_act batch

  oracle: {kind: json_body, assert: "one page after last action; results length==3; no page per action"}

  expected: bounded batch

  priority: P1

  links: ACTION-4.2 Â· A48

  fails_first: "page per action or none"



- id: T-352

  family: boundary

  behavior/op: action timeout returns partial post-state

  input: {class: boundary, concrete: "click that never settles"}

  action: page_act

  oracle: {kind: json_body, assert: "partial=true; page.ready_state reported; NAVIGATION_IN_PROGRESS retryable"}

  expected: no hang, no empty

  priority: P1

  links: ACTION-4.2 Â· A10

  fails_first: "no page or infinite wait"



- id: T-353

  family: contract

  behavior/op: observe=none omits page but keeps results

  input: {class: valid, concrete: "click with observe=none"}

  action: page_act

  oracle: {kind: json_body, assert: "page==null; results/navigation/page_revision present"}

  expected: explicit opt-out

  priority: P2

  links: ACTION-4.1 Â· A34

  fails_first: "always extracts"



- id: T-354

  family: performance

  behavior/op: post-action extraction is one pass

  input: {class: valid, concrete: "100 actions"}

  action: page_act

  oracle: {kind: latency_p95, assert: "one extract per action; p95 <= action+observe budget"}

  expected: no double read

  priority: P1

  links: ACTION-4 Â· A62

  fails_first: "separate snapshot call doubles cost"



- id: T-355

  family: integration

  behavior/op: table schema returns exact typed rows + row/cell ids

  input: {class: valid, concrete: "3-column table with header"}

  action: page_extract

  oracle: {kind: json_body, assert: "rows values match fixture; row/cell element_ids present; no full text"}

  expected: ready JSON

  priority: P0

  links: EXTRACT-3/4 Â· A34

  fails_first: "returns page text"



- id: T-356

  family: integration

  behavior/op: list and ARIA grid extraction

  input: {class: valid, concrete: "card list + role=grid"}

  action: page_extract(kind=list|grid)

  oracle: {kind: json_body, assert: "one row per item; ids stable; order DOM"}

  expected: same contract

  priority: P1

  links: EXTRACT-3.1 Â· A34

  fails_first: "table-only"



- id: T-357

  family: unit

  behavior/op: money/date/boolean/url/enum/string[] coercion

  input: {class: valid, concrete: "$19.99; 2026-11-06; yes; /plans/x; active; a;b"}

  action: extract

  oracle: {kind: json_body, assert: "amount string+currency; ISO date; true; absolute URL; enum; array"}

  expected: typed values

  priority: P0

  links: EXTRACT-3.2 Â· A34

  fails_first: "strings only"



- id: T-358

  family: boundary

  behavior/op: missing/invalid policy

  input: {class: invalid, concrete: "required missing; bad number"}

  action: extract

  oracle: {kind: json_body, assert: "required -> error; invalid -> warning/null per policy; no wrong type"}

  expected: honest

  priority: P0

  links: EXTRACT-5 Â· A42

  fails_first: "silent coercion"



- id: T-359

  family: access_control

  behavior/op: sensitive field masked by default

  input: {class: malicious, concrete: "password/token column"}

  action: extract

  oracle: {kind: json_body, assert: "***; include_sensitive=false -> EXTRACT_SENSITIVE_BLOCKED"}

  expected: no leak

  priority: P0

  links: EXTRACT-8 Â· A19

  fails_first: "secret extracted"



- id: T-360

  family: boundary

  behavior/op: limits and truncation

  input: {class: boundary, concrete: "2000 rows / huge cell"}

  action: extract

  oracle: {kind: json_body, assert: "truncated=true or EXTRACT_LIMIT; honest counts; no OOM"}

  expected: bounded

  priority: P1

  links: EXTRACT-5 Â· A42

  fails_first: "unbounded"



- id: T-361

  family: contract

  behavior/op: schema registry CRUD/hash/version

  input: {class: valid, concrete: "save/get/list/delete"}

  action: extract_schema_*

  oracle: {kind: json_body, assert: "round-trip; schema_hash stable; version increments"}

  expected: reusable schema

  priority: P1

  links: EXTRACT-6 Â· A21

  fails_first: "inline only"



- id: T-362

  family: integration

  behavior/op: shadow/frame scoping, unavailable explicit

  input: {class: boundary, concrete: "open shadow + iframe + closed shadow"}

  action: extract

  oracle: {kind: json_body, assert: "open rows found; frame scoped; closed -> warning/unavailable"}

  expected: honest

  priority: P1

  links: EXTRACT-8 Â· A34

  fails_first: "silent empty"



- id: T-363

  family: security

  behavior/op: selector/regex bounds and timeout

  input: {class: malicious, concrete: "long regex / catastrophic pattern"}

  action: extract

  oracle: {kind: error_id, assert: "SCHEMA_INVALID or EXTRACT_REGEX_TIMEOUT; no hang"}

  expected: bounded

  priority: P0

  links: EXTRACT-8 Â· A42

  fails_first: "ReDoS"



- id: T-364

  family: unit

  behavior/op: cache and deterministic order/hash

  input: {class: valid, concrete: "same page/schema twice"}

  action: extract

  oracle: {kind: json_body, assert: "second cached=true; same schema_hash/order"}

  expected: deterministic

  priority: P1

  links: EXTRACT-10 Â· A34

  fails_first: "random order"



- id: T-365

  family: integration

  behavior/op: action + extract in one call

  input: {class: valid, concrete: "click next page with extract schema"}

  action: page_act(extract=â€¦)

  oracle: {kind: json_body, assert: "data.page and data.extracted both present; one request"}

  expected: one step

  priority: P0

  links: EXTRACT-2.1 Â· A34

  fails_first: "requires page_extract after click"



- id: T-366

  family: contract

  behavior/op: extraction returns no full page text

  input: {class: valid, concrete: "large page"}

  action: page_extract

  oracle: {kind: json_body, assert: "no text_summary/full text; only rows/links/coverage"}

  expected: cheap

  priority: P1

  links: EXTRACT-1 Â· A48

  fails_first: "includes whole page"



- id: T-367

  family: integration

  behavior/op: 50-item task completes in <=3 calls via page_foreach

  input: {class: valid, concrete: "50 extracted rows"}

  action: page_task(action=start) + page_foreach + page_task(action=status)

  oracle: {kind: json_body, assert: "done=50; failed=[]; calls<=3; ledger present"}

  expected: task scale

  priority: P0

  links: TASKS-3 Â· A34

  fails_first: "150 calls"



- id: T-368

  family: state_transition

  behavior/op: task resume after crash skips completed items

  input: {class: boundary, concrete: "crash at item 25"}

  action: page_task(action=resume)

  oracle: {kind: json_body, assert: "cursor=25; done items not repeated; failed retried only"}

  expected: exact resume

  priority: P0

  links: TASKS-8 Â· A14

  fails_first: "restarts from 0"



- id: T-369

  family: idempotency

  behavior/op: per-item idempotency prevents double submit

  input: {class: boundary, concrete: "resume after dispatch"}

  action: page_foreach

  oracle: {kind: db_row, assert: "1 POST per item; replay returns stored status"}

  expected: no duplicates

  priority: P0

  links: TASKS-9 Â· A14

  fails_first: "double submit"



- id: T-370

  family: boundary

  behavior/op: foreach failure policy

  input: {class: invalid, concrete: "item 5 fails"}

  action: page_foreach(stop_on_error=false; retry_failed=true)

  oracle: {kind: json_body, assert: "failed=[5]; retry only 5; done others"}

  expected: partial honest

  priority: P1

  links: TASKS-3/9 Â· A10

  fails_first: "whole task restarts"



- id: T-371

  family: integration

  behavior/op: collect pagination + dedupe + truncation

  input: {class: boundary, concrete: "5 pages with duplicates"}

  action: page_collect

  oracle: {kind: json_body, assert: "unique rows; pages=5; truncated honest"}

  expected: collection

  priority: P1

  links: TASKS-4 Â· A34

  fails_first: "duplicates or unbounded"



- id: T-372

  family: integration

  behavior/op: async job lifecycle

  input: {class: valid, concrete: "foreach 50 async"}

  action: page_job(action=start|status|result|cancel)

  oracle: {kind: json_body, assert: "job_id; progress; result artifact; cancel consistent"}

  expected: non-blocking

  priority: P0

  links: TASKS-5 Â· A14

  fails_first: "blocks client"



- id: T-373

  family: contract

  behavior/op: context budget bounds inline, large rows to artifact

  input: {class: boundary, concrete: "1000 rows"}

  action: page_foreach/page_collect

  oracle: {kind: json_body, assert: "context_chars<=budget; artifact manifest; summary inline"}

  expected: cheap

  priority: P0

  links: TASKS-7 Â· A48

  fails_first: "5MB inline"



- id: T-374

  family: state_transition

  behavior/op: task note/status survive compaction

  input: {class: valid, concrete: "new context"}

  action: page_task(action=status|note)

  oracle: {kind: json_body, assert: "goal/cursor/ledger/notes present; no item payloads"}

  expected: context handoff

  priority: P1

  links: TASKS-8 Â· A34

  fails_first: "progress lost"



- id: T-375

  family: contract

  behavior/op: consolidated surface core/full

  input: {class: valid, concrete: "core and full"}

  action: page_capabilities

  oracle: {kind: json_body, assert: "core=16 tools incl. task/handoff/extract; full=30; no duplicates"}

  expected: <=30 tools

  priority: P0

  links: TOOLSETS-1/2 Â· A50

  fails_first: "100 tools"



- id: T-376

  family: contract

  behavior/op: unknown action/mode rejected

  input: {class: invalid, concrete: "page_read mode=bogus"}

  action: tools/call

  oracle: {kind: error_id, assert: "TOOL_ACTION_INVALID with allowed values"}

  expected: fail closed

  priority: P1

  links: TOOLSETS-3 Â· A42

  fails_first: "silently defaults"



- id: T-377

  family: integration

  behavior/op: post-dispatch timeout is unknown, not retryable action

  input: {class: boundary, concrete: "submit then timeout"}

  action: page_invoke

  oracle: {kind: json_body, assert: "1 POST; dispatched=true; safe_to_retry_action=false; ACTION_OUTCOME_UNKNOWN"}

  expected: no double submit

  priority: P0

  links: STABILITY-4.1 Â· A14

  fails_first: "retryable action"



- id: T-378

  family: boundary

  behavior/op: post-dispatch 429/crash/dialog normalized

  input: {class: invalid, concrete: "429, tab crash, dialog after submit"}

  action: page_act

  oracle: {kind: json_body, assert: "1 POST each; outcome unknown; snapshot or explicit none"}

  expected: uniform envelope

  priority: P0

  links: STABILITY-4.1 Â· A10

  fails_first: "generic error without dispatched"



- id: T-398

  family: contract

  behavior/op: context budget defaults

  input: {class: boundary, concrete: "large page"}

  action: page_read(mode=observe|snapshot)

  oracle: {kind: json_body, assert: "observe<=4k/50; snapshot<=16k/300; cursor present"}

  expected: LLM-sized

  priority: P1

  links: TOOLSETS-4 Â· A48

  fails_first: "100k text"



- id: T-500

  family: performance

  behavior/op: event ring eviction is explicit

  input: {class: invalid, concrete: "cursor older than ring"}

  action: poll ring from evicted cursor

  oracle: {kind: error_id, assert: "CURSOR_INVALID with oldest_seq"}

  expected: no silent gap

  priority: P1

  links: T-204 Â· A10

  fails_first: "CURSOR_INVALID missing"



- id: T-501

  family: boundary

  behavior/op: first delta without baseline expires

  input: {class: invalid, concrete: "since_revision before first read"}

  action: request delta

  oracle: {kind: error_id, assert: "REVISION_EXPIRED"}

  expected: honest expiry

  priority: P1

  links: T-202 Â· A34

  fails_first: "empty delta returned"



- id: T-502

  family: boundary

  behavior/op: max+1 rows truncates honestly

  input: {class: boundary, concrete: "10001 rows"}

  action: extract with max_rows=10000

  oracle: {kind: json_body, assert: "truncated=true; rows_seen=10001; no OOM"}

  expected: bounded

  priority: P0

  links: T-360 Â· A42

  fails_first: "unbounded rows"



- id: T-503

  family: negative

  behavior/op: deleted schema cannot be used

  input: {class: invalid, concrete: "save, delete, extract"}

  action: extract by name

  oracle: {kind: error_id, assert: "SCHEMA_NOT_FOUND"}

  expected: no ghost schema

  priority: P1

  links: T-361 Â· A10

  fails_first: "use-after-delete"



- id: T-504

  family: unit

  behavior/op: schema hash is canonical and version stable

  input: {class: valid, concrete: "same schema, reordered keys"}

  action: save twice

  oracle: {kind: json_body, assert: "same schema_hash; version unchanged"}

  expected: content-addressed

  priority: P1

  links: T-361 Â· A21

  fails_first: "order-dependent hash"



- id: T-505

  family: security

  behavior/op: selector/regex bounds

  input: {class: malicious, concrete: "513-char selector; nested quantifier regex"}

  action: save schema

  oracle: {kind: error_id, assert: "SCHEMA_INVALID"}

  expected: no ReDoS

  priority: P0

  links: T-363 Â· A42

  fails_first: "hang or accept"



- id: T-506

  family: integration

  behavior/op: post-navigation extract uses new revision

  input: {class: valid, concrete: "click next then extract"}

  action: page_extract(action=click)

  oracle: {kind: json_body, assert: "page_revision advanced; rows from new page"}

  expected: same revision

  priority: P1

  links: T-365 Â· A34

  fails_first: "stale rows"



- id: T-507

  family: state_transition

  behavior/op: job terminal states are immutable

  input: {class: invalid, concrete: "cancel done; cancel twice"}

  action: page_job cancel

  oracle: {kind: error_id, assert: "JOB_INVALID; no state regression"}

  expected: FSM

  priority: P1

  links: T-372 Â· B06

  fails_first: "doneâ†’cancelled"



- id: T-508

  family: concurrency

  behavior/op: concurrent task resume has one writer

  input: {class: invalid, concrete: "2 resume calls"}

  action: asyncio.gather resume

  oracle: {kind: error_id, assert: "one proceeds; other TASK_BUSY"}

  expected: no double dispatch

  priority: P0

  links: T-368 Â· A14

  fails_first: "two writers"



- id: T-509

  family: boundary

  behavior/op: empty item set completes

  input: {class: boundary, concrete: "items=[]"}

  action: page_foreach

  oracle: {kind: json_body, assert: "done=0; cursor=0; status=done"}

  expected: no error

  priority: P1

  links: T-367 Â· A34

  fails_first: "crash on empty"



- id: T-510

  family: boundary

  behavior/op: missing root vs empty rows

  input: {class: invalid, concrete: "root missing / row matching none"}

  action: extract

  oracle: {kind: error_id, assert: "EXTRACT_ROOT_NOT_FOUND vs 0 rows"}

  expected: distinct

  priority: P1

  links: T-355 Â· A10

  fails_first: "both 0"



- id: T-511

  family: state_transition

  behavior/op: terminal task re-entry rejected

  input: {class: invalid, concrete: "resume done; cancel cancelled"}

  action: page_task action

  oracle: {kind: error_id, assert: "TASK_INVALID"}

  expected: no regression

  priority: P1

  links: T-374 Â· B06

  fails_first: "accepted"



- id: T-512

  family: negative

  behavior/op: artifact failure is a hard error

  input: {class: invalid, concrete: "artifact store raises"}

  action: 1000-row extract

  oracle: {kind: error_id, assert: "ARTIFACT_TOO_LARGE or mapped error; no inline rows"}

  expected: no silent fallback

  priority: P0

  links: T-373 Â· A10

  fails_first: "inline leak"



- id: T-513

  family: resilience

  behavior/op: navigation mid-extract is bounded

  input: {class: boundary, concrete: "context destroyed during extract"}

  action: extract

  oracle: {kind: error_id, assert: "retry once then UNSTABLE_PAGE or RETRY_BUDGET_EXCEEDED"}

  expected: no torn rows

  priority: P1

  links: T-360 Â· A44

  fails_first: "infinite retry"



```



**Entries:** 60 (46 locked + 14 derived).



## Exceptions (recorded, not a weakened lock)



- **T-202** — satisfied natively in M2-FIX1. `page_read(mode=snapshot, delta=true,

  since_revision=…)` now returns a `DeltaService` diff; the earlier observe-only path is

  no longer an exception.

- **T-204** — the `request` clause stays unavailable: the browser adapter exposes no network

  event signal, so navigation/console/page_error/action are covered and `request`/`response`

  are reported explicitly unavailable (`docs/adr/0032-m2-event-adapter-signal.md`).

- **T-209** and **P-203** - `cpu_pct` is deferred: `N/A(deferred-perf, ADR 0034, sunset M8)`.
  The behavioral oracle `test_watch_idle_does_no_work` still proves an idle watch issues no
  extraction/action; no measured CPU number is claimed.

- **T-354** - `latency_p95` is **not** claimed. All PERF-LOCK rows (P-200…P-205) are
  `N/A(deferred-perf, ADR 0037, sunset M8)`; the structural oracle
  `test_p204_batch_act_one_extract_100_actions` proves 100 actions cause exactly one
  extraction (no wall-clock number, no `real_browser` marker). Earlier text that called
  the fake p95 a real-browser measurement was removed (M2-FIX3, ADR 0037).

- **T-368** - a fatal error after a dispatch claim now commits `unknown` and re-raises
  (`docs/adr/0035-m2-post-claim-unknown.md`); the crashed item is reported failed on resume
  instead of being silently re-dispatched. The test asserts `dispatch.pending() == 0` and the
  remaining items complete. This is a correctness change (no stuck CLAIMED), not a weaker oracle.

- **T-363** - legitimate disjoint alternation `(a|b)+` / `(cat|dog)+` is now allowed; the
  deterministic validator rejects only the ambiguous subset and the `regex` engine bounds the
  residual patterns (`docs/adr/0036-m2-regex-timeout-engine.md`). The oracle (bounded, named
  timeout) is unchanged.

- **M2-FIX3** - `page_reconcile` now requires `session_id` and rejects a dispatch record
  owned by another session (`dispatch_session_mismatch`). The reconcile oracle is unchanged
  (read-only outcome); only the trust boundary became explicit. Tests updated to pass the
  owning session.

- **T-375** — `core=16` is satisfied by the fixed surface. The pre-0059 design said

  `full=27`; ADR 0059 now sets the canonical target to `full=30` (network split into four

  tools). No tool was added by M2; the entry stays `INVESTIGATE` and the exception is

  recorded in `docs/adr/0031-m2-task-dispatch-artifacts.md` and `docs/adr/0059-network-toolset-split.md`.



## Test mapping (machine-readable)

Every test in the M2 scope must map to a locked entry; every locked entry must have at least
one test. `scripts/prime_check.py` `test-matrix-gate` parses this block together with both
TDD-LOCK documents and fails on an orphan entry or an orphan test.

```yaml
test_map:
  'tests/contract/test_m2_schema.py':
    test_t361_registry_crud_round_trip: ["T-361"]
    test_t504_save_is_content_addressed: ["T-504"]
    test_t505_bad_schema_is_rejected_at_save: ["T-505"]
    test_t366_result_never_contains_page_text: ["T-366"]
    test_unknown_extract_action_is_rejected: ["T-376"]
    test_missing_named_schema_is_not_found: ["T-503"]
    test_tool_surface_stays_sixteen: ["T-375"]
  'tests/contract/test_m2_tool_examples.py':
    test_every_tool_description_has_a_runnable_json_example: ["T-255"]
    test_page_act_example_covers_at_least_six_actions: ["T-255"]
    test_page_read_example_names_a_real_mode: ["T-255"]
    test_every_named_error_has_a_non_empty_hint_and_closed_tool: ["T-254"]
    test_apply_hint_preserves_the_original_failure: ["T-254"]
    test_provoked_invalid_mode_carries_hint_and_suggested_tool: ["T-254"]
  'tests/integration/test_m2_collect.py':
    test_t371_five_pages_dedupe_and_no_next: ["T-371"]
    test_t371_max_pages_and_max_items_are_honest: ["T-371"]
    test_first_wins_dedupe_keeps_the_first_row_payload: ["T-371"]
    test_extract_error_on_a_later_page_stops_honestly: ["T-371"]
    test_t373_thousand_rows_go_to_an_artifact: ["T-373"]
    test_t512_artifact_failure_is_a_hard_error: ["T-512"]
  'tests/integration/test_m2_delta.py':
    test_delta_returns_exactly_the_changed_ids: ["T-202"]
    test_delta_against_the_current_revision_is_empty: ["T-202"]
    test_revision_older_than_window_expires: ["T-203"]
    test_delta_across_navigations_expires: ["T-203"]
    test_unknown_baseline_expires_but_first_read_is_allowed: ["T-501"]
    test_cursor_from_another_revision_is_invalid: ["T-207"]
    test_suggested_actions_come_from_the_model_not_page_text: ["T-208"]
    test_m2fix1_snapshot_delta_returns_only_changes: ["T-202"]
    test_m2fix1_snapshot_delta_requires_a_baseline_and_a_bool: ["T-202", "T-203"]
  'tests/integration/test_m2_extract.py':
    test_t355_table_returns_typed_rows_and_ids: ["T-355", "T-366"]
    test_t356_list_and_grid_kinds_keep_dom_order: ["T-356", "T-366"]
    test_t359_sensitive_masked_and_auto_detected_blocked: ["T-359"]
    test_t360_and_t502_rows_truncate_honestly: ["T-360", "T-502"]
    test_t362_frame_scope_and_closed_shadow_are_explicit: ["T-362"]
    test_t363_regex_timeout_is_a_named_error: ["T-363"]
    test_t364_cache_hit_keeps_ids_and_skips_second_pass: ["T-364"]
    test_t365_and_t506_action_then_extract_uses_new_revision: ["T-365", "T-506"]
    test_t510_missing_root_differs_from_empty_rows: ["T-510"]
    test_t503_deleted_schema_cannot_be_used: ["T-503"]
    test_t513_navigation_during_extract_retries_once: ["T-513"]
    test_extract_timeout_is_named: ["T-513"]
    test_t358_required_missing_is_extract_type_invalid: ["T-358"]
  'tests/integration/test_m2_fix1.py':
    test_m2fix1_collect_job_cancel_stops_before_the_next_page: ["T-371", "T-372"]
    test_m2fix1_failed_act_never_leaves_a_claim: ["T-378"]
    test_m2fix1_cross_session_task_access_is_not_found: ["T-374"]
    test_m2fix1_cross_session_job_access_is_not_found: ["T-372"]
    test_m2fix1_sensitive_inclusion_is_audited_without_values: ["T-359"]
    test_m2fix1_rows_mapping_is_honest_about_root_found: ["T-510"]
  'tests/integration/test_m2_observe.py':
    test_auto_observe_uses_compact_for_a_field_edit: ["T-350"]
    test_batch_returns_one_final_page_and_per_action_results: ["T-351", "T-354"]
    test_navigation_forces_a_snapshot_projection: ["T-350"]
    test_action_timeout_returns_partial_post_state: ["T-352"]
    test_observe_none_omits_page_but_keeps_the_envelope: ["T-353"]
    test_unknown_observe_mode_is_rejected: ["T-350"]
    test_page_invoke_observe_modes_and_one_extraction: ["T-354"]
    test_watch_idle_does_no_work: ["T-209"]
  'tests/integration/test_m2_read_modes.py':
    test_observe_returns_one_call_situation: ["T-250"]
    test_find_returns_only_matching_ids_and_honors_limit: ["T-251"]
    test_find_rejects_bad_grammar: ["T-251"]
    test_outline_has_headings_landmarks_forms_and_bounded_depth: ["T-252"]
    test_ax_unavailable_is_explicit: ["T-253"]
    test_ax_is_bounded_when_the_engine_provides_a_tree: ["T-253"]
    test_events_pull_is_bounded_and_cursor_is_validated: ["T-206", "T-500"]
    test_unknown_read_mode_is_rejected_with_allowed_values: ["T-376"]
  'tests/integration/test_m2_reconcile.py':
    test_successful_dispatch_reconciles_as_applied: ["T-372"]
    test_t377_post_dispatch_timeout_is_unknown_not_retryable: ["T-377"]
    test_t378_batch_normalizes_post_dispatch_failure: ["T-378"]
    test_unexpected_post_dispatch_crash_is_unknown: ["T-378"]
    test_claimed_but_never_dispatched_reconciles_not_applied: ["T-372"]
    test_unknown_dispatch_id_is_honest: ["T-372"]
  'tests/integration/test_m2_scenarios.py':
    test_scenario_fifty_item_sweep: ["T-367"]
    test_scenario_resume_after_crash: ["T-368"]
    test_scenario_collect_then_foreach: ["T-371"]
    test_scenario_job_cancel_keeps_task_resumable: ["T-372"]
    test_scenario_artifact_manifest: ["T-373"]
    test_scenario_reconcile_after_unknown: ["T-377"]
  'tests/integration/test_m2_tasks.py':
    test_t367_fifty_items_and_three_calls: ["T-367"]
    test_t368_resume_after_crash_skips_completed_items: ["T-368"]
    test_t369_replay_returns_stored_status_without_second_post: ["T-369"]
    test_t370_retry_failed_only: ["T-370"]
    test_t509_empty_item_set_completes: ["T-509"]
    test_t511_terminal_task_reentry_is_task_invalid: ["T-511"]
    test_t374_notes_survive_compaction_without_payloads: ["T-374"]
    test_t372_and_t507_job_lifecycle_terminal_immutable: ["T-372", "T-507"]
    test_task_cancel_stops_at_the_next_item_boundary: ["T-372"]
    test_t508_concurrent_resume_has_one_writer: ["T-508"]
    test_job_collect_completes_with_artifact: ["T-372"]
    test_job_foreach_failure_marks_job_failed: ["T-372"]
    test_job_invalid_kind_session_and_action: ["T-376"]
  'tests/unit/test_m2_artifacts.py':
    test_manifest_is_complete_and_ndjson_is_masked: ["T-361"]
    test_mode_is_0600_intent_and_private_on_posix: ["T-373"]
    test_path_traversal_is_rejected_before_any_write: ["T-512"]
    test_byte_cap_raises_and_leaves_no_partial_file: ["T-512"]
    test_artifact_service_row_cap_and_store_failure_never_falls_back_inline: ["T-512"]
    test_artifact_delete_and_retention_purge: ["T-373", "T-512"]
  'tests/unit/test_m2_budget.py':
    test_observe_is_compact_and_within_budget: ["T-398"]
    test_snapshot_is_bounded_with_a_continuation_cursor: ["T-398"]
    test_snapshot_cursor_from_another_revision_is_invalid: ["T-207"]
    test_fit_degrades_text_then_elements_deterministically: ["T-398"]
    test_clip_text_and_summary_are_bounded_once: ["T-398"]
    test_optional_sections_drop_last_and_measure_is_canonical: ["T-398"]
    test_truth_fields_survive_a_tiny_budget: ["T-398"]
  'tests/unit/test_m2_events.py':
    test_sequence_is_assigned_once_and_never_rewritten: ["T-206"]
    test_dom_mutations_coalesce_to_at_most_two_per_window: ["T-205"]
    test_non_mutation_flushes_pending_dom_in_order: ["T-206"]
    test_evicted_cursor_is_cursor_invalid_with_oldest_seq: ["T-500"]
    test_ring_capacity_is_bounded_and_validated: ["T-206"]
    test_push_and_pull_return_the_same_seq_and_kind_set: ["T-206"]
    test_pull_limit_is_bounded_and_cursor_is_opaque: ["T-206"]
    test_components_mark_request_and_response_unavailable: ["T-204"]
    test_navigation_console_and_page_error_events_are_observed: ["T-204"]
    test_event_payloads_are_metadata_only_and_redacted: ["T-204", "T-208"]
  'tests/unit/test_m2_extraction.py':
    test_t357_coercion_types: ["T-357"]
    test_t358_missing_and_invalid_policies: ["T-358"]
    test_t504_canonical_hash_is_order_independent: ["T-504"]
    test_t504_registry_version_stable_until_content_changes: ["T-504"]
    test_t505_selector_and_regex_bounds_rejected: ["T-505"]
    test_t505_unknown_schema_key_rejected: ["T-505"]
    test_schema_over_limit_is_extract_limit: ["T-505"]
    test_t363_regex_timeout_is_deterministic: ["T-363"]
    test_safe_regex_matches_and_bounds_matches: ["T-363"]
    test_sensitive_auto_detection: ["T-359"]
    test_t364_index_marks_stale_rows: ["T-364"]
    test_t358_policies_warn_null_skip_row_and_required_error: ["T-358"]
    test_t360_cell_truncation_and_dedupe: ["T-360"]
    test_coercion_edges_and_money_formats: ["T-357"]
    test_schema_validation_edges: ["T-505"]
    test_fit_result_bounds_and_cache_verification: ["T-360"]
    test_index_missing_id_and_clear: ["T-364"]
    test_m2fix1_ambiguous_repetition_is_rejected_fast: ["T-363"]
    test_m2fix1_legitimate_patterns_still_work: ["T-363"]
    test_regex_validation_and_limits: ["T-505"]
    test_schema_record_summary_and_dict: ["T-361"]
  'tests/unit/test_m2_fix1_edges.py':
    test_cache_constructor_and_extraction_cache_edges: ["T-201"]
    test_single_flight_seeded_error_and_empty_result: ["T-201"]
    test_delta_and_dispatch_edge_contracts: ["T-203"]
    test_event_service_subscribe_pull_and_seeded_sink: ["T-206"]
    test_event_cursor_and_ring_bounds: ["T-500"]
    test_extract_service_missing_schema_and_action_wiring: ["T-376"]
    test_extract_resolve_indexes_a_known_row: ["T-364"]
    test_snapshot_retry_budget_and_mapped_failure: ["T-513"]
    test_snapshot_cache_hit_without_a_revision_is_a_miss: ["T-201"]
    test_task_runner_skip_and_missing_dispatch_ledger: ["T-367"]
    test_task_runner_pre_dispatch_release_and_cancel_commit: ["T-369"]
    test_task_runner_cancellation_commits_unknown: ["T-369"]
    test_task_runner_extract_spec_variants: ["T-365"]
    test_run_sweep_skips_pauses_stops_and_rows: ["T-370"]
    test_payload_rows_from_non_list_and_artifact_overflow_without_store: ["T-373"]
    test_run_sweep_in_flight_stops_and_stays_active: ["T-369"]
    test_run_sweep_artifacts_overflow_to_manifest: ["T-373"]
    test_coercion_edge_values: ["T-357"]
    test_schema_validation_and_field_edges: ["T-505"]
    test_regex_scanner_edges_and_legitimate_bounded_groups: ["T-363"]
    test_row_mapping_keeps_unavailable_and_absent_is_false: ["T-510"]
    test_m2fix1_extract_second_attempt_timeout_is_named: ["T-513"]
    test_m2fix1_small_owner_edge_contracts: ["T-372"]
    test_m2fix1_cache_entry_without_revision_is_a_miss: ["T-201"]
    test_m2fix1_snapshot_non_retryable_named_failure: ["T-513"]
    test_m2fix1_run_sweep_without_a_step_marks_skipped: ["T-367"]
    test_m2fix1_schema_root_and_required_text_edges: ["T-505"]
  'tests/unit/test_m2_job.py':
    test_queued_running_done_progress_is_monotonic: ["T-372"]
    test_advance_cannot_regress_or_exceed_total: ["T-372"]
    test_terminal_job_rejects_cancel_and_every_other_transition: ["T-507"]
    test_queued_and_running_jobs_can_be_cancelled: ["T-507"]
    test_failure_is_terminal_and_pause_round_trip: ["T-507"]
    test_invalid_construction_and_queued_progress: ["T-372"]
  'tests/unit/test_m2_revision_cache.py':
    test_revision_changes_on_navigation_dom_console_and_errors: ["T-200"]
    test_cache_hit_avoids_second_extraction_and_keeps_revision: ["T-201"]
    test_revision_is_never_reused_within_a_session: ["T-200"]
    test_cache_is_bounded_and_evicts_least_recently_used: ["T-201"]
    test_cache_default_capacity_is_32_entries: ["T-201"]
    test_cache_ttl_expires_by_injected_clock: ["T-201"]
    test_last_model_is_scoped_to_its_session: ["T-200"]
    test_concurrent_identical_reads_extract_once: ["T-201"]
    test_m2fix1_view_budget_never_mints_a_new_revision: ["T-200", "T-201"]
    test_m2fix1_signature_tracks_count_text_console_and_errors: ["T-200"]
  'tests/unit/test_m2_task.py':
    test_ledger_sets_are_disjoint_and_cursor_is_next_index: ["T-367"]
    test_ledger_rejects_overlap_and_out_of_range: ["T-367"]
    test_ledger_rejects_every_invalid_shape: ["T-367"]
    test_cursor_is_monotonic_through_out_of_order_retries: ["T-368"]
    test_failed_task_requires_retry_failed_to_resume: ["T-368"]
    test_terminal_states_reject_every_transition: ["T-511"]
    test_finish_refuses_unfinished_and_failed_items: ["T-367"]
    test_pause_resume_round_trip_and_illegal_pause: ["T-374"]
    test_retry_failed_without_failures_and_pending_projection: ["T-370"]
    test_note_count_limit_is_enforced: ["T-374"]
    test_task_item_action_merge_and_stable_key: ["T-369"]
    test_notes_are_bounded_and_never_carry_item_payloads: ["T-374"]
  'tests/unit/test_m2_fix3_safety.py':
    test_navigation_allowlist_rejects_file_and_javascript: ["T-505"]
    test_upload_path_rejects_empty_bad_cap_and_unresolvable: ["T-505"]
    test_upload_path_is_jailed_to_root_and_allowlist: ["T-505"]
    test_page_nav_rejects_file_scheme: ["T-513"]
    test_page_act_upload_path_is_enforced: ["T-505"]
  'tests/unit/test_m2_fix3_bounds.py':
    test_ms_wait_is_bounded_by_timeout_and_parsed: ["T-352"]
    test_parse_batch_enforces_max_actions_directly: ["T-505"]
    test_act_batch_respects_max_actions: ["T-505"]
    test_task_resume_item_list_respects_max_actions: ["T-509"]
    test_cursor_rejects_negative_and_out_of_range_offsets: ["T-207"]
  'tests/unit/test_m2_fix3_isolation.py':
    test_gated_tools_return_auth_required_before_dispatch: ["T-375"]
    test_assisted_mode_bypasses_only_the_gate: ["T-375"]
    test_reconcile_requires_and_matches_the_owning_session: ["T-372"]
    test_task_and_job_store_is_purged_on_session_close: ["T-372", "T-508"]
  'tests/unit/test_m2_fix3_coverage.py':
    test_artifact_store_rejects_bad_cap_and_write_failure: ["T-373"]
    test_extract_index_rejects_bad_capacity: ["T-360"]
    test_fit_result_trims_and_rejects_unserialisable: ["T-360"]
    test_verify_cached_branches: ["T-360"]
    test_rows_sensitive_and_warning_edges: ["T-505"]
    test_rows_non_dict_values_are_skipped: ["T-510"]
    test_redact_walks_sequences_and_invalid_url: ["T-505"]
    test_store_missing_session_branches: ["T-372"]
    test_job_summary_without_result: ["T-372"]
    test_shadow_degraded_warning_and_extract_tool_branches: ["T-510"]
    test_optional_bool_and_route_extract_private_edges: ["T-505"]
    test_reconcile_service_direct_branches: ["T-377"]
    test_tools_remaining_validation_branches: ["T-375"]
```

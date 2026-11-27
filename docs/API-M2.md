# API / MCP — M2 contract (16 tools)

**Status:** M2 implementation contract · **Tier:** PRIME+ · **Adoption:** greenfield
**SSOT for:** tool names, arguments, results, errors and examples of the core MCP surface.
**Machine-readable twin:** [`../openapi/mcp-tools.yaml`](../openapi/mcp-tools.yaml) — the
checker (`spec-parity-gate`) reads the tool names from both and fails on any drift.
**Owner docs:** `TOOLSETS.md` (exposure profiles) · `ARCH-pagehand.md` (behavior) ·
`ACTION-DSL.md` (action schema) · `EXTRACT.md` · `TASKS.md`.

Nothing in this file is aspirational: every argument, result field and error below exists
in `src/pagehand`. Options that are designed but not implemented are labelled
**M3+ / not implemented** and are rejected rather than ignored.

---

## 1. Transport and envelope

- Transport: MCP over **stdio** (`pagehand-mcp`). No HTTP surface, no cookies, no TLS.
- One response envelope for every tool:

```json
{
  "ok": true,
  "data": {"...": "tool-specific result"},
  "meta": {
    "duration_ms": 42,
    "untrusted": true,
    "audit_seq": 17,
    "trace_seq": 5,
    "session_id": "s_1",
    "snapshot_id": "snap_11",
    "url": "https://example.com/",
    "http_status": 200,
    "ready_state": "complete"
  }
}
```

- Failure envelope (same shape, `data` absent):

```json
{
  "ok": false,
  "error": {
    "code": "ELEMENT_NOT_FOUND",
    "message": "element not found",
    "retryable": false,
    "details": {"element_id": "el_missing"},
    "context": {},
    "hint": "read the page again",
    "suggested_tool": "page_read"
  }
}
```

- `meta.untrusted: true` always marks page content as data, never instructions.
- Unknown top-level arguments are ignored by the router; unknown **action** fields are
  rejected (`TOOL_ACTION_INVALID`) before any dispatch claim. See `ACTION-DSL.md` §2.
- The fixed surface is **16 tools** for profile `core`; `state` adds exactly
  `page_profile`, `page_storage`, `page_secret` (19 total, `docs/API-M3.md`).
  `full` (30 design, ADR 0059) stays `INVESTIGATE` (`AC-043 UNMET`, ADR 0031); no network
  tool is registered by this M2 contract.

## 2. Errors

Error codes are owned by `domain/errors.py`. The ones each tool can realistically return
are listed below; `INTERNAL_ERROR` is always possible and means an unmapped adapter
failure. Named errors carry `retryable` and a hint where the taxonomy knows one.

---

## 3. Tools

### 3.1 `page_session`

Session lifecycle. One session = one profile = one tab in M2.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `open\|close\|list\|checkpoint\|recover\|resume\|touch\|pin\|pause\|reload_state` | yes | operation |
| `profile_id` | string | no | explicit durable profile id |
| `profile_name` | string | no | idempotent name; resolved to one profile id |
| `attach` | boolean | no | `open` returns the live session for that profile; default `false` |
| `owner_id` | string | no | default `"agent"` |
| `session_id` | string | for `close`/`checkpoint`/`resume`/`touch`/`pin` | target session |
| `ttl_ms` | integer | no | `pin` TTL (default 24 h, cap 7 d) |

Result: `{"session": SessionInfo}` for `open`/`close`, `{"sessions": [SessionInfo]}` for
`list`. `SessionInfo` = `session_id, profile_id, owner_id, tab_id, state, url, created_ms,
last_seen_ms, trace_seq, context_mode, checkpoint_seq, last_checkpoint_ms,
actions_since_checkpoint, pinned_until_ms, in_flight` (+ `profile_name` when resolved by
name). `close` checkpoints first when state persistence is configured, then clears session
schemas and purges tasks/jobs. `checkpoint` returns `{checkpoint_seq, bytes, at, consistent,
last_url, session}`; `reload_state` is the explicit persisted→live direction and returns
`{reloaded, checkpoint_seq, warnings}` (or `reason:"already_current"`); `recover` returns
`{recovered, checkpoint_seq, consistent, last_url,
tabs, lag_ms, warnings}`; `resume` reopens a suspended session and restores its checkpoint;
`touch` resets the idle timer; `pin` disables idle suspension for `ttl_ms` and is audited.

A second `open` without `attach=true` is `PROFILE_BUSY` and carries the live `session_id` plus
`attachable:true`; `attach=true` returns that same session. Archived/deleted profiles are
refused (`PROFILE_ARCHIVED`); unknown ids are `PROFILE_NOT_FOUND`.

Errors: `TOOL_ACTION_INVALID`, `SESSION_NOT_FOUND`, `SESSION_EXPIRED`, `SESSION_BUSY`,
`SESSION_LEASED`, `PROFILE_NOT_FOUND`, `PROFILE_BUSY`, `PROFILE_ARCHIVED`, `STALE_CHECKPOINT`,
`CHECKPOINT_FAILED`, `STATE_WRITE_FAILED`, `STORAGE_TOO_LARGE`, `STATE_CORRUPT`,
`STATE_VERSION_UNSUPPORTED`, `BROWSER_UNAVAILABLE`, `CONFIG_INVALID`.

```json
{"action":"open","profile_name":"default","attach":false}
```

### 3.2 `page_nav`

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `goto\|back\|forward\|reload` | yes | operation |
| `session_id` | string | yes | session |
| `url` | string | for `goto` | http/https/data:text/html/about:blank only |

Result (`nav_payload`): `navigation` (id, from/to, status, redirects, ready_state,
duration_ms), `page` (full `PageModel`), `page_revision`, `revision`, `cached`.

Errors: `TOOL_ACTION_INVALID`, `SESSION_NOT_FOUND`, `POLICY_BLOCKED`,
`PAGE_NAVIGATION_FAILED`, `NAVIGATION_TIMEOUT`, `PAGE_NOT_READY`.

```json
{"action":"goto","session_id":"s_1","url":"https://example.com"}
```

### 3.3 `page_read`

Observation. Ungated by design (ADR 0042): a read never dispatches a side effect.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | session |
| `mode` | `observe\|snapshot\|text\|find\|outline\|ax\|events` | no | default `observe` |
| `max_chars` | int 1…100000 | no | text/element budget (`observe`, `snapshot`, `text`) |
| `max_elements` | int 1…2000 | no | observe budget |
| `include_hidden` | bool | no | include hidden elements (default false) |
| `since_revision` | string | no | base revision for a delta (`observe`/`snapshot`) |
| `delta` | bool | no | `snapshot` only; requires `since_revision` |
| `cursor` | string | no | text/element continuation cursor |
| `query` | string | for `find` | `role=button name~Sign limit=20` |
| `max_depth` | int 1…10 | no | `outline` depth |
| `max_nodes` | int | no | `ax` node budget |
| `limit` | int | no | `events` pull limit |

Mode results:

- `observe` → `compact` projection: `page` + `page_revision`/`revision`/`cached`,
  `diff`, `next_actions`, `context_chars`, `context_budget`.
- `snapshot` → bounded full projection; with `delta=true` a delta document instead.
- `text` → `text`, `cursor`, `truncated`, `page_revision`.
- `find` → `query`, `limit`, `count`, `total_matches`, `results[]`.
- `outline` → headings/landmarks tree, `snapshot_id`, `context_chars`.
- `ax` → accessibility tree, `snapshot_id`, `context_chars`.
- `events` → `events[]`, `cursor`, `dropped`, `context_chars`.

Errors: `TOOL_ACTION_INVALID`, `SESSION_NOT_FOUND`, `REVISION_EXPIRED`, `CURSOR_INVALID`,
`LIMIT_EXCEEDED`, `PAGE_NOT_READY`, `TEXT_UNAVAILABLE`.

```json
{"mode":"find","session_id":"s_1","query":"role=button name~Sign limit=5"}
```

### 3.4 `page_act`

Batch of typed actions; one post-action page in the same response.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | session |
| `actions` | array 1…100 | yes | action objects (`ACTION-DSL.md` §2) |
| `continue_on_error` | bool | no | default false |
| `stop_on_navigation` | bool | no | default true |
| `observe` | `auto\|compact\|snapshot\|none` | no | default `auto` |

Action fields implemented in M2: `type`, `element_id`, `ref`, `snapshot_id`, `value`,
`values` (dialog prompt only), `key`, `url`, `file_ref`, `wait_for`, `timeout_ms`, `ms`,
`delta_y`. Reserved and rejected: `button`, `count`, `modifiers`, `delay_ms`, `delta_x`,
`to`, `x`, `y`, `prompt_text`, `secret_ref`, `secret_handle`, `extract` (M3+; the
last one points at `page_extract(action=run)`).

Result: `results[]` (per action `index, type, status, dispatched`, optional
`code/outcome_unknown/navigation_observed/dispatch_id`), `partial`, `stop_reason`,
`navigation`, `page` (`null` when `observe=none`), `page_revision`, `revision`, `cached`,
`diff`, `next_actions`, `errors`, `timings`, `dispatched`, `safe_to_retry_action`,
`dispatch_id`, `observe`, `context_budget`, `context_chars`.

Errors: `TOOL_ACTION_INVALID`, `LIMIT_EXCEEDED`, `ELEMENT_NOT_FOUND`,
`ELEMENT_AMBIGUOUS`, `ELEMENT_NOT_ACTIONABLE`, `SNAPSHOT_STALE`, `AUTH_REQUIRED`,
`ACTION_TIMEOUT`, `ACTION_OUTCOME_UNKNOWN`, `NAVIGATION_IN_PROGRESS`,
`PAGE_NOT_READY`, `WAIT_TIMEOUT`.

```json
{"session_id":"s_1","observe":"auto","actions":[
  {"type":"fill","element_id":"el_email","value":"a@b.c"},
  {"type":"click","element_id":"el_login","wait_for":"navigation","timeout_ms":15000}
]}
```

### 3.5 `page_invoke`

Semantic form/link invoke with a dry-run plan.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | session |
| `element_id` | string | one target | submit/link/button |
| `ref` | int | one target | snapshot ref |
| `values` | object | no | field `name`/`element_id` → string |
| `observe` | `auto\|compact\|snapshot\|none` | no | default `auto` |
| `dry_run` | bool | no | return the plan, execute nothing |
| `idempotency_key` | string | no | replay-safe dedup (TTL 10 min) |
| `allow_extra` | bool | no | allow values not in the form |
| `allow_hidden` | bool | no | allow hidden field values |

Result: `{"plan": InvokePlan, "executable": bool, "errors": []}` when `dry_run`; otherwise
the same one-call page contract as `page_act`. A replayed key returns
`{"status","replayed":true,"dispatched":false,"dispatch_id"}`.

Errors: `TOOL_ACTION_INVALID`, `FIELD_UNKNOWN`, `FORM_INVALID`, `FIELD_HIDDEN`,
`FORM_NOT_BOUND`, `ELEMENT_NOT_ACTIONABLE`, `SNAPSHOT_STALE`, `IDEMPOTENCY_CONFLICT`,
`ACTION_OUTCOME_UNKNOWN`, `AUTH_REQUIRED`.

```json
{"session_id":"s_1","element_id":"el_register",
 "values":{"email":"user@example.com","password":"GoodPass123"},
 "wait":"navigation","idempotency_key":"reg-1"}
```

### 3.6 `page_wait_for`

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | session |
| `condition` | string | yes | `network_idle\|response\|mutation\|selector=…\|text=…\|url=…\|ready=load\|interactive\|complete\|ms=…` |
| `timeout_ms` | int 1…120000 | no | default 10000 |
| `since_seq` | int ≥0 | no | exclusive network cursor for `condition=response`; default is the current `network_seq` |
| `method` | string | no | response filter: HTTP method |
| `url` | string | no | response filter: URL glob |
| `url_regex` | string | no | response filter: bounded URL regex |
| `status` | string/int | no | response filter: code or range (`200`, `2xx`, `4xx`) |
| `kind` | `http\|ws\|sse` | no | response filter: record kind |
| `resource_type` | string | no | response filter: network resource type |
| `quiet_ms` | int ≥0 | no | `network_idle` quiet window |

Result: `condition`, `matched: true`, `elapsed_ms`, `url`, `ready_state`; for
`condition=response` also `request_id`, `status`, `seq`, `method`, `network_seq`; for
`network_idle` also `in_flight`, `quiet_ms`, `network_seq`.

`condition=response` waits for the **next** matching response after the cursor, never an old
one; pass `since_seq` explicitly to read history. Errors: `TOOL_ACTION_INVALID`,
`WAIT_TIMEOUT`, `LIMIT_EXCEEDED`, `SESSION_NOT_FOUND`.

```json
{"session_id":"s_1","condition":"response","url":"*/api/items","method":"POST","status":"2xx","timeout_ms":5000}
```

### 3.7 `page_extract`

Schema-driven typed extraction and the per-session schema registry.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `run\|save\|get\|list\|delete` **or** a schema object | no | default `run`; an object is shorthand for `run` |
| `session_id` | string | yes | session |
| `schema` | object | for `run`/`save` | `ExtractSchema` (EXTRACT.md) |
| `schema_name` / `name` | string | registry actions | schema name |
| `action_spec` | object | no | one action to run before extraction (same schema as `page_act`) |
| `frame_id` | string | no | scope to one frame (default `f0`) |
| `include_sensitive` | bool | no | include fields marked sensitive (audited) |

`run` result: `schema_hash`, `schema_name`, `schema_version`, `kind`, `page_revision`,
`columns`, `rows[]`, `count`, `truncated`, `warnings[]`, `coverage`, `cached`. With
`action_spec` the result also carries `page`, `action`, `results`, `extracted`.
`save` → schema summary; `get` → schema document; `list` → `{"schemas":[…]}`;
`delete` → `{"deleted": true, "name": …}`.

Errors: `SCHEMA_INVALID`, `SCHEMA_NOT_FOUND`, `EXTRACT_ROOT_NOT_FOUND`,
`EXTRACT_TYPE_INVALID`, `EXTRACT_LIMIT`, `EXTRACT_REGEX_TIMEOUT`, `EXTRACT_TIMEOUT`,
`EXTRACT_SENSITIVE_BLOCKED`, `FRAME_UNAVAILABLE`, `AUTH_REQUIRED`, `LIMIT_EXCEEDED`,
`TOOL_ACTION_INVALID`.

```json
{"action":"run","session_id":"s_1","schema":{
  "kind":"table","root":"table#prices","row":"tbody tr",
  "fields":[{"name":"title","selector":"td:nth-child(1)"}]}}
```

### 3.8 `page_task`

Session-scoped task manifest and ledger.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `start\|status\|note\|resume\|finish\|cancel\|list` | yes | operation |
| `session_id` | string | yes | session |
| `goal` | string | for `start` | human goal |
| `task_id` | string | most actions | task |
| `text` | string | for `note` | note (secret-shaped notes are refused) |
| `items` | array | for `resume` | work items |
| `step` | object | for `resume` | `{"action"?: Action, "invoke"?: Invoke, "extract"?: schema}` |
| `retry_failed` | bool | for `resume` | retry failed indices |

Result: `{"task": TaskSummary}` (or `{"tasks":[…]}` for `list`; `resume` returns the sweep
payload with `rows` when a step/extract is stored, or an `artifact` manifest + `summary`
when the row set overflows the inline budget). `TaskSummary` =
`task_id, session_id, goal, status, cursor, next, done, failed[], skipped[], items,
attempts, ledger{…}, notes[], durability:"process", created_ms…`.

Errors: `TASK_NOT_FOUND`, `TASK_INVALID`, `TASK_BUSY`, `TOOL_ACTION_INVALID`,
`POLICY_BLOCKED` (secret-shaped note), `ARTIFACT_TOO_LARGE`, `ARTIFACT_WRITE_FAILED`,
`ARTIFACT_PERMISSION_UNVERIFIED`, `AUTH_REQUIRED`. A sweep that overflows inline rows
publishes an artifact through the one SecureFile owner, so an unproven mode/DACL is
`ARTIFACT_PERMISSION_UNVERIFIED` and no manifest is returned.

```json
{"action":"start","goal":"collect 50 prices","session_id":"s_1"}
```

### 3.9 `page_foreach`

Server-side loop with a resumable ledger. One POST per item; a post-dispatch failure is
never re-clicked.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | session |
| `task_id` | string | yes | task |
| `items` | array ≤100 | yes | items |
| `step` | object | no | `action`/`invoke`/`extract` |
| `stop_on_error` | bool | no | default false |
| `retry_failed` | bool | no | default false |
| `idempotency_key` | string | no | stable per-item key template |

Result: sweep payload (`task_id, status, done, failed[], skipped[], cursor, items,
attempts, ledger, stop_reason, truncated, task`), plus `rows` when extraction is used, or
an `artifact` manifest + `summary` when the row set overflows the inline budget.

Errors: `TASK_NOT_FOUND`, `TASK_BUSY`, `LIMIT_EXCEEDED`, `ARTIFACT_TOO_LARGE`,
`ARTIFACT_WRITE_FAILED`, `ARTIFACT_PERMISSION_UNVERIFIED`, `AUTH_REQUIRED`,
`ACTION_OUTCOME_UNKNOWN`, `TOOL_ACTION_INVALID`. The sweep publishes overflows through
the one SecureFile owner, so an unproven mode/DACL is `ARTIFACT_PERMISSION_UNVERIFIED`
and no manifest is returned.

```json
{"session_id":"s_1","task_id":"task_1","items":[{"id":"1"},{"id":"2"}],
 "step":{"type":"click","element_id":"el_1"}}
```

### 3.10 `page_collect`

Paginated collection: one extract per page, first-wins dedupe, honest stop reason.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | session |
| `schema` / `schema_name` | object / string | one | extraction schema |
| `next` | string or `{selector\|element_id, wait_for}` | no | next-page trigger |
| `max_pages` | int 1…100 | no | default 20 |
| `max_items` | int 1…10000 | no | default 1000 |
| `dedupe_by` | string[] | no | row field names |
| `task_id` | string | no | artifact name context |

Result: `status done\|failed\|cancelled`, `pages`, `unique`, `duplicates`, `truncated`,
`stop_reason` (`no_next\|max_pages\|max_items\|error\|cancelled`), `error`, `durability`,
`items` (inline when small) **or** `artifact` manifest + `summary`, `context_chars`.

Errors: `SCHEMA_INVALID`, `TOOL_ACTION_INVALID`, `LIMIT_EXCEEDED`, `EXTRACT_*`,
`ARTIFACT_TOO_LARGE`, `ARTIFACT_WRITE_FAILED`, `ARTIFACT_PERMISSION_UNVERIFIED`,
`AUTH_REQUIRED`. A collection that overflows inline rows publishes an artifact through the
one SecureFile owner, so an unproven mode/DACL is `ARTIFACT_PERMISSION_UNVERIFIED` and no
manifest is returned.

```json
{"session_id":"s_1","schema":{"kind":"list","root":"ul#items","row":"li",
 "fields":[{"name":"title","selector":"a"}]},"next":{"selector":"a.next"},"max_items":50}
```

### 3.11 `page_job`

Async job registry; session-scoped.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `start\|status\|result\|cancel\|list` | yes | operation |
| `session_id` | string | yes (except start may embed in `params`) | session |
| `kind` | `foreach\|collect\|noop` | for `start` | job kind |
| `params` | object | for `start` | kind-specific (`task_id`, `items`, `step`, `schema`, `schema_name`, `stop_on_error`, `retry_failed`, `idempotency_key`) |
| `job_id` | string | status/result/cancel | job |

Result: `{"job": JobSummary}` (+ `"scheduled": true` for async starts, `"result"` for
`result`), `{"jobs":[…]}` for `list`. `JobSummary` = `job_id, kind, session_id, status,
done, total, progress, error, durability:"process", created_ms, updated_ms, result`.

Errors: `JOB_NOT_FOUND`, `JOB_INVALID`, `TOOL_ACTION_INVALID`, `SESSION_NOT_FOUND`.

```json
{"action":"start","kind":"noop","session_id":"s_1","params":{}}
```

### 3.12 `page_reconcile`

Read-only classification of a dispatch. Never re-clicks.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | owning session |
| `dispatch_id` | string | yes | id from a previous envelope |

Result: `outcome` (`applied\|not_applied\|unknown`), `dispatch_id`, `evidence`
(`revision_before/after/current`, `ledger_state`, `dispatched`, `diff`, `outcome`, or
`reason: dispatch_not_found\|dispatch_session_mismatch`), `redispatched: false`.

Errors: `TOOL_ACTION_INVALID` (missing session), `SESSION_NOT_FOUND`.

```json
{"session_id":"s_1","dispatch_id":"d_1"}
```

### 3.13 `page_tabs`

Single-tab registry in M2.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `list\|switch\|close\|open` | yes | operation |
| `session_id` | string | yes | session |
| `tab_id` | string | for `switch` | current tab only |

Result: `{"tabs":[{"tab_id","url","active"}]}` or `{"tab_id","active"}`.
`open` → `TOOL_DISABLED` (multi-tab is M6); `close` → `POLICY_BLOCKED` (last tab).

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `POLICY_BLOCKED`, `SESSION_NOT_FOUND`.

```json
{"action":"list","session_id":"s_1"}
```

### 3.14 `page_handoff`

Human handoff policy. The native console is not in this build (M7).

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `action` | `request\|attach\|status\|cancel\|events` | yes | operation |
| `session_id` | string | no | session context |
| `reason` | string | no | handoff reason |

Result: `status` → `{"state":"idle"}`; `cancel` → `{"cancelled":false,"state":"idle"}`;
`events` → `{"events":[]}`; `request`/`attach` → `HANDOFF_DISABLED` under
`autonomy=full`, otherwise `HANDOFF_UNAVAILABLE` (M3 url_fallback / M7 console).

Errors: `TOOL_ACTION_INVALID`, `HANDOFF_DISABLED`, `HANDOFF_UNAVAILABLE`.

```json
{"action":"status"}
```

### 3.15 `page_meta`

Health and audit history.

| Argument | Type | Required | Meaning |
|---|---|---|---|
| `mode` | `health\|history` | no | default `health` |

Result: `health` → `{"sessions":[…],"degraded":false}`; `history` →
`{"history":[AuditRecord]}` (`seq, tool, action, session_id, element_id, snapshot_id,
duration_ms, result`). CLI equivalent: `pagehand-health` (prints `App.health()`).

Errors: `TOOL_ACTION_INVALID`.

```json
{"mode":"health"}
```

### 3.16 `page_capabilities`

No arguments. Result: `toolset`, sorted `tools`, `groups` (lifecycle, navigation, read,
act, extract, task), `profiles` (`core:16`, `full:30`, `full_status:"INVESTIGATE"`),
`help` template.

Errors: none beyond `INTERNAL_ERROR`.

```json
{}
```

---

## 4. Cross-tool rules

- **One call = action + result.** `page_act`, `page_invoke` and `page_extract(action_spec)`
  embed the post-action page/diff; no second read is needed.
- **Dispatch truth is explicit.** `dispatched`, `dispatch_id` and
  `safe_to_retry_action` come from `DispatchMark`/`DispatchLedger`, never from an error
  class (ADR 0041). Reconcile is the only way to classify an unknown outcome.
- **Bounds at the boundary:** 100 actions, 120 s timeout, 100 pages/10 000 items,
  64 fields, 10 000 rows, 2 MB extraction response, 8 MB artifact.
- **Isolation:** every task/job/schema/dispatch lookup is session-scoped; a foreign id is
  a named `*_NOT_FOUND`.
- **Secrecy:** no action field, argument, log, audit record or artifact row may carry a
  secret; artifacts are redacted and protected (POSIX `0600`; Windows protected DACL,
  verified), artifacts may retain non-secret PII until
  retention (ADR 0038).
- **Durability:** all M2 stores are `durability: "process"` — a process restart loses
  tasks, jobs, schemas, dispatch records and artifacts (M3 adds SQLite). See
  `RUNBOOK-M2.md` §6.
- **No false promise:** `full` profile, `type` without a target, right-click options,
  coordinate targets, per-action extraction and secret refs are **not implemented in
  M2**; the request fails with `TOOL_ACTION_INVALID` instead of silently degrading.

---

*End of API-M2.*

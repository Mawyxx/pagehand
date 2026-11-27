# ACTION-DSL — page_act and page_invoke

**Status:** M2 implementation contract · **SSOT for:** action schema, targets, waits and the
one-call result envelope. Readiness/retry rules live in `STABILITY.md`; the tool envelope is
`API-M2.md` §3.4/§3.5; typed extraction is `EXTRACT.md`.

This file describes **what the M2 implementation accepts**. Options that are designed but
not implemented are labelled **M3+ / not implemented** and are **rejected** with
`TOOL_ACTION_INVALID` before a dispatch claim exists — they are never silently ignored. The
allowlist is `domain/action_fields.ACTION_KEYS`; `RESERVED_KEYS` names the milestone for each
future field.

---

## 1. Targets

Every action targets exactly one of:

| Target | Field | Validity |
|---|---|---|
| stable element | `element_id: "el_…"` | always; re-resolved by the server |
| snapshot ref | `ref: 3` | optionally with `snapshot_id`; a wrong `snapshot_id` → `SNAPSHOT_STALE` |

A target is required for `click`, `fill`, `type`, `select`, `check`, `uncheck`, `hover`,
`upload`. `press`, `scroll`, `wait`, `dialog`, `navigate`, `back`, `forward` and `reload` are
targetless. Missing target → `TOOL_ACTION_INVALID`.

**M3+ / not implemented:** viewport coordinates (`x`, `y`) as a target are not accepted;
`ACTION_KEYS` has no `x`/`y` and the request is rejected. Coordinate targeting remains a
design item for a later milestone.

---

## 2. Action schema

Implemented keys (the complete allowlist):

```json
{
  "type": "click | fill | type | press | select | check | uncheck | hover | scroll | upload | dialog | wait | navigate | back | forward | reload",
  "element_id": "el_…",
  "ref": 3,
  "snapshot_id": "snap_…",
  "value": "text",
  "values": ["dialog prompt"],
  "key": "Enter",
  "url": "https://…",
  "file_ref": "fixtures/cv.pdf",
  "wait_for": "navigation | none | network_idle | mutation | selector=… | text=… | url=… | ready=load|interactive|complete",
  "timeout_ms": 15000,
  "ms": 500,
  "delta_y": 600
}
```

Any other key is rejected. `values` is consumed only by `dialog` (prompt text, first item);
`select` takes a single `value` (multi-select is not implemented). Unknown or reserved fields
fail in domain validation **before** a dispatch claim exists (`TOOL_ACTION_INVALID` /
`LIMIT_EXCEEDED`), so a retry can never duplicate a side effect.

### 2.1 Reserved fields (M3+ / not implemented, rejected)

| Field | Why it is reserved |
|---|---|
| `button` (`left/right/middle`) | `ActionSpec` has no click button; a right-click request must not become a left click |
| `count` | multi-click is not implemented; one action = one click |
| `modifiers` | modifier keys are not implemented |
| `delay_ms` | typing delay is not implemented |
| `delta_x`, `to` | scroll supports `delta_y` only |
| `x`, `y` | viewport-coordinate targeting is not implemented |
| `prompt_text` | dialog prompt is passed as `values[0]` |
| `secret_ref`, `secret_handle` | secret resolution is not wired into `page_act` in M2; use a value sourced by the client only when policy allows it |
| `extract` | per-action extraction is not implemented; call `page_extract(action_spec=…)` |

### 2.2 Action table

| type | Target | Required | Notes |
|---|---|---|---|
| `click` | yes | — | `wait_for` supported (post-click); left click only |
| `fill` | yes | `value` | native fill; **replaces** the value |
| `type` | yes | `value` | M2 routes `type` through native fill; it does **not** type into the focused element without a target |
| `press` | no | `key` | Enter/Tab/Escape/Arrow/…; use a following `wait` |
| `select` | yes | `value` | `<select>` by value; one value |
| `check` / `uncheck` | yes | — | checkbox/radio |
| `hover` | yes | — | pointer hover |
| `scroll` | no | `delta_y` | default 600; returns the next observation on read |
| `upload` | yes | `file_ref` | path jailed to `PAGEHAND_UPLOAD_ROOT` + extension allowlist + size cap |
| `dialog` | no | `value` | `accept` or `dismiss`; prompt text = `values[0]` |
| `wait` | no | `wait_for` (or `value`/`ms`) | bounded by `timeout_ms` and `max_timeout_ms` |
| `navigate` | no | `url` | scheme allowlist; scope/policy checked |
| `back` / `forward` / `reload` | no | — | navigation supervisor settles |

### 2.3 Wait DSL

`wait_for` is supported on `click` (post-click condition) and `wait` (the condition itself).
Other action types reject it. There is **no** `wait_after` alias, no `networkidle` spelling
(the condition is `network_idle`) and no `response=STATUS` condition in M2. Unsupported
values, wrong types, empty conditions and `ms=` budgets above `max_timeout_ms` fail before a
claim exists (`TOOL_ACTION_INVALID` / `LIMIT_EXCEEDED`).

- `wait` accepts `network_idle`, `mutation`, `selector=`, `text=`, `url=`, `ready=`, `ms=`.
- `click` additionally accepts `navigation`, `none` and the same `ready=load|interactive|complete`
  targets (M3-S1 parser/doc parity; `ready=` is not a navigation-only condition).
- `dialog.value` is a closed allowlist: only `accept` and `dismiss` are accepted. Any other
  string (including a prompt action) is rejected with `TOOL_ACTION_INVALID` **before** the
  dispatch claim, so a retry cannot replay a different dialog decision.

---

## 3. Examples

### 3.1 Login and wait for navigation

```json
{
  "session_id": "s_1",
  "actions": [
    {"type":"fill","element_id":"el_email","value":"student@example.com"},
    {"type":"fill","element_id":"el_password","value":"…from the client’s approved source…"},
    {"type":"click","element_id":"el_login","wait_for":"navigation","timeout_ms":15000}
  ],
  "observe": "auto",
  "stop_on_navigation": true
}
```

Result (abridged; full envelope in `API-M2.md` §3.4):

```json
{
  "ok": true,
  "data": {
    "results": [
      {"index":0,"type":"fill","status":"ok","dispatched":true},
      {"index":1,"type":"fill","status":"ok","dispatched":true},
      {"index":2,"type":"click","status":"ok","dispatched":true,
       "navigation_observed":true,"navigation_id":"nav_8"}
    ],
    "navigation": {"navigation_id":"nav_8","to_url":"https://…/my/","status":200},
    "page": {"snapshot_id":"snap_11","page_revision":"nav_8:12:44:1","url":"https://…/my/"},
    "page_revision": "nav_8:12:44:1",
    "diff": {"added":["el_…"],"removed":[],"changed":[]},
    "next_actions": [{"id":"el_…","op":"invoke","label":"Open course","risk":"low"}],
    "timings": {"total_ms":1194},
    "partial": false,
    "stop_reason": "complete",
    "dispatched": true,
    "safe_to_retry_action": false,
    "dispatch_id": "d_10"
  }
}
```

### 3.2 Radio and select

```json
{"type":"check","element_id":"el_attempt_radio_1"}
{"type":"select","element_id":"el_course_select","value":"MATH101"}
{"type":"press","key":"Enter"}
{"type":"wait","wait_for":"mutation"}
```

### 3.3 Wait for AJAX content, then read

```json
{"type":"wait","wait_for":"selector=.course-card","timeout_ms":10000}
```

Then `page_read(mode=observe)`; no client sleep.

### 3.4 Upload from an allowed root

```json
{"type":"upload","element_id":"el_file_input","file_ref":"fixtures/essay.pdf"}
```

### 3.5 Scroll and re-read

```json
{"type":"scroll","delta_y":600}
{"type":"wait","wait_for":"mutation"}
```

### 3.6 Batch with stop-on-navigation

```json
{
  "actions": [
    {"type":"fill","element_id":"el_q1","value":"Answer 1"},
    {"type":"click","element_id":"el_next","wait_for":"navigation"},
    {"type":"fill","element_id":"el_q2","value":"Answer 2"}
  ],
  "stop_on_navigation": true
}
```

After the click navigates, actions 3+ are not executed; the result is `partial=true` with a
fresh page. The agent continues on the new page.

### 3.7 Rejected (documented, not silently ignored)

```json
{"type":"click","element_id":"el_go","button":"right"}
```

→ `TOOL_ACTION_INVALID`, `details.param="button"`, message
`action.button is not implemented in M2 (reserved for M3)`. No click was dispatched.

```json
{"type":"type","value":"hello"}
```

→ `TOOL_ACTION_INVALID` (`action requires element_id or ref`), because focused-element
typing without a target is not implemented.

---

## 4. Result envelope — one call = action + result

**Rule:** `page_act` / `page_invoke` return the post-action page **inside the same
response**. The agent must not need a second `page_read` after a normal click, submit or
navigation. `page_extract(action_spec=…)` returns the same one-call shape plus
`extracted`.

### 4.1 `observe` mode

| Mode | Behavior |
|---|---|
| `auto` (default) | `snapshot` when navigation/partial is observed, otherwise `compact` |
| `snapshot` | full bounded observe projection (forms, key elements, text summary, errors, revision) |
| `compact` | URL/title/status/revision + changed controls/fields + errors; no full text |
| `none` | no page projection; `page=null`, `page_revision` still returned |

There is no separate `full` mode in M2: `full` is the pre-M2 name and is rejected; use
`snapshot`. There is no `observe_each` and no per-call `max_page_chars`/`max_page_elements`;
the projection is bounded by the configured `Bounds`.

### 4.2 Rules

- **One extraction pass** after the action; no separate read call.
- `observe=snapshot` is bounded by the configured text/element budget; `page.text_cursor`
  continues text without re-running the action.
- `observe=none` is explicit for high-volume batches; `page=null`, but `page_revision`,
  `navigation` and `results` are still returned.
- Batch: one `page` after the last executed action; `results[]` carries per-action
  outcomes. A batch stops on the first error unless `continue_on_error=true`.
- Navigation during a batch stops it (`stop_on_navigation=true` default); the response has
  `partial=true`, the post-navigation `page`, and remaining actions are not executed.
- If a dialog/download/auth wall blocks the page: `page=null` or a page with `page_errors`;
  `results[].status` explains it; no fake page.
- `page_invoke` returns the same `page` contract; form validation errors appear in
  `page.page_errors`/`page.forms[].errors` and `page` is present.

### 4.3 Failure envelope

On a pre-dispatch failure (element missing/not actionable), the response is the standard
error envelope; `details` carries the actionable context:

```json
{
  "ok": false,
  "error": {
    "code": "ELEMENT_NOT_ACTIONABLE",
    "message": "element is covered by another element",
    "retryable": true,
    "details": {"element_id":"el_…","url":"…","ready_state":"complete",
                "navigation_id":"nav_8","snapshot_id":"snap_11"}
  }
}
```

On a post-dispatch failure (`ACTION_OUTCOME_UNKNOWN`, timeout, 429/5xx document,
tab/browser crash, blocking dialog), the batch result carries `dispatched:true`,
`dispatch_id`, `safe_to_retry_action:false` and `partial=true`; `page_reconcile` classifies
the outcome without re-clicking (ADR 0041).

---

## 5. page_invoke

`page_invoke(session_id, element_id|ref, values?, observe?, dry_run?, idempotency_key?)` is
the semantic layer over `page_act` for forms and links.

| Field | Meaning |
|---|---|
| `element_id` / `ref` | submit button, link, plain button (one required) |
| `values` | map keyed by form field `name` or field `element_id`; values are strings |
| `observe` | `auto/compact/snapshot/none`; default `auto` |
| `dry_run` | validate + return plan, execute nothing |
| `idempotency_key` | replay-safe dedup within TTL (default 10 min); stores keyed hash + status, never values |
| `allow_extra` | allow values that are not form fields |
| `allow_hidden` | allow hidden/readonly fields |

Secret refs (`{secret_ref: …}` / `{secret_handle: …}`) are **M3+ / not implemented**: a
non-string value is coerced by the current planner and must not be relied on; pass only
plain strings in M2.

The successful response is the **same one-call contract as §4**: `page`, `diff`,
`next_actions`, `navigation`, `page_errors`, `timings`. No second read call is needed.

Example:

```json
{"session_id":"s_1","element_id":"el_register","values":{
  "email":"user@example.com","password":"GoodPass123"},
 "idempotency_key":"reg-1"}
```

Plan (dry run):

```json
{"ok":true,"data":{"plan":{
  "operation":"submit","form_id":"f_1",
  "steps":[{"op":"fill","field":"email","element_id":"el_a1"},
           {"op":"fill","field":"password","element_id":"el_b2"},
           {"op":"submit","element_id":"el_register"}],
  "executable":true,"validation":{"ok":true,"errors":[]}},"executable":true,"errors":[]}}
```

Invoke rejects:

| Case | Error |
|---|---|
| unknown field | `FIELD_UNKNOWN` |
| missing required | `FORM_INVALID` (per-field details) |
| hidden/readonly field supplied | `FIELD_HIDDEN` (unless `allow_hidden=true`) |
| element is not a submit/link/button | `ELEMENT_NOT_ACTIONABLE` |
| stale ref | `SNAPSHOT_STALE` |
| replayed `idempotency_key` | replayed result, `dispatched:false` |
| dispatch then context destroyed | `ACTION_OUTCOME_UNKNOWN` (re-read; do not re-click) |

---

## 6. Native execution tiers

| Tier | Mechanism | Guarantee |
|---|---|---|
| 1 | Playwright `locator.click/fill/select_option/check/press` | default; works with most sites |
| 2 | CDP `Input.dispatchMouseEvent` / `Input.insertText` | fallback for frames/shadow roots |
| 3 | `page.evaluate` | only the explicit eval tool; never required for `page_act` |

If eval is blocked by CSP/Trusted Types, `page_act` still works and only the eval tool
returns `EVAL_BLOCKED` with a hint. `page_act` itself never depends on eval.

---

## 7. Timeouts and partial execution

- Every action accepts `timeout_ms`; cap 120 s (`Bounds.max_timeout_ms`). The click/wait
  default is 10 s and navigate defaults to 8 s.
- `wait_for` uses the action `timeout_ms` (default 10 s); `ms=` conditions are capped by it.
- A batch stops on the first error unless `continue_on_error=true`.
- A batch stops on navigation when `stop_on_navigation=true` (default), returning
  `partial=true`.
- No action is retried after dispatch (see `STABILITY.md` §4); `page_reconcile` is the only
  recovery step.

---

## 8. Documentation rule for tool descriptions

The MCP tool description for `page_act` must include a runnable example (login, select,
radio, upload, navigation wait). A tool without an example is not shippable (`A13`).
`page_act` is the batch primitive; there is no separate `page_batch` owner.

---

*End of ACTION-DSL.*

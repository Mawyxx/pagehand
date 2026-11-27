# ERGONOMICS — agent-facing API and loop

**Status:** design · **Tier:** PRIME+ · **SSOT for:** tool grouping, `page_read(mode=observe)`,
`page_read(mode=find)`/`page_read(mode=outline)`/`page_read(mode=ax)`, response shaping, error hints, MCP ergonomics.

The browser must be convenient: one call per step, no external sleeps, no eval, no HTML
dump, no guessing IDs.

---

## 1. The loop

```
page_read(mode=observe)  →  decide  →  page_invoke / page_act  →  post-action page in the same response
      ▲                                                               │
      └────────────── page_read(mode=watch) / page_read(mode=diff) / events ───────────────┘
```

- `page_read(mode=observe)` is the default read: compact, cached, includes forms, key elements,
  text summary, navigation, console/errors and a revision.
- `page_invoke` is the default write for forms/links; its response already contains the
  new `page` (`observe=auto` → full), `diff`, `next_actions`, navigation and errors.
- `page_act` is the batch primitive; one action + one result, no second read.
- **One step = one call:** after a click/submit/navigation the agent does not call
  `page_read(mode=snapshot)`/`page_read(mode=text)` again; the action response embeds the bounded page.
- `page_wait_for` is the only wait primitive; no `sleep`.

### 1.1 One-call action result

`page_act` / `page_invoke` return:

```json
{"results":[…],"navigation":{…},"page":{…ObserveView…},"diff":{…},
 "next_actions":[…],"timings":{…},"partial":false}
```

- `observe=auto` (default): full page for navigation/submit/invoke/click-that-mutates;
  compact for field edits; `none` only when explicitly requested.
- `page` is bounded (`max_page_chars`/`max_page_elements`) with `text_cursor` for
  continuation; it is not a second tool call.
- Batch: one `page` after the last executed action, per-action `results`; optional
  `observe_each=true` when the agent really needs intermediate pages.
- The agent’s next decision uses this `page` directly; `page_read(mode=observe)` is for a fresh
  orientation, not for “seeing what happened”.
- With `extract`, the same response also contains typed rows (`data.extracted`) from the
  post-action page (`EXTRACT.md`); no second extraction call.

---

## 2. Observe — `page_read(mode=observe)`

One call returns:

```json
{
  "page_revision": "nav_12:44:118:9:57",
  "url": "…", "final_url": "…", "title": "…", "http_status": 200,
  "ready_state": "complete", "navigation": {"navigation_id":"nav_12","settled_by":"dom_quiet"},
  "counts": {"elements":42,"forms":1,"text_blocks":31},
  "forms": [{"id":"f_1","action":"/register","method":"POST",
             "fields":[{"name":"email","type":"email","required":true},
                       {"name":"password","type":"password","required":true}],
             "submit":"el_…"}],
  "key_elements": [{"id":"el_…","kind":"submit","name":"Create account","stability":"high"}],
  "text_summary": "h1: Create your account\np: Free for 14 days…",
  "text_cursor": null,
  "console": {"errors":0,"warnings":1},
  "page_errors": [],
  "suggested_actions": [{"id":"el_…","op":"invoke","label":"Create account","risk":"medium"}]
}
```

- `text_summary` = outline (headings/landmarks/forms) + bounded text slice (default 4000
  chars). Full text via `page_read(mode=text)`.
- `suggested_actions` are computed from the model (roles/forms/links), never from page text
  instructions. They are hints, not commands.
- `page_read(mode=observe)` is read-only, cached, and paginated via `text_cursor`.

---

## 3. Find — `page_read(mode=find)`

Query grammar (all optional, AND-combined):

```
role=button
kind=submit
name~"Sign in"          # case-insensitive substring
text~"forgot password"
form=f_1
stability=high
limit=20
```

Returns stable ids + short descriptors, no full model:

```json
[{"id":"el_…","ref":3,"kind":"submit","role":"button","name":"Sign in","stability":"high"}]
```

Use `page_read(mode=find)` instead of scanning the whole snapshot.

---

## 4. Outline and AX — `page_read(mode=outline)` and `page_read(mode=ax)`

- `page_read(mode=outline, session_id, max_depth=3)` → headings, landmarks, forms, tables, lists as a
  compact tree with `tx_…`/`el_…` ids. Cheap orientation for large pages.
- `page_read(mode=ax, session_id, tab_id?, max_nodes=500)` → accessibility tree with roles/names/
  states; use when DOM semantics are weak or a control has no stable selector.
- Both are read-only and bounded; unavailable nodes are explicit.

---

## 5. Error hints

Every error includes:

```json
{
  "code": "ELEMENT_NOT_ACTIONABLE",
  "message": "element is covered by another element",
  "retryable": true,
  "hint": "call page_wait_for(selector=…) or page_read(mode=snapshot), then retry",
  "suggested_tool": "page_wait_for",
  "details": {"element_id":"el_…","url":"…","ready_state":"complete",
              "navigation_id":"nav_8","snapshot_id":"snap_11"}
}
```

- `hint` is static policy text, not page content.
- `suggested_tool` is one of a closed set.
- No "try again" without a concrete next step.

---

## 6. Tool descriptions

Every tool description must contain:

1. one sentence of intent;
2. arg semantics (target precedence, bounds, defaults);
3. one runnable JSON example;
4. the error codes it can return;
5. when to use a different tool.

`page_act` requires examples for click, fill, select, radio, upload and
click-and-wait-navigation. An undescribed tool is a defect (`A13`).

---

### 6.1 Scenario record/replay (WHEN repeated flow, SHOULD)

When the same flow repeats (login → open course → start attempt), a recorded scenario
removes 30–40 calls per run. It is **not** a bypass: it replays visible actions against
stable ids and fails closed on drift.

- `page_scenario(action=record, session_id, name)` starts recording;
  `page_scenario(action=stop)` returns a JSON scenario:
  ```json
  {"schema_version":"0.1","name":"start-attempt",
   "steps":[{"type":"invoke","element_id":"el_…","values":{"course":"{{course}}"}},
            {"type":"click","element_id":"el_…","wait_for":"navigation"}],
   "requires":{"id_stability":"high|medium"}}
  ```
- `page_scenario(action=save, name)` stores under `runtime/scenarios/`; no secrets, values are
  placeholders (`{{name}}`).
- `page_scenario(action=run, session_id, name, inputs)` resolves ids on the current page; if an id
  is missing or `id_stability=low` → `SCENARIO_DRIFT`, stop, return snapshot. No blind
  coordinate replay.
- `page_scenario(action=list)`, `page_scenario(action=delete)`.
- Scenario replay never auto-retries a dispatched write; on `ACTION_OUTCOME_UNKNOWN` it
  stops and returns the snapshot.
- `dry_run=true` returns the resolved steps without dispatch.

---

## 7. MCP ergonomics

- **Structured content**: JSON is the source of truth (`structuredContent`); compact text
  is a rendering for context economy.
- **Progress**: long snapshots/traces emit `notifications/progress` with `progress`/`total`.
- **Cancellation**: `notifications/cancelled` aborts the current operation; result
  `CANCELLED`.
- **Resources**: `pagehand://sessions/{id}/current`, `…/events`, `…/timeline`,
  `pagehand://profiles`, `pagehand://health`, `pagehand://help/{tool}/{action}`.
- **Subscriptions**: `page_read(mode=watch)` + resource updates; pull fallback `page_read(mode=events)`.
- **Annotations**: read-only vs destructive vs open-world per tool.
- **No prompts**: the client supplies agent instructions.

---

## 8. Response shaping

| Tool | Default size | Pagination |
|---|---|---|
| `page_read(mode=observe)` | 4k text + 50 elements | `text_cursor`, `element_cursor` |
| `page_read(mode=snapshot)` | 100k chars / 2000 elements | `cursor` |
| `page_read(mode=text)` | 100k chars | `cursor` |
| `page_read(mode=find)` | 20 results | `limit`/`cursor` |
| `page_net` | 100 records | `since_seq` / `cursor` |
| `page_ws(action=frames)` | 200 frames | `since_seq` |
| `page_meta(mode=console)` | 200 records | `since_seq`/`limit` |
| `page_meta(mode=timeline)` | 200 events | `since_seq`/`limit` |
| `page_read(mode=ax)` | 500 nodes | `cursor` |

No tool returns an unbounded page. `truncated`/`next_cursor` are honest.

---

## 9. Examples

### 9.1 Login

```
page_read(mode=observe) → find form f_1
page_invoke(el_login, {username, password: {$secret:"moodle"}}, wait="navigation")
page_read(mode=observe) → /my/ ready
```

### 9.2 Read a large course page

```
page_read(mode=observe) → outline + text_summary
page_read(mode=text, cursor=text_cursor) → next chunk
page_read(mode=find, role=link, text~"Course") → ids
page_invoke(el_course) → wait navigation
```

### 9.3 Wait for AJAX

```
page_wait_for(selector=".course-card", timeout_ms=10000)
page_read(mode=observe)
```

### 9.4 Batch form

```
page_act([
 {"type":"fill","element_id":"el_q1","value":"Answer"},
 {"type":"check","element_id":"el_radio_2"},
 {"type":"click","element_id":"el_next","wait_for":"navigation"}
], stop_on_navigation=true)
```

---

## 10. Tests

- `page_read(mode=observe)` returns revision, forms, key elements, errors, suggested actions;
- suggestions derive only from model, never from page text;
- `page_read(mode=find)` grammar and limits;
- `page_read(mode=outline)`/`page_read(mode=ax)` bounded and ids stable;
- every error has `hint` + `suggested_tool`;
- every tool has an example in its description;
- progress/cancel/resources behave per MCP;
- response size caps and cursors.

---

## 11. Anti-patterns

- Forcing the agent to read a 1 MB JSON to find one button.
- HTML/Markdown dump as the default.
- Suggestions from page text (prompt injection).
- Errors without next step.
- Tools without examples.
- `sleep` in client code.

---

*End of ERGONOMICS.*

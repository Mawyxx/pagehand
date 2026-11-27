# STABILITY — navigation, readiness, retry, waits

**Status:** design · **Tier:** PRIME+ · **Owner:** this file is the SSOT for navigation
lifecycle, readiness, retry policy, wait semantics, error retryability and session trace.
`ARCH-pagehand.md` and `ACTION-DSL.md` reference this file; they do not redefine it.

**Goal:** a browser that never makes the agent sleep, never returns a silent empty page,
and never double-submits because a context was destroyed mid-action.

---

## 1. Invariants

| ID | Invariant |
|---|---|
| S1 | Every page operation starts from an explicit **readiness gate**, never from a raw `page.evaluate`. |
| S2 | Every response carries `url`, `final_url`, `http_status`, `ready_state`, `navigation_id`, `duration_ms`. |
| S3 | Reads are auto-retried on navigation races; writes are **never** auto-retried after dispatch. |
| S4 | An empty snapshot is a typed state (`TEXT_UNAVAILABLE`), never `TEXT: (empty)` when the page is not ready. |
| S5 | A `ref` is valid only for its `snapshot_id`; a stale `ref` is `SNAPSHOT_STALE`. `element_id` is stable. |
| S6 | Every action has a deadline; no tool call waits forever. |
| S7 | No page-context exception (`Execution context was destroyed`, `null.innerText`) reaches the agent as a generic error. |
| S8 | The agent never needs an external `sleep`; waiting is a first-class operation. |

---

## 2. Session and navigation state machine

```
             open
               │
               ▼
          ┌─────────┐   framenavigated / history change   ┌────────────┐
          │  ready  │ ──────────────────────────────────▶ │ navigating │
          └─────────┘                                      └────────────┘
               ▲                                                │
               │  settle (body + dom + network + quiet)         │
               └────────────────────────────────────────────────┘
               │ crash / target closed
               ▼
          ┌────────────┐     close      ┌────────┐
          │  crashed   │ ─────────────▶ │ closed │
          └────────────┘                └────────┘
```

Internal states: `attached → body_ready → dom_ready → loaded → network_quiet →
dom_quiet → settled → ready`; plus `navigating`, `crashed`, `closed`.

### 2.1 Navigation supervisor

The supervisor listens to page events and maintains one `NavigationEpoch` per session:

| Signal | Source | Effect |
|---|---|---|
| `framenavigated` | Playwright | new `navigation_id`, reset quiet timers |
| history push/replace/pop | init script wrapper | same-document navigation → new `navigation_id` |
| `domcontentloaded` | Playwright | `ready_state=interactive` |
| `load` | Playwright | `ready_state=complete` |
| `request` / `requestfinished` / `requestfailed` | Playwright | `pending_requests` +/-; `last_network_at` |
| `response` | Playwright | record status/headers/timing |
| `console` | Playwright | append ring buffer |
| `pageerror` | Playwright | append ring buffer |
| `crash` / `close` | Playwright | `crashed` / `closed` |
| MutationObserver (throttled) | init script | `dom_revision++`, `last_mutation_at` |

`NavigationEpoch`:

```json
{
  "navigation_id": "nav_7",
  "url": "https://app.example.com/my/",
  "final_url": "https://app.example.com/my/",
  "http_status": 200,
  "ready_state": "complete",
  "started_at": "2026-11-06T10:00:00.000Z",
  "settled_at": "2026-11-06T10:00:00.700Z",
  "pending_requests": 0,
  "dom_revision": 42,
  "last_mutation_ago_ms": 420,
  "last_network_ago_ms": 600,
  "retry_count": 0,
  "settled_by": "dom_quiet"
}
```

`navigation_id` is monotonic per session. It is the key for snapshot cache, network
`since_navigation_id`, console/pageerror slices, and action trace.

---

## 3. Readiness policy

### 3.1 Levels

| Level | Condition |
|---|---|
| `attached` | page/context exists, `page.url` non-empty |
| `body_ready` | `document.body != null` and `document.documentElement != null` |
| `dom_ready` | `readyState` ∈ {`interactive`, `complete`} |
| `loaded` | `readyState == complete` (or `load` event seen) |
| `network_quiet` | no **blocking** in-flight request for `quiet_ms` (default 500 ms); SSE/WS/long-poll/media excluded |
| `dom_quiet` | no mutation for `settle_ms` (default 400 ms); `data-pagehand-*` mutations excluded |
| `settled` | `loaded` and (`network_quiet` or `network_quiet_disabled`) and `dom_quiet` |

### 3.2 Wait policy

`wait_until` / `wait_policy` values:

| Value | Semantics |
|---|---|
| `auto` (default) | `body_ready` → `loaded` → `network_quiet` → `dom_quiet`, bounded by `timeout_ms` |
| `domcontentloaded` | `dom_ready` only (fast, may be empty on AJAX pages) |
| `load` | `loaded` only |
| `networkidle` | `network_quiet` (own implementation, not Playwright's heuristic) |
| `selector=CSS` | wait for selector visible/attached, then `dom_quiet` |
| `text=TEXT` | wait for visible text match, then `dom_quiet` |
| `url=GLOB` | wait for `final_url` match, then `settled` |
| `mutation` | wait for one DOM mutation, then `dom_quiet` |
| `none` | attached only (explicit, for diagnostics) |

Defaults: `timeout_ms=8000`, `settle_ms=400`, `quiet_ms=500`, `max_retries=3`,
`retry_backoff_ms=[50, 100, 200]` with jitter.

**Blocking requests:** document/fetch/xhr/script/style/image/font; **excluded**:
WebSocket, EventSource/SSE, long-poll (no completion for >`quiet_ms`), media streaming,
beacon. A streaming page must still reach `settled` from DOM quiet + no new blocking
request.

**Adaptive settle:** if no request is in flight and the last mutation is older than
`settle_ms`, do not wait the full `quiet_ms`; return with `settled_by="dom_quiet"`.
`page_act`/`page_invoke` return a `settled` token so the next read can skip a second gate.

**Own markers:** mutations to `data-pagehand-*` attributes are ignored by the DOM
revision observer; extraction must not invalidate its own cache (`EVENTS.md` §3).

### 3.3 Readiness gate algorithm

```
ensure_ready(wait_policy, timeout_ms):
  deadline = now + timeout_ms
  for attempt in 0..max_retries:
    try:
      wait_body(timeout=min(deadline-now, 2000))
      if wait_policy == none: return state
      wait_for_policy(wait_policy, deadline)
      if settled_or_policy_met: return state
    catch ExecutionContextDestroyed | NavigationInProgress | TargetClosed:
      if write_operation: raise (no retry)
      wait_for_new_navigation(deadline)
    catch Timeout:
      if now >= deadline: break
    backoff(attempt)
  raise PAGE_NOT_READY | NAVIGATION_IN_PROGRESS with full context
```

`wait_body` prevents the `document.body === null` → `innerText` TypeError. The extractor
also guards `document.body` and returns `ready_state` even when the body is missing.

---

## 4. Operation classes and retry policy

| Class | Tools | Auto-retry | On context destroyed |
|---|---|---|---|
| **Read** | `page_read(mode=observe/snapshot/text/find/form/diff)` · `page_extract` · `page_source` · `page_net(action=list/get/summary/stats)` · `page_ws(action=connections/frames)` · `page_route(action=list)` · `page_transport(action=status)` · `page_meta` · `page_capture(action=screenshot)` · `page_wait_for` | yes, up to 3, idempotent | wait for new `navigation_id`, retry |
| **Navigate** | `page_nav(action=goto/back/forward/reload)` | no (caller may retry) | wait for navigation, return post-nav page |
| **Write** | `page_act` · `page_invoke` · `page_dialog` | **no after dispatch** | never re-dispatch; reconcile by reading new page; `ACTION_OUTCOME_UNKNOWN` if unknown |
| **Network control** | `page_route` · `page_ws(action=send/close)` · `page_transport` · `page_net(action=clear/export)` | no | re-read status; one writer per rule/connection; no duplicate frame send or export |
| **Task/job** | `page_task` · `page_foreach` · `page_collect` · `page_job` | per-item idempotency; no whole-task replay | resume from ledger/cursor |
| **Session/profile/state** | `page_session` · `page_profile` · `page_storage` · `page_secret` | no | typed error |

**Why writes are not auto-retried:** a click may have submitted a form. Re-dispatching it
can double-charge or double-register. The server may re-read the page to determine the
outcome, but it must not press the button again without an explicit new call.

### 4.1 Write dispatch protocol

```
1. ensure_ready(auto); if stable=false -> UNSTABLE_PAGE (no write)
2. resolve element (id preferred, ref bound to (tab_id, dom_revision, snapshot_id))
3. capture navigation_id_before + url_before + dom_revision_before
4. dispatch exactly once; record dispatch_id
5. wait for the action's wait_for policy (default: navigation | mutation | response)
6. on success: post-action page + navigation + console/pageerrors
7. on ANY post-dispatch failure class
   (context destroyed, timeout, 429/5xx document, tab/browser crash, blocking dialog):
     wait for a new epoch if possible
     snapshot the post-state or return snapshot=null explicitly
     return {status:"unknown", code:"ACTION_OUTCOME_UNKNOWN",
             dispatched:true, dispatch_id, safe_to_retry_action:false,
             retry_scope:"read_only", navigation:{before,after}, page?}
8. on failure before dispatch: typed error, no side effect
```

**Every write result** carries `dispatched` (bool), `dispatch_id`, `safe_to_retry_action`
and `retry_scope` (`read_only|none`). `ACTION_TIMEOUT`, `NAVIGATION_TIMEOUT`,
`RATE_LIMITED` and `NAVIGATION_IN_PROGRESS` are **not** action-retryable after dispatch;
they are `ACTION_OUTCOME_UNKNOWN` with an explicit reason. `page_reconcile(dispatch_id)`
classifies the outcome without re-clicking (`TASKS.md` §6).

---

### 4.2 Per-call retry budget

Readiness retries, read retries, 429 retries and extraction retry share **one**
`RetryBudget` per tool call:

- max attempts (default 4 total, not 4× each layer);
- wall-clock deadline (tool deadline);
- `Retry-After` capped to the remaining deadline; never sleep past it;
- budget exhausted → `RETRY_BUDGET_EXCEEDED` with attempt history.

This prevents retry amplification on redirect loops / repeated 429 from exceeding the
tool deadline.

---

## 5. Snapshot consistency and empty pages

### 5.1 Snapshot cache key

**SSOT:** `EVENTS.md` §3. Do not redefine it here.

If the DOM mutates during extraction (`dom_revision` changes), the extractor retries once;
if it still changes, the snapshot is returned with `stable=false` and a warning. This is
honest, not silent. **Writes require `stable=true`**; `stable=false` → `UNSTABLE_PAGE`
with a fresh snapshot, never a click on a torn model (`ARCH` §5.2).

### 5.2 Empty-page policy

An empty result is classified, never ambiguous:

| Condition | Result |
|---|---|
| body missing | `PAGE_NOT_READY` (retryable) with `ready_state` |
| body present, `text_total==0`, elements>0 | **success** with `text_kind="labels_only"`; text includes form labels and control names; no auto-retry |
| body present, `text_total==0`, elements==0, `dom_quiet` | valid empty page (`empty=true`) |
| body present, `text_total==0`, still mutating/requests pending | wait/retry, then `TEXT_UNAVAILABLE(reason="page_loading")` |
| extraction timeout | `TEXT_UNAVAILABLE(reason="extraction_timeout")` |

If `text_total==0` but elements exist, the text rendering **must** include control labels
and names; it must not print `TEXT: (empty)`.

### 5.3 AJAX settle

Default `wait_until=auto` means `dom_quiet` + `network_quiet`; this covers Moodle-style
post-load rendering. `page_read(mode=snapshot)` also performs one retry when `text_total==0` and
`dom_revision` changed within the last `settle_ms` window.

---

## 6. Wait primitive

`page_wait_for(session_id, condition, timeout_ms=10000)`:

| Condition | Meaning |
|---|---|
| `selector=CSS` | element attached + visible |
| `selector=CSS:detached` | element disappears |
| `text=TEXT` | visible text contains |
| `url=GLOB` / `url_regex=RE` | `final_url` matches |
| `network_idle` | no in-flight requests for `quiet_ms` |
| `mutation` | one DOM mutation occurs |
| `ready=load` / `ready=interactive` / `ready=complete` | `readyState` reached |
| `ms=N` | bounded sleep (explicit only; discouraged) |

The response contains `condition`, `matched`, `elapsed_ms`, `navigation`, `ready_state`,
`snapshot` (optional). `WAIT_TIMEOUT` is retryable and includes what was observed.

**Agent contract:** never use an external sleep. Call `page_wait_for` or rely on the
automatic readiness gate inside `page_read(mode=snapshot)` / `page_read(mode=text)` / `page_act`.

---

## 7. Click-and-wait-navigation

`page_act` action `click` accepts:

```json
{"type":"click","element_id":"el_…","wait_for":"navigation","timeout_ms":15000}
```

Semantics:

1. capture `navigation_id_before`;
2. register `waitForNavigation` / URL change / `navigation_id` change;
3. dispatch click exactly once;
4. wait until navigation observed or timeout;
5. return `navigation_observed`, `navigation`, and the **post-action page** (`ObserveView`)
   in the same response — no second `page_read(mode=snapshot)` call (`ACTION-DSL.md` §4).

`wait_for` values for actions (click and wait only): `navigation`, `none`, `network_idle`,
`mutation`, `selector=CSS`, `text=TEXT`, `url=GLOB`, `ms=N`. `wait_after`, `networkidle` and
`response=STATUS` are not implemented in M2; domain validation rejects them before any
dispatch claim (`ACTION-DSL.md` §2).

The click default (`wait_for` absent) does not arm a post-click wait: the action returns as
soon as the click resolves and the batch observes the page once. An explicit
`wait_for=navigation` waits for the navigation window; `mutation`/`network_idle`/`ms=N` are
the supported deterministic follow-ups. A click that changes the SPA route without a
navigation event is still observed by the post-action page read (revision + diff).

For SPA route changes, the init script wraps `history.pushState/replaceState` and
`popstate`, so `navigation_id` changes even without a document navigation.

---

## 8. Error taxonomy and retryability

Every error carries: `code`, `message`, `retryable`, `auto_retried`, `attempt`,
`retry_after_ms`, `url`, `final_url`, `ready_state`, `navigation_id`, `snapshot_id`,
`duration_ms`.

| Code | Retryable | Auto-retry | Meaning |
|---|---|---|---|
| `NAVIGATION_IN_PROGRESS` | true | read yes / write no | page is navigating; read again after settle |
| `EXECUTION_CONTEXT_DESTROYED` | true | read yes | context died mid-evaluate; retry after new navigation |
| `PAGE_NOT_READY` | true | read yes | body/DOM not ready within budget |
| `TEXT_UNAVAILABLE` | true | read yes | page not stable/loading; `labels_only` is **success**, not this |
| `SNAPSHOT_STALE` | true | no | `ref` belongs to an old snapshot; take a new one |
| `ELEMENT_NOT_FOUND` | true | no | id/ref not in the current model |
| `ELEMENT_NOT_ACTIONABLE` | true | no | hidden/disabled/covered; wait and retry |
| `UNSTABLE_PAGE` | true | no | `stable=false`; write refused; take a fresh snapshot |
| `ACTION_TIMEOUT` | false (post-dispatch) | no | deadline exceeded after dispatch → `ACTION_OUTCOME_UNKNOWN`; read/plan only |
| `NAVIGATION_TIMEOUT` | false (post-dispatch) | no | expected navigation not observed after dispatch → `ACTION_OUTCOME_UNKNOWN` |
| `RETRY_BUDGET_EXCEEDED` | true | no | per-call attempt/time budget exhausted |
| `NAVIGATION_NOT_OBSERVED` | false | no | click produced no navigation and no mutation |
| `ACTION_OUTCOME_UNKNOWN` | false | no | dispatch happened, context died; re-read, do not re-click |
| `EVAL_BLOCKED` | false | no | CSP/Trusted Types/JS disabled; use native actions |
| `TARGET_MISMATCH` | false | no | element resolved to a different target than the model |
| `WAIT_TIMEOUT` | true | no | `page_wait_for` condition not met |
| `PROFILE_BUSY` | true | no | session exists; details include `session_id`, `attachable` |
| `PROFILE_EXISTS` | false | no | use `page_profile(action=ensure)`/`page_profile(action=get)` |
| `KEYRING_UNAVAILABLE` | false | no | no plaintext fallback |
| `LIMIT_EXCEEDED` | false | no | hard cap reached |
| `CURSOR_INVALID` | false | no | pagination cursor expired or scope changed |

`BROWSER_ACTION_FAILED` remains only for truly unknown adapter failures; it is not a
bucket for navigation or readiness.

---

## 9. Telemetry and session trace

Every response includes:

```json
{
  "navigation": {
    "navigation_id": "nav_7",
    "from": "https://app.example.com/login",
    "to": "https://app.example.com/my/",
    "status": 200,
    "redirects": [{"url": "https://app.example.com/login", "status": 303}],
    "ready_state": "complete",
    "settled_by": "dom_quiet",
    "duration_ms": 684
  },
  "console": {"count": 3, "errors": 1},
  "page_errors": [{"message": "…", "url": "…", "line": 12, "column": 4}],
  "trace_seq": 41
}
```

`page_meta(mode=history, session_id, limit=100)` returns the session action trace:

```json
[{"seq":41,"tool":"page_invoke","action":"submit","element_id":"el_7f3a9c2d1b0e",
  "url_before":"…","url_after":"…","status":200,"navigation_id":"nav_7",
  "snapshot_id":"snap_…","duration_ms":684,"result":"ok"}]
```

Trace entries never contain values or secrets. Ring buffer, bounded.

---

## 10. Console and page errors

- Captured automatically from page open; never require a separate call.
- Ring buffer keyed by `navigation_id`.
- Every `page_read(mode=snapshot)`, `page_read(mode=text)`, `page_act`, `page_invoke`, `page_nav(action=goto)` returns a
  bounded summary: `console.errors`, `console.warnings`, `page_errors` (last 50 each,
  text ≤1000 chars).
- `page_meta(mode=console, session_id, level?, since_navigation?, limit?)` returns full records.
- `page_meta(mode=errors, session_id, since_navigation?, limit?)` returns uncaught exceptions.

---

## 11. Network model

Record per request:

```json
{
  "request_id": "req_12",
  "navigation_id": "nav_7",
  "method": "POST",
  "url": "https://app.example.com/login/index.php",
  "final_url": "https://app.example.com/my/",
  "status": 303,
  "resource_type": "document",
  "mime_type": "text/html",
  "request_headers": {"content-type": "application/x-www-form-urlencoded"},
  "response_headers": {"location": "/my/"},
  "request_bytes": 84,
  "response_bytes": 0,
  "timing": {"start_ms": 0, "ttfb_ms": 120, "done_ms": 180},
  "initiator": {"type": "navigation", "url": "…"},
  "redirect_chain": [{"url": "…", "status": 303}],
  "from_navigation": true,
  "failed": false,
  "error": null
}
```

`page_net` accepts filters: `url_glob`, `url_regex`, `resource_type[]`, `method[]`, `status[]`,
`kind`, `navigation_id`/`since_navigation_id`, `since_seq`, `include_body`/`include_bodies`,
`body_limit`, `body_offset`, `cursor`, `limit`; plus `page_net(action=clear, session_id)`.
Headers and bodies are returned complete and unmasked; bodies are base64 and paged with
`next_body_offset` when long. Duplicate headers are preserved in ordered
`request_header_list`/`response_header_list` pairs alongside the convenience object. `seq` is
strictly increasing; navigation boundaries may advance `network_seq` without a record, so
legal gaps are allowed. Logs/audit/trace/evidence remain value-free. `page_net(action=list)`
returns `network_seq` so the next call can continue exactly.

---

## 12. Profile lifecycle stability

Full profile/cookie/storage/auth model: `STATE.md`. This section keeps only the stability
invariants.

- `page_profile(action=ensure, name, origin, …)` is idempotent (upsert by `name`); `page_profile(action=get, name)`.
- `page_session(action=open, profile_name / profile_id, …)` accepts either; no UUID hunting.
- `PROFILE_BUSY` details: `{profile_id, session_id, attachable: true}`; `attach=true`
  returns the live session + snapshot; `force=true` closes the old session first
  (explicit, audited).
- `profile.status` is **derived**: `active` iff the session registry has a live session;
  the DB stores only `created|deleted`. Startup reconciliation marks orphaned sessions
  `interrupted` and clears stale `active` flags.
- `page_session(action=list)` and profile views read the same registry (no split-brain).
- Profiles are never auto-deleted by TTL or age; only explicit `page_profile(action=delete)`
  (or an operator-enabled purge policy, default off) removes them.

---

## 13. Native-first action execution

| Tier | Mechanism | When |
|---|---|---|
| 1 | Playwright locator actions (`click`, `fill`, `select_option`, `check`, `press`) | default |
| 2 | CDP `Input.dispatchMouseEvent` / `Input.insertText` | Playwright action fails or page overrides DOM prototypes |
| 3 | `page.evaluate` | only `page_eval` with explicit opt-in, or an extractor read |

`page_act` never requires in-page JS for click/fill/select/check/press. If a site has CSP
or Trusted Types that block eval, native actions still work. `EVAL_BLOCKED` is returned
only for `page_eval`, with a hint to use `page_act`.

---

## 14. Time budgets

| Operation | Default | Hard cap |
|---|---|---|
| readiness gate | 8 s | 30 s |
| click-and-wait navigation | 15 s | 60 s |
| `page_wait_for` | 10 s | 60 s |
| extraction | 5 s | 15 s |
| tool deadline | 30 s | 120 s |
| task/job step deadline | 120 s | tool deadline |
| handoff blocking call | 10 min | 30 min |
| retry backoff total | 350 ms | 1 s |

No operation may block indefinitely. `page_act` and `page_invoke` always return within
`tool deadline` with a typed result. **Handoff is the explicit exception**: a blocking
handoff may wait up to `timeout_ms` (`HANDOFF.md` §5); clients with shorter call timeouts
use `wait=false` + `page_handoff(action=attach)` (job handle), never polling.

---

## 15. Test fixtures required

- slow AJAX page (content appears after 1–3 s);
- redirect chain 303 → `/my/` with late theme render;
- login form with labels but empty main content;
- page where `document.body` is null for 500 ms;
- SPA that changes route via `history.pushState`;
- form POST that navigates;
- CSP page that blocks `page.evaluate`;
- page that overrides `HTMLInputElement.prototype.value`;
- crash/reload mid-action;
- huge DOM (10k elements);
- console/pageerror fixture;
- network fixture with redirects, XHR, failures.

---

## 16. Internal components

| Component | Responsibility | Owner of |
|---|---|---|
| `SessionRegistry` | live sessions, profile↔session mapping, derived status | lifecycle truth |
| `NavigationSupervisor` | page events → `NavigationEpoch`, `navigation_id`, quiet timers | navigation truth |
| `ReadinessGate` | `ensure_ready(policy, deadline)`, body guard, settle | readiness |
| `OperationRunner` | classifies read/write, applies retry matrix, deadlines | retry policy |
| `SnapshotService` | cache key, extraction retry, `stable` flag, pagination | snapshot consistency |
| `ActionPlanner` | resolves target, builds fill/submit/navigate plan | invoke semantics |
| `ActionExecutor` | dispatch once, wait_for, partial, outcome reconciliation | action safety |
| `ErrorClassifier` | adapter error → typed code + retryable + context | error taxonomy |
| `TraceLog` | bounded action journal, `trace_seq` | history |
| `NetworkRecorder` | request/response ring, filters, bodies, clear | network |
| `ConsoleRecorder` | console + pageerror ring by `navigation_id` | diagnostics |
| `PageExtractor` | DOM/AX/text/forms/frames/shadow extraction | PageModel |
| `Redactor` | masks values in logs/audit/trace/evidence only; agent-visible network records and bodies are complete (`NETWORK.md` §8, ADR 0060) | secrecy |

```
OperationRunner.read(tool, fn):
  gate.ensure_ready(policy=auto, deadline)
  attempt = 0
  loop:
    try: return fn()
    catch e:
      code = classifier.classify(e)
      if code in {EXECUTION_CONTEXT_DESTROYED, NAVIGATION_IN_PROGRESS, PAGE_NOT_READY}:
        if attempt++ >= max_retries: raise typed(code)
        supervisor.wait_for_new_epoch(deadline); backoff(attempt); continue
      raise typed(code)
```

```
OperationRunner.write(tool, fn):
  gate.ensure_ready(policy=auto, deadline)
  epoch_before = supervisor.epoch
  dispatch_id = ids.new()
  try:
    result = fn()                      # exactly once
    navigation = executor.wait_for(wait_for, deadline)
    snapshot = snapshot_service.take()
    trace.append(...)
    return result + navigation + snapshot
  catch e after dispatch:
    code = classifier.classify(e)
    if code == EXECUTION_CONTEXT_DESTROYED:
      supervisor.wait_for_new_epoch(deadline)
      snapshot = snapshot_service.take()
      return {status:"unknown", code:"ACTION_OUTCOME_UNKNOWN",
              dispatched:true, dispatch_id, snapshot}
    raise typed(code)                  # no retry
```

---

## 17. Sequences

### 17.1 Read during navigation (no failure)

```
agent page_read(mode=text)
  → OperationRunner.read
  → ReadinessGate.ensure_ready(auto)
  → supervisor sees navigating
  → wait new epoch settle (body → loaded → network quiet → dom quiet)
  → PageExtractor.extract
  → SnapshotService.build (stable=true)
  → TraceLog.append
  → 200 + text + navigation + ready_state
```

If the context dies mid-extraction, `OperationRunner.read` waits for the next epoch and
retries; the agent never sees `Execution context was destroyed`.

### 17.2 Click-and-wait-navigation

```
agent page_act [{click, wait_for:"navigation"}]
  → ensure_ready
  → epoch_before = nav_7
  → dispatch click once
  → wait: framenavigated OR history change OR url change (timeout 15s)
  → new epoch nav_8 settle
  → snapshot
  → {navigation_observed:true, navigation:{nav_8,...}, snapshot}
```

If nothing changes: `NAVIGATION_NOT_OBSERVED` + fresh snapshot (no hang).

### 17.3 Write with destroyed context

```
agent page_invoke submit
  → epoch_before nav_7
  → dispatch submit once
  → context destroyed (navigation)
  → wait nav_8 settle
  → snapshot new page
  → {status:"unknown", code:"ACTION_OUTCOME_UNKNOWN", dispatched:true, snapshot}
```

The agent inspects the snapshot and decides. The server never presses again.

---

## 18. Anti-patterns (MUST NOT)

- `BROWSER_ACTION_FAILED` for navigation races or readiness.
- `retryable:false` for `NAVIGATION_IN_PROGRESS`, `PAGE_NOT_READY`, `SNAPSHOT_STALE`.
- Auto-retrying a click/submit after dispatch.
- Returning `TEXT: (empty)` while the page is still loading.
- Calling `page.evaluate` without body/readiness guard.
- Making the agent sleep outside the server.
- Treating `domcontentloaded` as "page ready" on AJAX-heavy sites.
- Silent empty snapshots with `element_count: 0, text_total: 0`.

---

*End of STABILITY.*

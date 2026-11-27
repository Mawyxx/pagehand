# REQUIREMENTS TRACE — field report → design → test

**Purpose:** every reported problem from the bb-stack browser field report has an owner
in the PageHand design and a locked test. No item is "understood" without a control.

Legend: **Owner** = SSOT section; **Test** = `docs/TDD-LOCK-pagehand.md` id; **Status** =
designed (D) / needs implementation (I, normal for design phase). Tool names use the
canonical group-tool form (`TOOLSETS.md` §1.1); the “Reported problem” column may cite
legacy bb-stack names and is historical.

---

## P0 — blockers (slow / fragile)

| # | Reported problem | Design owner | Control | Test | Status |
|---|---|---|---|---|---|
| P0-01 | `Execution context was destroyed` on navigation; `browser_eval`/`browser_text` fail; `retryable:false` is wrong | `STABILITY.md` §3, §4, §8 | readiness gate `ensure_ready`; auto-retry reads on `EXECUTION_CONTEXT_DESTROYED` / `NAVIGATION_IN_PROGRESS`; `retryable:true`; write never auto-retried | T-100, T-101, T-102 | D |
| P0-02 | Empty snapshots after login/303/AJAX; `domcontentloaded` too early; need load/networkidle/selector + stable DOM 300–500 ms + retry if `text_total=0` | `STABILITY.md` §3.2, §5; `ARCH` §6.3 | `wait_until=auto` = loaded + network quiet + DOM quiet; `settle_ms=400`; empty snapshot retry; `TEXT_UNAVAILABLE(reason)` | T-103, T-104, T-105 | D |
| P0-03 | `Cannot read properties of null (reading 'innerText')` when `document.body === null` | `STABILITY.md` §3.3, §5.2; `ARCH` §6 | `wait_body` before any evaluate; extractor guards body; response always includes `ready_state` | T-106 | D |
| P0-04 | No wait primitive; agent slept in bash | `STABILITY.md` §6; `ARCH` §9 | `page_wait_for(condition=selector/text/url/network_idle/response/mutation/ready/ms)`; automatic gate in navigate/act/text | T-107, T-108 | D |
| P0-05 | `browser_act` undocumented; no examples; agent used JS | `ACTION-DSL.md` §2–§3; `ARCH` §9 | full action schema + runnable examples in tool description; `page_act` is the batch primitive | T-109, T-110 | D |
| P0-06 | No click-and-wait-navigation; POST/redirect hangs or returns mid-flight | `STABILITY.md` §7; `ACTION-DSL.md` §3.1 | `click` with `wait_for:"navigation"`; capture `navigation_id` before; return `navigation` + new snapshot; `NAVIGATION_NOT_OBSERVED` when none | T-111, T-112 | D |

---

## P1 — missing capabilities

| # | Reported problem | Design owner | Control | Test | Status |
|---|---|---|---|---|---|
| P1-01 | Snapshot lacks structured attrs (`id`, `name`, `type`, `href`, `value`, `checked`, `disabled`) | `ARCH` §4.2 | `Element.attributes{id,name,type,href,value,checked,disabled,placeholder,testid}` + `state`/`value` | T-113 | D |
| P1-02 | No `ref → action` mapping; ref changes after reload | `STABILITY.md` §1 S5; `ACTION-DSL.md` §1; `ARCH` §5.2 | `ref` bound to `snapshot_id`; stale → `SNAPSHOT_STALE`; `element_id` stable | T-114, T-115 | D |
| P1-03 | `browser_network` too poor (`{url,status}` only) | `STABILITY.md` §11; `ARCH` §9 | `request_id`, `navigation_id`, method, resource_type, mime, sizes, timing, initiator, redirects, filters, bodies, clear | T-116, T-117 | D |
| P1-04 | Console/pageerror not collected automatically | `STABILITY.md` §10 | always-on ring buffer; summary in every snapshot/act/invoke; `page_meta(mode=console)`/`page_meta(mode=errors)` | T-118 | D |
| P1-05 | No `networkidle` | `STABILITY.md` §3.2 | own `network_quiet` (no in-flight for `quiet_ms`) | T-119 | D |
| P1-06 | `browser_catalog` not positioned as form tool | `ARCH` §9; `ACTION-DSL.md` §8 | `page_read(mode=snapshot)` includes `forms/links/query/meta`; `page_read(mode=form)` is the explicit form tool; `page_read(mode=catalog)` is a derived view | T-120 | D |
| P1-07 | No batch/scenario; 30–40 calls per test | `ACTION-DSL.md` §3.6, §7 | `page_act` accepts ordered `actions[]`, `stop_on_navigation`, `continue_on_error`, returns final snapshot | T-121 | D |
| P1-08 | No fallback when eval is blocked (CSP/Trusted Types) | `STABILITY.md` §13; `ACTION-DSL.md` §6 | native-first actions (Playwright → CDP); `EVAL_BLOCKED` only for `page_eval` | T-122 | D |

---

## P2 — API/UX consistency

| # | Reported problem | Design owner | Control | Test | Status |
|---|---|---|---|---|---|
| P2-01 | Legacy `profile_create` (alias of `page_profile(action=ensure)`) not idempotent | `STABILITY.md` §12 | `page_profile(action=ensure)` upsert + `page_profile(action=get, name)`; `PROFILE_EXISTS` on strict create | T-123 | D |
| P2-02 | Cannot open existing profile by name | `STABILITY.md` §12 | `page_session(action=open, profile_name / profile_id)` | T-124 | D |
| P2-03 | `PROFILE_BUSY` lacks the existing `session_id` | `STABILITY.md` §12 | `details{profile_id, session_id, attachable}`; `attach=true` returns it; `force=true` closes explicitly | T-125 | D |
| P2-04 | Status desync between `page_session(action=list)` and `profile.status` | `STABILITY.md` §12 | status derived from the live registry; startup reconciliation; no stored `active` flag | T-126 | D |
| P2-05 | `page_read(mode=text)` lacks `readyState`, status, navigation id, duration | `STABILITY.md` §1 S2, §9; `ARCH` §4.1 | every response carries `navigation`, `ready_state`, `http_status`, `duration_ms` | T-127 | D |
| P2-06 | Status/redirect chain lost after `page_nav(action=goto)` | `STABILITY.md` §2.1, §9 | last `NavigationEpoch` attached to every response | T-128 | D |
| P2-07 | Generic error codes | `STABILITY.md` §8 | dedicated codes: `NAVIGATION_IN_PROGRESS`, `PAGE_NOT_READY`, `SNAPSHOT_STALE`, `EVAL_BLOCKED`, `TARGET_MISMATCH`, `ELEMENT_NOT_FOUND`, … | T-129 | D |
| P2-08 | Errors lack context | `STABILITY.md` §8 | every error carries url/final_url/ready_state/navigation_id/snapshot_id/attempt/duration | T-130 | D |
| P2-09 | "No elements" vs "page empty" contradiction | `STABILITY.md` §5.2 | typed `TEXT_UNAVAILABLE(reason)`; labels included when elements exist; no `TEXT: (empty)` while loading | T-131 | D |
| P2-10 | Text misses AJAX content | `STABILITY.md` §5.3 | `auto` wait + empty retry + `mutation`/`network_quiet` | T-103, T-119 | D |
| P2-11 | No `wait_for_url`/`expect_navigation` | `STABILITY.md` §6, §7 | `page_wait_for(url=…)`; action `wait_for:"navigation"` | T-107, T-111 | D |
| P2-12 | Masked passwords, no keyring `secret_ref`/`secret_handle` fill | `ACTION-DSL.md` §2.2 | `fill.secret_ref` resolves keyring; `fill.secret_handle` resolves an ephemeral origin-bound handle; value never logged; snapshot masks | T-132 | D |
| P2-13 | `browser_eval` runs in main world; prototype overrides break it | `STABILITY.md` §13 | native tiers (Playwright/CDP); `page_eval` optional and isolated where possible | T-133 | D |
| P2-14 | No per-action timeout/deadline; hangs | `STABILITY.md` §14; `ACTION-DSL.md` §7 | `timeout_ms` per action, tool deadline, typed timeout result | T-134 | D |
| P2-15 | Login text empty though form labels exist | `STABILITY.md` §5.2; `ARCH` §6.4 | text includes form labels/control names; `labels_only` classification | T-131 | D |
| P2-16 | No action history/trace | `STABILITY.md` §9 | session trace ring buffer; `page_meta(mode=history)`; `trace_seq` in responses | T-135 | D |

---

## Continuous-use additions (beyond the field report)

These come from the "agent lives in the browser all the time" review. Each has an owner
and a locked test; none is a vague aspiration.

### P0 — continuity and speed

| # | Addition | Owner | Test |
|---|---|---|---|
| CU-P0-01 | Persistent browser runtime, warm pool, recovery after MCP restart | `RUNTIME.md` §3, §7 | T-240, T-241, T-247 |
| CU-P0-02 | Revisions, cache, delta, `page_read(mode=watch)`, subscriptions, `page_read(mode=observe)` | `EVENTS.md` | T-200…T-209 |
| CU-P0-03 | Cancellation, deadlines, per-session queue | `RUNTIME.md` §6 | T-246 |
| CU-P0-04 | Read/write leases, ownership, no interleaved writers | `RUNTIME.md` §5 | T-243, T-244, T-245 |
| CU-P0-05 | One-call `page_read(mode=observe)` (text + forms + key elements + errors) | `ERGONOMICS.md` §2 | T-250 |
| CU-P0-06 | Self-healing identity: anchor ladder + `id_stability` | `ADR-0002`, `ARCH` §5 | T-002, T-003, T-115 |
| CU-P0-07 | Actionable errors (`hint`, `suggested_tool`) | `ERGONOMICS.md` §5 | T-254 |

### P1 — full browser surface

| # | Addition | Owner | Test |
|---|---|---|---|
| CU-P1-01 | Tabs/popups as first-class, per-tab revisions | `RUNTIME.md` §4.1 | T-274, T-242, T-247 |
| CU-P1-02 | Network route/block/fulfill/redirect/header, HAR, WS/SSE | `NETWORK.md` | T-220…T-228 |
| CU-P1-03 | localStorage/sessionStorage/IndexedDB/CacheStorage + import/export | `STATE.md` §3 | T-213…T-218 |
| CU-P1-04 | Auth handoff (OAuth/MFA/CAPTCHA) without bypass | `STATE.md` §5 | T-219 |
| CU-P1-05 | Trace/video/timeline/failure artifacts/metrics | `OBSERVABILITY.md` | T-230…T-236 |
| CU-P1-06 | Screenshot/PDF/downloads/uploads/permissions | `CAPTURE.md` | T-237…T-239 |
| CU-P1-07 | `page_read(mode=find)`/`page_read(mode=outline)`/`page_read(mode=ax)` | `ERGONOMICS.md` §3–§4 | T-251…T-253 |
| CU-P1-08 | Multi-origin profiles with explicit allowlist | `STATE.md` §1.1 | T-210, T-211 |
| CU-P1-09 | Engine/device/locale/timezone | `RUNTIME.md` §3 | T-249 |
| CU-P1-10 | Health and workload metrics | `RUNTIME.md` §8, `OBSERVABILITY.md` §6 | T-236, T-241 |
| CU-P1-11 | MCP resources, subscriptions, progress, cancellation | `ERGONOMICS.md` §7 | T-206, T-250 |
| CU-P1-12 | Tool descriptions with runnable examples | `ERGONOMICS.md` §6 | T-255 |

### P2 — polish and durability

| # | Addition | Owner | Test |
|---|---|---|---|
| CU-P2-01 | Scenario record/replay by stable ids, fail closed on drift | `ERGONOMICS.md` §6.1 | T-270…T-273 |
| CU-P2-02 | Snapshot cache/delta performance budgets | `EVENTS.md` §3–§4 | T-201, T-260, T-261 |
| CU-P2-03 | Artifact retention and local-only policy | `OBSERVABILITY.md` §7 | T-266 |
| CU-P2-04 | Clean install / packaging / health CLI | `CODE-MAP.md` §8 | T-268 |
| CU-P2-05 | Security sweep: injection, redaction, SEC-001…018 | `THREAT-MODEL.md` | T-264, T-265, T-267 |
| CU-P2-06 | Explicit non-goals (CAPTCHA/MFA solving, CSRF replay, multi-tenant) | `ARCH` §1, `THREAT-MODEL.md` §7 | `N/A(absent-trigger)` |

---

## Review-2 gaps (long-lived agent + native handoff)

Every remaining critique from the second review is closed by an owner and a locked test.

### P0 — long-lived continuity

| # | Gap | Owner | Test |
|---|---|---|---|
| R2-P0-01 | Session too short, no checkpoint/autosave, crash loses fresh cookies; recover only `interrupted` | `RUNTIME.md` §4.3 | T-300…T-303 |
| R2-P0-02 | One page only, no tabs/popups | `RUNTIME.md` §4.1 | T-274, T-242, T-247 |
| R2-P0-03 | No IndexedDB/service-worker cache; long SPA loses auth | `STATE.md` §3.2, `RUNTIME.md` §4.4 | T-304, T-305 |
| R2-P0-04 | Keyring-only fails on headless/CI/Docker; no portable backup | `STATE.md` §4.1, §4.5 | T-306, T-307, T-330, T-332 |
| R2-P0-05 | Multi-origin/SSO/partitioned cookies not explicit | `STATE.md` §1.1, §2 | T-310, T-311 |
| R2-P0-06 | No native human handoff (MFA/CAPTCHA/reauth) | `HANDOFF.md` | T-312…T-319, T-335…T-339 |

### P1 — long-session ergonomics

| # | Gap | Owner | Test |
|---|---|---|---|
| R2-P1-01 | `live` vs persisted state undefined; merge conflicts | `STATE.md` §4.3 | T-308, T-309 |
| R2-P1-02 | Profile/session limits too small; no archive/export/manual purge | `STATE.md` §4.5, `RUNTIME.md` §9 | T-330, T-331 |
| R2-P1-03 | `storage.bin` 5 MB too small; no compression/budget | `STATE.md` §4.4 | T-333 |
| R2-P1-04 | Downloads blocked globally; no per-profile policy/retention | `CAPTURE.md` §3 | T-325 (amended by ADR 0072) |

**R2-P1-04 amendment (M5-DOWNLOADS, 2026-11-26).** Downloads are no longer blocked:
`page_capture` (`downloads` / `download_save` / `download_delete` / `download_policy`) and
`page_wait_for(condition=download)` are implemented behind the opt-in `capture` toolset.
The policy is **process-wide config** in v1 (caps, quota, retention, staging TTL); a
per-profile override is explicitly deferred (ADR 0072 OPTIONS 5, revisit-if in the ADR).
The inherited T-325 "no global enable" oracle was amended by ADR 0072, not by editing a
test to pass; the caps/retention/`DOWNLOAD_LIMIT`/cleanup clauses stay. New coverage is
T-1000…T-1056.
| R2-P1-05 | No per-origin politeness/429/Retry-After | `TRANSPORT.md` §4 | T-323, T-324 |
| R2-P1-06 | No proxy/client cert/Basic/NTLM | `TRANSPORT.md` §1–§3 | T-320, T-321, T-322 |

### P2 — contracts and hygiene

| # | Gap | Owner | Test |
|---|---|---|---|
| R2-P2-01 | `page_eval` missing from tool table/new_operations | `ARCH` §9 | T-328 |
| R2-P2-02 | HAR export contract missing | `NETWORK.md` §4 | T-334 |
| R2-P2-03 | Rings too small for multi-hour; no durable export | `NETWORK.md` §2.1, `OBSERVABILITY.md` §7 | T-326, T-327 |
| R2-P2-04 | `page_meta(mode=history)` retention/export | `OBSERVABILITY.md` §7 | T-327 |
| R2-P2-05 | One-shot human secret not supported | `STATE.md` §4.2 | T-329 |
| R2-P2-06 | Docs/ADR consistency for the above | ADR 0017–0022, `IMPLEMENTATION-PLAN.md` | review gate |

---

## Review-3 polish (pre-code)

| # | Item | Resolution | Test |
|---|---|---|---|
| R3-01 | Tool sprawl (>100 tools) | `TOOLSETS.md`: `core/state/network/capture/trace/scenario/full/custom`, groups, aliases, `page_capabilities`, `TOOL_DISABLED` | T-340, T-341 |
| R3-02 | `live=false` default → `PROFILE_BUSY` pain | `STATE.md` §4.3: default `live=true` when session open; explicit persisted + warning | T-342 |
| R3-03 | Crash loss contradiction | `STATE.md` §6: bounded by checkpoint interval; `RUNTIME.md` §4.3 | T-302 |
| R3-04 | ARCH said “profile origin” | fixed to `origins[]`/`cookie_domains[]` | T-210, T-211 |
| R3-05 | `page_eval` left open | closed: tool exists, optional/off; native path never depends | T-328 |
| R3-06 | Milestone overlap (checkpoint/auth) | M3 = API + url_fallback; M6 = recovery; M7 = Tauri | plan review gate |
| R3-07 | One session per profile | explicit “one profile = one workflow”; `page_profile(action=clone)` | T-343 |
| R3-08 | Two pause owners | single `SESSION_PAUSED` owner = `HandoffCoordinator`; auth is a reason | T-344 |
| R3-09 | Companion delivery/signing risk | M3 `url_fallback`; M7 signed Tauri; risk register | T-312, T-335 |
| R3-10 | `robots` default ambiguity | explicit per-profile `respect_robots=false`; reported; ADR-0021 | T-345 |
| R3-11 | No LLM inside the browser/server; must be deterministic code | `ARCH` §2.1; `CODE-MAP` §6; LLM is the external MCP client | T-346, T-347 |
| R4-01 | One action call must return the new page (text/buttons/errors), no second read | `ACTION-DSL.md` §4; `STABILITY.md` §7; `ERGONOMICS.md` §1.1 | T-348…T-354 |
| R5-01 | Extract a ready table/JSON by schema, not read the whole page | `EXTRACT.md`; `ACTION-DSL.md` §2.1 | T-355…T-366 |

---

## Review-4 synthesis (5 sub-agents)

| # | Finding | Resolution | Test |
|---|---|---|---|
| R6-P0-01 | No task layer; 50 items = 150 calls | `TASKS.md`: task/foreach/collect/job/reconcile, ledger, resume | T-367…T-374, T-399 |
| R6-P0-02 | Handoff blocking vs client timeout | dual `wait=true/false` + attach; core includes handoff | T-388 |
| R6-P0-03 | Post-dispatch timeout/429/crash marked retryable | universal `ACTION_OUTCOME_UNKNOWN` + `safe_to_retry_action=false` | T-377, T-378 |
| R6-P0-04 | Lease expires during handoff/action | lease pinning + force waits | T-387 |
| R6-P0-05 | 60-min lifetime kills long tasks | no default hard lifetime; idle suspends with checkpoint; active task keeps the session; profile persists until explicit delete | T-386 |
| R6-P0-06 | Cache self-invalidates via `data-pagehand-*` | observer filters own markers; cache key SSOT EVENTS | T-379 |
| R6-P0-07 | AX full merge every snapshot | targeted/on-demand AX | T-380 |
| R6-P0-08 | Context caps are transport-sized | 4k/50 observe, 16k/300 snapshot, extraction 100 rows, artifacts | T-398, T-373 |
| R6-P0-09 | Core excludes auth/handoff; 100 tools | 30 tools total, core 16 incl. handoff/task/extract; network 23 | T-375, T-376 |
| R6-P1-01 | SSE/WS/long-poll block settle | blocking-request definition + adaptive settle | T-381 |
| R6-P1-02 | SPA click waits navigation 15 s | `wait_for=auto` (nav/mutation/response) | T-382 |
| R6-P1-03 | `stable=false` used for writes | `UNSTABLE_PAGE`, write refused | T-383 |
| R6-P1-04 | nav tools need extra read | `page_nav` embeds post-nav page | T-397 |
| R6-P1-05 | IDB/clone/export claims are fiction | persistent-only carrier; `IDB_EXPORT_UNSUPPORTED` | T-389 |
| R6-P1-06 | OAuth rotating tokens + SSO cookie scope | `AUTH_STALE`, provider rotation, SSO cookie scope/popup/CHIPS | T-390, T-391 |
| R6-P1-07 | Secret replay across origins | origin-bound secrets | T-392 |
| R6-P1-08 | Egress/SSRF and URL secret leakage | scheme/private/metadata deny; `redact_url` | T-393, T-394 |
| R6-P1-09 | Idempotency persists values; ReDoS | hash/status only; real regex timeout | T-395, T-396 |
| R6-P2-01 | Windows ACLs / packaging / MVP scope | ACL/DPAPI; phased MVP in plan | SEC-036; plan |
| R7-01 | Autonomy-first: no human at start, no token prompt, handoff only fallback | `AUTONOMY.md`; handoff `assisted` only | T-400…T-405 |

---

## Cross-cutting acceptance

| Requirement | Acceptance |
|---|---|
| No external sleeps | A fixture flow completes with zero bash sleeps; all waits are server-side |
| No silent empty page | Every empty result has `empty=true` or `TEXT_UNAVAILABLE(reason)` |
| No double submit | Invoke/click after dispatch is never auto-retried; test proves one POST |
| No generic bucket | No `BROWSER_ACTION_FAILED` for navigation/readiness/stale cases |
| Context complete | Every error includes url + ready_state + navigation_id + snapshot_id |
| Fast path | One call returns text + elements + forms + navigation + console/errors |

---

*End of trace.*

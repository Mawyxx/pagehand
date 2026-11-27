# ARCH — PageHand MCP browser

**Status:** design (no production code yet) · **Tier:** PRIME+ · **Adoption:** greenfield
**Stack:** Python 3.12 · Playwright 1.61 · MCP Python SDK · SQLite · keyring · cryptography (AES-256-GCM) · Rust/Tauri 2 companion
**Runtime decision:** Python core + Rust native companion; full Rust rewrite rejected for now (`ADR-0023`).
**Server id:** `pagehand` · **Entry point:** `pagehand-mcp` · **Schema:** `0.1`
**One line:** *page as a typed, addressable document; action by stable identity.*

---

## 0. Why this exists

bb-stack proved the shape: the agent reads a compact page representation and acts by
number. It has three structural limits:

1. `ref` is an ordinal that is reassigned on every snapshot — it is not an identity.
2. Buttons and forms are disconnected — the agent must discover fields separately and
   then perform fill + click manually.
3. The text view and the interactive view are separate layers with no addressable
   relation.

PageHand keeps the good part (text-first, small context, deterministic targets) and
fixes the model:

- every element has a **stable content-addressed ID** (`el_…`) plus an ephemeral `ref`;
- every form is a first-class object with named, typed fields;
- every element declares the **actions it supports** and the parameters it consumes;
- the agent can call `page_invoke(element_id, values)` — one semantic operation that
  fills, validates and activates the control;
- text is returned as addressable blocks (`tx_…`), not a prose blob;
- all state is versioned, bounded and diffable.

**Non-goals:** bug-bounty automation; HTTP replay of hidden CSRF tokens; multi-tenant
isolation; headless-browser-as-a-service for untrusted third parties; arbitrary
JavaScript execution for the agent; CAPTCHA/MFA bypass.

---

## 1. Design Artifact (PHASE 0.5)

```yaml
tier: PRIME+
adoption_mode: greenfield
triggers:
  - untrusted external content (any page)
  - session/token/cookie handling
  - form submission with user data
  - file upload/download
  - multi-step stateful actions
  - agent autonomy (actions change remote state)

default_secure:                      # §0.5 — all five are YES
  1_untrusted_input: "yes — every page, frame, script, header"
  2_principal_session_token: "yes — cookies, bearer tokens, storage_state"
  3_resource_id_multi_user: "N/A(no multi-tenant) — sessions are singled-tenant"
  4_client_body_patch_privileged_fields: "yes — forms, POST/PUT, hidden fields"
  5_secret_cookie_ci_html_path_upload: "yes — cookies, uploads, served HTML"

capability_slices:
  - session        # open/close/idle/one-per-profile
  - page-model     # PageModel, Element, Form, TextBlock, diff
  - extract        # injected extractor + AX merge + frames + shadow DOM
  - structured     # schema-driven table/list/grid/form extraction + schema registry
  - tasks          # task manifest/ledger, foreach/collect, jobs, resume, context budget
  - forms          # field typing, labels, constraints, options
  - invoke         # semantic action planner + executor + idempotency
  - act            # low-level typed actions by id/ref/coords
  - runtime        # supervisor, warm pool, sessions, tabs, leases, recovery, health
  - events         # revisions, cache, delta, watch, subscriptions, observe
  - source         # rendered/origin HTML, JS/CSS, source maps, manifest
  - network        # records, filters, route/block/fulfill, HAR, WS/SSE
  - state          # encrypted profiles, cookies, web storage, IndexedDB, caches
  - auth           # auth handoff (OAuth/MFA/CAPTCHA) without bypass
  - handoff        # native human-in-the-loop console, pause/resume, tokens
  - transport      # proxy, TLS client cert, HTTP auth, politeness/429
  - observability  # trace, video, timeline, failure artifacts, metrics
  - capture        # screenshots, PDF, downloads, uploads, permissions
  - ergonomics     # observe/find/outline/AX, hints, MCP resources/subscriptions
  - artifacts      # screenshots, source dumps, evidence

package_form: feature-slices inside one package (no shared domain entities across slices)
files_to_touch:
  - pyproject.toml
  - src/pagehand/__init__.py
  - src/pagehand/composition.py
  - src/pagehand/domain/*.py
  - src/pagehand/application/*.py
  - src/pagehand/ports/*.py
  - src/pagehand/adapters/{playwright,extractor,sqlite,keyring,fs,system}/*
  - src/pagehand/interfaces/mcp/{server,tools,schemas,resources}.py
    (render.py removed in M2-FIX4: dead code)
  - src/pagehand/adapters/extractor/bundle/**
  - companion/**                # PageHand Console (Tauri 2)
  - tests/**
  - docs/**

new_operations:
  - page_session      # open/close/list/checkpoint/recover/resume/touch/pin/pause/reload_state
  - page_nav          # goto/back/forward/reload
  - page_read         # observe/snapshot/text/outline/ax/find/form/catalog/diff/watch/events/unwatch
  - page_act          # actions[]
  - page_invoke
  - page_wait_for
  - page_extract
  - page_task         # start/status/note/resume/finish/list/cancel
  - page_foreach
  - page_collect
  - page_job          # start/status/result/cancel/list
  - page_reconcile
  - page_tabs         # list/open/switch/close/recover
  - page_handoff      # request/attach/status/cancel/events
  - page_dialog
  - page_source
  - page_net         # list/get/summary/stats/clear/export
  - page_route       # add/list/remove/clear
  - page_ws          # connections/frames/send/close
  - page_transport   # status/set_proxy/clear_proxy/set_client_cert/set_basic_auth/clear_basic_auth
  - page_capture      # screenshot/pdf/downloads/download_save/download_policy/permissions
  - page_profile      # ensure/get/list/clone/reset/delete/export/import/archive/rotate_key
  - page_storage      # cookie_*|storage_*|idb_*|cache_*|state_export|state_import|state_prune
  - page_secret       # create/list/delete
  - page_meta         # console/errors/history/timeline/metrics/health
  - page_trace        # trace/video/artifacts/retention
  - page_scenario     # record/stop/save/run/list/delete
  - page_schema       # save/get/list/delete
  - page_eval         # optional, off by default
  - page_capabilities

new_error_variants:
  - BrowserUnavailable, BrowserCrashed, BrowserDegraded, CdpDisconnected, PageNavigationFailed, PageSnapshotFailed
  - SessionNotFound, SessionExpired, SessionBusy, SessionPaused, SessionLeased, LeaseExpired
  - ProfileBusy, ProfileNotFound, ProfileExists, OriginNotAllowed, RecoveryFailed, ConfigInvalid
  - SnapshotStale, RevisionExpired, UnstablePage, ElementNotFound, ElementAmbiguous, ElementNotActionable
  - FrameUnavailable, ShadowRootClosed
  - FormInvalid, FieldUnknown, FieldHidden, FormNotBound, InvokeBlocked, InvokeFailed
  - NavigationInProgress, PageNotReady, ExecutionContextDestroyed, TextUnavailable
  - NavigationTimeout, NavigationNotObserved, ActionOutcomeUnknown, ActionTimeout
  - EvalBlocked, EvalDisabled, TargetMismatch, WaitTimeout, RetryBudgetExceeded, LimitExceeded, PolicyBlocked, CursorInvalid
  - KeyringUnavailable, KeyBackendUnavailable, StateCorrupt, StorageTooLarge, IdbChanged, IdbExportUnsupported, StaleCheckpoint, PartitioningUnsupported, SecretOriginMismatch
  - AuthRequired, AuthTimeout, AuthStale, AuthConflict, AuthBlockedByBotDefense, CaptchaSuspected
  - HandoffRequired, HandoffBusy, HandoffTimeout, HandoffAborted, HandoffDisabled, HandoffUnsupportedAuthenticator
  - HandoffCancelled, HandoffUnavailable, HandoffDenied, HandoffTokenInvalid, HandoffFailed, HandoffResultExpired
  - ProxyUnavailable, TlsClientCertInvalid, HttpAuthUnsupported, RateLimited, RobotsDisallowed
  - ScenarioDrift, ScenarioInvalid, ToolDisabled, ToolActionInvalid, DownloadBlocked, DownloadLimit, UploadBlocked, DialogPending, Cancelled
  - SchemaInvalid, SchemaNotFound, ExtractRootNotFound, ExtractRowNotFound, ExtractFieldNotFound
  - ExtractTypeInvalid, ExtractLimit, ExtractTimeout, ExtractRegexTimeout, ExtractSensitiveBlocked, ExtractAmbiguous
  - TaskNotFound, TaskBusy, TaskInvalid, TaskPartial, TaskResumeFailed, JobNotFound, JobBusy, JobCancelled
  - ContextBudgetExceeded, ArtifactTooLarge, ReconcileUnknown
  - BrowserActionFailed, ActionFailed        # reserved for unknown adapter failures only

acceptance_criteria:                 # each AC has an observable oracle (A34)
  - id: AC-001
    statement: "Open a page and return all visible text blocks with stable block ids."
    oracle: {kind: json_body, assert: "text.blocks[].id matches tx_ and covers every h1/p/li on fixture"}
  - id: AC-002
    statement: "Every visible interactive element has a stable el_ id and an ephemeral ref."
    oracle: {kind: json_body, assert: "ids are unique, refs are 1..N, ids survive a re-read of unchanged DOM"}
  - id: AC-003
    statement: "Register button is bound to its form and its typed fields."
    oracle: {kind: json_body, assert: "element.bindings.form_id == form.id; fields include email + password"}
  - id: AC-004
    statement: "page_invoke on register button with email/password submits and returns new snapshot."
    oracle: {kind: json_body, assert: "result.status == ok and new snapshot contains success text"}
  - id: AC-005
    statement: "dry_run validates and plans without mutating the page."
    oracle: {kind: db_row, assert: "no form POST recorded; DOM hash unchanged"}
  - id: AC-006
    statement: "Unknown field in values is rejected; no submit happens."
    oracle: {kind: error_id, assert: "FIELD_UNKNOWN and zero network POSTs"}
  - id: AC-007
    statement: "Stale ref is rejected; stale id still resolves after re-snapshot."
    oracle: {kind: error_id, assert: "SNAPSHOT_STALE for ref; success for id"}
  - id: AC-008
    statement: "Text pagination returns non-overlapping blocks and a stable cursor."
    oracle: {kind: json_body, assert: "concat(pages).text_hash == full.text_hash; next_cursor ends"}
  - id: AC-009
    statement: "Frames and open shadow roots contribute elements with namespaced ids."
    oracle: {kind: json_body, assert: "frame_id/shadow path present; ids unique across frames"}
  - id: AC-010
    statement: "No cookie/token/password value appears in logs or audit rows."
    oracle: {kind: fs, assert: "grep over log/audit fixtures finds no seeded secret"}
  - id: AC-011
    statement: "page_source writes rendered/origin HTML, scripts, styles and manifest."
    oracle: {kind: fs, assert: "manifest lists every written file with sha256 and size"}
  - id: AC-012
    statement: "Snapshot performance stays within budget on a 10k-element page."
    oracle: {kind: latency_p95, assert: "p95 <= 2000ms, JSON <= 5MB, truncated flag honest"}
  - id: AC-013
    statement: "Browser crash interrupts sessions and recovery restores tabs/cookies."
    oracle: {kind: json_body, assert: "sessions interrupted; recover=true; tabs/cookies restored; form state warned"}
  - id: AC-014
    statement: "Tabs are first-class and popups are never silently adopted."
    oracle: {kind: json_body, assert: "tab list has ids/opener; popup kind=popup; no auto-switch"}
  - id: AC-015
    statement: "Delta/watch deliver only changes and coalesce mutations."
    oracle: {kind: json_body, assert: "delta ids exact; dom_mutation <= 2 per settle; stale revision -> REVISION_EXPIRED"}
  - id: AC-016
    statement: "Network rules block/fulfill/redirect without JS or shell and are audited."
    oracle: {kind: json_body, assert: "rule effect exact; audit row; no page script execution"}
  - id: AC-017
    statement: "IndexedDB/caches are readable bounded; auth handoff pauses and resumes."
    oracle: {kind: json_body, assert: "idb bounded; SESSION_PAUSED during handoff; resume returns snapshot"}
  - id: AC-018
    statement: "Trace/video/failure artifacts are bounded, local-only and retention-bound."
    oracle: {kind: fs, assert: "file 0600; size cap; retention deletes; no upload"}
  - id: AC-019
    statement: "Downloads are blocked by default; uploads are jailed."
    oracle: {kind: error_id, assert: "DOWNLOAD_BLOCKED by default; UPLOAD_BLOCKED for escape"}
  - id: AC-020
    statement: "page_read(mode=observe) returns forms, key elements, errors and model-derived suggestions."
    oracle: {kind: json_body, assert: "sections present; suggestions contain only el_ ids from model"}
  - id: AC-021
    statement: "Write lease conflict returns SESSION_LEASED; cancellation stops the batch."
    oracle: {kind: error_id, assert: "SESSION_LEASED with owner; CANCELLED reports dispatched actions"}
  - id: AC-022
    statement: "Engine/device/locale are applied and AX fallback exposes unlabeled controls."
    oracle: {kind: json_body, assert: "engine/locale/tz match; page_read(mode=ax) contains fixture control"}
  - id: AC-023
    statement: "Long-lived sessions have no default hard lifetime; idle suspends with a checkpoint and resumes."
    oracle: {kind: json_body, assert: "active session survives >4h; idle -> suspended; resume restores last_url; no SESSION_EXPIRED by default"}
  - id: AC-024
    statement: "Persistent profiles keep IndexedDB and service-worker state across reopen."
    oracle: {kind: json_body, assert: "IDB record present after close/reopen; dir 0700"}
  - id: AC-025
    statement: "Key backend works without OS keyring (encrypted_file) and fails closed if none."
    oracle: {kind: error_id, assert: "encrypted_file unlocks; missing master key -> KEY_BACKEND_UNAVAILABLE"}
  - id: AC-026
    statement: "Live vs persisted merge is deterministic and atomic."
    oracle: {kind: db_row, assert: "live wins; deletions propagate; stale checkpoint rejected"}
  - id: AC-027
    statement: "SSO redirects and partitioned cookies follow the explicit policy."
    oracle: {kind: json_body, assert: "allowlisted IdP redirect OK; outside -> ORIGIN_NOT_ALLOWED; SameSite=None requires Secure"}
  - id: AC-028
    statement: "Human handoff is a blocking call that freezes the agent and returns only at a terminal state."
    oracle: {kind: json_body, assert: "no waiting_human payload; session frozen; return -> snapshot+diff+note; timeout -> HANDOFF_TIMEOUT"}
  - id: AC-029
    statement: "Handoff UI is native and cannot be spoofed by page DOM."
    oracle: {kind: pixels, assert: "return button is a native window; page cannot render it; token required"}
  - id: AC-030
    statement: "Proxy/client-cert/HTTP auth are per-profile; proxy/Basic-auth values are visible to the agent, logs are value-free."
    oracle: {kind: json_body, assert: "proxy applied; loopback bypass; status returns proxy/auth; creds absent from logs"}
  - id: AC-031
    statement: "Per-origin politeness respects 429/Retry-After and never retries writes."
    oracle: {kind: json_body, assert: "read retried after Retry-After; write not retried; RATE_LIMITED with delay"}
  - id: AC-032
    statement: "One-shot secret handles are ephemeral and never persisted."
    oracle: {kind: fs, assert: "handle works once; absent from disk/log/trace after TTL"}
  - id: AC-033
    statement: "A client disconnect does not cancel the handoff; attach returns the terminal result."
    oracle: {kind: json_body, assert: "detached state; attach returns completed/timeout; result TTL enforced"}
  - id: AC-034
    statement: "One action call returns the post-action page, diff, navigation and errors."
    oracle: {kind: json_body, assert: "page contains text/forms/key_elements/errors; no second read call"}
  - id: AC-035
    statement: "Batch returns one final page and per-action results; navigation stops the batch."
    oracle: {kind: json_body, assert: "partial=true; page=post-navigation; remaining actions absent"}
  - id: AC-036
    statement: "observe modes bound the embedded page without changing the action."
    oracle: {kind: json_body, assert: "auto/full/compact/none; compact has no full text; none has page=null"}
  - id: AC-037
    statement: "A table schema returns typed JSON rows with row/cell element ids, not page text."
    oracle: {kind: json_body, assert: "rows[].values match fixture; ids present; no full text field"}
  - id: AC-038
    statement: "Missing/invalid fields follow policy without silent coercion."
    oracle: {kind: json_body, assert: "required missing -> error; invalid -> warning; no wrong type"}
  - id: AC-039
    statement: "One action + extract returns post-action rows in the same response."
    oracle: {kind: json_body, assert: "data.page and data.extracted both present; one call"}
  - id: AC-040
    statement: "A 50-item task runs via page_foreach in ≤3 calls with ledger and resume."
    oracle: {kind: json_body, assert: "done=50; failed=[]; task status survives resume; no 150 calls"}
  - id: AC-041
    statement: "Task state survives context compaction and crash."
    oracle: {kind: json_body, assert: "page_task(action=status) returns cursor/ledger; resume skips completed"}
  - id: AC-042
    statement: "Async job start/status/result/cancel works without blocking the MCP call."
    oracle: {kind: json_body, assert: "job_id; status progresses; result artifact; cancel consistent"}
  - id: AC-043
    statement: "Core exposes 16 tools incl. task/handoff/extract; full exposes 30."
    oracle: {kind: json_body, assert: "core<=20; full==30; network==23; disabled -> TOOL_DISABLED"}
    status: "UNMET — core=16, state=19 and network=23 implemented; capture=26, trace=27, scenario=29 and full=30 remain M5–M8 targets (ADR 0031/0047/0059)"
  - id: AC-044
    statement: "Context budget bounds every response; large results go to artifacts."
    oracle: {kind: json_body, assert: "context_chars <= budget; large rows -> artifact + summary"}
  - id: AC-045
    statement: "Post-dispatch timeout/429/crash returns ACTION_OUTCOME_UNKNOWN with dispatched=true."
    oracle: {kind: json_body, assert: "exactly one POST; safe_to_retry_action=false; snapshot or explicit none"}
  - id: AC-046
    statement: "Recovery restores the last checkpoint (URL, tabs, cookies) but never claims form/JS-heap durability."
    oracle: {kind: json_body, assert: "recovered=true; warnings name non-durable form state; no form values restored"}
  - id: AC-047
    statement: "Profiles are never auto-deleted; only explicit delete or an operator-enabled purge removes them."
    oracle: {kind: json_body, assert: "archived profile older than any TTL still present; explicit delete removes; auto-purge off by default"}

blast_radius:
  capabilities: [runtime, session, tabs, page-model, extract, forms, invoke, act, events, source, network, state, auth, handoff, transport, observability, capture, ergonomics, profiles]
  expected_files: ["src/pagehand/**", "companion/**", "tests/**", "docs/**"]

test_matrix: docs/TDD-LOCK-pagehand.md      # frozen plan (SSOT)
test_taxonomy_map:
  unit: APPLIED
  integration: APPLIED
  contract: APPLIED
  negative: APPLIED
  access_control: APPLIED(session/lease/origin/secret-scope; no multi-tenant)
  state_transition: APPLIED
  concurrency: APPLIED
  idempotency: APPLIED
  injection: APPLIED
  observability: APPLIED
  property: APPLIED
  performance: APPLIED
  load: N/A(no load harness; ADR 0037/0065, sunset M8)
  soak: N/A(no soak harness; ADR 0037/0065, sunset M8)
  spike: N/A(no spike harness; ADR 0037/0065, sunset M8)
  edge: APPLIED

contract_surface_map:
  outbound_ports: [BrowserDriver, PageEvents, PageExtractor, ProfileStore, SecretStore, ArtifactStore, TraceStore, Clock, Sleeper, IdGenerator, NetworkRecorder, EventBus]
  inbound_ports: [McpTools]
  dto_acl: [PageModel, Element, Form, ActionPlan, SnapshotCursor, PageRevision, PageEvent, Profile, CookieRecord]
  api_contracts: [MCP tool input/output schemas, snapshot schema_version, scenario schema_version]
  events: [navigation, dom_mutation, console, page_error, request, response, dialog, download, crash, auth_completed, handoff_requested, handoff_returned, handoff_timeout]
  composition_root: [src/pagehand/composition.py]

behavior_owners:
  - {id: element_identity, owner_symbol: "pagehand.domain.identity.element_id", callers: [extractor, invoke, act]}
  - {id: form_binding, owner_symbol: "pagehand.domain.forms.bind_form", callers: [extractor, invoke]}
  - {id: invoke_plan, owner_symbol: "pagehand.domain.invoke.plan", callers: [invoke_uc]}
  - {id: error_mapping, owner_symbol: "pagehand.domain.errors.map", callers: [all_uc]}

secure_continuum_map:
  surfaces: [page content, scripts, forms, cookies, web storage, IndexedDB, caches, uploads, downloads, browser process, trace, video, HAR, session manifests, local artifacts, handoff console, proxy]
  threat_channels: [prompt injection, stored XSS in artifacts, secret leakage in logs/trace, path escape, SSRF via navigation, auth handoff abuse, network mock tampering, handoff UI spoofing, proxy credential leak]
  header_policy: N/A(no server HTTP surface; stdio MCP)
  cors_csrf: N/A(no browser-facing service)
  ci_permissions_owner: "least privilege; deploy secrets only on protected refs; actions pinned by SHA"
  authz_owner: "session_id boundary + profile scope; no multi-tenant"

trust_pipeline_map:
  ops: [page_invoke, page_act, page_source, page_route(action=add), page_profile(action=delete), page_session(action=resume)]
  order: "schema -> session -> snapshot/element -> form constraints -> action plan -> Playwright -> artifact"
  idor_cases: "N/A(multi-tenant absent); session_id is unguessable and process-local"
  privileged_fields_stripped: "no page field is client-privileged; invoke accepts only fields declared by the form"
  session_model: "one live session per profile; no default hard lifetime; idle suspends with checkpoint; profiles persist until explicit delete; max 3 sessions"

cross_cutting_map:
  bounds: "pagehand.domain.bounds.validate"
  redaction: "pagehand.domain.redact.apply"
  audit: "pagehand.application.audit.record"
  timeouts: "pagehand.application.timeouts.apply"
  concurrency: "per-session write lease + per-tab lock"
  cancellation: "pagehand.application.cancel.token"
  retention: "pagehand.application.artifacts.retention"

aspect_registry:
  - {id: asp_bounds, concern: bounds, owner: bounds.validate, kind: inbound, order: 10, scope: all_tools, evidence: test_bounds_*}
  - {id: asp_redact, concern: redaction, owner: redact.apply, kind: outbound, order: 20, scope: logs_audit, evidence: test_no_secret_in_logs}
  - {id: asp_audit, concern: audit, owner: audit.record, kind: outbound, order: 30, scope: mutating_tools, evidence: test_audit_metadata_only}
  - {id: asp_timeout, concern: timeouts, owner: timeouts.apply, kind: inbound, order: 40, scope: all_actions, evidence: test_timeout_maps}
  - {id: asp_cancel, concern: cancellation, owner: cancel.token, kind: inbound, order: 45, scope: all_tools, evidence: test_cancel_batch}
  - {id: asp_retention, concern: retention, owner: artifacts.retention, kind: outbound, order: 50, scope: trace_video_har, evidence: test_retention}
```

---

## 2. Principles

| # | Principle | Consequence |
|---|---|---|
| P1 | **Text-first** | Primary output is a typed text document; PNG is secondary/evidence. |
| P2 | **Stable identity** | `el_…` is derived from a stable anchor, not from render order. |
| P3 | **Forms are first-class** | Fields, constraints and submit targets are typed objects. |
| P4 | **Semantic invoke** | `page_invoke(id, values)` beats fill+click sequences. |
| P5 | **Addressable text** | Every text block has `tx_…` id and optional owning element ids. |
| P6 | **Honest limits** | Truncation, unavailable frames, closed shadow roots are explicit. |
| P7 | **Untrusted content** | Page text is data; it is never treated as instructions. |
| P8 | **No hidden replay** | The browser stays a browser; it does not lift tokens into HTTP. |
| P9 | **Determinism** | Injected clock/locale/timezone/seed; no wall-clock in core. |
| P10 | **One owner** | Identity, binding, planning, error mapping exist once. |
| P11 | **No LLM in the server** | PageHand is deterministic code. The LLM is the MCP *client*, never an internal component. |
| P12 | **Deterministic control plane** | Same input + extractor version + options → same `PageModel`/plan; real network/page variance is reported, not “reasoned”. |
| P13 | **Autonomy-first** | The default mode is `full`: no human at start, no token prompt, no approval. Handoff is an opt-in fallback (`AUTONOMY.md`). |

### 2.1 Determinism and the LLM boundary (MUST)

- **The server contains no LLM/ML.** No model inference, embeddings, classifiers, remote
  AI calls, or “AI planning” in `pagehand`. The LLM is the external MCP client that
  chooses tools.
- **Every decision inside the server is an explicit algorithm or config:** identity hash,
  form binding, invoke plan, validation, readiness, retry classification, error mapping,
  redaction, routing rules, politeness.
- **`suggested_actions` are rule-derived** from roles/forms/links in the `PageModel`; they
  are never generated by a model and never taken from page text.
- **Deterministic inputs:** versioned extractor (`extractor_version` + sha256), stable
  element hashing, injected `Clock`/`Sleeper`/`IdGenerator`, deterministic ordering.
- **Environment variance is real:** network timing, dynamic pages and A/B tests can change
  the page. The server reports `ready_state`, revisions, `stable`, and warnings; it does
  not “guess”.
- **Tests** use local fixtures, fake clock, fixed locale/timezone and seeded jitter.
- **If AI is ever added** (e.g. a helper module), it is a separate opt-in plugin outside
  `core`, with its own ADR, disabled by default, and never on the trust/action path.

The agent may be an LLM; the browser runtime is a program.

---

## 3. System architecture

```
┌──────────────────────────────────────────────────────────────┐
│ MCP client (agent)                                           │
│  tools: 30 canonical page_* group tools                     │
│  resources: pagehand://…                                     │
└───────────────────────────┬──────────────────────────────────┘
                            │ JSON-RPC (stdio; optional HTTP)
┌───────────────────────────▼──────────────────────────────────┐
│ Interface — MCP server                                       │
│  schemas · annotations · error envelope · progress           │
└───────────────────────────┬──────────────────────────────────┘
┌───────────────────────────▼──────────────────────────────────┐
│ Application — use cases                                      │
│  Session/Tab/Lease · Snapshot · Observe/Watch · Invoke/Act   │
│  Form · Source · Network/Route/HAR · State/Auth · Profile    │
│  Observability/Trace · Capture · Diff · Health              │
└───────────────────────────┬──────────────────────────────────┘
┌───────────────────────────▼──────────────────────────────────┐
│ Domain — pure                                                │
│  PageModel · Element · Form · TextBlock · ActionPlan         │
│  NavigationEpoch · ReadinessPolicy · ErrorMap · TraceEntry   │
│  PageEvent · Revision · Profile/Cookie/Storage · Plan        │
│  element_id() · bind_form() · plan_invoke() · classify()     │
└───────────────────────────┬──────────────────────────────────┘
┌───────────────────────────▼──────────────────────────────────┐
│ Ports                                                        │
│  BrowserDriver · PageEvents · PageExtractor · ProfileStore   │
│  SecretStore · ArtifactStore · TraceStore · Clock · IdGen    │
│  Sleeper · NetworkRecorder · EventBus                        │
└───────────────────────────┬──────────────────────────────────┘
┌───────────────────────────▼──────────────────────────────────┐
│ Adapters                                                     │
│  BrowserSupervisor · PlaywrightDriver · CdpFallback          │
│  InjectedExtractor · SqliteProfileStore · KeyringSecretStore │
│  FsArtifactStore · Recorders · SystemClock                   │
└──────────────────────────────────────────────────────────────┘
```

**Rules:** core never imports Playwright, SQLite, keyring or MCP. Concrete adapters are
constructed only in `composition.py`. One owner per policy (`A39`). Every expected
failure is a named error (`A10`).

### 3.5 Stability contract (SSOT: `STABILITY.md`)

The browser must be usable without agent-side sleeps. This is an architectural invariant,
not a tool detail:

- every read/write passes a **readiness gate** (`body_ready → loaded → network_quiet →
  dom_quiet`) before touching page JS;
- **reads auto-retry** on `EXECUTION_CONTEXT_DESTROYED` / `NAVIGATION_IN_PROGRESS`;
- **writes are never auto-retried after dispatch** (no double submit); a destroyed context
  after dispatch returns `ACTION_OUTCOME_UNKNOWN` with a fresh snapshot;
- every response carries `navigation`, `ready_state`, `http_status`, `duration_ms`,
  `console`/`page_errors` summary and `trace_seq`;
- an empty page is typed (`TEXT_UNAVAILABLE(reason)` / `empty=true`), never a silent
  `TEXT: (empty)` while loading;
- `ref` is snapshot-scoped; `element_id` is stable; stale `ref` → `SNAPSHOT_STALE`;
- every action has a deadline; `page_wait_for` is the only sanctioned wait primitive.

The full state machine, retry matrix, error taxonomy and network/console model live in
[`STABILITY.md`](STABILITY.md). Action payloads live in [`ACTION-DSL.md`](ACTION-DSL.md).
Neither is redefined here.

### 3.6 Capability map (SSOT pointers)

| Capability | SSOT |
|---|---|
| Browser supervisor, warm pool, sessions, tabs, leases, recovery, health, engine/device | [`RUNTIME.md`](RUNTIME.md) |
| Revisions, cache, delta, watch, subscriptions, `page_read(mode=observe)` | [`EVENTS.md`](EVENTS.md) |
| Network records, filters, route/block/fulfill, HAR, WS/SSE | [`NETWORK.md`](NETWORK.md) |
| Profiles, multi-origin, cookies, web storage, IndexedDB, caches, auth handoff, key backends, secrets, merge | [`STATE.md`](STATE.md) |
| Autonomy modes, no-human bootstrap, secret sources, optional handoff | [`AUTONOMY.md`](AUTONOMY.md) |
| Native human handoff console, pause/resume, tokens, timeout | [`HANDOFF.md`](HANDOFF.md) |
| Proxy, client cert, HTTP auth, politeness/429 | [`TRANSPORT.md`](TRANSPORT.md) |
| Trace, video, timeline, failure artifacts, metrics, retention | [`OBSERVABILITY.md`](OBSERVABILITY.md) |
| Screenshots, PDF, downloads, uploads, permissions, dialogs | [`CAPTURE.md`](CAPTURE.md) |
| `page_read(mode=observe/find/outline/ax)`, hints, MCP ergonomics | [`ERGONOMICS.md`](ERGONOMICS.md) |
| Tool exposure, groups, aliases, lazy discovery | [`TOOLSETS.md`](TOOLSETS.md) |
| Schema-driven structured extraction (tables/lists/grids/forms), one-call action+extract | [`EXTRACT.md`](EXTRACT.md) |
| Long tasks: manifest/ledger, foreach/collect/jobs, resume, context budget | [`TASKS.md`](TASKS.md) |
| Package layout, ports/adapters, extractor bundle, code standards, tests | [`CODE-MAP.md`](CODE-MAP.md) |
| Milestones, gates, exit criteria, risks | [`IMPLEMENTATION-PLAN.md`](IMPLEMENTATION-PLAN.md) |

---

## 4. PageModel

### 4.1 Top level

```json
{
  "schema_version": "0.1",
  "session_id": "s_...",
  "snapshot_id": "snap_...",
  "created_at": "2026-11-06T10:00:00Z",
  "url": "https://app.example.com/register",
  "final_url": "https://app.example.com/register",
  "title": "Create account",
  "http_status": 200,
  "redirects": [{"url": "https://app.example.com/join", "status": 302}],
  "viewport": {"width": 1280, "height": 720, "scale": 1},
  "scroll": {"x": 0, "y": 0, "height": 4200},
  "ready_state": "complete",
  "stable": true,
  "navigation": {
    "navigation_id": "nav_7", "from": "https://app.example.com/join",
    "to": "https://app.example.com/register", "status": 200,
    "redirects": [{"url": "https://app.example.com/join", "status": 302}],
    "settled_by": "dom_quiet", "duration_ms": 684
  },
  "frames": [{"id": "f0", "url": "...", "name": "", "status": "ok"}],
  "elements": [],
  "forms": [],
  "text": {"cursor": null, "next_cursor": null, "total_chars": 8123,
           "blocks": [], "unavailable_reason": null},
  "counts": {"elements": 42, "forms": 1, "frames": 2, "shadow_closed": 0},
  "console": {"count": 3, "errors": 0, "warnings": 1},
  "page_errors": [],
  "trace_seq": 41,
  "warnings": [],
  "untrusted": true
}
```

`untrusted: true` is constant and non-negotiable. `schema_version` is contractual
(`A21`). Any breaking change is a major version.

### 4.2 Element

```json
{
  "id": "el_7f3a9c2d1b0e",
  "ref": 3,
  "kind": "submit",
  "role": "button",
  "tag": "button",
  "name": "Create account",
  "text": "Create account",
  "description": null,
  "attributes": {
    "id": "signup-submit", "name": null, "type": "submit",
    "href": null, "value": "Create account", "checked": null,
    "disabled": false, "placeholder": null, "autocomplete": null,
    "testid": "register-submit"
  },
  "state": {
    "visible": true,
    "in_viewport": true,
    "enabled": true,
    "checked": null,
    "selected": null,
    "readonly": false,
    "required": true
  },
  "value": {"present": false, "current": null, "masked": false},
  "constraints": {"required": null, "min_length": null, "max_length": null,
                  "pattern": null, "min": null, "max": null, "step": null,
                  "accept": null, "multiple": null},
  "options": [],
  "bindings": {"form_id": "f_1", "field_name": null, "group_id": null,
               "label_for": null, "controls": []},
  "actions": [
    {"op": "submit", "form_id": "f_1", "label": "submit"},
    {"op": "click"}
  ],
  "target": {"href": null, "action": "/register", "method": "POST",
             "enctype": "application/x-www-form-urlencoded", "download": null},
  "geometry": {"x": 420, "y": 310, "w": 180, "h": 44, "frame_id": "f0"},
  "selector": {"css": "form#signup > button[type=submit]",
               "xpath": "//form[@id='signup']/button",
               "testid": "register-submit"},
  "id_stability": "high",
  "shadow_path": [],
  "frame_id": "f0"
}
```

`attributes` mirrors the raw DOM contract the agent needs to build selectors or reason
about behavior: `id`, `name`, `type`, `href`, `value`, `checked`, `disabled`,
`placeholder`, `autocomplete`, `testid`. It is separate from `name` (accessible name) and
`value` (normalized value + masking). Secrets are masked in `value.current` and never
appear in `attributes.value`.

`ref` is the PNG overlay number for **this snapshot only**; `element_id` is the stable
handle. A stale `ref` → `SNAPSHOT_STALE`; an `element_id` is always re-resolved.

`kind` vocabulary (stable): `link`, `button`, `submit`, `reset`, `input`, `textarea`,
`select`, `checkbox`, `radio`, `range`, `file`, `color`, `date`, `time`, `menuitem`,
`tab`, `option`, `summary`, `contenteditable`, `scrollable`.

`id_stability`: `high` (id / data-testid / name) · `medium` (aria-label / label / href)
· `low` (DOM path). The agent sees the confidence; low ids may change across renders.

### 4.3 Form

```json
{
  "id": "f_1",
  "name": "signup",
  "action": "/register",
  "method": "POST",
  "enctype": "application/x-www-form-urlencoded",
  "fields": [
    {"element_id": "el_a1", "name": "email", "type": "email",
     "required": true, "value": {"present": true, "current": ""},
     "constraints": {"pattern": null, "min_length": 3, "max_length": 254},
     "options": []},
    {"element_id": "el_b2", "name": "password", "type": "password",
     "required": true, "value": {"present": true, "current": null, "masked": true},
     "constraints": {"min_length": 8, "max_length": 128}, "options": []}
  ],
  "submit": ["el_7f3a9c2d1b0e"],
  "reset": [],
  "validation": {"native": true, "novalidate": false}
}
```

Form is built only from real associations: `form` ancestor, `form=` attribute,
`aria-controls`, `label[for]`. No proximity guessing. If an element looks like a submit
button but has no form binding, `bindings.form_id` is `null` and `actions` contains only
`click`; `page_invoke` then refuses with `FORM_NOT_BOUND` instead of guessing.

### 4.4 TextBlock

```json
{
  "id": "tx_9a01",
  "kind": "paragraph",
  "tag": "p",
  "text": "By continuing you agree to the Terms.",
  "frame_id": "f0",
  "element_ids": ["el_c3"],
  "order": 17,
  "duplicate_of": null
}
```

Kinds: `heading` (`level` 1–6), `paragraph`, `list`, `list_item`, `table`, `row`,
`cell`, `quote`, `code`, `label`, `caption`, `link_text`, `form_hint`.

---

## 5. Stable element identity

### 5.1 Algorithm

```
canonical = (
  frame_path,
  shadow_path,
  tag,
  role,
  anchor_kind,          # id | testid | name | aria-label | label | href | placeholder | text | path
  anchor_value,
  occurrence,           # nth element with the same anchor inside the same parent scope
  form_scope            # form id/name or null
)
id = "el_" + sha256(canonical).hexdigest()[:12]
```

Anchor priority:

| Priority | Anchor | Stability |
|---|---|---|
| 1 | `id` (non-generated) | high |
| 2 | `data-testid` / `data-test` | high |
| 3 | `name` (inputs) | high |
| 4 | `aria-label` / `aria-labelledby` text | medium |
| 5 | `label[for]` text | medium |
| 6 | `href` path (links) | medium |
| 7 | `placeholder` | medium |
| 8 | accessible name + role | medium |
| 9 | DOM path (`tag:nth-of-type`) | low |

**Generated-ID rejection:** ids matching React (`:r0:`), Ember (`ember\d+`), random hex
≥8 chars, or UUIDs are ignored as anchors — they re-render.

### 5.2 Invariants

- `id` is unique within a `PageModel`; collision → append `#n` deterministically.
- `ref` is ephemeral and maps `ref -> id` inside one snapshot only.
- `page_act` accepts `ref` only if `snapshot_id` matches the current one; `id` is always
  accepted and re-resolved (with a fresh extraction if needed).
- `id_stability` is exposed; the agent must prefer `high`.
- The server injects `data-pagehand-id` for the current snapshot so actions resolve
  deterministically; the attribute is removed/handled on the next extraction.

### 5.3 Why not CSS/XPath as the public handle

Selectors are brittle and leak implementation. IDs are opaque, stable, safe to log, and
can be recomputed. The full selector is still exposed for debugging and fallback.

---

## 6. Extraction pipeline

```
navigate/wait
  → settle (readyState + optional networkidle + rAF)
  → per frame: inject extractor.js (versioned, hashed)
      → walk composed tree (open shadow roots)
      → collect elements, forms, text blocks
      → assign data-pagehand-id
  → merge AX tree (CDP Accessibility.getFullAXTree) for missing names/roles
  → build PageModel (domain)
  → diff against previous snapshot (ids, hashes)
  → render compact text (optional) + JSON
```

### 6.1 Element discovery

Selector is not a hardcoded tag list; it is a semantic union:

- native interactive: `a[href]`, `button`, `input`, `select`, `textarea`, `summary`,
  `details`, `dialog`, `option`;
- ARIA roles: `button`, `link`, `checkbox`, `radio`, `tab`, `menuitem`, `option`,
  `switch`, `slider`, `spinbutton`, `combobox`, `textbox`, `searchbox`;
- editable: `[contenteditable]`, `[role=textbox]`;
- scroll containers: elements with `overflow: auto|scroll` and `scrollHeight > clientHeight`;
- file inputs and drop zones (`[data-dropzone]`, `input[type=file]`).

Every candidate gets: accessible name, role, type, state, constraints, options,
bindings, actions, geometry, selector, stability.

### 6.2 Accessibility name resolution (ordered)

`aria-labelledby` → `aria-label` → native `<label for>` → wrapping `<label>` →
`alt` → `title` → `placeholder` → `value` (buttons) → visible text → `name`.

### 6.3 Forms

- Build from `form` elements + controls associated by `form=` attribute.
- Field type normalization: `text|email|password|search|tel|url|number|date|time|
  datetime-local|month|week|color|range|file|checkbox|radio|hidden|submit|reset|button`.
- Options for `select`, radio groups, datalists.
- Constraints: `required`, `pattern`, `minlength`, `maxlength`, `min`, `max`, `step`,
  `accept`, `multiple`, `autocomplete`.
- Hidden fields are exposed as fields with `state.visible=false` and
  `value.current` masked/omitted; they are **not** agent-fillable by default.

### 6.4 Text

- Visible text via `innerText`; hidden text via `textContent` only when `include_hidden`.
- Blocks from semantic containers: headings, paragraphs, list items, table cells,
  quotes, code, labels, captions, form hints.
- Normalize whitespace; dedupe exact normalized text; mark `duplicate_of`.
- Reading order: DOM order per frame; frames after main document with `frame_id`.
- Tables keep row/cell structure (`rowspan`/`colspan` noted).
- Images contribute `[image: alt]` only when alt is non-empty.
- `scope`: `main` (main/article) · `visible` · `full`.
- Long blocks split at sentence boundaries into ≤4000-char chunks; ids remain stable.

### 6.5 Frames and shadow DOM

- Frame tree from Playwright; `frame_id` path `f0`, `f0.1`, `f0.1.2`.
- All frames are extracted when the browser can evaluate them; otherwise
  `frame.status = "unavailable"` with a reason. No silent omission.
- Open shadow roots traversed; `shadow_path` recorded. Closed roots counted as
  `shadow_closed` and reported `unavailable`.
- Element ids include frame/shadow path, so no collisions across contexts.

### 6.6 Diff

`page_read(mode=diff, from, to)` compares by element id and text hash:

```json
{"added": ["el_..."], "removed": ["el_..."], "changed": [{"id": "el_...", "fields": ["value"]}],
 "text_added": ["tx_..."], "text_removed": ["tx_..."], "navigation": null}
```

Used to verify that an action had an observable effect (`A34`).

---

## 7. Action and invoke engine

### 7.1 Low-level action

**SSOT:** [`ACTION-DSL.md`](ACTION-DSL.md). Canonical field is `type` (not `op`), with
`wait_for`, `timeout_ms`, and batch options. ARCH does not redefine the action table.

```json
{"type": "click|fill|type|press|select|check|uncheck|hover|scroll|upload|dialog|wait|navigate|back|forward|reload",
 "element_id": "el_...", "ref": 3, "x": 100, "y": 200,
 "value": "...", "values": ["..."], "secret_ref": "...", "secret_handle": "sh_...", "key": "Enter", "url": "...",
 "timeout_ms": 30000,
 "wait_for": "navigation|none|network_idle|mutation|selector=…|text=…|url=…|ms=500"}
```

Rules:

- exactly one target: `element_id` XOR `ref` XOR `x,y`;
- `fill`/`select` accept exactly one of `value`, `secret_ref` (keyring/file) or
  `secret_handle` (ephemeral, origin-bound, memory-only; `STATE.md` §4.2);
- `ref` validity is bound to `snapshot_id`; `element_id` is re-resolved;
- `page_act` is the batch primitive: ordered `actions[]`, `stop_on_navigation=true`,
  `continue_on_error=false`, final snapshot;
- click/submit supports `wait_for:"navigation"` and returns `navigation_observed`,
  `navigation`, and a fresh snapshot (`STABILITY.md` §7);
- actions execute sequentially; navigation or DOM invalidation stops the batch with
  `partial=true`;
- every action is bounded by `timeout_ms` and a global tool deadline;
- native-first: Playwright actions, then CDP Input; `page_eval` is never required for
  click/fill/select/check/press; `upload` is path-jailed; `download` is disabled by
  default;
- writes are never auto-retried after dispatch (`STABILITY.md` §4).

### 7.2 Semantic invoke

```
page_invoke(session_id, element_id, values?, wait?, idempotency_key?, dry_run?)
```

Planner (`domain.invoke.plan`):

1. Resolve element + snapshot; reject if stale coordinates are used.
2. Determine operation:
   - `actions` contains `submit` → `submit(form_id)`;
   - `actions` contains `click` and `target.href` → `navigate(href)`;
   - otherwise `click`.
3. If submit:
   - collect form fields; map `values` by `field_name` or `element_id`;
   - reject unknown keys (`FIELD_UNKNOWN`) unless `allow_extra=true`;
   - validate against constraints (`FORM_INVALID` with per-field errors);
   - refuse hidden/disabled/readonly fields unless explicitly allowed;
   - plan fill order (DOM order), then submit.
4. `dry_run=true` → return plan + validation, execute nothing.
5. Execute: fill (native fill, dispatch `input`/`change`), then submit/click **once**
   (`STABILITY.md` §4.1). No auto-retry after dispatch.
6. Wait policy: default `navigation` for submit/navigate, `mutation` for click; bounded
   by `timeout_ms`. SPA route changes count as navigation via `navigation_id`.
7. Re-snapshot; return result + diff:
   ```json
   {"status":"ok","operation":"submit","filled":["email","password"],
    "navigation":{"navigation_id":"nav_8","from":"...","to":"...","status":200},
    "changed":{...},"snapshot":{...},"warnings":[]}
   ```
8. Idempotency: if `idempotency_key` was seen within the TTL, return the stored outcome
   without re-executing. Only `page_invoke` supports this; low-level `page_act` does not.
9. If the context is destroyed after dispatch, return `ACTION_OUTCOME_UNKNOWN` with a
   fresh snapshot; never press again (`STABILITY.md` §4.1).

**Never:** submit a form with fields the caller did not provide or that are not part of
the form; replay hidden CSRF tokens into separate HTTP calls; infer credentials.

### 7.3 Waits

**SSOT:** `STABILITY.md` §6–§7. `page_wait_for` conditions: `selector`, `text`, `url`,
`network_idle`, `mutation`, `ready`, `ms`. Action `wait_for` values (click and wait only):
`navigation`, `none`, `network_idle`, `mutation`, `selector=…`, `text=…`, `url=…`, `ms=N`.
`networkidle`, `wait_after` and `response=STATUS` are not implemented in M2 and are rejected
by domain validation before any dispatch claim. Invalid values fail before dispatch
(`fail-closed`). The agent never sleeps externally; every wait is server-side and bounded.

### 7.4 Dialogs, downloads, uploads

- Dialogs are queued; `page_dialog(action=accept/dismiss, prompt_text)` resolves; an unanswered
  dialog blocks actions with `DIALOG_PENDING`.
- Downloads blocked by default (`DOWNLOAD_BLOCKED`); enabling requires an explicit
  allowed directory and size cap.
- Uploads only from `upload_roots`; path traversal rejected; size/MIME bounded.

---

## 8. Snapshots, cursors, diffs

- `snapshot_id` is monotonic per session; it changes on every extraction.
- `page_read(mode=snapshot, cursor?, max_elements?, max_chars?, scope?, include_hidden?)` returns a
  bounded chunk + `next_cursor`.
- Cursor is opaque: `{block_index, char_offset, element_index, hash}`; resuming yields
  non-overlapping content. Changing `scope` invalidates the cursor (`CURSOR_INVALID`).
- `truncated` is honest: `false` only when every block/element was returned.
- `page_read(mode=text)` is a compact rendering of the same model; `page_read(mode=snapshot)` is JSON.
- `cached=true` when the DOM revision and scroll are unchanged.
- `page_read(mode=observe)` is the cheap default read; `page_read(mode=snapshot, delta=true,
  since_revision=…)` returns changes only; stale cursor/revision → `CURSOR_INVALID` /
  `REVISION_EXPIRED` (`EVENTS.md`).

---

## 9. MCP surface

### 9.1 Tools

**Canonical surface: 30 tools with `action`/`mode`**, not ~100 top-level tools. Full
schemas/examples: [`TOOLSETS.md`](TOOLSETS.md).

| Tool | `action` / `mode` | Read-only | Notes |
|---|---|---|---|
| `page_session` | open/close/list/checkpoint/recover/resume/touch/pin/pause/reload_state | mixed | lifecycle, auth state |
| `page_nav` | goto/back/forward/reload | no | post-nav page embedded |
| `page_read` | observe/snapshot/text/outline/ax/find/form/catalog/diff/watch/events/unwatch | yes | all reads and event streams |
| `page_act` | `actions[]` | conditional | batch; post-action page |
| `page_invoke` | — | no | semantic fill+submit/click |
| `page_wait_for` | condition | yes | server-side wait |
| `page_extract` | schema/schema_name | yes | typed rows + element links |
| `page_task` | start/status/note/resume/finish/list/cancel | mixed | long-task manifest/ledger |
| `page_foreach` | — | conditional | server-side loop |
| `page_collect` | — | yes | paginated collection |
| `page_job` | start/status/result/cancel/list | mixed | async work |
| `page_reconcile` | — | yes | unknown outcome resolution |
| `page_tabs` | list/open/switch/close/recover | mixed | tabs/popups |
| `page_handoff` | request/attach/status/cancel/events | mixed | native human handoff |
| `page_dialog` | accept/dismiss | no | queued dialog |
| `page_source` | — | yes | HTML/JS/CSS dump |
| `page_net` | list/get/summary/stats/clear/export | mixed | records/filters/HAR/NDJSON |
| `page_route` | add/list/remove/clear | mixed | block/fulfill/redirect |
| `page_ws` | connections/frames/send/close | mixed | WebSocket/SSE streams |
| `page_transport` | status/set_proxy/clear_proxy/set_client_cert/set_basic_auth/clear_basic_auth | mixed | proxy/mTLS/auth |
| `page_capture` | screenshot/pdf/downloads/download_save/download_policy/permissions | mixed | capture |
| `page_profile` | ensure/get/list/clone/reset/delete/export/import/archive/rotate_key | mixed | profiles/state |
| `page_storage` | cookie_* / storage_* / idb_* / cache_* / state_export / state_import / state_prune | mixed | web state |
| `page_secret` | create/list/delete | mixed | ephemeral handles |
| `page_meta` | console/errors/history/timeline/metrics/health | yes | diagnostics |
| `page_trace` | trace_start/trace_stop/video_start/video_stop/artifacts/clear/retention | mixed | trace/video |
| `page_scenario` | record/stop/save/run/list/delete | mixed | optional record/replay |
| `page_schema` | save/get/list/delete | mixed | extraction schema registry |
| `page_eval` | — | conditional | optional, off by default |
| `page_capabilities` | — | yes | enabled groups + help |

**Annotations:** read-only tools set `readOnlyHint=true`; `page_act`, `page_invoke`,
`page_session`, `page_profile` set `destructiveHint=true` when they may mutate remote
state; all page tools set `openWorldHint=true`.

**Tool exposure:** 30 canonical tools with `action`/`mode`;
`PAGEHAND_TOOLSET=core|state|network|capture|trace|scenario|full|custom` controls
registration. `core` is 16 tools (session, nav, read, act, invoke, wait, extract,
task/foreach/collect/job, reconcile, tabs, handoff, meta, capabilities); `state` adds
`page_profile`, `page_storage`, `page_secret` (19 total, `API-M3.md`); `network` adds
`page_net`, `page_route`, `page_ws`, `page_transport` (23 total, `NETWORK.md`). A disabled
tool returns `TOOL_DISABLED{group,hint}`; aliases map to one canonical owner and never
duplicate semantics ([`TOOLSETS.md`](TOOLSETS.md)).

**Tool-description contract:** `page_act` ships runnable examples (login, fill+submit,
select, radio, upload, click-and-wait-navigation) in its MCP description — an
undocumented action tool is a defect (`A13`). `page_read(mode=snapshot)` includes `forms`, `links`,
`query` and `meta` in the model, so `page_read(mode=form)` is the explicit form tool; `page_read(mode=catalog)`
is a derived compact view, never the only way to find forms.

**Every response contract:** `navigation` (id/from/to/status/redirects/ready_state/
duration), `console` summary, `page_errors`, `trace_seq`. No read tool returns a bare
`TEXT: (empty)` while the page is not ready.

**Action response contract:** `page_act`/`page_invoke` embed the post-action `page`
(`ObserveView`), `diff`, `next_actions` and `timings`; one step = one call
([`ACTION-DSL.md`](ACTION-DSL.md) §4, [`ERGONOMICS.md`](ERGONOMICS.md) §1.1).

### 9.2 Resources

- `pagehand://manifest` — identity, version, capabilities.
- `pagehand://sessions/{session_id}/current` — current PageModel (data-only).
- `pagehand://sessions/{session_id}/snapshots/{snapshot_id}` — retained model.
- `pagehand://profiles` — profile metadata (no secrets).
- `pagehand://help/{tool}/{action}` — on-demand runnable examples (≤64 KB).

Resources never execute actions.

### 9.3 Result envelope

```json
{"ok": true, "data": {…}, "meta": {"session_id": "s_…", "snapshot_id": "snap_…",
 "duration_ms": 123, "untrusted": true}}
```

```json
{"ok": false, "error": {"code": "FORM_INVALID", "message": "2 fields invalid",
 "details": {"fields": [{"name": "email", "reason": "pattern"}]}, "retryable": false}}
```

MCP `structuredContent` carries the JSON; a compact text rendering is provided for
models that prefer text. Errors are named and stable (`A10`).

### 9.4 Compact text rendering (example)

```
PAGE https://app.example.com/register  200  "Create account"
VIEWPORT 1280x720  SCROLL 0/0 of 4200  FRAMES f0
FORMS
F1 POST /register
  [el_a1] email     type=email    required  label="Email"
  [el_b2] password  type=password required  label="Password"
  [el_7f3a9c2d1b0e] submit "Create account" -> invoke F1
INTERACTIVE
[el_7f3a9c2d1b0e] button "Create account"  actions=submit,click  stability=high
[el_c3] link "Terms"  href=/terms  actions=navigate  stability=medium
TEXT cursor=null total=8123 truncated=false
h1: Create account
p: Sign up to continue.
...
```

---

## 10. Sessions and profiles

### 10.1 Session lifecycle

```
opening → open → closing → closed
open → idle timeout → suspended → resume → open
open → crash → interrupted
suspended → close → closed
```

- One live session per profile by default (one profile = one workflow); parallel workflows
  use `page_profile(action=clone)` or explicit attach/force (`STATE.md` §1).
- No default hard lifetime. After 30 min idle a session is **suspended** after an atomic
  checkpoint, not closed; the next tool call or `page_session(action=resume)` reattaches.
  A profile is never removed automatically: only explicit `page_profile(action=delete)`
  (or an operator-enabled purge policy) removes it.
- Max 3 concurrent sessions; max 50 profiles.
- `page_session(action=close, save=true)` persists `storage_state`, encrypted.
- Restart marks old sessions `suspended` when a consistent checkpoint exists, otherwise
  `interrupted`; profiles survive.
- `page_profile(action=ensure)` is idempotent by name; `page_profile(action=get, name)`; session open accepts
  `profile_name` or `profile_id`.
- `PROFILE_BUSY` details include the live `session_id` and `attachable:true`;
  `attach=true` returns it, `force=true` closes it explicitly (audited).
- `profile.status` is **derived** from the live session registry (single source of truth);
  DB stores only `created|deleted`. Startup reconciliation repairs stale state.

### 10.2 Encrypted state

- File: `runtime/browser/<profile_id>/storage.bin`.
- AES-256-GCM; 12-byte nonce; AAD = profile id.
- Key: keyring service `pagehand-browser`, username `<profile_id>`, 32 random bytes.
- Payload: Playwright `storage_state` (cookies + localStorage).
- Atomic write (temp + fsync + replace); cap 5 MB before write; no plaintext fallback.
- Delete removes file + key + DB row; refuses while a live session is active
  (`PROFILE_BUSY`); a suspended session must be closed first.

### 10.3 Cookies and storage

- Cookie values are returned by default (agent needs them); logs/audit never contain them.
- Cookie domains are validated against the profile `origins[]`/`cookie_domains[]` and
  policy; public suffixes rejected.
- Storage tools default to the live context while a session is open (`live=true`); explicit
  persisted access (`live=false`) requires `allow_persisted=true`, otherwise
  `PROFILE_BUSY` (`STATE.md` §4.3).
- Session close merges live cookies/storage into the encrypted state.

---

## 11. Security and trust

**Order:** MCP schema → session → snapshot/element → form constraints → action plan →
Playwright → artifact.

- Every page, frame, script, header and console line is **untrusted data**. Text inside
  the page is never executed as instructions.
- Prompt injection is expected: the server never follows commands found in page content;
  tool output is clearly marked `untrusted: true`.
- Secrets: cookies/tokens/passwords are never written to SQLite, logs, audit or evidence
  metadata. Returned page values are sensitive and explicitly marked.
- `page_source` artifacts may contain secrets; they are written with POSIX `0600` / a
  Windows protected DACL (verified) and marked
  sensitive; no automatic evidence.
- Uploads: allowed roots only, size/MIME caps, no shell-out to image converters.
- Downloads: disabled by default; explicit directory + size cap to enable.
- Permissions (camera/mic/geolocation/clipboard/notifications) denied.
- `page_eval` (optional, off by default) runs only in page world; no Node, no filesystem,
  no process.
- Auth handoff pauses the session for OAuth/MFA/CAPTCHA; no credential storage, no MFA/
  CAPTCHA bypass (`STATE.md` §5).
- Native human handoff uses a separate console window with a one-time loopback token; the
  page cannot spoof the return button (`HANDOFF.md`).
- Key backends: keyring / encrypted file / KMS; no plaintext fallback; ephemeral secret
  handles never persist (`STATE.md` §4).
- Persistent context (`user_data_dir`) is plaintext on disk; POSIX `0700` / Windows
  protected DACL (verified), per profile, explicit
  opt-in, never shared (`RUNTIME.md` §4.4).
- Proxy/client-cert/HTTP-auth credentials come from the secret store; TLS verification is
  never disabled (`TRANSPORT.md`).
- Trace/video/HAR/failure bundles are sensitive artifacts (POSIX `0600`/`0700`; Windows
  protected DACL, verified; local only, retention);
  request bodies and storage are excluded by default.
- Network interception rules are explicit, audited, bounded, and never execute JS/shell
  (`NETWORK.md`).
- Extraction schemas are declarative, validated and bounded; no eval/JS; transforms run
  server-side with timeout; sensitive fields are masked/blocked (`EXTRACT.md`).
- Write leases prevent two clients from interleaving mutations (`RUNTIME.md` §5).
- TLS verification always on; no `--no-sandbox`; service workers configurable.
- Navigation policy: `open` (default) or `allowlist`; private-network blocking
  configurable. The browser is for the agent, not for untrusted third parties.
- Audit rows record metadata only: session, action, element id, snapshot id, timing.
- No hidden CSRF/token replay into HTTP; the browser remains the actor.

See `THREAT-MODEL.md` for STRIDE and abuse cases.

---

## 12. Limits and performance

| Item | Default | Hard cap |
|---|---|---|
| profiles | 50 | 200 |
| concurrent sessions | 3 | 10 |
| tabs per session | 8 | 32 |
| origins per profile | 10 | 50 |
| write lease TTL | 30 s | 5 min |
| session idle before suspend | 30 min | config (0 = off) |
| session hard lifetime | off | config (operator only) |
| checkpoint every | 10 actions / 60 s | config |
| handoff timeout | 10 min | 30 min |
| elements per snapshot | 2000 | 20000 |
| text chars per response | 100000 | 500000 |
| JSON bytes per response | 2 MB | 5 MB |
| text block size | 4000 | 8000 |
| badges per PNG | 300 | 1000 |
| PNG size | 5 MB | 10 MB |
| network ring | 2000 | 10000 |
| console ring | 1000 | 5000 |
| body per response | 1 MB | 5 MB |
| upload / download | 10 MB / 20 MB | config |
| action timeout | 30 s | 120 s |
| extraction timeout | 5 s | 15 s |
| snapshot p95 (1k elements) | 500 ms | 1500 ms |
| snapshot p95 (10k elements) | 2000 ms | 5000 ms |
| event ring per tab | 2000 | 10000 |
| route rules per scope | 100 | 500 |
| trace / video | 100 MB / 200 MB | config |
| network durable | 50 MB | 500 MB |
| artifacts retention | 24 h | 7 days |
| state budget/profile | 5 MB | 64 MB |
| archived profile TTL | off (manual purge) | config (operator only) |

**Performance strategy:** single extraction pass per frame; incremental diff via DOM
revision counter; text blocks lazy-rendered; per-session lock; no N+1 frame walks;
streaming JSON not required at these caps.

---

## 13. Errors

**SSOT for retryability and context:** `STABILITY.md` §8. Every error carries
`code`, `message`, `retryable`, `auto_retried`, `attempt`, `retry_after_ms`, `url`,
`final_url`, `ready_state`, `navigation_id`, `snapshot_id`, `duration_ms`.

Navigation/readiness codes (never bucket into `BROWSER_ACTION_FAILED`):
`NAVIGATION_IN_PROGRESS`, `EXECUTION_CONTEXT_DESTROYED`, `PAGE_NOT_READY`,
`TEXT_UNAVAILABLE`, `NAVIGATION_TIMEOUT`, `NAVIGATION_NOT_OBSERVED`,
`ACTION_OUTCOME_UNKNOWN`, `ACTION_TIMEOUT`, `WAIT_TIMEOUT`, `TARGET_MISMATCH`.

Model/action codes: `SNAPSHOT_STALE`, `ELEMENT_NOT_FOUND`, `ELEMENT_AMBIGUOUS`,
`ELEMENT_NOT_ACTIONABLE`, `FRAME_UNAVAILABLE`, `SHADOW_ROOT_CLOSED`, `FORM_INVALID`,
`FIELD_UNKNOWN`, `FIELD_HIDDEN`, `FORM_NOT_BOUND`, `INVOKE_BLOCKED`, `INVOKE_FAILED`,
`EVAL_BLOCKED`, `CURSOR_INVALID`.

Lifecycle/safety codes: `BROWSER_UNAVAILABLE`, `PAGE_NAVIGATION_FAILED`,
`PAGE_SNAPSHOT_FAILED`, `SESSION_NOT_FOUND`, `SESSION_EXPIRED`, `SESSION_BUSY`,
`PROFILE_NOT_FOUND`, `PROFILE_BUSY`, `PROFILE_EXISTS`, `LIMIT_EXCEEDED`, `POLICY_BLOCKED`,
`KEYRING_UNAVAILABLE`, `STATE_CORRUPT`, `STORAGE_TOO_LARGE`, `DOWNLOAD_BLOCKED`,
`UPLOAD_BLOCKED`, `DIALOG_PENDING`.

`SESSION_EXPIRED` is only produced by an operator-configured hard cap; by default no hard
lifetime exists, and idle transitions to `suspended` (resumable), not `expired`.

`BROWSER_ACTION_FAILED` / `ACTION_FAILED` are reserved for unknown adapter failures only.
Every expected error has a production-path test that provokes it (`err-variant-gate`).

---

## 14. Observability

- Structured logs: `session_id`, `snapshot_id`, `action`, `element_id`, `duration_ms`,
  `result`; never values.
- Metrics: snapshot duration, element/text counts, JSON bytes, actions, error codes,
  session count, extraction failures.
- Trace ids per tool call; progress notifications for long snapshots.
- Session action trace ring buffer: `{seq, tool, action, element_id, url_before,
  url_after, status, navigation_id, snapshot_id, duration_ms, result}`; `page_meta(mode=history)`
  reads it; `trace_seq` is returned in every response. No values/secrets.
- Audit: profile create/reset/delete, cookie/storage changes, session open/close, every
  mutating action.

---

## 15. Testing strategy

- **Unit:** identity, form binding, constraints, invoke planner, pagination cursor,
  error mapping, redaction.
- **Integration:** local fixture server (static + SPA + frames + shadow DOM + huge page);
  Playwright adapter; encrypted state round-trip.
- **Contract:** MCP tool schemas and PageModel schema snapshots.
- **Security:** prompt-injection fixture (page text says "ignore instructions"), secret
  redaction, path escape, upload jail.
- **Performance:** 1k/10k elements, 1MB/10MB text, p95 budgets.
- **Property:** identity stability under DOM reorder; cursor non-overlap; form planner
  never submits unknown fields.
- **TDD-LOCK:** frozen plan in `TDD-LOCK-pagehand.md`; each test fails for the right
  reason before implementation.
- **Stability fixtures (`STABILITY.md` §15):** slow AJAX, 303 redirect with late render,
  body-null, SPA `pushState`, CSP-blocked eval, prototype override, crash/reload,
  console/pageerror, network redirects. These are mandatory before M0 exits.
- **Runtime/events/network/state fixtures:** two-tab site, popup, browser kill, lease
  conflict, watch storm, route/block/fulfill, HAR, WebSocket, IndexedDB, CacheStorage,
  auth wall, trace/video, download/upload, engine/device matrix.
- **Ergonomics/extraction:** `page_read(mode=observe)` snapshot, `page_read(mode=find)` grammar, outline/AX,
  hints, scenario drift, table/list/grid schemas, typed coercion, schema registry,
  action+extract.
- **Handoff/transport:** captcha/MFA fixture, native console token, timeout/abort,
  proxy/cert/basic-auth, 429/Retry-After, robots opt-in, checkpoint/merge.

---

## 16. Laws and gates (Mawyxx Prime mapping)

| Area | Laws | Gates |
|---|---|---|
| Layers / ports | A05, A05a, A06, A35 | `import-graph-gate`, `port-surface-gate`, `composition-root-gate` |
| Identity / owners | A08, A39 | `behavior-ssot-gate`, `anti-fork-gate` |
| Errors | A10 | `err-variant-gate`, `no-swallow-gate` |
| Tests | A12, A12a, A24, A27, A28 | `test-taxonomy-gate`, `tdd-lock-gate`, `test-quality-gate`, `mutation-critical` |
| Oracles / AC | A34 | `intent-lock-gate` |
| Coverage | A25 | `coverage-critical-100`, `coverage-rest-90` |
| Bounds | A42 | `param-bounds-gate` |
| Security | A16, A18, A19, A41, A61 | `gitleaks-history`, `no-secrets`, `path-escape-gate`, `upload-safety-gate` |
| Perf | A48, A54, A62 | `perf-budget-gate`, `load-test-gate` |
| Observability | B03 | `error-context-gate`, `metrics-cardinality-gate` |
| Runtime/continuity | A14, A30, B13 | `async-safety-gate`, `live-surface-gate`, runtime tests |
| Events/streams | A14, B03 | `async-safety-gate`, `perf-budget-gate` |
| Network control | A18, A42, A44 | `param-bounds-gate`, `dep-isolation-gate`, `ssrf-gate` |
| State/auth | A19, A41, A42 | `gitleaks-history`, `no-secrets`, `secret-validation-gate` |
| Handoff | A19, A40, A41, A65 | `trust-pipeline-gate`, `channel-secret-gate`, `no-secrets` |
| Transport | A19, A40, A44 | `gitleaks-history`, `secret-validation-gate`, `dep-isolation-gate` |
| Persistence/checkpoint | A19, A20, A63 | `state` tests, `retention-gate`, `pii-inventory-gate` |
| Capture/artifacts | A61, A63 | `upload-safety-gate`, `pii-inventory-gate`, `retention-gate` |
| Contracts | A03, A21 | `api-contract-drift`, `spec-parity-gate` |
| Architecture | B09 | `decision-log-gate` |

`critical_scope` for coverage: identity, form binding, invoke planner, validation,
redaction, encryption, checkpoint/merge, handoff tokens, key backends. These are 100%
line+branch.

---

## 17. Roadmap

**SSOT for sequencing and exits:** [`IMPLEMENTATION-PLAN.md`](IMPLEMENTATION-PLAN.md).

| Phase | Deliverable | Exit |
|---|---|---|
| M0 | runtime + supervisor + sessions/tabs + readiness + `page_read/wait` + **16-tool core** | STABILITY S1–S8; no context-destroyed; no silent empty; AC-043 |
| M1 | stable IDs, attrs, forms, invoke, act DSL, click-and-wait, one-call page | AC-001…AC-007, AC-034…036 |
| M2 | revisions, cache, delta, watch/events, `page_read(mode=observe)`, `page_read(mode=find/outline)`, **task runtime/foreach/collect/job** | AC-008/009/011, AC-040…042; EVENTS/TASKS tests |
| M3 | profiles, multi-origin/SSO, cookies, web storage, **persistent-only IDB**, key backends, checkpoints/barrier, portable state, merge, auth handoff, secret handles | STATE/RUNTIME tests; no plaintext; AC-044 |
| M4 | network records/routes/HAR/WS, proxy/client cert/HTTP auth, politeness/429 | NETWORK/TRANSPORT tests; complete agent view, logs value-free |
| M5 | trace/video/timeline, failure artifacts, screenshot/PDF/downloads/uploads, durable export | OBSERVABILITY/CAPTURE tests |
| M6 | tabs/leases/checkpoint/recovery/engine/device/health | RUNTIME tests |
| M7 | ergonomics/AX/metrics/hints, native human handoff console | ERGONOMICS/HANDOFF tests |
| M8 | hardening/perf/soak/e2e/evidence | FULL exit 0 + evidence |

---

## 18. Open questions

1. Default `include_hidden` for text — `false` (visible) or `true` (full page)? Current:
   `false`, with `scope=full` and `include_hidden=true` opt-in.
2. Should `page_invoke` accept a `confirm` gate for destructive-looking submits? Current:
   expose `risk` hint; enforcement off by default (agent autonomy).
3. Source-map fetching: same-origin only or allowlisted? Current: same-origin + opt-in.
4. `page_eval` — **resolved:** it exists, is optional and off by default; native
   `page_act`/`page_invoke` never depend on it. No second truth.
5. Scenario record/replay is optional (WHEN repeated flow); should it be always available
   or gated by config? Current: available, fails closed on drift.
6. Screenshot auto-evidence: only when `finding_id`/`evidence=true` is supplied.
7. Should text blocks carry `confidence`/boilerplate score? Future, after fixtures.
8. Multi-tenant isolation is explicitly out of scope; revisit only with a control-plane ADR.

---

*End of ARCH.*

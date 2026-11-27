# 02 — Module Map

**Derives:** `CODE-MAP.md` §1–§2 · `A05` · `A05a` · `A39`
**Status:** implementation contract

This file is the per-module contract card. `CODE-MAP.md` owns the package tree; this file
owns what each module may expose and what it must never do. A module without a card is not
ready for implementation.

---

## Module card format

```
### path/module.py
- Owns: one policy or capability slice
- Public: symbols callers may import
- Inputs: DTOs/ports only
- Depends: allowed imports
- Never: forbidden responsibilities
- Tests: TDD-LOCK section/family
- Gates: additional gates
```

## 1. Domain — pure, no I/O

### `domain/model.py`
- Owns: `PageModel`, `Element`, `Form`, `TextField`, `TextBlock`, `Snapshot`, `Frame`, navigation/readiness DTOs.
- Public: dataclasses/value objects; serializers only via `interfaces/mcp`.
- Depends: `domain.errors`, `domain.bounds`.
- Never: DOM access, browser types, JSON schema, time, UUID.
- Tests: TDD-LOCK §1, §4, §10.
- Gates: `coverage-critical-100`, `typecheck`.

### `domain/identity.py`
- Owns: stable `element_id`, anchor ladder, generated-ID rejection, collision suffix, `id_stability`.
- Public: `element_id(desc)`, `stability(desc)`, `canonical_anchor(desc)`.
- Depends: `domain.model`, `domain.errors`.
- Never: DOM access, selectors as public identity, render order.
- Tests: TDD-LOCK §1 (`T-001…T-005`).
- Gates: `behavior-ssot-gate`.

### `domain/forms.py`
- Owns: form binding, field typing, constraints, options, label/aria association.
- Public: `bind_form(...)`, `normalize_field(...)`, `validate_constraints(...)`.
- Depends: `domain.model`, `domain.errors`.
- Never: proximity guessing, Playwright calls.
- Tests: TDD-LOCK §2.

### `domain/invoke.py`
- Owns: semantic invoke planning, field mapping, validation, `dry_run`, idempotency plan.
- Public: `plan(element, form, values, options) -> ActionPlan`.
- Depends: `domain.model`, `domain.forms`, `domain.actions`, `domain.errors`.
- Never: dispatch, retry after dispatch, credential inference.
- Tests: TDD-LOCK §3, §5.

### `domain/extraction.py`
- Owns: extraction schema model, field validation, type coercion, policies, server-side transforms.
- Public: `validate_schema`, `coerce_field`, `apply_transform`, `schema_hash`.
- Depends: `domain.model`, `domain.errors`, `domain.bounds`.
- Never: `eval`, page-side regex, LLM parsing, DOM access.
- Tests: TDD-LOCK §13 (EXTRACT), §4.
- Gates: `param-bounds-gate`, regex timeout test.

### `domain/actions.py`
- Owns: action types, target union, batch semantics, wait policy validation, `ActionPlan`.
- Public: `parse_action`, `validate_batch`, `plan_wait`.
- Depends: `domain.model`, `domain.errors`.
- Never: Playwright/CDP dispatch.
- Tests: TDD-LOCK §5.

### `domain/readiness.py`
- Owns: readiness levels, settle policy, `NavigationEpoch`, retryability classification.
- Public: `evaluate(epoch, policy)`, `is_settled`, `settle_reason`.
- Depends: `domain.model`, `domain.errors`.
- Never: timers, I/O, browser events.
- Tests: TDD-LOCK §12 (STABILITY).
- Gates: `coverage-critical-100`.

### `domain/errors.py`
- Owns: `ErrorCode`, `PageHandError`, `map_exception`, retryability, context fields.
- Public: `map_exception`, `retryable`, `error_envelope`.
- Depends: stdlib only.
- Never: logging, transport formatting, adapter imports.
- Tests: all error-variant tests (`err-variant-gate`).
- Gates: `err-variant-gate`, `no-swallow-gate`.

### `domain/bounds.py`
- Owns: all limits, cursor validation, pagination bounds, truncation decisions.
- Public: `validate(name, value, policy)`, `clamp`, `cursor`.
- Depends: `domain.errors`.
- Never: config/env access, I/O.
- Tests: TDD-LOCK §9, §11.
- Gates: `param-bounds-gate`.

### `domain/redact.py`
- Owns: secret masking for logs/audit/trace/evidence, URL redaction and sensitive-field
  policy for extraction artifacts. Agent-visible network records/bodies are complete and do
  not pass through this owner (`NETWORK.md` §8, ADR 0060).
- Public: `apply`, `redact_url`, `mask_value`, `is_sensitive`.
- Depends: `domain.model`.
- Never: logging, audit, trace sinks; never the `page_net`/`page_ws` result path.
- Tests: TDD-LOCK §7, §13.
- Gates: `no-secrets`, `gitleaks-history`.

### `domain/trace.py`
- Owns: `TraceEntry`, action-journal shape, redaction-safe metadata.
- Public: dataclass + validation.
- Depends: `domain.model`, `domain.redact`.
- Never: storage, sinks, timestamps without `Clock`.
- Tests: TDD-LOCK §7.

### `domain/events.py`
- Owns: `PageEvent`, `PageRevision`, event kinds, composite revision key.
- Public: dataclasses + `revision_key`.
- Depends: `domain.model`.
- Never: event bus, subscriptions, I/O.
- Tests: TDD-LOCK §10, §13.

### `domain/state.py`
- Owns: `Profile`, `CookieRecord`, `StorageRecord`, origin/cookie scope, secret origin check, merge rules.
- Public: `validate_cookie_domain`, `check_secret_origin`, `merge_state`.
- Depends: `domain.model`, `domain.errors`.
- Never: keyring, SQLite, browser storage APIs.
- Tests: TDD-LOCK §13, §14.
- Gates: `coverage-critical-100`.

### `domain/handoff.py`
- Owns: handoff state machine, reasons, terminal transitions, token rules, timeout precedence.
- Public: `HandoffState`, `transition`, `validate_token`, `terminal`.
- Depends: `domain.model`, `domain.errors`.
- Never: console UI, network, I/O.
- Tests: TDD-LOCK §14.
- Gates: `fsm-transition-gate`.

### `domain/route.py`
- Owns: route rule shape, mode (`allow|block|fulfill|redirect|header|delay`), match precedence, bounds.
- Public: `RouteRule`, `matches`, `precedence`, `validate_rule`.
- Depends: `domain.errors`.
- Never: browser I/O, rule persistence, secret access.
- Tests: TDD-LOCK T-221…T-228.
- Gates: `coverage-critical-100`, `ssrf-gate`.

### `domain/stream.py`
- Owns: WebSocket/SSE stream metadata, frame shape, direction/opcode, drop accounting.
- Public: `StreamRecord`, `Frame`, `bounded_frames`.
- Depends: `domain.errors`.
- Never: socket I/O, payload logging, secret store.
- Tests: TDD-LOCK T-226.
- Gates: `coverage-critical-100`.

### `domain/transport.py`
- Owns: proxy/cert/HTTP-auth policy, per-origin politeness, 429 classification, robots policy.
- Public: `policy_for`, `classify_response`, `retry_after`.
- Depends: `domain.errors`.
- Never: network I/O, secret store.
- Tests: TDD-LOCK §13 (TRANSPORT).

### `domain/task.py`
- Owns: task manifest, ledger, cursor, per-item idempotency, item status.
- Public: `TaskManifest`, `Ledger`, `next_item`, `record_item`.
- Depends: `domain.model`, `domain.errors`.
- Never: page I/O, task runtime, jobs.
- Tests: TDD-LOCK §15.
- Gates: `fsm-transition-gate`.

### `domain/job.py`
- Owns: job state, progress, cancellation semantics, result metadata.
- Public: `JobRecord`, `transition`, `progress`.
- Depends: `domain.errors`.
- Never: scheduler, I/O, task execution.
- Tests: TDD-LOCK §15.

## 2. Application — orchestration

| Module | Owns | Public | Depends | Never | Tests |
|---|---|---|---|---|---|
| `application/session.py` | session/tab/lease lifecycle, registry, idle suspension | `SessionUseCase` | domain, ports | browser launch, HTML parsing | §13–14 |
| `application/snapshot.py` | read model, cache, delta, observe | `SnapshotUseCase` | domain, ports | raw DOM selectors | §4, §10 |
| `application/action.py` | batch/invoke execution, waits, idempotency | `ActionUseCase` | domain, ports | raw DOM selectors, retry after dispatch | §5, §12 |
| `application/navigation.py` | navigation supervisor orchestration | `NavigateUseCase` | domain, ports | page JS | §12 |
| `application/network.py` | record journal, filters, bodies | `NetworkUseCase` | domain, ports | page JS | §13 |
| `application/network_export.py` | HAR/NDJSON writer, `0600`, path jail; bypasses extraction redaction | `NetworkExport` | domain, ports | extraction redactor | §13 |
| `application/routes.py` | route rules add/list/remove/clear, precedence, audit | `RouteUseCase` | domain, ports | page JS, secret access | §13 |
| `application/streams.py` | WS/SSE connections, frames, send/close, backpressure | `StreamUseCase` | domain, ports | HTTP records, auth injection | §13 |
| `application/state.py` | cookies/storage/IDB/auth/merge/checkpoint | `StateUseCase` | domain, ports | crypto primitives, SQL | §13–14 |
| `application/extract.py` | schema registry, extraction, action+extract | `ExtractUseCase` | domain, ports | page JS | §13 |
| `application/handoff.py` | `HandoffCoordinator`, pause/resume, console bridge | `HandoffUseCase` | domain, ports | page logic, UI rendering | §14 |
| `application/transport.py` | proxy/cert/auth/politeness orchestration | `TransportUseCase` | domain, ports | page logic | §13 |
| `application/task.py` | task/foreach/collect, ledger, resume | `TaskUseCase` | domain, ports | page I/O | §15 |
| `application/job.py` | async jobs, progress, cancel | `JobUseCase` | domain, ports | task execution | §15 |
| `application/reconcile.py` | dispatch outcome classification | `ReconcileUseCase` | domain, ports | re-dispatch | §15 |
| `application/observability.py` | trace/video/timeline/failure artifacts | `ObservabilityUseCase` | domain, ports | metrics labels | §13 |
| `application/capture.py` | screenshot/PDF/downloads/uploads/permissions | `CaptureUseCase` | domain, ports | page logic | §13 |
| `application/health.py` | health/metrics view | `HealthUseCase` | domain, ports | process control | §13 |
| `application/audit.py` | metadata-only audit | `AuditUseCase` | domain, ports | values/secrets | §7 |
| `application/timeouts.py` | deadlines, retry budget, cancellation | `Timeouts` | domain, ports | policy duplication | §12 |
| `application/cancel.py` | cancellation token | `CancelToken` | stdlib | I/O | §12 |
| `application/artifacts.py` | retention, path jail | `ArtifactUseCase` | domain, ports | rendering | §13 |

All application modules:

- accept port types, never concrete adapters;
- return domain DTOs + `PageHandError`;
- call `bounds.validate` at the boundary;
- call `redact.apply` before any log/audit/evidence/extraction-artifact sink; network
  exports use `application/network_export.py` and stay complete (ADR 0060);
- never read `os.environ` directly.

## 3. Ports

`ports/browser.py` — `BrowserDriver`, `PageEvents`.
`ports/extractor.py` — `PageExtractor`.
`ports/profiles.py` — `ProfileStore`.
`ports/secrets.py` — `SecretStore`.
`ports/artifacts.py` — `ArtifactStore`.
`ports/trace.py` — `TraceStore`.
`ports/handoff.py` — `HandoffConsole`.
`ports/transport.py` — `TransportProvider`.
`ports/network.py` — `NetworkRecorder`.
`ports/events.py` — `EventBus`.
`ports/clock.py` — `Clock`, `Sleeper`.
`ports/ids.py` — `IdGenerator`.

Every port has a Fake in `tests/fakes/` and a card in `03-PORTS.md`.

## 4. Adapters

| Adapter | Implements | Mechanism |
|---|---|---|
| `adapters/playwright/driver.py` | `BrowserDriver` | Playwright browser/context/page, native actions |
| `adapters/playwright/cdp.py` | CDP fallback | Input, AX, DOMSnapshot |
| `adapters/playwright/recorder.py` | `PageEvents`, `NetworkRecorder` | event/console/network rings |
| `adapters/extractor/js.py` | `PageExtractor` | injects versioned bundle |
| `adapters/extractor/schema.py` | extraction query plan | CSS + typed transforms |
| `adapters/extractor/bundle/` | JS/TS extractor | versioned, hashed |
| `adapters/sqlite/profiles.py` | `ProfileStore` | SQLite |
| `adapters/sqlite/audit.py` | audit sink | SQLite |
| `adapters/keyring/secrets.py` | `SecretStore` | keyring / encrypted_file |
| `adapters/fs/artifacts.py` | `ArtifactStore` | path-jailed `0600` |
| `adapters/fs/trace.py` | `TraceStore` | trace/video/HAR |
| `adapters/handoff/console.py` | `HandoffConsole` | loopback console bridge |
| `adapters/handoff/tokens.py` | token rules | one-time tokens |
| `adapters/transport/proxy.py` | `TransportProvider` | proxy |
| `adapters/transport/certs.py` | `TransportProvider` | client certs |
| `adapters/transport/http_auth.py` | `TransportProvider` | Basic/NTLM |
| `adapters/system/clock.py` | `Clock`, `Sleeper` | system time |
| `adapters/system/ids.py` | `IdGenerator` | IDs |

Adapters never import `application` or `interfaces`.

## 5. Interfaces and composition

| Module | Owns | Never |
|---|---|---|
| `interfaces/mcp/server.py` | stdio lifecycle, tool registration | page logic |
| `interfaces/mcp/tools.py` | 30 grouped tools, action/mode dispatch | direct adapters |
| `interfaces/mcp/schemas.py` | strict JSON schemas | business rules |
| `interfaces/mcp/resources.py` | `pagehand://` resources/subscriptions | actions |
| `interfaces/mcp/render.py` | REMOVED (dead code; no live renderer) | secrets |
| `composition.py` | wiring, lifecycle, fakes for tests | policy |
| `config.py` | typed config, validation | secrets output |
| `application/__init__.py` etc. | package markers | logic |

## 6. Rule of first implementation

At M0 only these modules exist:

```
domain/model.py · identity.py · errors.py · bounds.py · readiness.py · redact.py
ports/browser.py · clock.py · ids.py
application/session.py · snapshot.py · navigation.py
adapters/playwright/driver.py
adapters/system/clock.py · ids.py
interfaces/mcp/server.py · tools.py · schemas.py
composition.py · config.py
```

Add modules only when the owning test requires them. No “future” module without a locked
test and a port call.

---

*End of 02-MODULE-MAP.*

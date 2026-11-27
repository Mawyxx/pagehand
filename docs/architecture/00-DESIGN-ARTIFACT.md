# 00 — Architecture Design Artifact

**Derives:** Mawyxx Prime §1.3 · `A07` Design-first · `A33` Blast radius
**Status:** frozen for M0–M8
**Task id:** `pagehand-core`

This is the architecture-level Design Artifact. It records the decisions needed to write
code; behavior, limits and acceptance criteria remain in `docs/ARCH-pagehand.md`.

---

```yaml
tier: PRIME+
adoption_mode: greenfield
stack:
  language: Python 3.12
  browser: Playwright 1.61 + CDP fallback
  mcp: MCP Python SDK
  storage: SQLite + encrypted state files
  crypto: AES-256-GCM, keyring / encrypted_file
  companion: Rust + Tauri 2
  tooling: ruff · mypy --strict · pytest

triggers:
  - untrusted page content
  - session/token/cookie handling
  - form submission with user data
  - file upload/download
  - multi-step stateful actions
  - agent autonomy (remote side effects)

default_secure:
  1_untrusted_input: "yes — page, frame, script, header, console line"
  2_principal_session_token: "yes — cookies, bearer, storage_state, leases"
  3_resource_id_multi_user: "N/A(no multi-tenant); session/profile boundary"
  4_client_body_patch_privileged_fields: "yes — forms, POST/PUT, hidden fields"
  5_secret_cookie_ci_html_path_upload: "yes — cookies, uploads, served HTML"

capability_slices:
  - session
  - page-model
  - extract
  - structured
  - tasks
  - forms
  - invoke
  - act
  - runtime
  - events
  - source
  - network
  - state
  - auth
  - handoff
  - transport
  - observability
  - capture
  - ergonomics
  - artifacts

package_form: feature_slices_in_one_package
package_rule: >
  One Python package `pagehand` with feature slices. `domain/` is the pure core;
  `application/` orchestrates; `ports/` declares contracts; `adapters/` implements I/O;
  `interfaces/mcp/` is the only inbound transport; `composition.py` is the only wiring root.

files_to_touch:
  - pyproject.toml
  - src/pagehand/__init__.py
  - src/pagehand/composition.py
  - src/pagehand/config.py
  - src/pagehand/domain/*.py
  - src/pagehand/application/*.py
  - src/pagehand/ports/*.py
  - src/pagehand/adapters/playwright/*.py
  - src/pagehand/adapters/extractor/*.py
  - src/pagehand/adapters/extractor/bundle/**
  - src/pagehand/adapters/handoff/*.py
  - src/pagehand/adapters/transport/*.py
  - src/pagehand/adapters/sqlite/*.py
  - src/pagehand/adapters/keyring/*.py
  - src/pagehand/adapters/fs/*.py
  - src/pagehand/adapters/system/*.py
  - src/pagehand/interfaces/mcp/*.py
  - companion/src-tauri/**
  - companion/ui/**
  - tests/unit/**
  - tests/integration/**
  - tests/contract/**
  - tests/security/**
  - tests/perf/**
  - tests/e2e/**
  - tests/fixtures/**

new_operations:
  - page_session
  - page_nav
  - page_read
  - page_act
  - page_invoke
  - page_wait_for
  - page_extract
  - page_task
  - page_foreach
  - page_collect
  - page_job
  - page_reconcile
  - page_tabs
  - page_handoff
  - page_dialog
  - page_source
  - page_net
  - page_route
  - page_ws
  - page_transport
  - page_capture
  - page_profile
  - page_storage
  - page_secret
  - page_meta
  - page_trace
  - page_scenario
  - page_schema
  - page_eval
  - page_capabilities

new_error_variants: see ARCH-pagehand.md §1 `new_error_variants`
acceptance_criteria: see ARCH-pagehand.md AC-001…AC-047
blast_radius:
  capabilities: [runtime, session, tabs, page-model, extract, forms, invoke, act, events,
                 source, network, state, auth, handoff, transport, observability, capture,
                 ergonomics, profiles]
  expected_files: ["src/pagehand/**", "companion/**", "tests/**", "docs/**"]

test_matrix: docs/TDD-LOCK-pagehand.md
arch: docs/ARCH-pagehand.md · docs/architecture/**
security: docs/THREAT-MODEL.md
perf_lock: docs/TDD-LOCK-pagehand.md §9
```

## Contract surface map

```yaml
outbound_ports:
  - BrowserDriver
  - PageEvents
  - PageExtractor
  - ProfileStore
  - SecretStore
  - ArtifactStore
  - TraceStore
  - HandoffConsole
  - TransportProvider
  - NetworkRecorder
  - EventBus
  - Clock
  - Sleeper
  - IdGenerator
inbound_ports:
  - McpTools
dto_acl:
  - PageModel
  - Element
  - Form
  - ActionPlan
  - SnapshotCursor
  - PageRevision
  - PageEvent
  - Profile
  - CookieRecord
  - StorageRecord
  - TaskManifest
  - JobRecord
  - HandoffRequest
  - HandoffResult
api_contracts:
  - MCP tool input/output schemas
  - PageModel schema_version 0.1
  - scenario schema_version 0.1
  - extraction schema_version 0.1
events:
  - navigation
  - dom_mutation
  - console
  - page_error
  - request
  - response
  - dialog
  - download
  - crash
  - auth_completed
  - handoff_requested
  - handoff_returned
  - handoff_timeout
composition_root:
  - src/pagehand/composition.py
```

## Behavior owners

| id | owner symbol | callers |
|---|---|---|
| `element_identity` | `pagehand.domain.identity.element_id` | extractor, act, invoke |
| `form_binding` | `pagehand.domain.forms.bind_form` | extractor, invoke |
| `invoke_plan` | `pagehand.domain.invoke.plan` | invoke use case |
| `readiness` | `pagehand.domain.readiness.evaluate` | navigation, snapshot, action |
| `error_mapping` | `pagehand.domain.errors.map_exception` | all use cases |
| `bounds` | `pagehand.domain.bounds.validate` | all inbound tools |
| `redaction` | `pagehand.domain.redact.apply` | logs, audit, trace, render |
| `timeouts` | `pagehand.application.timeouts.apply` | all actions |
| `cancellation` | `pagehand.application.cancel.token` | all tools |
| `audit` | `pagehand.application.audit.record` | all mutating tools |
| `retention` | `pagehand.application.artifacts.retention` | trace/video/HAR |
| `handoff_pause` | `pagehand.application.handoff.HandoffCoordinator` | session pause/resume |
| `task_ledger` | `pagehand.application.task.ledger` | task/foreach/collect |
| `idempotency` | `pagehand.application.action.idempotency` | invoke/task items |
| `merge` | `pagehand.application.state.merge` | checkpoint/close |
| `secret_scope` | `pagehand.domain.state.check_secret_origin` | fill/select |
| `extract_transforms` | `pagehand.domain.extraction.apply_transform` | page_extract |

## Test taxonomy map

```yaml
unit: APPLIED
integration: APPLIED
contract: APPLIED
negative: APPLIED
access_control: APPLIED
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
```

## Secure continuum map

```yaml
surfaces: [page content, scripts, forms, cookies, web storage, IndexedDB, caches,
           uploads, downloads, browser process, trace, video, HAR, session manifests,
           local artifacts, handoff console, proxy]
threat_channels: [prompt injection, stored XSS in artifacts, secret leakage in logs/trace,
                  path escape, SSRF via navigation, auth handoff abuse, network mock
                  tampering, handoff UI spoofing, proxy credential leak]
header_policy: "N/A(no server HTTP surface; stdio MCP)"
cors_csrf: "N/A(no browser-facing service)"
ci_permissions_owner: "least privilege; deploy secrets only on protected refs; actions pinned by SHA"
authz_owner: "session_id boundary + profile scope; no multi-tenant"
```

## Trust pipeline map

```yaml
ops: [page_invoke, page_act, page_source, page_route(action=add),
      page_profile(action=delete), page_session(action=resume)]
order: "schema -> session -> snapshot/element -> form constraints -> action plan -> Playwright -> artifact"
idor_cases: "N/A(multi-tenant absent); session_id is unguessable and process-local"
privileged_fields_stripped: "no page field is client-privileged; invoke accepts only fields declared by the form"
session_model: "one live session per profile; no default hard lifetime; idle suspends; profiles persist until explicit delete; max 3 sessions"
```

## Cross-cutting map

```yaml
bounds: pagehand.domain.bounds.validate
redaction: pagehand.domain.redact.apply
audit: pagehand.application.audit.record
timeouts: pagehand.application.timeouts.apply
concurrency: per-session write lease + per-tab lock
cancellation: pagehand.application.cancel.token
retention: pagehand.application.artifacts.retention
```

## Aspect registry

| id | concern | owner | kind | order | scope | evidence |
|---|---|---|---|---|---|---|
| `asp_bounds` | bounds | `bounds.validate` | inbound | 10 | all_tools | `test_bounds_*` |
| `asp_redact` | redaction | `redact.apply` | outbound | 20 | logs_audit | `test_no_secret_in_logs` |
| `asp_audit` | audit | `audit.record` | outbound | 30 | mutating_tools | `test_audit_metadata_only` |
| `asp_timeout` | timeouts | `timeouts.apply` | inbound | 40 | all_actions | `test_timeout_maps` |
| `asp_cancel` | cancellation | `cancel.token` | inbound | 45 | all_tools | `test_cancel_batch` |
| `asp_retention` | retention | `artifacts.retention` | outbound | 50 | trace_video_har | `test_retention` |

---

*End of 00-DESIGN-ARTIFACT.*

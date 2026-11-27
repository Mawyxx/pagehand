# CODE MAP — package layout, ownership, standards

**Status:** design · **Tier:** PRIME+ · **SSOT for:** package/module layout, ports and
adapters, extractor bundle, dependency rules, test layout, packaging, bb-stack reuse map.

`ARCH-pagehand.md` owns the conceptual architecture; this file owns the concrete code shape
so the design can be implemented without re-deciding structure.

**Runtime choice:** Python core + Rust/Tauri companion (`ADR-0023`). No full Rust rewrite:
Playwright maturity and iteration speed dominate; Rust is used where native packaging/OS
integration matters.

---

## 1. Package tree

```text
pagehand/
  pyproject.toml
  README.md
  docs/                         # SSOT design (this folder)
  src/pagehand/
    __init__.py
    composition.py              # composition root; only place concrete adapters are wired
    config.py                   # typed config, defaults, validation
    domain/
      __init__.py
      model.py                  # PageModel, Element, Form, TextBlock, Snapshot
      identity.py               # element_id(), stability, anchor ladder
      forms.py                  # bind_form(), field typing, constraints
      invoke.py                 # plan_invoke(), validation
      extraction.py             # ExtractionSchema, fields, types, policies (pure)
      actions.py                # Action, ActionPlan, batch semantics (pure)
      readiness.py              # ReadinessPolicy, NavigationEpoch, settle rules
      errors.py                 # typed errors, ErrorMap, retryability
      bounds.py                 # limits, cursor, pagination
      redact.py                 # masking/redaction rules
      trace.py                  # TraceEntry (pure)
      events.py                 # PageEvent, revision types
      state.py                  # Profile, Cookie, StorageRecord (pure)
      handoff.py                # Handoff state machine, reasons, tokens (pure)
      transport.py              # Proxy/cert/auth/politeness policy (pure)
      route.py                  # route rule shape, match precedence, bounds (pure)
      stream.py                 # WS/SSE metadata, frames, drop accounting (pure)
      task.py                   # Task, ledger, cursor, item policy (pure)
      job.py                    # Job state, progress, cancellation (pure)
    application/
      __init__.py
      session.py                # open/close/recover, tabs, leases
      snapshot.py               # read model, cache, delta, observe
      action.py                 # execute batch, invoke, wait
      navigation.py             # supervisor orchestration
      network.py                # record journal, filters, bodies
      network_export.py         # complete HAR/NDJSON writer, private leaf, no extraction redaction
      routes.py                 # route rules add/list/remove/clear
      streams.py                # WS/SSE connections, frames, send/close
      state.py                  # cookies/storage/idb/auth handoff/merge/checkpoint
      extract.py                # schema registry, extraction use case, action+extract
      handoff.py                # HandoffCoordinator, pause/resume, console
      transport.py              # proxy/cert/auth/politeness orchestration
      task.py                   # page_task/foreach/collect, ledger, resume
      job.py                    # page_job async start/status/result/cancel
      reconcile.py              # dispatch outcome classification
      observability.py          # trace/video/timeline/failure artifacts
      capture.py                # screenshot/PDF/downloads/uploads
      health.py                 # health/metrics
      audit.py                  # metadata-only audit
      timeouts.py               # deadline + retry budget
      cancel.py                 # cancellation token
      artifacts.py              # retention + path jail
    ports/
      __init__.py
      browser.py                # BrowserDriver, PageEvents
      extractor.py              # PageExtractor
      profiles.py               # ProfileStore
      secrets.py                # SecretStore
      artifacts.py              # ArtifactStore
      trace.py                  # TraceStore
      handoff.py                # HandoffConsole
      transport.py              # TransportProvider
      network.py                # NetworkRecorder
      events.py                 # EventBus
      clock.py                  # Clock, Sleeper
      ids.py                    # IdGenerator
    adapters/
      __init__.py
      playwright/
        driver.py               # browser/context/page, events, native actions
        cdp.py                  # CDP fallback, AX tree, DOMSnapshot
        recorder.py             # network/console recorders
      extractor/
        __init__.py
        js.py                   # injects versioned bundle, maps result
        schema.py               # declarative schema → in-page query plan, typed transforms
        bundle/                 # extractor source + build output + manifest
      handoff/
        console.py              # native console bridge (loopback WS/HTTP)
        tokens.py               # one-time handoff/resume tokens
      transport/
        proxy.py
        certs.py
        http_auth.py
      sqlite/
        profiles.py
        audit.py
        migrations/
      keyring/
        secrets.py
      fs/
        artifacts.py
        trace.py
      system/
        clock.py
        ids.py
    interfaces/
      mcp/
        server.py               # stdio server, lifecycle
        tools.py                # grouped tool entry points
        schemas.py              # JSON schemas, validation
        resources.py            # pagehand:// resources, subscriptions
        # render.py removed in M2-FIX4 (dead code)
  tests/
    conftest.py
    unit/
    integration/
    contract/
    security/
    perf/
    e2e/
    fakes/                      # port doubles
    fixtures/                   # local sites: static, SPA, frames, shadow, CSP, AJAX
  companion/                    # PageHand Console (native handoff UI)
    src-tauri/                  # Tauri 2 shell, tray, always-on-top, deep link
    ui/                         # reason/instructions/checklist/button
    README.md
```

---

## 2. Ownership

| Module | Owns | Never does |
|---|---|---|
| `domain/identity.py` | stable element ids | DOM access |
| `domain/forms.py` | form/field model, binding | Playwright calls |
| `domain/invoke.py` | invoke plan + validation | dispatch |
| `domain/extraction.py` | schema model/validation/types/policies | DOM access |
| `application/extract.py` | schema registry, extraction, action+extract | page JS |
| `domain/readiness.py` | readiness policy, epoch rules | timers/IO |
| `domain/errors.py` | error mapping, retryability | transport formatting |
| `application/session.py` | sessions/tabs/leases | HTML parsing |
| `application/snapshot.py` | read model, cache, delta | browser launch |
| `application/action.py` | batch/invoke execution | raw DOM selectors |
| `application/network.py` | record journal, filters, bodies | page JS |
| `application/network_export.py` | complete HAR/NDJSON, security facts from the sink, bypasses extraction redaction | extraction redactor, upload |
| `application/routes.py` | route rules, precedence, audit | page JS, secrets |
| `application/streams.py` | WS/SSE connections, frames, send/close | HTTP records, auth injection |
| `application/state.py` | profiles/cookies/storage/auth/merge/checkpoint | encryption primitives |
| `application/handoff.py` | handoff state machine, pause/resume, tokens | page logic |
| `application/transport.py` | proxy/cert/auth/politeness | page logic |
| `application/task.py` | task/foreach/collect, ledger, resume | page logic |
| `application/job.py` | async jobs, progress, cancel | page logic |
| `application/reconcile.py` | dispatch outcome classification | re-dispatch |
| `application/observability.py` | trace/video/timeline | metrics labels |
| `application/capture.py` | screenshot/PDF/downloads/uploads | page logic |
| `application/timeouts.py` | deadline + retry budget | policy duplication |
| `application/cancel.py` | cancellation token | I/O |
| `application/artifacts.py` | retention + path jail | rendering |
| `adapters/playwright/*` | Playwright/CDP | business rules |
| `adapters/handoff/*` | loopback console bridge, one-time tokens | page logic |
| `interfaces/mcp/*` | schemas, tools, resources | page logic |

One owner per policy (`A39`). Copies are defects.

---

## 3. Dependency rules

```
interfaces → application → domain
                   ↓
                 ports
                   ↑
               adapters → composition
```

- `domain` imports only stdlib + domain.
- `application` imports domain + ports; never adapters.
- `adapters` implement ports; never import interfaces.
- `composition.py` is the only place that constructs adapters.
- No cycles; no deep imports across feature slices (`A05`, `A32`, `import-graph-gate`).

---

## 4. Extractor bundle

- Source: `src/pagehand/adapters/extractor/bundle/src/extractor.ts` (or `.js`).
- Build: `bundle/dist/extractor@<version>.js` + `manifest.json` with sha256.
- Injection: one `add_init_script` per context (history hooks, MutationObserver) + one
  `page.evaluate(bundle, options)` per snapshot.
- The bundle is **not** a Python string blob; it is versioned, hashed and tested.
- The snapshot records `extractor_version` and `extractor_sha256`.
- The bundle must be idempotent: no duplicate `data-pagehand-id`; cleans stale attributes.
- No network, no storage writes, no eval of page content; pure read + attribute marking.

---

## 5. Ports

| Port | Methods (minimal) |
|---|---|
| `BrowserDriver` | launch/close, new_context, new_page, goto, action, evaluate, screenshot, pdf, trace, video |
| `PageEvents` | on_navigation/dom/console/error/request/response/dialog/download/crash |
| `PageExtractor` | extract(tab, options) → raw model; ax(tab); extract_schema(tab, schema) |
| `ProfileStore` | ensure/get/list/clone/reset/delete, manifest |
| `SecretStore` | get/put/delete; keyring / encrypted_file / kms / dev |
| `ArtifactStore` | write/read/list/delete; path jail; POSIX `0600` / Windows protected DACL (verified) |
| `TraceStore` | trace/video/timeline/failure bundles |
| `NetworkRecorder` | request/response/WS/SSE ring, filters, HAR |
| `EventBus` | navigation/dom/console/network/dialog/download/crash events |
| `HandoffConsole` | native console bridge, one-time tokens, loopback |
| `TransportProvider` | proxy/cert/HTTP auth/politeness |
| `Clock` | now, monotonic |
| `Sleeper` | sleep (fake in tests) |
| `IdGenerator` | session/tab/snapshot/request/watch/scenario ids |

Ports carry domain types, never Playwright types (`A06`, `A35`).

---

## 6. Code standards

- Python 3.12, `ruff`, `mypy --strict`, `pytest`.
- File ≤120 lines SHOULD; >200 decompose; >300 block (`A11`).
- Function ≤40 lines; cyclomatic ≤10.
- No `Any` in domain signatures; typed DTOs at boundaries.
- Named errors; no bare `except`; no swallow (`A10`).
- No `time.time()`/`uuid4()` in domain; inject `Clock`/`IdGenerator` (`A15`).
- No Playwright import outside `adapters/playwright`.
- No SQL outside `adapters/sqlite`.
- No keyring import outside `adapters/keyring`.
- **No LLM/ML SDK, model inference, embeddings, or remote AI calls anywhere in
  `src/pagehand`.** The LLM is the MCP client; the server is deterministic code.
- No `random`/`secrets` in domain; injected ids; jitter is seeded/configurable and never
  used for policy decisions.
- Extractor version + sha256 recorded in every snapshot.
- Every JS bundle has a hash and a test.
- Public functions have docstrings with Why, not restating the name.

---

## 7. Test layout

| Folder | Scope | Gate |
|---|---|---|
| `tests/unit` | identity, forms, invoke, readiness, errors, bounds | coverage-critical-100 |
| `tests/integration` | Playwright adapter, fixtures, navigation, events, network | integration |
| `tests/contract` | MCP schemas, PageModel schema, tool descriptions | contract |
| `tests/security` | prompt injection, redaction, state tamper, path/upload | security |
| `tests/perf` | snapshot p95, watch overhead, memory | perf-budget |
| `tests/e2e` | local site flows: login, register, AJAX, frames, CSP | e2e |

Fixtures are local, deterministic, no external network. A fake `Clock`/`Sleeper` is used
for timeouts and idle sweeps.

---

## 8. Packaging and ops

- `pyproject.toml` with `pagehand-mcp = pagehand.interfaces.mcp.server:main`.
- Install: `pipx install pagehand` or `uvx pagehand`.
- Browser install helper: `pagehand install --engine chromium`.
- Native console: `pagehand-console` (Tauri 2) packaged per OS; `pagehand console` opens it.
- Headless fallback: `pagehand handoff serve` exposes a loopback URL with a one-time token.
- Docker image: non-root, Chromium, no sandbox flag disabled; handoff remote via VNC/tunnel only.
- CI: lint → typecheck → unit → integration → contract → security → coverage → perf smoke;
  identical command local/CI (`A22`).
- Health endpoint/CLI: `pagehand health`.

---

## 9. bb-stack reuse map (if migrating)

| bb-stack | PageHand |
|---|---|
| `features/browser/adapters.py` `_TEXT_JS` | `adapters/extractor/bundle` |
| `features/browser/usecases.py` | `application/{session,snapshot,action}.py` |
| `domain.py ElementRef` | `domain/model.py Element` + `identity.py` |
| `interfaces/mcp/tools.py browser_*` | `interfaces/mcp/tools.py` grouped tools |
| `PlaywrightDriver` | `adapters/playwright/driver.py` |
| `profiles.py` / `crypto.py` | `application/state.py` + adapters |
| `browser_fetch` | deleted (text model only) |

Migration is strangler: add new tools behind the same MCP server, keep old names as
aliases only where contract-compatible; no `BB_BROWSER_PRO` flag.

---

## 10. Gates

`import-graph-gate` · `port-surface-gate` · `composition-root-gate` · `live-surface-gate` ·
`behavior-ssot-gate` · `file-size-guard` · `cyclomatic-gate` · `dead-code-gate` ·
`typecheck` · `lint` · `test-taxonomy-gate` · `tdd-lock-gate` ·
`coverage-critical-100` · `coverage-rest-90` · `err-variant-gate` · `no-swallow-gate` ·
`param-bounds-gate` · `gitleaks-history` · `no-secrets` · `perf-budget-gate` ·
`checker-integrity-gate`.

---

*End of CODE MAP.*

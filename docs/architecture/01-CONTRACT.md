# 01 — Architecture Contract

**Derives:** `A05` Layer Law · `A05a` Package Cohesion · `A06` DI/Ports · `A10` Errors ·
`A11` Decomposition · `A21` Contracts · `A35` Contract Surface · `A39` Behavior SSOT
**Enforced by:** `import-graph-gate` · `port-surface-gate` · `composition-root-gate` ·
`behavior-ssot-gate` · `err-variant-gate` · `no-swallow-gate` · `file-size-guard` ·
`cyclomatic-gate` · `coverage-critical-100`

This contract is binding for every module in `src/pagehand`. A violation is a design defect,
not a style preference.

---

## 1. Dependency law

```
interfaces → application → domain
                  ↓
                ports
                  ↑
              adapters → composition
```

| Layer | May import | Must not import |
|---|---|---|
| `domain` | stdlib, `pagehand.domain.*` | application, ports, adapters, interfaces, config, Playwright, SQLite, keyring, MCP |
| `ports` | stdlib, `pagehand.domain.*` | application, adapters, interfaces |
| `application` | stdlib, `pagehand.domain.*`, `pagehand.ports.*` | adapters, interfaces, Playwright, SQLite, keyring, MCP |
| `adapters` | stdlib, `pagehand.domain.*`, `pagehand.ports.*`, `pagehand.config` | application, interfaces |
| `interfaces/mcp` | stdlib, `pagehand.application.*`, `pagehand.domain.*`, `pagehand.ports.*` | adapters |
| `composition.py` | all layers | — |
| `config.py` | stdlib, `pagehand.domain.*` | application, adapters, interfaces |

Additional rules:

- no cycles;
- no deep imports across feature slices;
- no `from pagehand.adapters...` in application/domain;
- no `from pagehand.interfaces...` in adapters/application;
- no SQL outside `adapters/sqlite`;
- no Playwright outside `adapters/playwright`;
- no keyring outside `adapters/keyring`;
- no MCP SDK outside `interfaces/mcp` and `composition.py`.

## 2. Layer responsibilities

### Domain (pure)

Owns: invariants, identity, form binding, invoke planning, readiness rules, error mapping,
bounds, redaction, DTOs, state/handoff/task/job state machines.

Must be deterministic: no I/O, no wall clock, no `uuid4()`, no filesystem, no environment.

### Application (orchestration)

Owns: use cases, session/tab/lease coordination, snapshot/orchestration, action dispatch,
network/state/handoff/task/job orchestration, reconcile, audit, health, observability.

Each use case is **thin**: validate input → call owner(s) → dispatch through ports → map
errors → return envelope. Target 10–15 lines per operation; extract helpers instead of
inlining policy.

### Ports (contracts)

Own: `typing.Protocol` definitions and domain DTO signatures. No implementation, no concrete
types, no Playwright/SQLite/keyring types.

### Adapters (I/O)

Own: Playwright/CDP, extractor bundle, SQLite, keyring, filesystem, system clock/IDs, handoff
console, proxy/certs/HTTP auth, recorders. Adapters translate infrastructure errors into
domain errors at the boundary.

### Interfaces (MCP)

Own: tool registration, JSON schemas, strict validation, annotations, resources, progress,
cancellation, compact text rendering. No page logic, no browser calls.

### Composition (root)

Own: construct config, ports, adapters, fakes (tests), registries and the MCP server. The only
place where concrete adapter classes are named.

## 3. Package layout

Use the `CODE-MAP.md` tree. Files are grouped by capability slice inside a single package.
Do not create a second domain tree, a second port set or a second composition root.

```
src/pagehand/
  composition.py
  config.py
  domain/        # pure
  application/   # orchestration
  ports/         # contracts
  adapters/      # I/O
  interfaces/mcp # inbound
```

A new capability gets its module in the correct layer and, if it crosses layers, its port and
adapter. A new helper belongs to the owner module that already owns that behavior, not to a
new `utils.py` (`A39`).

## 4. Naming

| Kind | Rule | Example |
|---|---|---|
| file | `snake_case.py` | `identity.py`, `form_binding.py` |
| class | `PascalCase` | `PageModel`, `Element` |
| port | noun + role, no `I` prefix | `BrowserDriver`, `ProfileStore` |
| adapter | mechanism + role | `PlaywrightDriver`, `SqliteProfileStore` |
| use case | `*UseCase` | `OpenSessionUseCase` |
| function | `verb_noun` | `element_id`, `bind_form`, `plan_invoke` |
| error | `SCREAMING_SNAKE` code | `FORM_INVALID`, `SNAPSHOT_STALE` |
| test | `test_<behavior>__<condition>` | `test_stale_ref__rejected` |
| ID | prefix + opaque | `s_`, `tab_`, `snap_`, `el_`, `tx_`, `f_`, `task_`, `job_`, `h_` |

No abbreviations that hide meaning. No `util`, `helpers`, `common`, `manager` as an owner
without a named policy.

## 5. Errors

- One base: `PageHandError(code: ErrorCode, message, retryable, details, hint,
  suggested_tool, context)`.
- One mapper: `domain/errors.py::map_exception`.
- Every expected failure has a stable code from `ARCH-pagehand.md` §1.
- `retryable` is computed in `domain/errors.py` only; adapters do not decide it.
- Every error carries `url`, `final_url`, `ready_state`, `navigation_id`, `snapshot_id`,
  `attempt`, `duration_ms` when available (`STABILITY.md` §8).
- No bare `except:`; no `except Exception: pass`; no swallow (`A10`).
- Unknown adapter failures are `BROWSER_ACTION_FAILED`/`ACTION_FAILED` only; navigation,
  readiness and stale cases never use that bucket.

## 6. DTO and boundary rules

- Domain DTOs are frozen dataclasses or immutable value objects.
- No Playwright, SQLite, keyring or MCP types in domain signatures.
- `interfaces/mcp/schemas.py` validates inbound JSON and maps to domain commands.
- Outbound JSON is mapped by the tool payload/page model and schema snapshots
  (the dead `interfaces/mcp/render.py` module was removed; no live renderer exists).
- No `Any` in domain signatures; `Any` at an adapter boundary needs a comment and a test.
- `schema_version` is contractual; a breaking change is MAJOR + ADR.

## 7. Time, IDs, randomness

- `Clock` port: `now()`, `monotonic()`.
- `Sleeper` port: `sleep_ms()`; faked in tests.
- `IdGenerator` port: session/tab/snapshot/task/job/handoff IDs.
- No `time.time()`, `datetime.now()`, `uuid4()`, `random` in domain.
- Jitter and backoff are adapter/application concerns with explicit values; never a policy
  decision in domain.

## 8. Bounds

- `domain/bounds.py` is the only owner of limits and cursor validation.
- Every inbound tool validates `max_chars`, `max_elements`, `max_rows`, timeouts, page counts,
  file sizes and storage sizes before dispatch.
- Over-limit is `LIMIT_EXCEEDED` or an honest `truncated=true`; never silent truncation.
- Cursors are opaque and revision-scoped; stale cursor → `CURSOR_INVALID`.

## 9. Redaction and audit

- `domain/redact.py` is the only owner of masking and URL/header redaction.
- Logs, audit, trace, timeline, metrics, HAR, NDJSON, scenario and evidence use it.
- Audit rows contain metadata only: session, action, element id, snapshot id, timing, result.
- No cookie/token/password/localStorage value in any log or audit row.
- Artifacts are `0600`, local-only, bounded and retention-bound.

## 10. Concurrency, cancellation, idempotency

- One write lease per session; read leases may coexist.
- Per-tab lock for page mutation; no parallel writers.
- Every tool call carries a cancellation token; check before dispatch, during waits and
  between batch actions.
- A dispatched write is never auto-retried. After a post-dispatch failure return
  `ACTION_OUTCOME_UNKNOWN` with `dispatched=true`, `dispatch_id`,
  `safe_to_retry_action=false`.
- `page_invoke` and task items use idempotency keys; store keyed hash + status, never values.

## 11. Contracts and versioning

- MCP tool schemas are strict and versioned by `schema_version`.
- PageModel, scenario and extraction schemas have snapshot tests.
- Tool descriptions are ≤1 KB and include one runnable example.
- Adding a test is free; weakening, renaming or deleting a locked test requires ADR + reason.
- Contract changes update the schema snapshot in the same change set.

## 12. Configuration

- `config.py` defines a typed, validated `Config`.
- Environment names use `PAGEHAND_*`; secrets never come from config dumps.
- Invalid config fails closed at startup (`CONFIG_INVALID`).
- `PAGEHAND_TOOLSET`, `PAGEHAND_AUTONOMY`, `PAGEHAND_MASTER_KEY` and related variables are
  documented in one place; no duplicated defaults.
- Config values are read once at composition and injected; no module reads `os.environ`
  directly.

## 13. Code limits (`A11`)

- File ≤120 lines SHOULD; >200 decompose; >300 block.
- Function ≤40 lines; cyclomatic complexity ≤10.
- No clone-splitting to satisfy a limit; extract the behavior owner.
- Public functions have a docstring explaining **Why**, not restating the name.
- No dead code; no `TODO` without an issue and an owner.
- `ruff`, `mypy --strict`, `pytest` are mandatory.

## 14. Definition of Done (module)

A module is done only when:

- [ ] its contract card in `02-MODULE-MAP.md` is updated;
- [ ] every public behavior has a locked test with an observable oracle;
- [ ] every expected error is provoked on the production path;
- [ ] I/O goes through a port with a Fake;
- [ ] the adapter is constructed only in `composition.py`;
- [ ] the MCP tool/schema example is updated if exposed;
- [ ] `import-graph`, `port-surface`, `composition-root`, `live-surface`, `err-variant`,
  `no-swallow`, `file-size`, `cyclomatic` gates pass;
- [ ] coverage is 100% line+branch for critical scope and ≥90% otherwise;
- [ ] docs and evidence are updated in the same change set.

## 15. Anti-patterns

- `domain` importing Playwright, SQLite, keyring, MCP or `os.environ`.
- `application` importing an adapter or constructing a concrete client.
- A port with no call site, or an adapter with no port.
- Error mapping duplicated in adapters or tools.
- A `utils.py` that becomes a second owner.
- Catch-all error handling or silent retries.
- Page values in logs, audit, trace or evidence.
- `time.time()`/`uuid4()` in domain.
- A tool that bypasses `bounds.validate` or `redact.apply`.
- A second composition root, service locator or global mutable registry.

---

*End of 01-CONTRACT.*

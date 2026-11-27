# 05 — Testing, Gates, Evidence

**Derives:** `A12` Tests · `A12a` Taxonomy · `A24` TDD-LOCK · `A25` Coverage ·
`A27` Test Quality · `A28` Mutation · `A34` Intent Lock · `A38` Checker Integrity
**SSOT for tests:** `docs/TDD-LOCK-pagehand.md` (frozen)
**SSOT for gates:** `docs/IMPLEMENTATION-PLAN.md` §3 and Mawyxx Prime §3.2

The test suite proves behavior, not line coverage. Every locked test has an observable
oracle; every expected error is provoked on the production path.

---

## 1. Test layout

```
tests/
  unit/          # identity, forms, invoke, readiness, errors, bounds, redact, state, handoff, task, job
  integration/   # Playwright adapter, fixtures, navigation, events, network, state
  contract/      # MCP schemas, PageModel schema, scenario schema, tool descriptions
  security/      # prompt injection, redaction, state tamper, path/upload, secret scope
  perf/          # snapshot p95, watch overhead, extraction p95, memory
  e2e/           # local site flows: login, register, AJAX, frames, CSP, task
  fakes/         # port doubles
  fixtures/      # local static/SPA/frames/shadow/CSP/AJAX/WS/IDB sites
  conftest.py
```

Rules:

- no external network in any test;
- local fixture server only;
- fake `Clock`/`Sleeper` for every timeout/idle test;
- fixed locale/timezone and seeded jitter;
- no `sleep()` in tests; advance the fake clock;
- no test depends on order or shared mutable state.

## 2. TDD-LOCK mapping

| TDD-LOCK section | Primary modules | Families |
|---|---|---|
| §1 identity/model | `domain/model`, `identity` | unit, property |
| §2 forms | `domain/forms` | unit, negative |
| §3 invoke | `domain/invoke` | unit, negative |
| §4 extraction | `domain/extraction`, `adapters/extractor` | integration, contract |
| §5 invoke/act | `application/action`, `adapters/playwright` | integration, idempotency |
| §6 MCP surface | `interfaces/mcp` | contract |
| §7 security/observability | `domain/redact`, `application/audit` | injection, observability |
| §8 concurrency/recovery | `application/session`, `application/reconcile` | concurrency, state_transition |
| §9 performance | `application/snapshot`, `extract` | performance, load |
| §10 pagination/diff | `application/snapshot`, `domain/events` | property, contract |
| §11 edge sweep | all public behaviors | edge |
| §12 stability | `domain/readiness`, `application/navigation` | integration, negative |
| §13 continuous-use | runtime, events, network, state, capture, ergonomics | integration, security |
| §14 long-lived/handoff | `application/handoff`, `state`, `session` | state_transition, security |
| §15 tasks/fixes | `application/task`, `job`, `reconcile` | concurrency, idempotency |
| §16 autonomy | `interfaces/mcp`, `application/handoff` | integration |

Every module card in `02-MODULE-MAP.md` names its section/family. A module without a mapped
locked test is not ready.

## 3. Test anatomy (locked entry)

```yaml
- id: T-XXX
  family: unit | integration | contract | negative | access_control |
          state_transition | concurrency | idempotency | injection |
          observability | property | performance | load | soak | spike | edge
  behavior/op: <public entry>
  input: {class: valid|invalid|boundary|missing|null|duplicate|type-confusion, concrete: ...}
  action: <call>
  oracle: {kind: hwnd|pixels|fs|order|error_id|toast|state|db_row|http_status|json_body, assert: "observable fact"}
  expected: <outcome>
  priority: P0 | P1 | P2
  links: AC-xxx · Axx
  fails_first: "<what fails while behavior is missing>"
```

Rules:

- the assert must fail if production lies (`A34`);
- no name-lock (`"AC-001" in test_name` does not count);
- no `assert response.ok` as the only oracle for a behavioral AC;
- one test may cover one behavior/edge; parameterized cases are allowed when each case has an
  explicit oracle;
- failing for the wrong reason (import/syntax) is not a valid red run.

## 4. Fakes

Use `tests/fakes/` only; never implement a fake by copying adapter logic.

- `FakeBrowserDriver` — scripted navigation, DOM, action outcomes, crash/timeout.
- `FakePageEvents` — deterministic event sequences.
- `FakePageExtractor` — fixture model, unavailable frame/shadow.
- `InMemoryProfileStore`, `InMemorySecretStore`, `InMemoryArtifactStore`, `InMemoryTraceStore`.
- `FakeHandoffConsole`, `FakeTransportProvider`, `InMemoryNetworkRecorder`, `InMemoryEventBus`.
- `FakeClock`, `FakeSleeper`, `SeqIdGenerator`.

A fake that reimplements domain policy is a defect; it must call the same owner or return
scripted data.

## 5. Fixtures

Required local sites (`tests/fixtures/`):

- static page; SPA with `pushState`; 303 redirect with late render;
- slow AJAX; body-null for 500 ms; CSP-blocked eval;
- open shadow DOM; closed shadow root; iframe;
- table/list/ARIA grid for extraction;
- login/register form with labels; hidden/readonly fields;
- network redirect/block/fulfill; WebSocket/SSE;
- IndexedDB/CacheStorage; auth wall/CAPTCHA/MFA;
- huge page (1k/10k elements); 1 MB/10 MB text;
- task list (50 items); pagination;
- upload/download; dialog; crash/reload.

Fixtures are deterministic and local-only.

## 6. Coverage and quality

| Scope | Requirement |
|---|---|
| critical scope: identity, form binding, invoke plan, validation, redaction, encryption, checkpoint/merge, handoff tokens, key backends | 100% line + branch |
| rest | ≥90% line + branch |
| diff | 100% |
| mutation | critical invariants only (`mutation-critical`) |

No coverage vanity: an uncovered error path is a defect even if the line is “reachable”.
Every named error has a production-path test (`err-variant-gate`).

## 7. Gate matrix

| Gate | When | Evidence |
|---|---|---|
| `lint` · `typecheck` | every change | command output |
| `import-graph-gate` | every change | no forbidden imports |
| `port-surface-gate` | ports changed | port card + fake |
| `composition-root-gate` | adapters changed | only composition constructs |
| `live-surface-gate` | port/field added | construction + call site |
| `behavior-ssot-gate` | policy changed | one owner, no clone |
| `tdd-lock-gate` | feature | locked test exists/fails first |
| `test-taxonomy-gate` | every behavior | family APPLIED or N/A(reason) |
| `intent-lock-gate` | every AC | oracle in test body |
| `err-variant-gate` | every error | production-path provocation |
| `no-swallow-gate` | every change | no bare except/pass |
| `param-bounds-gate` | every tool | bounds validated |
| `gitleaks-history`/`no-secrets` | every change | no secret in history/logs |
| `path-escape-gate`/`upload-safety-gate` | capture/upload | jail test |
| `perf-budget-gate` | snapshot/extract | p95 within budget |
| `load-test-gate` | M8 | soak/spike |
| `checker-integrity-gate` | every FULL run | no fake-green |

## 8. Evidence block

Every milestone closes with:

```
PRIME_CHECK: exit 0
STEP: <id> PASS (reason/evidence)
COVERAGE: critical 100/100; rest <x>/<y>
TAXONOMY: APPLIED <n>; SKIPPED(ADR/N-A) <n>
SURFACE: ports constructed <n>/<n>; called <n>/<n>
SECRETS: gitleaks GREEN; no-secrets GREEN
PERF: snapshot p95 <x>ms; extract p95 <x>ms
ARTIFACTS: path/size/0600 verified
NOTES: <deviations or ADR>
```

No evidence block = milestone not done. `steps_green = registered − skipped`.

## 9. Bug → gate

Every production bug adds a gate or a locked test in the same PR. A bug cannot be closed by
“fixed in code” alone; it must become a regression test with an observable oracle.

## 10. Definition of Done (test)

- [ ] locked test added/updated with oracle;
- [ ] red run recorded for the right reason;
- [ ] fake/port used instead of real I/O;
- [ ] deterministic clock/locale/timezone;
- [ ] no external network, no sleeps;
- [ ] error path provoked;
- [ ] contract snapshot updated if schema changed;
- [ ] coverage/gates green;
- [ ] evidence updated.

---

*End of 05-TESTING.*

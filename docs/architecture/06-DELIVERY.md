# 06 — Delivery Plan

**Derives:** `docs/IMPLEMENTATION-PLAN.md` · `A07` Design-first · `A33` Blast radius
**Purpose:** file-creation order and milestone exits. No feature work before the runtime and
readiness gates are green.

---

## 1. Dependency graph

```
M0 runtime + readiness + text
  → M1 model + identity + forms + invoke/act
    → M2 events + watch + diff + extract + tasks
      → M3 state + profiles + storage + auth
        → M4 network + routes + HAR + transport
          → M5 observability + capture
            → M6 tabs + leases + recovery + engine
              → M7 ergonomics + AX + native handoff
                → M8 hardening + perf + evidence
```

M0 and M1 are sequential. M2–M5 may overlap only after M1 is green. M6 depends on M0 and M3.
M7 depends on M2 and M5.

## 2. First 10 files (M0 order)

Create in this order; each step has a failing locked test first.

1. `pyproject.toml` — deps, ruff, mypy, pytest, entry point.
2. `src/pagehand/__init__.py` — version, schema version.
3. `src/pagehand/config.py` — typed config + validation.
4. `src/pagehand/domain/errors.py` — codes, envelope, mapper.
5. `src/pagehand/domain/bounds.py` — limits, cursors.
6. `src/pagehand/domain/model.py` — PageModel/Element/Form/TextBlock.
7. `src/pagehand/domain/identity.py` — stable IDs.
8. `src/pagehand/domain/readiness.py` — gate policy.
9. `src/pagehand/ports/browser.py` — BrowserDriver/PageEvents.
10. `src/pagehand/adapters/system/clock.py` + `ids.py` — deterministic adapters.

Then `application/session.py`, `application/snapshot.py`, `application/navigation.py`,
`adapters/playwright/driver.py`, `interfaces/mcp/*`, `composition.py`.

## 3. Milestones

### M0 — Runtime, readiness, text

**Create:** config, errors, bounds, model, readiness, redact, ports/browser, ports/clock,
ports/ids, application/session, snapshot, navigation, adapters/playwright/driver,
adapters/system, interfaces/mcp/server/tools/schemas/render, composition.

**Green:** T-100…T-108, T-119, T-127, T-128, T-130, T-340, T-341, T-346, T-347.
**Exit:** STABILITY S1–S8; no context-destroyed leak; no silent empty; page_read/wait/text;
`prime_check` FOCUS green; evidence.

### M1 — Model, identity, forms, invoke

**Create:** domain/forms, invoke, actions; application/action; ports/extractor;
adapters/extractor/js + bundle; MCP act/invoke schemas.

**Green:** T-001…T-023, T-030…T-045, T-109…T-115, T-348…T-354, T-400…T-402, T-405.
**Exit:** AC-001…AC-007; no eval for click/fill/select/check/press.

### M2 — Events, watch, diff, observe, extract, tasks

**Create:** domain/events, extraction, task, job; application/snapshot delta/watch,
extract, task, job, reconcile; ports/events, artifacts; adapters/fs/artifacts.

**Green:** T-103, T-105, T-116…T-120, T-200…T-209, T-355…T-378, T-398.
**Exit:** 50-item task ≤3 calls; observe p95; 1k-row extract p95; context budget; watch ≤5% CPU.

### M3 — State, profiles, storage, auth handoff

**Create:** domain/state, handoff; application/state, handoff; ports/profiles, secrets,
handoff; adapters/sqlite/profiles/audit/migrations; adapters/keyring; adapters/handoff/tokens.

**Green:** T-123…T-126, T-132, T-210…T-219, T-300…T-312, T-329…T-334, T-342…T-344,
T-389…T-392.
**Exit:** no plaintext; tamper fails closed; encrypted_file works; checkpoint/merge; SSO scope;
blocking handoff + url_fallback; profile status derived.

### M4 — Network toolset: records, routes, streams, transport

**Create:** domain/route, domain/stream, domain/transport; application/network, routes,
streams, network_export, transport; ports/network, transport; adapters/playwright/recorder;
adapters/transport/proxy/certs/http_auth; interfaces/mcp/routes_net, routes_route, routes_ws,
routes_transport.

**Green:** T-116, T-117, T-220…T-228, T-320…T-327, T-345.
**Exit:** `page_net` filters/`since_seq` exact; bodies on by default and paged;
block/fulfill/redirect/header audited; HAR/NDJSON contain complete values and are `0600`;
`page_ws` bounded with payloads on; `page_transport` status returns proxy/auth values; 429
reads only; `network` profile 23 tools, full 30; logs, audit, trace and evidence remain
value-free.

### M5 — Observability and capture

**Create:** application/observability, health; ports/trace; adapters/fs/trace; capture flows.

**Green:** T-135, T-230…T-239.
**Exit:** artifacts `0600`, bounded, retention; failure bundle excludes bodies/storage;
download quarantine; upload jail.

### M6 — Tabs, leases, recovery, engine

**Create:** tabs/leases in application/session; recovery; engine/device/locale;
persistent context integration; health.

**Green:** T-240…T-249, T-274, T-300…T-305, T-386…T-388.
**Exit:** no default hard lifetime; idle suspend/resume; crash recover; lease conflict;
tabs isolated; popups explicit; recovery restores tabs/cookies, not form state.

### M7 — Ergonomics, AX, health, native handoff

**Create:** page_read ax/outline/find; page_meta metrics/health; error hints; resources;
Tauri companion (`companion/`).

**Green:** T-250…T-255, T-270…T-273, T-312…T-319, T-335…T-339.
**Exit:** every tool has an example; every error has hint/suggested_tool; native handoff
not spoofable; scenario replay fails closed; cancellation clean.

### M8 — Hardening and evidence

**Create:** perf/load/soak tests, security sweep, e2e, packaging, docs, evidence.

**Green:** T-080…T-082, T-260…T-269, T-327, T-328, T-379…T-385, T-393…T-397, T-399.
**Exit:** p95 budgets; 2h task with crash/handoff/429 resumes; soak 1h; security suite;
`prime_check` FULL exit 0 + evidence; clean install.

## 4. Per-milestone gates

| Milestone | Mandatory gates |
|---|---|
| M0 | lint · typecheck · import-graph · port-surface · composition-root · err-variant · no-swallow · param-bounds · coverage-critical-100 |
| M1 | + tdd-lock · intent-lock · test-taxonomy · behavior-ssot · live-surface |
| M2 | + test-quality · perf smoke |
| M3 | + gitleaks-history · no-secrets · path-escape · upload-safety |
| M4 | + retry-policy · metrics-cardinality · log-sampling |
| M5 | + secret-validation · retention test |
| M6 | + async-safety · immutability · recovery tests |
| M7 | + checker-integrity · contract snapshots |
| M8 | + perf-budget · load-test · mutation-critical |

## 5. Work protocol

For every task:

1. Read the owning SSOT and AC.
2. Update the Design Artifact/test matrix if scope changed.
3. Write the locked test; run it red; record why.
4. Implement in layer order: domain → ports → application → adapter → composition → MCP.
5. Run `--only` gates for touched areas, then `--diff`, then FULL before handoff.
6. Update docs/ADR/evidence in the same change set.
7. No “done” without exit 0 and evidence.

## 6. Parallelization

Safe in parallel after M1:

- M2 events vs M2 extraction vs M2 tasks (separate modules, shared test fixtures);
- M3 state vs M4 network (different ports/adapters);
- M5 observability vs M6 tabs (different application modules).

Never parallelize edits to the same owner symbol, the same port, `composition.py`, or
`interfaces/mcp/schemas.py`. One owner per change set (`A39`).

## 7. Definition of Done (milestone)

- locked tests green and fails-first recorded;
- `prime_check --diff` and FULL exit 0;
- coverage critical 100/100; rest ≥90%;
- taxonomy complete or N/A(reason);
- ports live (constructed + called);
- no swallowed errors; every named error provoked;
- no secrets in logs/audit/evidence;
- trace/history bounded; artifact caps enforced;
- docs/ADR updated;
- evidence block pasted.

---

*End of 06-DELIVERY.*

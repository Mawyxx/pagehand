# 09 — Detailed Roadmap

**Status:** execution plan · **Tier:** PRIME+ · **Adoption:** greenfield
**Derives:** `docs/IMPLEMENTATION-PLAN.md` · `docs/architecture/06-DELIVERY.md`
**Current:** Phase 0 + M0 + M1 + M2 + M3 implemented (runtime, read/model/forms/invoke/act,
frames/shadow + CDP fallback, revision/cache/delta, events ring, observe projection, typed
extraction, task/foreach/collect, job/reconcile, artifacts, profiles/SQLite, encrypted state,
checkpoint/resume/leases, handoff, egress/redaction); evidence in `reports/evidence.md`.
**Purpose:** a granular, dependency-ordered roadmap from empty repo to M8 evidence.

This roadmap does not redefine behavior. It assigns **work**, **files**, **tests** and
**gates** to milestones. If it conflicts with `ARCH-pagehand.md` or `TDD-LOCK`, those win.

---

## 0. Current state

| Area | State |
|---|---|
| conceptual design | complete (`ARCH`, `STABILITY`, `RUNTIME`, `STATE`, `NETWORK`, `TASKS`, `EXTRACT`, `TOOLSETS`, `THREAT-MODEL`) |
| implementation architecture | complete (`docs/architecture/`) |
| locked tests | 256 entries in `docs/TDD-LOCK-pagehand.md` + 60 M2 entries in `design/TDD-LOCK-M2.md` |
| acceptance criteria | AC-001…AC-047 (AC-043 stays UNMET/INVESTIGATE by ADR 0031/0047/0059) |
| production code | M0 + M1 + M2 + M3 (runtime, read/model/forms/invoke/act, frames/shadow, CDP fallback, revisions/cache/delta, events ring, observe projection, typed extraction, task/foreach/collect, job/reconcile, artifacts, profiles/SQLite, encrypted state, checkpoint/resume/leases, handoff, egress/redaction) |
| test code | 1050 passed / 10 browser-smoke skipped without `PAGEHAND_BROWSER_SMOKE=1` |
| API / tool surface | 19 implemented (`docs/API-M3.md`, `openapi/mcp-tools.yaml`); canonical design is 30 (`docs/TOOLSETS.md`, ADR 0059); `full=30` is UNMET until M4–M8 land |
| CI / prime_check | bootstrapped; `prime_check` **103 PASS / 0 FAIL / 36 SKIP / 139 registered** |
| coverage | critical 100% line+branch (exact `critical_scope`), rest ≥90%; perf rows deferred (ADR 0034/0037, sunset M8) |
| ops | `docs/RUNBOOK-M2.md` (health, tests, rollback, retention, rotation, process durability) |

## 1. Rules

- No production code before the locked test exists and fails for the right reason.
- No milestone is done without `prime_check` exit 0 + evidence block.
- One owner per policy; no clone-splitting.
- Runtime and readiness before features.
- No default hard session lifetime; idle suspends with checkpoint.
- Profiles are never auto-deleted; only explicit delete/purge.
- Every new error code has a production-path test.
- Every new port has a Fake and a call site.
- Every change updates docs/ADR/evidence in the same set.

## 2. Phase graph

```
Phase 0  bootstrap + gates
  → M0 runtime + readiness + text
    → M1 model + identity + forms + invoke/act
      → M2 events + extract + tasks
        → M3 state + profiles + storage + auth
          → M4 network + transport
            → M5 observability + capture
              → M6 tabs + recovery + engine
                → M7 ergonomics + AX + native handoff
                  → M8 hardening + evidence
```

M0→M1 sequential. After M1 green, M2/M3/M4/M5 may overlap by module boundary. M6 needs M0+M3.
M7 needs M2+M5. M8 closes everything.

## 3. Phase 0 — Bootstrap

**Goal:** a repository that can run gates before it runs features.

| ID | Task | Output | Gate / evidence |
|---|---|---|---|
| R0-01 | create package skeleton | `pyproject.toml`, `src/pagehand/__init__.py`, `tests/` | `lint`, `typecheck` |
| R0-02 | tooling | ruff, mypy strict, pytest, coverage, asyncio config | local command green |
| R0-03 | prime_check bootstrap | `prime_check.config.yaml`, FOCUS 31 steps | `prime_check --list` |
| R0-04 | CI | lint → type → unit → contract → security → coverage | CI ≡ local |
| R0-05 | config + composition skeleton | `config.py`, `composition.py`, `App` | `CONFIG_INVALID` test |
| R0-06 | test harness | `tests/conftest.py`, `tests/fakes/`, fake clock/sleeper/ids | fake determinism test |
| R0-07 | evidence template | `reports/evidence.md` template | `evidence-block` |
| R0-08 | docs links | architecture/ADR pointers | link check |
| R0-09 | baseline ADR | ADR-0027 accepted | decision-log gate |

**Exit:** FOCUS 31 registered; empty suite green; evidence template works; no feature code.

## 4. M0 — Runtime, readiness, text

**Goal:** a browser that never makes the agent sleep, never returns silent empty, and never
leaks `Execution context destroyed`.

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R1-01 | error model | `domain/errors.py` | err-variant set | every code mapped |
| R1-02 | bounds/cursors | `domain/bounds.py` | T-080…T-082 | caps + cursors |
| R1-03 | PageModel DTO | `domain/model.py` | T-010…T-023 | schema 0.1 |
| R1-04 | readiness policy | `domain/readiness.py` | T-100…T-108, T-119 | S1–S8 |
| R1-05 | browser port | `ports/browser.py`, `clock.py`, `ids.py` | fake contract | port + fake |
| R1-06 | Playwright driver | `adapters/playwright/driver.py` | integration | navigate/act/eval |
| R1-07 | session registry | `application/session.py` | T-123…T-128, T-130 | open/close/list |
| R1-08 | navigation supervisor | `application/navigation.py` | T-100…T-108 | epoch + settle |
| R1-09 | snapshot/text | `application/snapshot.py` | T-103…T-108, T-127 | bounded read |
| R1-10 | wait primitive | `application/action.py` (wait only) | T-107, T-108 | server-side wait |
| R1-11 | trace journal | `domain/trace.py`, `application/audit.py` | T-135 | bounded ring |
| R1-12 | MCP core | `interfaces/mcp/*`, `composition.py` | T-340, T-341, T-346, T-347 | 16 tools |
| R1-13 | fixtures | `tests/fixtures/` slow AJAX, body-null, 303, SPA | T-100…T-108 | deterministic |
| R1-14 | M0 evidence | `reports/m0.md` | FULL | exit 0 |

**Exit:** STABILITY S1–S8; no context-destroyed; no silent empty; `page_read` snapshot/text;
`page_wait_for`; core toolset; evidence.

## 5. M1 — Model, identity, forms, invoke

**Goal:** stable IDs, forms as objects, semantic invoke, typed act DSL, one-call result.

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R2-01 | identity | `domain/identity.py` | T-001…T-005, T-115 | anchor ladder |
| R2-02 | attributes/model | `domain/model.py`, extractor | T-113, T-114 | attrs + stability |
| R2-03 | text blocks | `domain/model.py`, extractor | T-010…T-016 | tx_ ids |
| R2-04 | forms | `domain/forms.py` | T-030…T-035 | binding + fields |
| R2-05 | invoke planner | `domain/invoke.py` | T-040…T-045 | plan + validation |
| R2-06 | action DSL | `domain/actions.py`, `application/action.py` | T-109…T-115 | batch + timeouts |
| R2-07 | native-first | `adapters/playwright/driver.py`, `cdp.py` | T-122 | no eval dependency |
| R2-08 | click-and-wait | `application/action.py` | T-111, T-112 | `navigation_observed` |
| R2-09 | one-call page | `interfaces/mcp/render.py` (removed in M2-FIX4) | T-348…T-354 | page+diff+next |
| R2-10 | extractor bundle | `adapters/extractor/bundle` | hash/version | versioned |
| R2-11 | M1 evidence | `reports/m1.md` | FULL | exit 0 |

**Exit:** AC-001…AC-007, AC-034…AC-036; no eval for click/fill/select/check/press.

## 6. M2 — Events, extract, tasks

**Goal:** cheap observation, structured extraction and 50-item work in few calls.

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R3-01 | revisions/cache | `domain/events.py`, `application/snapshot.py` | T-200…T-205 | cache key |
| R3-02 | delta/diff | `application/snapshot.py` | T-206…T-209 | exact changes |
| R3-03 | watch/events | `ports/events.py`, `application/snapshot.py` | T-205, T-206 | notifications + pull |
| R3-04 | observe/find/outline | `application/snapshot.py`, `interfaces/mcp` | T-250…T-255 | bounded read |
| R3-05 | extraction | `domain/extraction.py`, `application/extract.py` | T-355…T-366 | typed rows |
| R3-06 | action+extract | `application/action.py`, `extract.py` | T-367…T-370 | one call |
| R3-07 | task/foreach/collect | `domain/task.py`, `application/task.py` | T-367…T-374 | ledger/resume |
| R3-08 | job/reconcile | `domain/job.py`, `application/job.py`, `reconcile.py` | T-375…T-378 | async/cancel |
| R3-09 | context budget | `domain/bounds.py` (`render.py` removed) | T-398 | artifacts |
| R3-10 | M2 evidence | `reports/m2.md` | FULL | exit 0 |

**Exit:** 50-item task ≤3 calls; observe p95 ≤300/800 ms; 1k rows p95 ≤500 ms; watch ≤5% CPU.

**M2 evidence (implemented, re-checked by M2-FIX6):**

| Claim | Evidence |
|---|---|
| 50 items in few calls | `test_t367_fifty_items_and_three_calls`; `page_foreach` ledger/cursor |
| resume after crash | `test_t368_resume_after_crash_skips_completed_items` |
| one extract pass per batch | `test_p204_batch_act_one_extract_100_actions` (structural; no wall-clock claim) |
| revisions/cache/delta | ADR 0029/0033; `test_m2_revision_cache.py` |
| events ring | ADR 0032; `test_m2_events.py` (`page_read(mode=events)`) |
| typed extraction | ADR 0030; `test_m2_extraction.py` + extraction registry tests |
| dispatch truth | ADR 0041; `test_fix5_dispatch.py`, `test_concurrency.py` |
| jobs/reconcile | ADR 0031/0035; `test_m2_job.py`, reconcile isolation tests |
| artifacts/retention | ADR 0038; `test_m2_artifacts.py` |
| perf budgets | **deferred** (ADR 0034/0037, sunset M8) — no measured p95 is claimed |
| gates | 99 PASS / 0 FAIL / 40 SKIP / 139 registered; coverage critical 100% (line+branch) |

The M2 performance rows remain deferred; a green gate is not a measured latency claim.

## 7. M3 — State, profiles, storage, auth

**Goal:** profiles are durable and immortal; auth is reusable without credential storage.

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R4-01 | profile store | `ports/profiles.py`, `adapters/sqlite/profiles.py` | T-123…T-126 | ensure/get/list |
| R4-02 | multi-origin/SSO | `domain/state.py`, `application/state.py` | T-210, T-211 | allowlist |
| R4-03 | cookies | `domain/state.py`, `application/state.py` | T-212…T-214 | scope + CHIPS |
| R4-04 | localStorage/sessionStorage | `application/state.py` | T-215, T-216 | bounded |
| R4-05 | IDB/cache persistent-only | `application/state.py`, `RUNTIME` | T-217, T-218, T-389 | honest limits |
| R4-06 | key backends | `ports/secrets.py`, `adapters/keyring` | T-306, T-307, T-330, T-332 | encrypted_file |
| R4-07 | checkpoint/suspend/resume | `application/session.py`, `state.py` | T-300…T-303, T-386 | no hard lifetime |
| R4-08 | portable state | `application/state.py` | T-330…T-334 | export/import |
| R4-09 | live/persisted merge | `domain/state.py`, `application/state.py` | T-308, T-309 | live wins |
| R4-10 | auth handoff API | `domain/handoff.py`, `application/handoff.py` | T-312…T-319 | pause/resume |
| R4-11 | ephemeral secrets | `domain/state.py`, `application/action.py` | T-329, T-392 | origin-bound |
| R4-12 | M3 evidence | `reports/m3.md` | FULL | exit 0 |

**Exit:** no plaintext; tamper fails closed; checkpoint/merge; SSO/partitioned; blocking
handoff + url_fallback; profile status derived; profiles never auto-deleted.

## 8. M4 — Network toolset: records, routes, streams, transport

Four tools, one recorder. Network is not a `page_read` mode and not one `page_network`
mega-tool (ADR 0059). `core` stays 16; `state` stays 19; the `network` profile adds four
tools (23 total).

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R5-01 | `page_net` records/filters/bodies: `list`, `get`, `summary`, `stats` | `ports/network.py`, `adapters/playwright/recorder.py`, `application/network.py`, `interfaces/mcp/routes_net.py` | T-116, T-117, T-220…T-224 | bounded, `since_seq` exact |
| R5-02 | `page_net` export/durable: complete HAR/NDJSON, `clear`, `0600`, retention | `application/network_export.py`, `ports/artifacts.py`, `interfaces/mcp/routes_net.py` | T-225, T-226, T-326, T-334 | complete, `0600` |
| R5-03 | `page_route` `add/list/remove/clear`: block, fulfill, redirect, header, delay | `domain/route.py`, `application/routes.py`, `interfaces/mcp/routes_route.py` | T-221…T-224, T-228 | audited, bounded |
| R5-04 | `page_ws` `connections/frames/send/close`; WS and SSE, bounded frames, payloads on | `domain/stream.py`, `application/streams.py`, `interfaces/mcp/routes_ws.py` | T-226, T-227 | bounded, payload on |
| R5-05 | `page_transport` `status/set_proxy/clear_proxy/set_client_cert/set_basic_auth/clear_basic_auth` | `domain/transport.py`, `application/transport.py`, `interfaces/mcp/routes_transport.py`, `adapters/transport` | T-320…T-322 | agent-visible config |
| R5-06 | politeness/429/Retry-After; reads only; robots opt-in | `domain/transport.py`, `application/transport.py` | T-323, T-324, T-345 | reads only, explicit |
| R5-07 | `network_seq` in `page_act`/`page_invoke`; `page_meta` recorder health | `application/act_result.py`, `application/invoke_service.py`, `interfaces/mcp/routes_meta.py` | T-116, T-117 | cursor only, no dump |
| R5-08 | real `request`/`response` events on the shared recorder; close ADR 0032 | `application/events.py`, `ports/events.py`, `adapters/playwright/recorder.py` | T-204, T-206 | one buffer, two views |
| R5-09 | M4 evidence and toolset profile | `reports/m4.md`, `interfaces/mcp/{contract,server}` | FULL | exit 0 |

**Exit:** `page_net` filters and `since_seq` are exact; headers, bodies and frame payloads are
complete and unmasked; `page_route` block/fulfill/redirect/header proven by fixture and
audited; HAR/NDJSON contain complete values, are local-only and `0600`; `page_ws` bounds
frames but returns payloads by default; `page_transport` proxy/cert/auth are resolved for the
agent and loopback-bypassed; 429 retries reads only; robots is opt-in; the M3 SSO/origin
allowlist still bounds redirects; `page_act`/`page_invoke` return `network_seq` only; logs,
audit, trace and evidence remain value-free; the `network` profile registers 23 tools and
`full` is 30.

## 9. M5 — Observability and capture

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R6-01 | trace/video | `ports/trace.py`, `adapters/fs/trace.py` | T-230…T-234 | local, `0600` |
| R6-02 | timeline/failure bundle | `application/observability.py` | T-235, T-236 | bounded |
| R6-03 | metrics/health | `application/health.py` | T-236 | bounded labels |
| R6-04 | screenshot/PDF | `application/capture.py`, `ports/artifacts.py` | T-237 | no secrets |
| R6-05 | downloads/uploads | `application/capture.py` | T-238, T-239 | quarantine/jail |
| R6-06 | permissions/dialogs | `application/capture.py`, `action.py` | T-237…T-239 | deny by default |
| R6-07 | M5 evidence | `reports/m5.md` | FULL | exit 0 |

**Exit:** artifacts `0600`, bounded, retention; failure bundle excludes bodies/storage;
download quarantine and upload jail proven.

## 10. M6 — Tabs, recovery, engine

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R7-01 | tabs/popups | `application/session.py` | T-240…T-242, T-274 | ids/opener |
| R7-02 | leases | `application/session.py` | T-243…T-246 | write/read |
| R7-03 | recovery/manifest | `application/session.py`, `state.py` | T-247…T-249, T-302 | suspended/interrupted |
| R7-04 | crash classes | `adapters/playwright/driver.py`, `application/session.py` | T-247 | tab/context/browser |
| R7-05 | engine/device/locale | `application/session.py`, `adapters/playwright` | T-249 | applied |
| R7-06 | persistent context | `adapters/playwright/driver.py` | T-304, T-305 | `0700`, IDB |
| R7-07 | health | `application/health.py` | T-241 | process view |
| R7-08 | M6 evidence | `reports/m6.md` | FULL | exit 0 |

**Exit:** browser crash → interrupted → recover; no default hard lifetime; lease conflict;
tabs isolated; popups explicit; recovery restores tabs/cookies, not form state.

## 11. M7 — Ergonomics, AX, native handoff

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R8-01 | AX/outline/find | `application/snapshot.py`, `interfaces/mcp` | T-250…T-253 | bounded |
| R8-02 | error hints | `domain/errors.py`, `interfaces/mcp` | T-254 | hint + tool |
| R8-03 | tool descriptions | `interfaces/mcp/tools.py` | T-255 | example |
| R8-04 | resources/progress/cancel | `interfaces/mcp/resources.py`, `server.py` | T-250…T-255 | MCP semantics |
| R8-05 | scenario | `application/extract.py`, `interfaces/mcp` | T-270…T-273 | drift fails closed |
| R8-06 | native console | `companion/`, `adapters/handoff/console.py` | T-312…T-319, T-335…T-339 | not spoofable |
| R8-07 | M7 evidence | `reports/m7.md` | FULL | exit 0 |

**Exit:** every tool has an example; every error has hint/suggested_tool; handoff blocking and
non-spoofable; scenario replay fail-closed; cancellation clean.

## 12. M8 — Hardening and evidence

| ID | Task | Files | Tests | Exit |
|---|---|---|---|---|
| R9-01 | perf budgets | `tests/perf/` | T-260…T-263 | p95 |
| R9-02 | load/soak/spike | `tests/perf/` | T-264…T-266 | no leak |
| R9-03 | security sweep | `tests/security/` | T-264, T-265, T-267, T-393…T-397 | green |
| R9-04 | e2e flows | `tests/e2e/` | T-260…T-269 | local sites |
| R9-05 | packaging | `pyproject`, Docker, Tauri, pipx/uvx | T-268, T-327, T-328 | clean install |
| R9-06 | docs/evidence | docs, `reports/m8.md` | FULL | exit 0 |
| R9-07 | release candidate | tag, changelog, SBOM | `prime_check` FULL | evidence |

**Exit:** snapshot p95 budgets; 2h task with crash/handoff/429 resumes; soak 1h; security
suite; clean install; FULL exit 0 + evidence.

## 13. Cross-cutting tracks

| Track | Work | Owner |
|---|---|---|
| Security | threat model gates, secrets, path/upload, SSRF, redaction, handoff tokens | `domain/redact`, `domain/errors`, `application/audit` |
| Tests | TDD-LOCK, fakes, fixtures, coverage, mutation | every module owner |
| Docs | SSOT, ADR, architecture cards, evidence | change author |
| Perf | snapshot/extract/watch budgets, soak | `application/snapshot`, `extract` |
| Packaging | pipx/uvx, Docker, Tauri signing, health CLI | `composition`, `companion` |
| Contracts | MCP schemas, PageModel/scenario/extraction snapshots | `interfaces/mcp` |

## 14. Parallelization

Safe after M1:

- Track A: M2 events/watch/diff.
- Track B: M2 extraction/tasks.
- Track C: M3 state/profiles.
- Track D: M4 network.
- Track E: M5 observability.

Never parallelize edits to:

- the same owner symbol;
- the same port;
- `composition.py`;
- `interfaces/mcp/schemas.py`;
- `docs/TDD-LOCK-pagehand.md` additions that touch the same behavior.

Maximum 3 concurrent workstreams; one integrator per phase.

## 15. Estimates (developer-days)

| Phase | Range | Notes |
|---|---:|---|
| Phase 0 | 2–4 | tooling/gates |
| M0 | 8–12 | runtime/readiness hardest |
| M1 | 10–15 | identity/forms/invoke |
| M2 | 10–15 | events/extract/tasks |
| M3 | 12–18 | state/crypto/handoff |
| M4 | 10–15 | network/transport |
| M5 | 6–10 | observability/capture |
| M6 | 8–12 | tabs/recovery/engine |
| M7 | 8–12 | ergonomics/native console |
| M8 | 8–12 | hardening/evidence |
| **Total** | **82–125** | 1 dev ≈ 4–6 months; 2–3 parallel ≈ 2.5–4 months |

These are planning ranges, not commitments. Add 20–30% for fixtures, ADR churn and review.

## 16. Definition of Ready (task)

- [ ] owning SSOT and AC identified;
- [ ] locked test exists or is added;
- [ ] module card updated;
- [ ] port/fake identified;
- [ ] blast radius known;
- [ ] gates listed.

## 17. Definition of Done (task)

- [ ] red test recorded for the right reason;
- [ ] code in correct layer, no forbidden imports;
- [ ] port constructed + called;
- [ ] error path tested;
- [ ] bounds/redaction/audit applied;
- [ ] docs/ADR/evidence updated;
- [ ] gates green;
- [ ] no secrets/values in logs.

## 18. First 14 days

| Day | Work |
|---|---|
| 1 | R0-01 package skeleton, pyproject, lint/type/test |
| 2 | R0-03 prime_check FOCUS, R0-07 evidence template |
| 3 | R0-05 config/composition, R0-06 fakes |
| 4 | R1-01 errors, R1-02 bounds |
| 5 | R1-03 model DTO, R1-04 readiness |
| 6 | R1-05 ports, R1-06 driver skeleton |
| 7 | R1-07 session registry |
| 8 | R1-08 navigation supervisor |
| 9 | R1-09 snapshot/text |
| 10 | R1-10 wait primitive |
| 11 | R1-11 trace/audit |
| 12 | R1-12 MCP core |
| 13 | R1-13 fixtures |
| 14 | M0 evidence + review |

## 19. Risk register (roadmap-level)

| Risk | P | Mitigation |
|---|---|---|
| Navigation races leak | P0 | readiness gate, fixtures, no raw evaluate |
| Double submit | P0 | dispatch-once, `ACTION_OUTCOME_UNKNOWN` |
| Hard lifetime kills long work | P0 | no default hard lifetime, idle suspend |
| TTL deletes a profile | P0 | auto-purge off, explicit delete only |
| Huge DOM memory | P1 | CDP DOMSnapshot, caps, pagination |
| Watch overhead | P1 | coalescing, bounded rings, perf test |
| Secret leakage | P1 | redaction, `0600`, no values |
| Handoff deadlock/spoof | P0 | native console, token, timeout |
| Companion delivery | P1 | url_fallback first, signed Tauri later |
| Multi-agent lease bug | P1 | lease TTL, force audit |
| Crash loses sessions | P1 | checkpoint/manifest/recover |
| Keyring absent | P1 | encrypted_file |
| Live/disk merge | P1 | live-wins, checkpoint_seq |
| Extraction ReDoS | P1 | declarative schema, timeout |
| Gate theatre | P0 | checker-integrity-gate |

## 20. Status tracker template

```
| ID | Task | Owner | Status | Test | Gate | Evidence |
|---|---|---|---|---|---|---|
| R1-01 | error model | … | TODO/DOING/RED/GREEN/DONE | T-xxx | err-variant | reports/m0.md |
```

Statuses: `TODO` · `DOING` · `RED` (test fails for right reason) · `GREEN` · `BLOCKED` ·
`DONE` (evidence).

## 21. Change control

- Roadmap changes require an updated Design Artifact and a note in the milestone evidence.
- A new feature requires AC + TDD-LOCK + ADR before code.
- Milestone exits are immutable once evidence is published; reopen only with a new ADR.
- No scope creep from M4–M7 into M0–M1; runtime stability comes first.

---

*End of 09-ROADMAP.*

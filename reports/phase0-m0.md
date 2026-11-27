# Phase 0 + M0 + M1 + M2 + M3 — bootstrap evidence

> **Historical snapshot (M0/M1).** The counters below (91/0/48) are intentionally frozen for
> that handoff. Live M2 counters are in `reports/evidence.md` (99/0/40, 42 ADRs).

**Date:** 2026-11-07
**Status:** M0 + M1 + M2 + M3 complete (profiles, state/storage, checkpoint, auth handoff); M4–M8 pending
**Tier:** PRIME+
**Checker:** full 139-gate registry (`prime_check.py`)

---

## Implemented

### Phase 0

- `pyproject.toml` — package, deps, ruff, mypy strict, pytest, entry points.
- `prime_check.config.yaml` — FOCUS 31 registry with active/skipped statuses.
- `scripts/prime_check.py` — gate runner (`--list`, `--only`, `--json`, `--evidence`).
- `.github/workflows/ci.yml` — lint → format → typecheck → pytest → prime_check list.
- `reports/evidence.md` — evidence template.
- `tests/conftest.py` + `tests/fakes/` — deterministic clock/sleeper/IDs/browser/extractor.

### M0 core subset

- `domain/errors.py` — named `ErrorCode`, `PageHandError`, single `map_exception`.
- `domain/bounds.py` — limits, cursors, truncation.
- `domain/model.py` — PageModel, Element, TextBlock, Navigation, Frame, console/page errors.
- `domain/identity.py` — stable `el_` IDs, generated-ID rejection, stability ladder.
- `domain/readiness.py` — navigation epoch, readiness levels, wait policy, settle.
- `domain/redact.py` — secret masking and URL redaction.
- `domain/trace.py` — bounded action journal.
- `ports/browser.py`, `ports/extractor.py`, `ports/clock.py`, `ports/ids.py`.
- `application/session.py` — session registry, one session per profile, async open lock.
- `application/navigation.py` — readiness gate, retry budget, goto/reload/back/forward.
- `application/snapshot.py` — observe/text, bounds, cursor, read retry budget.
- `application/action.py` — wait, act batch, invoke, element resolution.
- `application/extract.py` — table/list extraction and collect.
- `application/task.py` — task ledger, foreach.
- `application/job.py` — async job registry.
- `application/tabs.py` — single-tab registry.
- `application/handoff.py` — autonomy-aware handoff policy.
- `application/audit.py` — metadata-only audit ring with sequence.
- `application/retry.py` — per-call retry budget.
- `adapters/playwright/driver.py` — Playwright driver (lazy import) + native act methods.
- `adapters/extractor/js.py` — one-pass injector and raw model mapping.
- `adapters/system/clock.py`, `adapters/system/ids.py`.
- `interfaces/mcp/tools.py` — strict 16-tool dispatch and envelope.
- `interfaces/mcp/contract.py` — `ToolResult`, `TOOLS`, argument helpers.
- `interfaces/mcp/server.py` — MCP stdio server with 16 tools.
- `interfaces/mcp/render.py` — compact text rendering.
- `tests/fixtures/server.py` — local fixture server.
- `tests/integration/test_stability_s1_s8.py` — S1–S8 regression.
- `composition.py` — single composition root.
- `config.py` — typed config, fail-closed validation.

### M1 — forms + full model/invoke

- `domain/model.py` — full `Attributes`, `ElementState`, `Value`, `Constraints`, `Option`,
  `Bindings`, `ElementAction`, `Target`, `Field`, `Form`, `FormValidation`, `FormDescriptor`;
  `PageModel.forms`; `TextBlock.level/rowspan/colspan`.
- `domain/identity.py` — full anchor ladder (`id` → `data-testid` → `name` → `aria-label` →
  `label[for]` → `href` → `placeholder` → accessible name → DOM path), generated-ID rejection
  (React `:rN:`, Ember, UUID, random hex), deterministic collision suffixes, `id_stability`.
- `domain/forms.py` — form binding, field typing, constraint validation, hidden/readonly/disabled
  policy, option enumeration.
- `domain/invoke.py` — semantic submit/navigate/click plans, `FIELD_UNKNOWN`, `FORM_INVALID`,
  `FIELD_HIDDEN`, `FORM_NOT_BOUND`.
- `domain/actions.py` — full act DSL: `click`, `fill`, `type`, `press`, `select`, `check`,
  `uncheck`, `hover`, `scroll`, `upload`, `dialog`, `wait`, `navigate`, `back`, `forward`, `reload`.
- `domain/diff.py` — `PageDiff` and `next_actions`.
- `domain/auth.py` — CAPTCHA/MFA detection; full autonomy returns `AUTH_REQUIRED`, no hang.
- `adapters/extractor/bundle/extractor@0.2.0.js` + `manifest.json` + `mapping.py` +
  `text_mapping.py` — versioned, sha256-verified, idempotent `data-pagehand-id`; open shadow DOM,
  frame-namespaced text/elements (`f0`, `f0.1`, `f0.1.2`), `>>` shadow-piercing selectors, closed
  shadow roots reported as an honest gap in `counts.shadow_closed` + warnings.
- `adapters/playwright/frames.py`, `cdp.py`, `actions.py`, `dom.py` — native-first actions with
  automatic CDP fallback (`Input.dispatchMouseEvent`, `DOM.focus`, `DOM.setFileInputFiles`,
  `Runtime.callFunctionOn`), frame routing by `frame_id`, per-frame CDP sessions, deep shadow
  selectors for `extract_table`/`mark_ids`, CDP closed-shadow census. Real-browser smoke proves
  a CDP click inside a closed shadow root that Playwright cannot pierce.
- `application/wait.py`, `resolve.py`, `plan_exec.py`, `invoke_service.py`, `act_helpers.py`,
  `idempotency.py`, `auth.py` — wait/resolve/plan/invoke split; keyed-hash idempotency (status
  only, never values); `dry_run`; `ACTION_OUTCOME_UNKNOWN`; one-call page + diff + next_actions
  + errors.
- `application/action.py` — click-and-wait-navigation, `stop_on_navigation`, `partial=true`,
  full DSL dispatch.
- `tests/unit/test_m1_*.py`, `tests/integration/test_m1_*.py` — T-001…T-045, T-109…T-115,
  T-348…T-354, T-400…T-403, T-405 coverage on deterministic fakes; T-033…T-035 and T-122 covered
  by mapping/CDP/frames tests plus a real-browser fixture (iframe + open/closed shadow roots).

## Evidence

```text
TESTS:        1050 passed + 10 real-browser smoke tests (skipped by default; 10/10 when enabled)
COVERAGE:     critical 100% line+branch (83 files); rest 91.87% (runtime minus critical)
DOMAIN:       identity/model/errors/bounds 100% line+branch
PRIME_CHECK:  139 registered · 103 PASS · 0 FAIL · 36 SKIPPED · strict exit 0
TIERS:        FOCUS 27/31 pass · CORE 34/40 pass · EXTENDED 42/68 pass
LINT:         ruff clean
FORMAT:       ruff format clean
TYPECHECK:    mypy strict clean (207 files, src+scripts)
IMPORTS:      architecture import gate green
PORTS:        4 outbound ports, 4 fakes
TDD-LOCK:     256 entries complete; 47 AC with oracles
ARTIFACTS:    reports/prime-check-full.json · reports/prime-check-full.txt · reports/sbom.txt
```

## Checker matrix

`prime_check.py` registers all **139** canonical gates:

| Tier | Registered | PASS | FAIL | SKIP |
|---|---:|---:|---:|---:|
| FOCUS | 31 | 27 | 0 | 4 |
| CORE non-FOCUS | 40 | 34 | 0 | 6 |
| EXTENDED | 68 | 42 | 0 | 26 |
| **Total** | **139** | **103** | **0** | **36** |

Full output: `reports/prime-check-full.json` and `reports/prime-check-full.txt`.
Gate status/reasons: `python scripts/prime_check.py --list`.
Checker spec: `docs/architecture/10-CHECKER.md`.

Skipped gates are explicit: `N/A(trigger absent)`, `pending M2/...`, or
`tool unavailable`. No fake-green, no `return GREEN`.

### M2 — events, extract, tasks

- `domain/{events,context_budget,find,outline,revision,signature,extraction*,coerce,regex,task,job}.py`; `application/{events,read,project,observe,ax,revision,cache,delta,extract*,schemas,extract_index,task*,collect,job*,reconcile,dispatch,artifacts,act_*}.py`; `ports/{events,schemas,artifacts}.py`; adapters `memory/schemas.py`, `fs/artifacts.py`, Playwright signature/rows.
- Revision is adapter-owned and view-independent; cache/delta/cursors share it. Event ring with push/pull, coalescing and honest `CURSOR_INVALID`. Observe compact/snapshot/none with 4k/50 and 16k/300 budgets. Typed extraction with canonical schema hash, registry, masking, limits, safe-regex timeout, frame/shadow scope. Task/job FSMs, claim-before-dispatch, collect pagination/dedupe, artifacts with retention, real reconcile. Auth gate rechecks live signature per action. 16-tool surface unchanged.
- Docs: `design/{ARCH-M2,TDD-LOCK-M2,PERF-LOCK-M2,SECURITY-M2}.md`, `docs/API-M2.md`, `openapi/mcp-tools.yaml`, `docs/RUNBOOK-M2.md`, ADR 0029–0042, reasoning/reviews 2026-11-07/08.

### M3 — profiles, state, checkpoint, auth handoff

- SQLite durable profiles/keys/state/dispatch (WAL, ciphertext-only, versioned migrations 001–003), derived profile status, ensure/open-by-name/attach/archive/delete, per-profile AEAD DEK + keyring→encrypted_file→env fail-closed chain, rotation revokes persistent home before epoch.
- Cookies/localStorage/sessionStorage/IDB/cache with encrypted vault, live-wins merge, budget/compress/prune, honest carrier truth; checkpoint autosave/recover/idle suspend/resume, read/write leases, 24h FakeClock + real persistent-context durability.
- Blocking handoff FSM (return/timeout/abort/cancel/attach/detach, single-use scoped tokens, result TTL), egress deny (loopback/private/metadata), OAuth/SAML redaction at every sink, auth epoch stale/conflict, durable dispatch log with process-keyed HMAC.
- Opt-in `state` toolset (19 tools: page_profile/page_storage/page_secret); core remains 16. 83 critical files at 100% line+branch.
- Docs: `design/{ARCH-M3,SECURITY-M3,TDD-LOCK-M3,M3-PLAN}` + FIX locks, `docs/API-M3.md`, OpenAPI 19 tools, `docs/{STATE,HANDOFF,TOOLSETS,RUNBOOK-M2}.md`, ADR 0043–0057, reasoning/reviews. Final Verifier PASS (P0/P1=0).

## Not done yet

- Named extraction schema registry (inline schema works; M2).
- Delta/cache/watch and events (M2).
- Multi-tab open/switch/close (single tab now; M6).
- Persistent browser profile across restarts / 24h (T-404; M3).
- Native human handoff console (full/assisted policy is explicit; M3/M7).
- File-upload path jail (T-045; M5 `path-escape-gate`).
- Real network/IDB/state/capture (M3–M5).
- Full load/soak and mutation gates (M8).

## Next

1. M4: network/transport (routes/HAR/WS/proxy/TLS); M5: observability/capture; M6: tabs/recovery/engine; M7: ergonomics/AX/native console; M8: hardening/evidence.
2. M3 residual P2/P3 (weak session-cookie oracle, skipped_steps rows, OpenAPI rotation result fields, evidence taxonomy line) are documented for M4 cleanup.
3. T-375/AC-043 (full=27) remains UNMET by design (16 core + 19 state); PERF-LOCK deferred to M8 (ADR 0034/0037).

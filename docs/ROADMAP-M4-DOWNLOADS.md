# ROADMAP — M4 residual + downloads (the only remaining scope)

**Status date:** 2026-11-26 · **Tier:** PRIME+ · **Standard:** `Mawyxx Prime V7.0.md`
(sha256 `ba9a22ab6a31879322491e94bfe08dedb9d7a0316b7b71a6045650ceaa5c513a`).
**Scope decision:** the program has exactly two workstreams — close the M4 residual
(Steps 5–8) and implement browser-initiated downloads. Everything else is out of
scope; existing working capabilities stay, but no new trace/video, screenshot/PDF,
permissions, dialogs, source, scenario, schema registry, eval, corporate SSO,
multi-tab/popup recovery, native console or upload expansion is built.

**Truth source:** `prime_check --strict` exit 0 + a valid evidence block. A stage is
done only when its gate is green; no stage is closed by a report alone.

**Current position (2026-11-27):** **M4 CLOSED** and **M5-DOWNLOADS CLOSED**. Fresh Verifier
PASS (`docs/reviews/2026-11-26-M5-FINAL-VERIFIER.md`), FULL `--strict` exit 0
(106 pass / 0 fail / 33 skip / 139), full suite **2145 passed / 15 skipped / 2160 collected**,
critical **126/126 at 100% with floor 126**, capture **24 of 26** (`full` 24 of 30, UNMET),
flaky pr/nightly green. ADR 0072 is implemented: `page_capture` is registered under the
`capture` profile, `openapi/mcp-tools.yaml` is 24 tools. The six P2/P3 residuals
(evidence attestation paths, delete-all truncation, sibling stale saved, suspend/resume
ledger, ephemeral staging visibility, Windows junction/reparse refusal) are fixed and
signed.

---

## 0. Legend and current baseline

| Mark | Meaning |
|---|---|
| ✅ | closed with a green gate |
| 🟡 | implemented but not signed (gate/evidence missing) |
| 🔴 | red (a gate fails now) |
| ⬜ | not started |
| 🔒 | blocked by an earlier stage |

| Area | Status | Fact |
|---|---|---|
| Step 1 SecureFile / ACL / FFI | ✅ | POSIX `0600`/`0700`, Windows protected DACL, verify, fail-closed; `ffi-safety-gate` |
| Step 2 WS transmit/close | ✅ | Guardian PASS; real WS smoke 1/1 |
| Step 3 SSE CDP | ✅ | real smoke 1/1; Guardian Step 3/4 PASS; full strict after the fixes green |
| Step 4 crash supervisor | ✅ | killed-child oracle; targeted 45 passed; full strict green |
| Step 5 flaky N=10 | ✅ | `runs=10`, 10 distinct `(pid, seed)` pairs, `ok=true`, no timeout; ADR 0071; `flaky-detector` |
| Step 6 critical scope | ✅ | `critical_file_floor: 126` (M5); M4 baseline was 109; `coverage-critical-100` green at 126/126 |
| Step 7 docs/ADRs | ✅ | ADR 0066a/0066b renamed and referenced; ADR 0071 present; P3 drift fixed; evidence paths refreshed |
| Step 8 fresh Verifier | ✅ | fresh session PASS; FULL `--strict` exit 0; 106 pass / 0 fail / 33 skip / 139; evidence valid |
| Downloads design | ✅ | `design/ARCH-DOWNLOADS.md`, `SECURITY-DOWNLOADS.md`, `TDD-LOCK-DOWNLOADS.md`, `docs/API-DOWNLOADS.md`, ADR 0072 |
| Downloads code | ✅ | D0–D6 implemented; `page_capture` 4 actions registered; openapi 24; capture 24/26; Verifier PASS |
| P2/P3 residual fixes | ✅ | evidence attestation paths, delete-all truncated/remaining, sibling stale saved, suspend/resume ledger, ephemeral staging visibility, Windows junction refusal |

**Current red gate:** none. `evidence-block`, `flaky-detector` (pr + nightly),
`coverage-critical-100`, `tdd-lock-gate`, `spec-parity-gate`, `decision-log-gate`,
`reasoning-gate`, `adversarial-gate`, `lint`, `format-check` are green on the final
tree. The M4 sign-off is `reports/m4.md`; the M5 strict log is
`reports/prime-check-strict-m5-final.txt`.

---

## 1. Dependency graph (strict order)

```
M4 baseline (Step 3/4 evidence) ──► Step 5 flaky N=10 ──► Step 6 critical 100%
        │                                                   │
        └───────────────────────────────────────────────────┴──► Step 7 docs/ADRs/evidence
                                                                        │
                                                                        ▼
                                                              Step 8 fresh Verifier
                                                              FULL --strict exit 0
                                                                        │
                                                                        ▼
                                              D0 domain ─► D1 store ─► D2 bridge
                                                                        │
                                                                        ▼
                                              D3 service ─► D4 surface ─► D5 wiring
                                                                        │
                                                                        ▼
                                              D6 gates/evidence ─► downloads Verifier
```

Rules:

- Builders run **sequentially** (no two builders editing the same tree).
- Writer ≠ Verifier; Guardian is a separate session; the final Verifier is a fresh
  session/model.
- No downloads production code before Step 8 is green — **Step 8 is green**, so
  D0 is authorized; the order below is still strict.
- No stage closes on a report; only a deterministic gate + evidence.

---

## 2. Stage M4-0 — unblock the baseline (S)

**Goal:** make the evidence honest before touching Step 5 behavior.

Tasks:

- [x] Run the full suite (not just collection) and record the real
      `passed / skipped / collected` → **1903 passed / 12 skipped / 1915 collected**.
- [x] Update `reports/evidence.md` counters to the measured run; no invented pass
      count.
- [x] Re-check the Step 3/4 sections: no stale `T-903 deferred to M5`, SSE real
      smoke, recording supervisor.
- [x] `python scripts/prime_check.py --only evidence-block` → PASS
      (106 pass / 33 skipped / 139 registered).

Exit: `evidence-block` green; the counter equals the measured run.

---

## 3. Stage M4-5 — flaky N=10 green (M)

**Goal:** A27 flaky detector is real, can fail, and is green within budget.

**Root cause of the red:** the detector runs the whole `tests/unit` suite in each
of 10 processes with `per_run_timeout_s=300`; on this machine every run is killed
at ~303 s. The runner itself is correct (13/13 tests pass) — the **suite/timeout
policy** is wrong, not the flaky logic.

Tasks:

- [x] Choose the PR profile — full `tests/unit` (180 s/run, 720 s total), bounded by an
      honest budget rather than an arbitrary subset; `nightly` = unit+integration+
      contract+security (600 s/run, 2400 s total). Recorded in `prime_check.config.yaml`,
      not in prose.
- [x] Keep `runs=10`, distinct `PAGEHAND_FLAKY_SEED`/`PYTHONHASHSEED`/`TZ`/run id,
      randomized order, mixed-outcome FAIL, timeout FAIL, no fake report.
- [x] Add `docs/adr/0071-flaky-detector-n10.md` (6 fields, ≥2 options: bounded PR
      suite vs full suite with a larger budget; nightly full).
- [x] Prove the negative control catches a seed-dependent failure.
- [x] `python scripts/prime_check.py --only flaky-detector` → exit 0,
      `reports/flaky.json` `ok=true`, exactly 10 distinct `(pid, seed)` pairs,
      no `timeout` (pr 219.8 s, nightly 260.2 s).
- [x] CI: PR job (bounded) + nightly (full); same command local/CI.
- [x] Refresh evidence with the detector result.

Exit: flaky gate green, ADR 0071 present, report honest, CI job defined.

**Do not:** raise `per_run_timeout_s` to 900 and call the full suite “≤5 min”; that
violates A27’s budget and hides the real cost.

---

## 4. Stage M4-6 — critical scope 100% (M/L)

**Goal:** the configured `critical_scope` is 100% line+branch, with a file-count
floor and no pragma/exclusion tricks.

Tasks:

- [x] Critical scope policy: stream/recording/secure-file owners are included;
      transport/route/export remain M5 scope by ADR 0066a and are **not promoted** —
      the 109-file floor protects the current scope.
- [x] No uncovered critical lines required new branch tests; the existing 100% is
      maintained; no `# pragma: no cover`, no `istanbul ignore`, no composition/adapters
      exclusion.
- [x] Set a **file-count floor** in the checker/config so deleting a file cannot
      make 100% easier → `coverage.critical_file_floor: 109`, two-sided
      (`test_floor_is_a_two_sided_boundary`, `test_floor_rejects_scope_shrinkage`).
- [x] Reconcile the two evidence numbers (`109` vs the stale `99` line); no `99 files`
      line remains.
- [x] `--only coverage-critical-100` and `--only coverage-rest-90` green.

Exit: critical 100% line+branch, floor enforced, no exclusions, evidence matches the
measured count.

---

## 5. Stage M4-7 — docs, ADRs and evidence (M)

**Goal:** the docs match the code and the decisions are traceable.

Tasks:

- [x] Fix duplicate ADR 0066: renamed to `0066a-m4-critical-scope-narrowing.md` and
      `0066b-m4-transport-guard-redirect-egress.md`, every reference and the ADR map
      updated (map rows now point at the real filenames; no caveat).
- [x] ADR 0071 from Stage M4-5; ADR 0072 present and its numbering note corrected.
- [x] `openapi/mcp-tools.yaml`, `docs/API-M4.md`, `docs/NETWORK.md`,
      `docs/TRANSPORT.md`, `docs/TOOLSETS.md`, HLD/architecture and runbook verified in
      sync (no M4 surface change; `spec-parity-gate` PASS); runbook `RUNBOOK-M4.md` added.
- [x] Fix the reproducible Guardian P3 drift: `99` vs `109`, reasoning/adversarial keys
      refreshed to `2026-11-26-M4-RESIDUAL-CLOSE`, `reports/m4.md` carries a SUPERSEDED
      banner, `reports/evidence-rendered.txt` is marked SUPERSEDED. The `record_missing`
      prose was checked and is not reproducible (no edit).
- [x] `--only spec-parity-gate`, `--only decision-log-gate`, `--only reasoning-gate`,
      `--only adversarial-gate`, `--only evidence-block` green (plus `tdd-lock-gate`
      after the link-only hash regen).

Exit: docs/spec/ADR/evidence agree; no dangling duplicate number; no stale date.

---

## 6. Stage M4-8 — fresh Verifier (L) — ✅ CLOSED

**Goal:** an independent sign-off, not a self-review. **Status: CLOSED 2026-11-26.**

Tasks:

- [x] Fresh session/model, FULL-READ the standard, confirm V7.0.
- [x] Two-Agent adversarial: bounds, atomicity, isolation, config guard, spec parity;
      `docs/reviews/2026-11-26-M4-FINAL.md` with 8 concrete test/gate references.
- [x] FULL `python scripts/prime_check.py --strict` → exit 0
      (`reports/prime-check-strict-m4-final.txt`).
- [x] Evidence block valid; no hidden N/A; no P0/P1; `reports/m4.md` updated.
- [x] Final sign-off: M4 residual **CLOSED** (106/0/33/139; tests 1903/12/1915;
      critical 109/floor 109; flaky pr/nightly green).

Exit: strict exit 0 + fresh Verifier PASS + evidence. Downloads D0 is now authorized.

---

## 7. Stage D0–D6 — downloads — ✅ DONE

**Entry criteria (met):** M4-8 green; design frozen; `page_capture` is registered in the
`capture` profile (24 of 26); `openapi/mcp-tools.yaml` is 24 tools (`full=30` target stays
UNMET). D0 started with domain + locked tests.

Design: `design/ARCH-DOWNLOADS.md`; locked tests: `design/TDD-LOCK-DOWNLOADS.md`
(T-1000…T-1056); contract: `docs/API-DOWNLOADS.md`; ADR 0072.

| Phase | Work | Status | Gate / exit |
|---|---|---|---|
| **D0** | `domain/errors`, `download_name`, `download_state` | ✅ | unit + `param-bounds-gate` |
| **D1** | `ports/downloads`, FS jail (prepare/temp/publish/discard/delete/usage/sweep) | ✅ | `path-escape`, `atomicity`, `retention` |
| **D2** | Playwright bridge, early buffer, popup, session layout/binder, driver options | ✅ | `live-surface`, real smoke 1/1 |
| **D3** | `application/downloads`, audit, views, MIME, `page_wait_for(download)` | ✅ | `trust-pipeline`, `pii-log-scan` |
| **D4** | `page_capture` surface, registry/toolset, `page_capabilities`, openapi/docs | ✅ | `spec-parity`, `param-bounds` |
| **D5** | composition, config/env validation, startup sweep | ✅ | `config-valid`, `retention` |
| **D6** | critical_scope/floor 126, evidence, FULL run, fresh Verifier | ✅ | `coverage-critical-100`, `evidence-block`, strict exit 0 |

**Downloads exit criteria — met:**

- `page_capture` works in `capture`: attachment, direct navigation, `blob:`/`data:`,
  JS-generated, parallel/repeated, popup-bounded.
- `download_save` publishes exact bytes with sha256 and verified `0600`/DACL;
  `download_delete`/retention work; session IDOR closed.
- Any extension; nothing executed/opened/uploaded; no URL-fetch action.
- `capture` 24/26; `full=30` UNMET; FULL `--strict` exit 0; fresh Verifier PASS.

### 7.1 Post-M5 backlog (no feature work outstanding)

The agreed feature scope is complete. Remaining work is operational/optional:

1. **Run GitHub Actions** (`check`, `windows-secure-file`, `flaky`, nightly) and record
   the run URLs. This is the only unproven CI claim; local strict is green.
2. **Decide `full=30`**: keep it honestly UNMET (current) or write a scope ADR that
   cancels the six remaining tools. Do not silently relabel.
3. Optional P3 hardening already disclosed: bounded delete-all `remaining` count is an
   extra walk when truncated; real Windows symlink (not junction) relies on Ubuntu CI;
   ephemeral pre-save body is in OS temp outside the jail/quota.
4. No new tools: trace/video, screenshot/PDF, permissions, dialog, source, scenario,
   schema, eval, corporate SSO, multi-tab recovery, native console, upload expansion.

---

## 8. Program definition of done

- [x] M4 residual Steps 5–8 closed: strict exit 0, evidence valid, fresh Verifier PASS
      (106/0/33/139; critical 126/floor 126 at M5).
- [x] Downloads implemented per D0–D6: all locked tests green, real browser smoke,
      strict exit 0, evidence valid, fresh Verifier PASS (2145/15/2160).
- [x] No scope creep: trace/video, screenshot/PDF, permissions, dialogs, source,
      scenario, schema, eval, corporate, multi-tab/recovery, native console, upload
      expansion were **not** added.
- [x] Six P2/P3 residuals fixed: evidence attestation paths, delete-all truncation,
      sibling stale saved, suspend/resume ledger, ephemeral staging visibility,
      Windows junction/reparse refusal.
- [ ] `full=30` is honestly UNMET (current) and may be left as a scope fact or
      explicitly CANCELLED by a scope ADR — never silently re-labelled.

---

## 9. Risks and blockers

| Risk | Impact | Mitigation |
|---|---|---|
| Server restarts cut long sessions | lost builder work | short phases, one builder at a time, checkpoint after each gate |
| Windows CI job never executed | DACL/flaky CI claims unproven | run `check`, `windows-secure-file`, `flaky`, nightly; record run URLs; keep explicit NOT_RUN until then |
| `full=30` ambiguity | doc/code drift | keep UNMET until a scope ADR changes it |
| Ephemeral pre-save body outside jail/quota | temp disk use before save | `staging_mode=engine_temp`/`engine_temp_outside_jail` exposed in `download_policy`; pre-write CDP cap is revisit-if |
| Bounded `delete(all=true)` `remaining` count | extra walk when truncated | disclosed P3; second call finishes |
| No git baseline | diff-100/blast-radius N/A | frozen lock hashes + explicit review; do not claim diff-100 |

**Resolved blockers (kept as history):** Step 5 flaky timeouts (M4-5, ADR 0071 +
bounded `pr`/`nightly` profiles), stale evidence counters (M4-0 measured run),
ADR 0071 missing (written in M4-5), duplicate ADR 0066 (renamed to 0066a/0066b in M4-7).

---

## 10. What we deliberately do not do

- No `page_trace`, `page_scenario`, `page_schema`, `page_eval`, `page_dialog`,
  `page_source`.
- No screenshot/PDF/permissions actions under `page_capture`.
- No corporate SSO, multi-tab/popup recovery, native console.
- No upload expansion, no raw HTTP client, no URL-fetch download.
- No per-profile download policy, AV/CDR, or pre-write byte cap in v1.
- No new top-level tool: downloads live in `page_capture`.

---

*End of ROADMAP-M4-DOWNLOADS.*

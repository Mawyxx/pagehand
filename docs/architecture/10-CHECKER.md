# 10 — Mawyxx Checker (139 gates)

**Status:** implemented · **Maturity:** full registry · **Command:** `python scripts/prime_check.py`
**Config:** `prime_check.config.yaml` · **Evidence:** `reports/prime-check-full.json`

The checker registers the canonical **139** gates:

```
139 = FOCUS 31 + CORE non-FOCUS 40 + EXTENDED 68
```

Every gate is either:

- **PASS** — a real check ran and succeeded;
- **FAIL** — a real check ran and failed;
- **SKIP** — explicit `N/A(trigger absent)`, `pending M<n>`, or `tool unavailable`.

There is no `return GREEN`, no always-pass stub and no fake skip.

---

## 1. Current matrix

| Tier | Registered | PASS | FAIL | SKIP |
|---|---:|---:|---:|---:|
| FOCUS | 31 | 23 | 0 | 8 |
| CORE non-FOCUS | 40 | 33 | 0 | 7 |
| EXTENDED | 68 | 31 | 0 | 37 |
| **Total** | **139** | **87** | **0** | **52** |

**CORE total (71)** = FOCUS 31 + CORE non-FOCUS 40 → **56 PASS**, **0 FAIL**, **15 SKIP**.

Artifacts:

- `reports/prime-check-full.json` — machine-readable matrix;
- `reports/prime-check-full.txt` — human-readable matrix;
- `reports/tdd-lock.sha256` — regression lock baseline;
- `reports/coverage-baseline.txt` — coverage ratchet baseline;
- `reports/sbom.txt` — dependency inventory.

## 2. Command contract

```bash
python scripts/prime_check.py              # run all 139 gates
python scripts/prime_check.py --list       # list gate → ACTIVE/SKIP(reason)
python scripts/prime_check.py --only lint  # one gate
python scripts/prime_check.py --json       # machine-readable report
python scripts/prime_check.py --strict     # fail on non-N/A skips
python scripts/prime_check.py --evidence   # print evidence template
```

Exit codes:

- `0` — no FAIL (skips are reported);
- `1` — at least one FAIL, or `--strict` with non-N/A skips;
- `2` — checker registry/config error.

## 3. Gate groups

| Group | Gates |
|---|---|
| PREFLIGHT | stack-detect, config-valid, ci-parity |
| STATIC | lint, typecheck, format-check, dead-code, file-size, cyclomatic |
| ARCH | import-graph, port-surface, package-cohesion, import-boundaries, deterministic-runtime, anti-null, anemic-mutation, di-purity, composition-root, no-string-sql, no-ddl, di-graph, dto-boundary, inbound-port, plugin-boundary, event-contract, handler-purity, anti-fork, behavior-ssot, immutability, context-leak |
| TESTS | taxonomy, intent-lock, tdd-lock, test-quality, regression-lock, pytest-unit, pytest-integration, pytest-contract, pytest-property, live-surface, no-swallow, checker-integrity, ignored-test, err-variant, test-matrix, boundary-value, negative-path, fsm-transition, flaky-detector, exclude-honesty, e2e-only, concurrency, crash-recovery, scenario-matrix |
| SECURITY | gitleaks-history, no-secrets, dependency-audit, no-debug, zta, trust-pipeline, idor, mass-assign, path-escape, static-security, pii-log, session-token, ci-harden, security-headers, cors-csrf, sbom, injection-fuzz, ssrf, channel-secret, iac-scan, webhook, upload, notification, pii-inventory, secret-validation |
| COVERAGE | coverage-critical-100, coverage-diff-100, coverage-rest-90, coverage-ratchet, no-pragma |
| DATA | migration-path-only, schema-drift, api-contract-drift, snapshot-contract, tx-isolation, lock-order, backfill |
| INFRA/OPS | docker-security, compose-security, prod-config, health |
| PERFORMANCE | perf-budget, query-hygiene, pagination, cache-policy, resource-bounds |
| API | api-hygiene, rate-limit |
| OBSERVABILITY | metrics-cardinality, log-sampling |
| RESILIENCE | retry-policy, breaker-config, error-budget |
| CONCURRENCY | async-safety |
| PLATFORM | graphql, websocket, search, i18n, pci |
| SAFETY | tls-min-version, clang/cppcheck/clippy, cert-forbidden |
| DEPTH | reasoning, adversarial, decision-log |
| OUTPUT | evidence, mutation-critical |

## 4. Skip policy

Allowed reasons:

- `N/A(trigger absent)` — no HTTP, Docker, DB, UI, webhooks, native code, etc.;
- `pending M<n>` — feature not implemented yet; becomes active at its milestone;
- `tool unavailable` — external tool not installed (e.g. gitleaks).

Forbidden:

- `return GREEN`;
- a gate that only checks file existence when it promises semantics;
- hiding a failing check as `SKIPPED` without a reason;
- `SKIPPED` for a trigger that is actually present.

## 5. Checker integrity

`checker-integrity-gate` scans `scripts/*.py` (except itself) for fake-green markers.
The checker also validates its own registry:

- exactly 139 gates;
- unique IDs;
- every active gate has a runner;
- every skipped gate has a reason.

## 6. Activating a gate

1. Implement the real check function in `scripts/prime_check.py`.
2. Add it to `CHECKS`.
3. Change the registry entry from `skip` to the check key.
4. Remove the skip reason or replace it with `pending M<n>` only if the check is not possible yet.
5. Run `python scripts/prime_check.py --only <gate>`.
6. Update `reports/prime-check-full.json` and the matrix above.

## 7. FULL exit

`--strict` fails while any `pending` gate remains. Current: **18 non-N/A skips**
(pending M1–M8 plus `gitleaks-history`); all other skips are `N/A(trigger absent)`.
That is intentional: FULL green is not claimed until the product catches up with the checker.
The default run proves that every currently applicable gate is real and green, and every
skipped gate is explicit.

---

*End of 10-CHECKER.*

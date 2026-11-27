# PERF-LOCK — M4 (network records, routes, streams, transport, export)

**Tier:** PRIME+ · **Trigger:** A62 (list/query/hot path/large payload) + A48 (bounded lists)
+ A54 (latency budget). `perf-budget-gate` maps every P-id either to a test or to an explicit
`Deferred(ADR 0065, M8)`; a threshold without a test is not a test.

**Status (ADR 0065):** P-400…P-409 are **Deferred(ADR 0065, M8)** — no wall-clock p95 is
claimed. P-410/P-411 are deterministic byte bounds over the production recorder and are
measured now (`tests/perf/test_m4_net_perf.py`, `reports/perf-m4.json`). The M8 real-browser
harness owns latency/soak/spike because a local single-client MCP cannot produce that load
honestly (A27/A62).

**Common rules**

- Harness: `pytest -m perf` + `time.perf_counter_ns`; 10 warmup iterations, 100 measured
  (or the stated duration); p50/p95/p99 from the recorded samples.
- Environment recorded per run: CPU model, RAM, OS, Python 3.12, commit sha, fixture seed.
- **Baseline:** the first green M4 run writes `reports/perf-m4.json`; it is frozen as the
  baseline before the lock executes. Absolute ceilings below are the contract; a regression
  beyond **+30 %** against the baseline fails unless an ADR records the reason.
- Data is generated, not hand-written: records/headers/bodies/frames with fixed seeds.
- Error rate target is 0 for every measured call; a non-zero error fails the run.
- Memory is `tracemalloc` peak (in-process) or process RSS for the file writer; the ceiling
  is per test, not global.
- A test that cannot distinguish a real implementation from a stub (e.g. a no-op list) is
  invalid: every perf test also asserts a correctness fact (count/first/last/sha256).

---

| id | load_model | target (records / bytes / frames / rps) | oracle (p95 / p99 / error / memory) | data volume | duration | baseline |
|---|---|---|---|---|---|---|
| **P-400** | constant, single client | `page_net(list)` 100-record page over 2 000 records | **Deferred(ADR 0065, M8)** — wall-clock p95/p99 needs a real-browser producer; no honest local harness in M4 | 2 000 records × 12 fields, 20 % with bodies | — | — |
| **P-401** | constant, single client | `page_net(list)` 100-record page over 10 000 records (cap) | **Deferred(ADR 0065, M8)** — scaling p95 requires the M8 load harness | 10 000 records, 5 filters | — | — |
| **P-402** | constant, single client | `page_net(get)` body page | **Deferred(ADR 0065, M8)** — p95 of the 2 MB body page is not measurable without the M8 harness | one 2 MB body | — | — |
| **P-403** | constant, single client | `page_ws(frames)` 200-frame page | **Deferred(ADR 0065, M8)** — frame p95 deferred with the real-browser harness | 5 000 frames × 1 KB | — | — |
| **P-404** | constant, single client | `page_route` match at 500 rules | **Deferred(ADR 0065, M8)** — per-match p95 deferred; unit correctness stays covered | 500 rules | — | — |
| **P-405** | constant, single client | `page_net(export)` HAR 1.2 | **Deferred(ADR 0065, M8)** — export p95/RSS needs the M8 harness and a controlled disk profile | 20 MB HAR | — | — |
| **P-406** | streaming producer | 1 GB response body capture | **Deferred(ADR 0065, M8)** — 1 GB producer requires the M8 browser harness; byte bounds are unit-tested now | 1 GB stream | — | — |
| **P-407** | constant, parallel tabs | 10 tabs × 1 000 records, interleaved `page_net(list)` | **Deferred(ADR 0065, M8)** — parallel-tab p95 requires the M8 harness | 10 000 records / 10 tabs | — | — |
| **P-408** | soak ≥ 1 h | recorder + export churn | **Deferred(ADR 0065, M8)** — no honest soak before a real-browser harness and a CI budget; memory/fd/conn leak must be measured, not guessed | — | — | — |
| **P-409** | spike | burst of 1 000 requests then idle | **Deferred(ADR 0065, M8)** — a local MCP has no burst source without a real browser + traffic generator | — | — | — |
| **P-410** | constant, generated | 2 000 × 2 MB captured bodies against `body_bytes_max=4 MB` | `inline_bytes ≤ body_bytes_max` · spilled/truncated counters honest · error 0 | 2 000 records × 2 MB generated | deterministic, 2 000 appends | `test_p410_inline_body_budget_2000x2mb` · `reports/perf-m4.json` |
| **P-411** | constant, generated | durable NDJSON with `disk_bytes_max=4 KB` | file ends at a complete line · `disk_truncated=true` · `disk_bytes == len(file)` | 12 records × 128 B body | deterministic, 12 appends | `test_p411_durable_cap_ends_on_a_complete_line` · `reports/perf-m4.json` |

---

## Mapping

| P-id | Test | AC / law | Notes |
|---|---|---|---|
| P-400 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)** |
| P-401 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)** |
| P-402 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)** |
| P-403 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)** |
| P-404 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)** |
| P-405 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)** |
| P-406 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)** |
| P-407 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)** |
| P-408 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)**; exit `soak 1 h no leak` |
| P-409 | — | A62 · ADR 0065 | **Deferred(ADR 0065, M8)**; exit `spike recovers` |
| P-410 | `tests/perf/test_m4_net_perf.py::test_p410_inline_body_budget_2000x2mb` | A48/A54 · ADR 0065 | byte bound + honest spill counters |
| P-411 | `tests/perf/test_m4_net_perf.py::test_p411_durable_cap_ends_on_a_complete_line` | A42/A63 · ADR 0065 | complete-line cap + truncated flag |

## Non-goals / honesty

- No p95 is claimed for **browser-driven** navigation latency in M4; that budget belongs to
  M8 (`T-080…T-082`, ADR 0037) and to the navigation supervisor, not the recorder.
- No throughput (RPS) claim: the MCP client is single-threaded per call and the local server
  is not a network service. P-407 measures concurrency across tabs, not RPS.
- `P-405` measures the writer with a warm page cache; a cold-disk run is recorded but is not
  the gate (filesystem variance is not product behavior).
- A run that cannot reproduce the baseline environment records `env_mismatch=true` and the
  gate treats the delta as advisory, never as green.

## Evidence template (A26)

```
perf: P-410/P-411 in reports/perf-m4.json · env=<cpu/ram/os/python> · baseline=first-green
P-410 inline body budget: inline_bytes=… ≤ body_bytes_max=… · spilled=… · truncated=0
P-411 durable cap: file_bytes=… ≤ disk_bytes_max=… · lines=… · truncated=true
P-400..P-409: Deferred(ADR 0065, M8)
soak/spike: Deferred(ADR 0065, M8)
```

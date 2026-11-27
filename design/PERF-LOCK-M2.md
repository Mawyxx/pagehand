# PERF-LOCK — M2

**Tier:** PRIME+ · **Trigger:** A48 hot read path, A62 latency budget, watch overhead.

| id | load_model | target / concurrency | oracle | data | duration | baseline |
|---|---|---|---|---|---|---|
| P-200 | repeated observe, warm cache | 1 client, 100 reads | N/A(deferred-perf, ADR 0037, sunset M8) | 300 elements / 50 forms | deferred | M1 snapshot p95 |
| P-201 | cold snapshot | 1 client, 20 reads | N/A(deferred-perf, ADR 0037, sunset M8) | 2000 elements / 16k text | deferred | M1 snapshot p95 |
| P-202 | typed extraction | 1 client, 10 runs | N/A(deferred-perf, ADR 0037, sunset M8) | 1000 rows × 6 cols | deferred | none |
| P-203 | watch idle | 1 client, 60 s | N/A(deferred-perf, ADR 0034, sunset M8) | idle page, 2 watches | deferred | idle snapshot |
| P-204 | batch act | 1 client, 100 actions | N/A(deferred-perf, ADR 0037, sunset M8); structural oracle `test_p204_batch_act_one_extract_100_actions` proves one extract/batch | form page | deferred | M1 act |
| P-205 | context budget | 1 client, 1000 rows | N/A(deferred-perf, ADR 0037, sunset M8) | 1000 rows | 1 run | T-398 |

**Rules:** thresholds are oracles; unit tests assert call counts and bytes. No
entry claims a measured p95 until a reproducible real-browser harness exists
(ADR 0037). `N/A(deferred-perf, ADR <id>, sunset <milestone>)` is mandatory for
every unmeasured row; `perf-budget-gate` maps every P-id either to a test or to
such a deferral. Fake clocks/pages are used for TTL/settle only and are never a
`real_browser` timing oracle.

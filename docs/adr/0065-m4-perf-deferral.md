# ADR 0065 — Defer M4 wall-clock p95 perf entries (P-400…P-409) to M8

**Status:** accepted (deferral). Deterministic byte-bound perf entries P-410/P-411
are measured now in `tests/perf/test_m4_net_perf.py` and
`reports/perf-m4.json`. The wall-clock p95/soak/spike rows are not claimed.

## CONTEXT
`design/PERF-LOCK-M4.md` lists P-400…P-407 as p95/p99 budgets over pure
in-process recorder work, and P-408/P-409 as soak/spike. The slice has no
real-browser traffic generator and no stable process supervision harness, so a
local MCP client cannot honestly produce 2 000/10 000-record browser load, a
20 MB export at a controlled rate, a 1 GB streamed response, or a one-hour soak.
Measuring those rows on a CI runner with a fake producer would test the harness,
not the product, and would be flaky under shared-runner scheduling noise (A27).

## OPTIONS
1. **Claim the p95 numbers from a one-off local run.** Rejected: a single
   unrecorded run is not a baseline, cannot separate product cost from runner
   noise, and would turn an untested target into a false green (A62).
2. **Build a synthetic in-process load harness and mark the numbers measured.**
   Rejected for M4: the browser is the producer in the real path; a synthetic
   producer would not exercise Playwright, IPC or the recorder bridge, so the
   p95 would describe a different system.
3. **Drop the rows silently.** Rejected: a missing PERF-LOCK entry must fail
   `perf-budget-gate`, not disappear; deleting a frozen claim needs this ADR.
4. **Defer the wall-clock rows to M8, measure the deterministic byte bounds now,
   and make the gate read BOTH locks (chosen).** P-410/P-411 are exact,
   repeatable assertions (inline budget never exceeded; durable file ends at a
   complete line) with a real baseline artifact. P-400…P-409 carry an explicit
   `Deferred(ADR 0065, M8)` token that the gate resolves to this ADR and its
   sunset; the M8 real-browser harness owns the remaining numbers.

## CHOICE
- P-400…P-407 (p50/p95/p99 wall clock) and P-408/P-409 (soak/spike) are marked
  `Deferred(ADR 0065, M8)` in `design/PERF-LOCK-M4.md`; no p95 is emitted.
- P-410 (2 000 × 2 MB generated bodies → `inline_bytes ≤ body_bytes_max` with
  honest spill counters) and P-411 (durable cap stops at a complete line) are
  measured by `tests/perf/test_m4_net_perf.py`; the first green run is recorded
  in `reports/perf-m4.json`.
- `perf-budget-gate` reads every `design/PERF-LOCK-*.md`, accepts a deferral
  only when its ADR exists and contains a sunset, and requires a mapped test for
  every non-deferred row. An M4 lock entry cannot silently pass without either.

## REASON
The honest M4 performance claim is a bound, not a latency curve: the journal
must not exceed its documented byte budgets, and an overflow must be visible.
Those facts are deterministic and cheap to prove. Latency under browser load is
an M8 concern with a real traffic source; deferring it with a sunset keeps the
claim falsifiable instead of decorative.

## TRADE-OFF
- M4 ships without a measured p95 for `page_net(list)`, export, streams or the
  route matcher. A regression in those paths is caught only by unit/integration
  oracles until M8.
- The baseline artifact contains environment and byte counts, not timings, so it
  cannot be compared to a future p95; M8 must publish a new baseline under a new
  ADR/lock update.

## REVISIT-IF
- A real-browser load generator and a CI perf budget exist (M8): re-measure
  P-400…P-409, replace the deferral tokens, and record the new baseline.
- The MCP transport becomes a networked service with a burst source: P-409 spike
  becomes measurable without a fake producer.
- Byte budgets themselves change: P-410/P-411 tests and `NetworkBounds` must be
  updated together. Sunset: **M8**.

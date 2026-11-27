# ADR 0037 — M2 performance entries are deferred, not fake-measured

**Status:** accepted · **Date:** 2026-11-07 · **Supersedes:** ADR 0034 for P-204 · **Sunset:** M8

## CONTEXT

`design/PERF-LOCK-M2.md` lists six entries (P-200…P-205). Only P-204 had a test,
and that test ran 20 **fake** actions while carrying the `real_browser` marker and
claiming `latency_p95 ≤ 500 ms`. The other five entries had no test at all. A fake
page cannot prove a browser latency or the one-extract-per-action contract under a
real engine, so the measured claim was dishonest (A62/A34).

## OPTIONS

1. **Measure all entries on a real browser now.** Rejected for this fix: the CI
   image has no installed Playwright browser, so the harness cannot produce a
   reproducible p95 and would either skip silently or fake the number again.
2. **Keep the fake p95 claim.** Rejected: it is exactly the theatre the Verifier
   flagged; a fake clock/page cannot be a `real_browser` oracle.
3. **Defer every PERF-LOCK entry explicitly with a sunset, keep only behavioural
   oracles.** Chosen: call counts, byte budgets and artifact routing remain proven;
   no timing number is claimed until a real-browser harness exists.

## CHOICE

All six P-ids are marked `N/A(deferred-perf, ADR 0037, sunset M8)` in the lock.
`test_p204_batch_act_one_extract_100_actions` keeps the structural oracle (100
actions, exactly one extraction) but no longer measures or asserts wall time and
no longer carries the `real_browser` marker. P-203/T-209 CPU deferral from ADR
0034 remains in force.

## REASON

Honesty beats a green-looking number (A26/A62). The structural oracle still fails
if a regression adds an extra extraction per action; the deferred rows state the
missing measurement and the date when it must be revisited.

## TRADE-OFF

No latency regression is detectable until M8. A slow extraction passes while the
structural call-count oracle stays green. Accepted because an unmeasured fake p95
detects nothing either and falsely reassures.

## REVISIT-IF

- CI gains a reproducible headless browser with installed engines, or
- a product SLA needs a p95 for read/act, or
- M8 arrives (whichever is first): replace each deferred row with a real
  `real_browser` test or a new ADR with a later sunset.

# ADR 0034 — M2 perf oracle deferral (P-203 watch idle CPU / T-209)

## CONTEXT

`design/PERF-LOCK-M2.md` defines P-203 (`watch idle`, `cpu_pct ≤ 5`) and T-209's oracle is
`cpu_pct`. The M2 harness runs deterministic fakes on a shared CI-like machine; there is no
reliable per-watch CPU accounting and no browser-capable runner attached to this task. The
older exception text claimed the CPU run "lives under the `real_browser` marker on a
browser-capable machine", which was not true — no such measurement exists.

## OPTIONS

1. **Measure `time.process_time()` over a wall window on the fake fixture.** Rejected: the
   number measures the pytest process doing nothing, not the watch; it would be a fake oracle.
2. **Add psutil/cgroup accounting and a 60 s idle run.** Rejected for M2-FIX2: new dependency,
   CI is not isolated, and a 60 s sleep-based measurement contradicts the deterministic
   harness. This is an M8 load/soak concern.
3. **Declare the perf entry deferred and keep only the behavioral oracle now (chosen).**
   `test_watch_idle_does_no_work` proves no extraction/action is issued while idle; the
   `cpu_pct` claim is not made.

## CHOICE

Option 3. T-209 and P-203 are recorded as `N/A(deferred-perf, ADR 0034, sunset M8)`. The
`real_browser` marker exists and P-204 is measured under it on the local fixture (one
extraction per action batch + p95 threshold). No "measured CPU" claim remains in evidence,
reasoning or the lock.

## REASON

AX2/A34: an oracle must be falsifiable and honest. A CPU percentage produced by an untrusted
window is not evidence. The behavior (idle watch does no work) is still proven by a test; the
resource claim moves to the milestone that can measure it.

## TRADE-OFF

- P-203 has no numeric CPU oracle until M8; a watch that burns CPU while idle would not fail a
  numeric gate (the no-work call-count test still catches the common regression).
- One perf entry is honestly N/A instead of green, so the evidence denominator stays truthful.

## REVISIT-IF

- M8 adds a real-browser runner with isolated CPU accounting and a soak model; then replace the
  N/A with a measured `cpu_pct` entry and remove the sunset.

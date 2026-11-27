# ADR 0062 — Route precedence erratum: stable (-priority, insertion)

## CONTEXT
T-840 freezes route precedence as "higher priority first, then insertion order" but its
oracle expects `[r2, r3, r1]` for rules added `r3, r1, r2` with priorities `r3=20`,
`r2=20`, `r1=10`. A stable `(-priority, insertion)` sort yields `[r3, r2, r1]`, and that is
also what the test's `fails_first: "last-added wins"` forbids. The implementation, ARCH-M4
§5/§19 and NETWORK §3 all use the stable sort; the locked expected order is the outlier.

## OPTIONS
1. **Change the implementation to produce `[r2, r3, r1]`.** Rejected: it would make a later
   equal-priority rule jump ahead of an earlier one, i.e. "last-added wins", which the test
   itself declares a failure and which makes rule order unstable.
2. **Remove priority and use insertion only.** Rejected: priority is required for explicit
   override and is already in NETWORK §3/ARCH-M4.
3. **Correct T-840 to `[r3, r2, r1]` with an ADR erratum; keep the lock id and its
   falsifiability.** Chosen: the behavior stays stable and deterministic; the oracle now
   matches the only rule consistent with its own name and fails_first.

## CHOICE
- Precedence is a stable sort by `(-priority, insertion_index)`; the first match alone is
  applied; changing insertion order changes only equal-priority ties.
- T-840 keeps its id, family, input and priority; `oracle.assert` and `expected` are corrected
  to `[r3, r2, r1]`, with an `erratum` note referencing this ADR.
- No other locked test is changed. The route implementation and tests already follow the
  corrected order.

## REASON
A lock that contradicts its own `fails_first` and the accepted design is not a stronger test;
it is a false oracle. Correcting the expected order preserves the test's purpose (stable,
priority-aware, single-winner precedence) and keeps the implementation honest.

## TRADE-OFF
- The M4 lock hash changes; `reports/tdd-lock-m4.sha256` must be regenerated.
- A reader comparing T-840 to an older copy will see a different order; the `erratum` note
  and this ADR make the change explicit.
- No production behavior changes, so no migration or feature flag is needed.

## REVISIT-IF
- A future product requirement makes "last-added wins" intentional; then change the design,
  ADR and all route tests together, not just the oracle.
- Route rules become persisted profile state with a different tie-breaker; record a new ADR
  and a migration plan.

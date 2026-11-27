# ADR 0040 — mutation-critical is deferred; invariant tests are the current oracle

**Status:** accepted · **Date:** 2026-11-07 · **Sunset:** M8

## CONTEXT

`mutation-critical` needs a mutation runner (for Python, mutmut/cosmic-ray) and
an invariant-scoped test harness. Neither is installed in this environment, and
a partial mutation run over non-invariant code would not prove the invariant
kill rate required by A28.

## OPTIONS

1. **Adopt a mutation runner now and gate every invariant.** Rejected for this
   fix: the tool is absent, and adding a new dev dependency plus a full CI job
   is a milestone-sized change, not a P1 correction.
2. **Report a fake kill rate.** Rejected: it is exactly the theatre A28/A22
   forbid.
3. **Keep the gate registered as SKIPPED with reason and sunset.** Chosen; the
   existing invariant tests (FSM edges, auth gate, dispatch atomicity, bounds)
   remain the active oracles.

## CHOICE

`mutation-critical` stays registered with `SKIPPED(ADR 0040, sunset M8)` and is
listed in `reports/evidence.md` under `skip_reasons`.

## REASON

Visible deferral preserves honesty; the invariant tests still fail when the
behaviour changes, even though no mutation score is claimed.

## TRADE-OFF

Surviving mutants on invariants are not measured until M8. Test strength is
proven by the named invariant tests, not by a score.

## REVISIT-IF

- a mutation runner is available in CI, or
- CRITICAL tier is requested for this capability, or
- M8 arrives: enable it on `critical_scope` only and record the kill rate.

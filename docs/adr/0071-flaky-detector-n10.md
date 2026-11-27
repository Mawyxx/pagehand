# ADR 0071 — Flaky detector: bounded PR profile, nightly full profile (N=10, separate processes)

## CONTEXT

A27 requires the flaky detector to run the same suite ten times in **separate
processes** with randomized order, seed and clock/TZ — not three times in one process.
The repository shipped that shape (ADR 0071 was reserved for it), but the cost profile
was wrong in two directions:

1. The budget was `per_run_timeout_s: 300` × `total_budget_s: 900` with
   `runs: 10, concurrency: 4`. Ten runs need three waves, so the total budget was
   exactly `3 × 300` — **zero slack**. One slow run consumed the budget for its whole
   wave and the gate reported a timeout instead of a real flake. `reports/flaky.json`
   stayed red from that defect long after the underlying recursion in the unit tests
   was fixed, so the report no longer described the code.
2. The suite was selected by the free-form `PAGEHAND_FLAKY_SUITE` environment
   variable. That made the PR gate an arbitrary subset with no record of what ran and
   no way to tell a bounded PR instrument from the nightly full run.

M4-0 made the base honest: the full suite is `1886 passed / 12 skipped / 1898
collected` in ~82 s, and the whole `tests/unit` suite is ~70–80 s per process. A
smaller subset therefore buys no meaningful wall-clock saving while shrinking the
failure surface. The A27 ceiling is "budget ≤5 min/suite".

Constraints: the PR job must stay inside the A27 wall-clock budget on a normal
runner; the nightly job must cover the integration/contract/security suites; a report
must exist per profile and must never be hand-written; a red budget must not be
launderable into a different verdict.

## OPTIONS

1. **Full suite on PR with `per_run_timeout_s: 900` (the "just raise the timeout"
   fix).** Rejected: it violates A27's ≤5 min/suite budget by design, hides the real
   recursion/cost (a single pathological test can burn 15 minutes), and keeps the
   zero-slack budget math where a kill is indistinguishable from a timeout defect.
2. **N=3, or a second in-process pass over the same collected tests.** Rejected: A27
   requires ten **separate** processes. In-process repetition shares the hash seed,
   the TZ, the module-level state and the event loop, which is exactly the class of
   flake the gate exists to catch.
3. **A bounded PR subset (e.g. `tests/unit/test_properties.py tests/unit/test_m4*.py`).**
   Rejected for now: after M4-0 the measured full unit suite is ~70–80 s, so the subset
   reduces the observable failure surface for no time gain, and it would silently stop
   covering new unit tests added under `tests/unit/`.
4. **Two profiles: `pr` = the whole `tests/unit`, `nightly` = unit + integration +
   contract + security (chosen).** The checker merges shared keys with
   `profiles.<name>`, validates the profile name, enforces a budget floor with real
   slack, and writes a profile-specific report.

## CHOICE

- `prime_check.config.yaml` replaces the flat block with:
  `default_profile: pr`, shared `runs: 10 · concurrency: 4 · order: random ·
  tz_pool: [UTC, Europe/Berlin, Pacific/Kiritimati] · seed_source: random ·
  max_run_utilization: 0.9`, and two profiles:
  - `pr`: `suite: [tests/unit]`, `per_run_timeout_s: 180`, `total_budget_s: 720`
    (3 waves × 180 s + 60 s slack ≤ 720 s; measured 217 s wall, max run 77 s).
  - `nightly`: `suite: [tests/unit, tests/integration, tests/contract,
    tests/security]`, `per_run_timeout_s: 600`, `total_budget_s: 2400`
    (3 × 600 + 60 ≤ 2400; measured 260 s wall, max run 92 s).
- `scripts/prime_check.py`:
  - `PAGEHAND_FLAKY_PROFILE` (`pr | nightly`, default from `default_profile`)
    replaces the free-form `PAGEHAND_FLAKY_SUITE`; an unknown name FAILs before any
    process is spawned.
  - `FlakySettings.profile` and `FlakySettings.max_run_utilization` carry the
    selected profile; a legacy flat block (no `profiles` mapping) still resolves for
    repositories that have not adopted profiles.
  - Budget math is explicit: `waves = ceil(runs / concurrency)`,
    `min_total = waves × per_run + min(60, max(1, per_run))`; `total_budget_s <
    min_total` is a config FAIL. `max_run_utilization` must be in `(0, 1]`.
  - Report paths: `reports/flaky.json` for `pr`, `reports/flaky-nightly.json` for
    `nightly`; the payload records `profile`, `max_run_utilization`, `waves`,
    `min_total_budget_s`, `headroom_s` and `max_duration_s`.
  - After the timeout verdict is clean, a run whose `duration_s` exceeds
    `max_run_utilization × per_run_timeout_s` FAILs and names run/seed/tz/pid. The
    headroom check never runs before the budget verdict, so a kill keeps its own
    "budget exceeded" message.
- CI: a dedicated `flaky` job in `ci.yml` (`PAGEHAND_FLAKY_PROFILE: pr`, literal
  `python -m scripts.prime_check --only flaky-detector`) and a new `nightly.yml`
  (`schedule` + `workflow_dispatch`, read-only permissions, pinned actions,
  `PAGEHAND_FLAKY_PROFILE: nightly`, optional report upload on failure).
  `check_ci` now requires both facts; `check_ci_harden` parses `nightly.yml` too,
  including PyYAML's `on:` → boolean `True` shape.

**Supersession.** This ADR supersedes the earlier two-pass checker expectation
("run the suite twice in one process and compare") and the flat
`flaky_detector.per_run_timeout_s/total_budget_s/suite` shape as the only accepted
configuration. The two-pass design can no longer satisfy A27 and is removed, not
weakened: `test_flaky_mixed_outcomes_fail_the_gate` keeps the mixed-outcome oracle,
and the nested-run guard stays first in `check_flaky`.

## REASON

The gate's verdict must be about flakiness, not about its own budget. Making the
budget floor explicit turns the old `900 == 3 × 300` shape into a configuration FAIL
instead of a timeout that looks like a flake. Selecting the profile by name (instead
of a free-form suite string) makes both CI instruments inspectable and reproducible:
the PR job covers the whole unit suite, and the nightly job covers the suites whose
I/O and process boundaries actually produce flakes. The measured numbers justify the
choice: a PR wall of ~217 s and a nightly wall of ~260 s both sit under the A27
≤5 min budget, with per-run headroom of 162 s (PR) and 540 s (nightly).

## TRADE-OFF

- The full unit suite at 4-way concurrency may still red on a 2-vCPU CI runner: ten
  runs × ~75 s on four workers needs roughly the same CPU as four full suites, and a
  slower runner can push a run past the 162 s PR headroom. The profile is honest about
  that risk instead of hiding it behind a subset.
- The nightly job is a real cost: four suites × ten processes, ~260 s wall on this
  machine, and it needs its own runner time every night.
- Two report files and two CI jobs are more surface than one; the shared checker
  keeps one implementation, but the operator must know which report to read.
- The legacy flat fallback stays for one migration window, so the config parser has
  two shapes until the fallback is removed.

## REVISIT-IF

- Measured PR wall time exceeds 300 s (A27's ≤5 min/suite budget) on the CI runner, or
  a run exceeds the 162 s PR headroom repeatedly → shrink the PR suite with a
  recorded reason, or raise `per_run_timeout_s` **and** `total_budget_s` together.
- A flake escapes the nightly full profile → add the missing suite to `nightly` and
  record why the PR profile could not have caught it.
- The unit suite grows enough that the whole-suite PR profile no longer fits the
  budget → revisit option 3 (a bounded PR subset) with measured numbers, not a guess.

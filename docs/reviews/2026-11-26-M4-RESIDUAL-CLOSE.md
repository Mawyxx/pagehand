# 2026-11-26 · M4-RESIDUAL-CLOSE — adversarial review (ADR identity, docs, evidence)

Scope: the M4-7 close slice — ADR 0066 uniqueness (0066a/0066b), the link-only TDD-LOCK
edit plus hash regen, the evidence/status artifacts and the roadmap status. Writer ≠
reviewer: this pass tries to break the claims the slice makes.

q1_input_1000x: test_real_tree_scope_equals_configured_floor (a growing critical tree must bump the 109 floor before the gate), coverage-critical-100
q2_double_call: test_flaky_nested_run_is_refused (a detector process cannot start a second detector; re-entry is refused, not counted twice)
q3_parallel: test_detector_records_ten_distinct_pid_seed_pairs (10 separate processes → 10 distinct pid/seed pairs, no in-process fake)
q4_dep_down: test_standards_map_never_executes_an_unobserved_gate (an unobserved gate is NOT-RUN, never launched and never assumed green)
q5_empty_data: test_report_validation_rejects_missing_and_short_reports (a missing or short flaky report is a named problem, not a green)
q6_hostile_user: test_floor_rejects_scope_shrinkage (deleting critical files cannot make 100% easier; the floor is two-sided)
q7_prod: ci-parity (CI runs the same command as local) and ci-harden-gate (least permissions, pinned actions)
q8_wrong: test_floor_is_a_two_sided_boundary (flipping either comparison fails the test) and evidence-block

## Findings this pass raised (all fixed in the same change set)

1. **A duplicated ADR number was still reachable through the old filenames.** The map said
   0066a/0066b but a reader following `ADR 0066` landed on one of two different decisions.
   Renaming the files and pointing the map rows at the new names closes the ambiguity; the
   suffix avoids rewriting 0067–0072.
2. **The evidence block cited a reasoning/adversarial pair from 2026-11-09.** Both were M3
   artifacts; the block now names this slice's reasoning and review files, and
   `decisions_logged:` lists 0066a, 0066b, 0071 and 0072.
3. **`reports/m4.md` still claimed a 2026-11-14 "CLOSED WITH DEFERRALS" while Steps 5–8 were
   open.** It now carries a SUPERSEDED banner and states that final numbers belong to the
   fresh Verifier in M4-8.
4. **`reports/evidence-rendered.txt` was a stale M4-BODY-FIX rendering.** It is marked
   SUPERSEDED by `reports/evidence.md` so it cannot be read as current.
5. **The roadmap listed resolved blockers as live.** "ADR 0071 missing" and duplicate-0066
   were removed; M4-0/5/6/7 are ticked with their real gates and M4-8 stays open.
6. **A link-only TDD-LOCK edit could have masked a test change.** The hash was regenerated
   from the edited file and `tdd-lock-gate` re-proved green; only `links:` values changed,
   no id/field/oracle moved.

## Not claimed

- Final M4 sign-off is **not** claimed here; the fresh Verifier in M4-8 owns the FULL
  `--strict` run and the final counters.
- No behaviour, test body, coverage threshold, flaky budget/profile or downloads design was
  changed; the 1903/12/1915 test line is unchanged because no test changed.
- The rename is a filesystem move (no git in this workspace), so history is not rewritten;
  only the on-disk identity and its references changed.

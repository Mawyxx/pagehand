# 2026-11-26 · M4-RESIDUAL-CLOSE — ADR identity, docs/evidence truth, M4-7 sign-off prep

## CONTEXT

The M4 residual is complete in behaviour (M4-0…M4-6 green) but not yet provable as a
closed body of work:

- Two different decisions were written to the same ADR number. `docs/adr/` held
  `0066-m4-critical-scope-narrowing.md` and `0066-m4-transport-guard-redirect-egress.md`,
  while `docs/architecture/08-ADR-MAP.md` already disambiguated them as 0066a/0066b but
  still pointed at the old filenames.
- `reports/evidence.md` still named the 2026-11-09 M3-FIX4 reasoning/adversarial files and
  its `decisions_logged:` list omitted 0066a, 0066b, 0071 and 0072.
- `reports/m4.md` still read "CLOSED WITH DEFERRALS" dated 2026-11-14, although residual
  Steps 5–8 were open until now; `reports/evidence-rendered.txt` was a stale M4-BODY-FIX
  rendering.
- `docs/ROADMAP-M4-DOWNLOADS.md` still listed "ADR 0071 missing" and the duplicate-0066
  blocker and marked M4-0/5/6 as red/not-started.

## INTENT

Make the M4 residual close *traceable*: one owner per ADR number, every doc reference
resolving to a real file, the evidence block naming the artifacts that actually exist, and
the roadmap stating the measured status instead of the pre-close status — without touching
behaviour, tests, gates, coverage scope or downloads.

## RULE

- A03/A08 + B09: one fact, one owner. A duplicated ADR number is two decisions behind one
  identifier; the fix is a stable suffix (0066a/0066b), not a renumbering ADR that would
  rewrite frozen history.
- A21/A47 spec parity in the doc sense: an ADR map row, a code comment and a reasoning link
  are all contracts; each must resolve to the same file the decision actually lives in.
- A26 evidence block: `reasoning:`, `adversarial:` and `decisions_logged:` are path
  claims; a stale path is a false handoff artifact.
- A22/A38 checker integrity: the ADRs, TDD-LOCK and evidence are validated by
  `decision-log-gate`, `tdd-lock-gate` and `evidence-block`; an edit must keep those
  deterministic gates green, not be hand-waved.
- A33 blast radius: docs/ADR/evidence/roadmap only; no production behaviour, no test body,
  no coverage threshold, no flaky budget changes in this slice.

## WHY

The standard's central failure mode is fake green: a checker or a report that says "done"
while the underlying fact is absent. A duplicated ADR number is exactly that at the
documentation layer — a reader follows `ADR 0066`, lands on the wrong decision, and the
transport/redirect trade-off is lost. The same logic applies to an evidence block that cites
a reasoning file from three milestones ago: the attester and the artifact disagree, so the
attestation proves nothing. The frozen TDD-LOCK hash exists so that a silent link edit is
visible; regenerating it from the edited file while proving `tdd-lock-gate` still passes is
the only honest way to change a link-only field.

## FIT

- The disambiguation already existed in the map (`0066a`/`0066b`); the filesystem simply had
  not caught up. A rename + H1 change is the minimal cut and matches the map's vocabulary.
- Each of the five `ADR 0066` references in `design/TDD-LOCK-M4.md` is a `links:` value on a
  transport/wait-cursor entry (T-847/T-895/T-889/T-929), so all five belong to 0066b; no test
  id, field name or oracle string moves, so the lock semantics are unchanged.
- `reports/m4.md` lines split cleanly: the critical-scope narrowing paragraphs are 0066a; the
  redirect/egress and the "transport guard missing" line are 0066b.
- `prime_check.config.yaml` already carries `coverage.critical_file_floor: 109`, ADR 0071 and
  0072 already exist, and the flaky profiles are already `pr`/`nightly`; only the narrative
  artifacts lag, so no config change is required or allowed here.

## ALT

1. **Renumber 0066b to 0067… and shift every later ADR.** Rejected: it would rewrite the
   identity of 0067–0072 (WS transmit, SSE producer, recording supervisor, secure file,
   flaky, downloads), break every existing link and the map, and require a meta-ADR for a
   purely cosmetic gain. The suffix keeps both decisions stable and is already the map's
   convention.
2. **Leave both files on `0066` and rely on the map row to disambiguate.** Rejected: the map
   is not the file a reader opens from a link; `ADR 0066` in `config.py` or a reasoning doc
   would still be ambiguous, and `decision-log-gate`/grep cannot tell the two apart.
3. **Rewrite `reports/evidence-rendered.txt` by re-rendering the whole evidence.** Rejected
   for this slice: it is a historical rendering, not the SSOT; a one-line SUPERSEDED header
   pointing at `reports/evidence.md` states the truth with a smaller, reversible diff and no
   risk of hand-editing a machine-shaped block.
4. **Edit the TDD-LOCK links and skip hash regeneration, or edit the hash without re-running
   the gate.** Rejected: the hash is the freeze proof. Regenerating from the edited file and
   proving `--only tdd-lock-gate` green is the only sequence that distinguishes a link-only
   edit from a silent test change.

## CHOICE

- Renamed to `docs/adr/0066a-m4-critical-scope-narrowing.md` and
  `docs/adr/0066b-m4-transport-guard-redirect-egress.md` (filesystem move, no git), and set
  each H1 to `ADR 0066a — …` / `ADR 0066b — …`.
- Pointed every reference at its owner: `reports/m4.md` critical-scope lines → 0066a;
  transport/redirect/wait-cursor lines → 0066b; all five `design/TDD-LOCK-M4.md` `links:`
  values (1436, 1636, 1746, 1757, 1768) → 0066b; `src/pagehand/config.py:68` → 0066b;
  `docs/reasoning/2026-11-14-M4-FINAL-TRANSPORT-ROUTE.md:60` → 0066b;
  `docs/reviews/2026-11-14-M4-FINAL-TRANSPORT-ROUTE.md:43,51` → 0066b.
- Replaced the two map caveats with direct rows pointing at the new filenames; ADR 0072's
  numbering note now says 0071 is the flaky-detector ADR and this ADR remains 0072.
- Regenerated `reports/tdd-lock-m4.sha256` from the edited lock and proved
  `--only tdd-lock-gate` green (178 entries, M4 hash recorded).
- Wrote the evidence paths/decision list, a SUPERSEDED banner on `reports/m4.md` (final
  numbers belong to the fresh Verifier in M4-8), a SUPERSEDED header on
  `reports/evidence-rendered.txt`, and ticked M4-0/M4-5/M4-6/M4-7 in the roadmap with their
  real gates (M4-8 stays open).

## VERIFY

- `python -m scripts.prime_check --only decision-log-gate` → `adrs=73: 6 fields + >=2 options
  with dispositions` (each ADR parsed, OPTIONS ≥2, every option with a disposition).
- `python -m scripts.prime_check --only tdd-lock-gate` → `locks 256+60+85+178 complete;
  M2/M3/M4 hashes recorded` after the hash regen.
- `python -m scripts.prime_check --only reasoning-gate` selects this file (latest mtime) and
  requires the 8 sections + a concrete VERIFY; `--only adversarial-gate` selects
  `docs/reviews/2026-11-26-M4-RESIDUAL-CLOSE.md` and requires all 8 labels to name existing
  tests/gates.
- Structural falsifiability: `tests/unit/test_m4_critical_floor.py::test_real_tree_scope_equals_configured_floor`
  (109 real files == floor), `::test_floor_rejects_scope_shrinkage`,
  `::test_floor_is_a_two_sided_boundary`; `tests/unit/test_m4_checker.py::test_flaky_nested_run_is_refused`,
  `::test_standards_map_never_executes_an_unobserved_gate`;
  `tests/unit/test_flaky_runner.py::test_detector_records_ten_distinct_pid_seed_pairs`,
  `::test_report_validation_rejects_missing_and_short_reports`.
- Surface gates: `--only spec-parity-gate`, `--only evidence-block`, `--only no-pragma-no-cover`,
  `--only exclude-honesty-gate`, plus `coverage-critical-100` (109 files) and `flaky-detector`
  (pr/nightly, 10 distinct `(pid, seed)` pairs) from the green M4-5/M4-6 state.
- Doc-consistency probe: `grep -R "0066-m4-\|ADR 0066[^ab]" docs design reports src` returns
  no live reference (historical roadmap prose is updated in the same change set).

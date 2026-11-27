# Adopting Mawyxx Prime V7.0

**Status:** accepted · **Date:** 2026-11-10 · **Standard:** `Mawyxx Prime V7.0.md` (only).

## What changed in V7.0

V7.0 is a converged one-file constitution. The project-relevant deltas:

1. **Attestation ≠ gate.** `reasoning`, `adversarial`, ADR and evidence are LLM-written
   artifacts — they are **PRESENT/MISSING + spot-check**, not PASS/FAIL. A gate is a
   deterministic command (`§3.1`).
2. **Deterministic gate execution model.** Gates are commands (ruff/mypy/pytest/coverage/
   security/AST/perf); the agent runs them; no LLM-as-gate.
3. **Reading contract.** CORE (§0) is always read; reference zones are read by trigger;
   full-read is reserved for PRIME+/CRITICAL audits (not the default every iteration).
4. **Compact reference zones.** §5 is compressed (no changelog, no duplicated tables);
   the canonical gate count remains **139**.
5. **STEP 0 target** is `Mawyxx Prime V7.0.md`.

## What did NOT change (no code migration required)

- Axioms AX1–AX7 and kernel K1–K6.
- Laws A01–A65 and B01–B14; aliases; Policy Index.
- Phases §1.2, five roles, sub-agent protocol §1.11, TDD-LOCK §1.3a.
- `prime_check` registry: 139 gates, FOCUS 31 / CORE 71 / EXTENDED 68.
- Security Constitution S00–S09; Decision vs Action; 3-strike; fix-until-green.

## Repository changes

- Root and only standard: `Mawyxx Prime V7.0.md` (sha256 `ba9a22ab…c513a`, 2953 lines).
- No copy of the previous standard revision remains in the repository.
- Active references updated: `docs/README.md`, `design/M3-PLAN.md`, `docs/RUNBOOK-M2.md`,
  `standards.yaml`; `reports/evidence.md` states `Standard: Mawyxx Prime V7.0`.
- Decision recorded in `docs/adr/0058-adopt-mawyxx-prime-v7.md`.
- Reasoning: `docs/reasoning/2026-11-10-standard-v7.md`.
- Review: `docs/reviews/2026-11-10-standard-v7.md`.

## Operational impact for the current repo

- `prime_check` behavior is unchanged; it already uses deterministic commands and 139 gates.
- `reasoning-gate`, `adversarial-gate`, `decision-log-gate`, `evidence-block` remain useful
  as **presence/consistency checks**; their output must not be presented as a deterministic
  PASS. Evidence must show the command result separately.
- No production code change is required by the standard migration.
- Historical documents keep their dates and are not rewritten; the active SSOT is V7.0.

## Verification

```bash
python -m pytest -q
python -m scripts.prime_check --only decision-log-gate
python -m scripts.prime_check --only reasoning-gate
python -m scripts.prime_check --only adversarial-gate
python -m scripts.prime_check --only standards-map-gate
python -m scripts.prime_check
python -m scripts.prime_check --strict
```

**Rollback:** re-download the current standard from the upstream repository and restore the
reference/ADR edits; there is no local archived copy to restore.

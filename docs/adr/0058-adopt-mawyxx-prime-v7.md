# ADR 0058 — Adopt Mawyxx Prime V7.0 as the project standard

## CONTEXT

The upstream standard published `Mawyxx Prime V7.0.md` (2953 lines, sha256
`ba9a22ab6a31879322491e94bfe08dedb9d7a0316b7b71a6045650ceaa5c513a`). The repository was
governed by a previous revision of the same standard. V7.0 changes the governance model
(Attestation ≠ gate; deterministic gate execution; CORE-first reading contract) while
keeping the 139 gates, A01–A65/B01–B14, AX1–AX7, K1–K6 and the five phases.

## OPTIONS

1. **Keep the previous revision.** Rejected: the repository would drift from the current
   upstream SSOT and would keep treating LLM attestations as gates, which V7.0 forbids.
2. **Keep both revisions in the root.** Rejected: two root standards create an ambiguous
   SSOT and make STEP 0 non-deterministic.
3. **Adopt V7.0 as the only standard, remove the previous copy, migrate active references
   and record the decision.** Chosen.

## CHOICE

- Root and only standard: `Mawyxx Prime V7.0.md`.
- No copy of the previous revision remains in the repository.
- Active references updated (`docs/README.md`, `design/M3-PLAN.md`, `docs/RUNBOOK-M2.md`,
  `standards.yaml`).
- `docs/MIGRATION-V7.md` records the deltas and rollback path.
- No product code change; `prime_check` stays 139 deterministic gates.

## REASON

V7.0 is the current upstream constitution and clarifies the distinction the project was
already approximating: deterministic gates produce PASS/FAIL; reasoning, adversarial
reviews, ADRs and evidence are attestations that must be present and spot-checked, not
counted as green gates. A single standard preserves K3 (one owner) and STEP 0 determinism.

## TRADE-OFF

- Historical reasoning and review documents keep their original dates and wording; older
  entries may describe governance from an earlier period. They are historical artifacts,
  not the active SSOT.
- The reading contract is CORE-first, so agents must route by trigger instead of defaulting
  to a full read. This reduces token cost but requires correct trigger selection.
- Attestation ≠ gate means reasoning/adversarial/ADR presence cannot be reported as PASS;
  evidence must pair attestation presence with the deterministic command result.

## REVISIT-IF

Revisit if upstream publishes a newer major version, if the repository adopts a different
canonical gate count, or if a regulatory/audit requirement demands immutable signed
attestations rather than PRESENT/MISSING + spot-check.

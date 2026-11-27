# Architecture — implementation SSOT

**Status:** design · **Tier:** PRIME+ · **Adoption:** greenfield
**Scope:** technical architecture and development protocol for `src/pagehand`, `companion/`,
`tests/`.

This folder is the **implementation architecture**. It does not redefine page behavior,
stability, runtime, state, network or security policy. Those remain owned by their SSOT
documents in `docs/`.

**One sentence:** *one package, feature slices, ports at the edge, composition at the root,
TDD-LOCK before code.*

**Decision:** ADR-0027 (`docs/adr/0027-implementation-architecture.md`) makes this folder the
implementation-architecture SSOT.

---

## 1. What this folder owns

| Document | Owns |
|---|---|
| [`00-DESIGN-ARTIFACT.md`](00-DESIGN-ARTIFACT.md) | architecture-level Design Artifact (§1.3) |
| [`01-CONTRACT.md`](01-CONTRACT.md) | dependency law, layers, naming, errors, DTOs, bounds, redaction, audit, time/IDs, config, code limits |
| [`02-MODULE-MAP.md`](02-MODULE-MAP.md) | module-by-module ownership and public contract |
| [`03-PORTS.md`](03-PORTS.md) | port catalog, fakes, adapters, composition root, live-surface rules |
| [`04-FLOWS.md`](04-FLOWS.md) | canonical execution sequences and response contracts |
| [`05-TESTING.md`](05-TESTING.md) | TDD-LOCK mapping, fakes, fixtures, gates, coverage, evidence |
| [`06-DELIVERY.md`](06-DELIVERY.md) | M0–M8 file-creation order and milestone exits |
| [`07-TEMPLATES.md`](07-TEMPLATES.md) | standard code skeletons for every module kind |
| [`08-ADR-MAP.md`](08-ADR-MAP.md) | ADR → module → test mapping |
| [`09-ROADMAP.md`](09-ROADMAP.md) | detailed phase/task roadmap from bootstrap to M8 |
| [`10-CHECKER.md`](10-CHECKER.md) | 139-gate Mawyxx checker, current matrix, skip policy |

## 2. Canonical order

```
conceptual SSOT (ARCH/STABILITY/RUNTIME/STATE/…)
  → architecture contract (this folder)
    → docs/TDD-LOCK-pagehand.md (frozen tests)
      → ports + fakes
        → adapters
          → composition root
            → gates + evidence
```

If a rule conflicts:

1. `docs/ARCH-pagehand.md` and the capability SSOT win for **behavior**.
2. `docs/CODE-MAP.md` wins for **package tree, ports/adapters list, coding standards**.
3. This folder wins for **module contract, templates, flow wiring and delivery order**.
4. A locked test in `docs/TDD-LOCK-pagehand.md` wins over prose in this folder.

No new behavior is introduced here. If this folder needs new behavior, update the owning
SSOT first.

## 3. Non-negotiables

- **No LLM/ML inside the server.** The agent is the MCP client; the server is deterministic.
- **Core has no I/O.** No Playwright, SQLite, keyring, filesystem, network, clock or UUID in
  `domain/`.
- **Application depends on ports, never adapters.**
- **Adapters are constructed only in `composition.py`.**
- **One owner per policy.** Copying retry, validation, error mapping, identity, authz or
  redaction is a defect (`A39`).
- **Named errors, no swallow.** Every expected failure is a typed `PageHandError` (`A10`).
- **Every expected error has a test** that provokes it on the production path.
- **TDD-LOCK first.** No production code before the locked test exists and fails for the right
  reason.
- **Bounds at the boundary.** Page, text, network, storage, artifact and context sizes are
  validated by `domain/bounds.py`.
- **No secrets in logs, audit, trace or evidence metadata.**
- **Deterministic inputs.** `Clock`, `Sleeper`, `IdGenerator` are injected; no wall clock or
  `uuid4()` in domain.

## 4. Quick placement rules

| You are adding… | Put it in |
|---|---|
| a pure rule, invariant, DTO, planner, validator | `domain/<owner>.py` |
| an orchestration step / use case | `application/<capability>.py` |
| an external dependency (browser, DB, FS, keyring, console) | `ports/<name>.py` + `adapters/<mechanism>/<name>.py` + `tests/fakes/` |
| a new MCP tool or action/mode | `interfaces/mcp/tools.py` + `schemas.py` |
| wiring / adapter choice | `composition.py` only |
| a limit / cursor / truncation rule | `domain/bounds.py` |
| a secret mask / URL redaction | `domain/redact.py` |
| an error code or mapping | `domain/errors.py` |
| a test double | `tests/fakes/` |
| a local site fixture | `tests/fixtures/` |

If the answer is “`utils.py`”, the behavior already has an owner or needs a new named owner
module. Do not create a second owner.

## 5. Development protocol (one feature)

1. Locate the owning SSOT and AC in `ARCH-pagehand.md`.
2. Locate or add locked tests in `docs/TDD-LOCK-pagehand.md`; adding tests is free.
3. Write the module contract card in `02-MODULE-MAP.md` (or update it).
4. Define/extend the port in `03-PORTS.md`; add a Fake.
5. Write the failing test; record the “fails for the right reason” run.
6. Implement domain → application → adapter → composition.
7. Wire the tool in `interfaces/mcp`; add schema and description example.
8. Run the milestone gates in `05-TESTING.md` and `06-DELIVERY.md`.
9. Update the Design Artifact, docs and Evidence block in the same change set.
10. No milestone is done without `prime_check` exit 0 and evidence.

## 6. Default reading order

1. `docs/ARCH-pagehand.md` §2, §4, §5, §7, §9, §11.
2. `docs/STABILITY.md` §1, §4, §8.
3. `docs/RUNTIME.md` §4–§7.
4. `docs/CODE-MAP.md`.
5. This folder: `01` → `02` → `03` → `04`.
6. `docs/TDD-LOCK-pagehand.md`.
7. `docs/IMPLEMENTATION-PLAN.md`.

## 7. Status rule

`docs/architecture/` is **design**. Code starts at M0 only when:

- `00-DESIGN-ARTIFACT.md` is complete;
- `01-CONTRACT.md` and `02-MODULE-MAP.md` are reviewed;
- `03-PORTS.md` has a Fake for every outbound port;
- the M0 test subset is green-failing in the TDD-LOCK;
- `prime_check` FOCUS 31 bootstrap exists.

---

*End of architecture README.*

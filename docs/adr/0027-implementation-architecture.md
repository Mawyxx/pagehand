# ADR 0027 — Implementation architecture package

## CONTEXT

The conceptual design is complete (`ARCH`, `STABILITY`, `RUNTIME`, `STATE`, `NETWORK`,
`TASKS`, `EXTRACT`, `TOOLSETS`, `THREAT-MODEL`), but the code-level contract is spread across
`CODE-MAP.md`, ADRs, TDD-LOCK and prose. A developer still has to infer:

- the exact per-module public surface;
- which port owns which I/O;
- the canonical wiring for a read/act/invoke/extract/handoff/task flow;
- the file-creation order per milestone;
- the standard skeleton for a module, port, adapter, use case and test.

Without one implementation-architecture package, each feature risks re-deciding structure and
drifting from `A05/A06/A35/A39`.

## OPTIONS

1. **Keep only `CODE-MAP.md`.** Rejected: it owns the package tree and standards, not
   per-module contracts, flows or templates.
2. **Generate code from docs.** Rejected: too early; the design is still being stabilized and
   generated code would hide ownership errors.
3. **Add `docs/architecture/` as a derived implementation SSOT (chosen).** It owns module
   contracts, ports, flows, testing/gates, delivery order and templates, while conceptual
   behavior stays in the existing SSOT.

## CHOICE

- `docs/architecture/` contains:
  `README`, `00-DESIGN-ARTIFACT`, `01-CONTRACT`, `02-MODULE-MAP`, `03-PORTS`, `04-FLOWS`,
  `05-TESTING`, `06-DELIVERY`, `07-TEMPLATES`, `08-ADR-MAP`.
- `CODE-MAP.md` remains SSOT for the package tree, ports/adapters list and coding standards.
- `ARCH-pagehand.md` and capability SSOT remain SSOT for behavior and limits.
- `docs/TDD-LOCK-pagehand.md` remains the frozen test plan.
- If documents conflict: behavior SSOT → CODE-MAP → architecture → prose.
- A module without a card in `02-MODULE-MAP.md`, a fake for its port and a locked test is not
  ready for implementation.

## REASON

One place answers “where does this code go, what may it import, what does it expose, how is it
wired, which test proves it and in which milestone is it created?”. This makes development
repeatable and keeps `A39` ownership enforceable.

## TRADE-OFF

One more document set to maintain. Mitigated by derivation: architecture docs point to
existing SSOT and do not redefine behavior; they are updated in the same change set as code.

## REVISIT-IF

The package tree changes materially, or code generation becomes reliable enough that module
cards and templates can be generated from a machine-readable model.

---

*End of ADR 0027.*

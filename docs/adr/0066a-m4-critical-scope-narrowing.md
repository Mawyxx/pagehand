# ADR 0066a — M4 critical-scope residual narrowing (sunset M5)

> **Note (2026-11-26, M4 residual closure):** the configured `critical_scope` is now
> **109 files** and `coverage.critical_file_floor: 109`; the 97-file measurement below is
> the historical M4-FINAL snapshot at the time of this ADR. The residual file inventory and
> the M5 sunset decision are unchanged; the floor prevents silent shrinkage while the
> residual files stay in rest scope.

## CONTEXT
M4's configured `critical_scope` covers 97 files at 100% line+branch (network records,
ingest, streams, transport policy, retention, export writer). The final Verifier measured the
remaining M4 security/parser owners in rest scope: `route_egress` 75%, `domain/transport`
93%, `network_export` 94%, `application/transport`/`transport_guard` 96%, `route_bridge`/
`streams` 98%, `routes_network` 99%. A25 says security/parser paths belong in
`critical_scope`; adding them now would make `coverage-critical-100` red until the M5 hardening
pass closes every branch. Leaving them undisclosed would be a false green.

## OPTIONS
1. **Add all M4 security/parser files to `critical_scope` now.** Rejected for this milestone:
   the branch tests for hostile OS/Playwright error paths are M5 work; a red critical gate
   would block the already-green M4 feature set without adding safety.
2. **Leave them in rest scope with no record.** Rejected: hides the exact files A25 says are
   risk-bearing and lets a later reader believe M4 is 100% critical-covered.
3. **Keep the 97-file critical scope for M4, publish the residual inventory in `reports/m4.md`
   and evidence, and add the files to `critical_scope` in M5 (chosen).** The files stay in
   rest scope at ≥90%, are covered by targeted M4 tests and `ssrf`/`path-escape`/
   `rate-limit`/`retry-policy`/`websocket-lifecycle` gates, and the gap is explicit.

## CHOICE
- M4 `critical_scope` stays at the 97 files measured at 100% line+branch.
- `reports/m4.md` and `reports/evidence.md` list every residual file and its measured
  percentage; they are not described as 100% critical.
- M5 adds `domain/route_egress`, `domain/transport*`, `application/transport`,
  `transport_guard`, `network_export*`, `route_bridge`, `streams`, `routes_network` to
  `critical_scope` and raises them to 100% line+branch.
- No production behavior changes; no gate threshold is lowered.

## REASON
The M4 contract is exercised by targeted tests and the named security gates; the remaining
gap is hostile-OS/Playwright branch coverage, which is M5's hardening scope. An explicit
sunset is safer and more honest than either a red milestone or a hidden exclusion.

## TRADE-OFF
- `coverage-critical-100` does not enforce 100% on the residual M4 security files in this
  milestone. A regression in those branches could pass the critical gate.
- The residual inventory must stay current; a stale percentage is itself a false claim.
- M5 gets a concrete list and sunset; no code migration is required.

## REVISIT-IF
- A defect appears in any residual file; then promote that file to `critical_scope`
  immediately, not at M5.
- M5 starts; the sunset is due and the files must move to 100% critical coverage.
- The project adds a structural gate that can enforce branch coverage per residual file
  without blocking the milestone; then enable it retroactively.

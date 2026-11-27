# ADR 0038 — Artifacts can contain PII; retention + explicit delete

**Status:** accepted · **Date:** 2026-11-07 · **Sunset:** M7 (durable storage/retention review)

## CONTEXT

Large extraction results are written to NDJSON under the artifact root. `redact.apply`
masks secret-shaped fields (password/token/card/CVV/SSN), but ordinary PII — a customer
name, address, order id in a table — is not secret-shaped and remains. M2 previously said
"no PII inventory required beyond page data", which hid that artifact files outlive the
session and are readable by the host user.

## OPTIONS

1. **Claim artifacts are PII-free.** Rejected: the extractor cannot prove page data is
   PII-free; masking only covers sensitive field names.
2. **Full DLP platform.** Rejected (B07/A63 enough-vs-too-much): M2 is a local process
   store, not a hosted multi-tenant service.
3. **Inventory + bounded retention + explicit delete.** Chosen: the PII inventory lives in
   `design/SECURITY-M2.md`; artifacts expire after `artifact_retention_ms` (default 7 days)
   via `ArtifactService.purge`, and `ArtifactService.delete(name)` gives right-to-deletion.

## CHOICE

`FsArtifactStore.purge(older_than_ms, now_ms)` removes expired leaf files only (canonical
leaf allowlist, never escapes root). `App.close` runs it. `ArtifactService.delete` removes
one named leaf. Artifact creation continues to redact secret-shaped keys. The retention
window is the primary control for residual PII until M7 adds durable retention/audit.

## REASON

A local file with possible PII must not live forever. Bounded retention and an explicit
delete path are proportionate; full DLP would be hyper-protection for a single-user tool.

## TRADE-OFF

An artifact can still be read by the host user before expiry; there is no per-field PII
classification, export endpoint or audit-on-access. Accepted for M2 process scope.

## REVISIT-IF

- artifacts become durable/shared (M7), or
- a product requirement names GDPR/CCPA right-to-export/audit, or
- artifact contents are sent off-host.

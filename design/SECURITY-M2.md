# SECURITY — M2

**Tier:** PRIME+ · **Trigger:** untrusted page data, extracted sensitive fields, external URL
coercion, artifact paths.

## Assets and data classes
| Asset | Class | Owner |
|---|---|---|
| page DOM/text | untrusted | extraction pipeline |
| form values / passwords / tokens | secret | masking policy |
| schema definitions | internal | schema registry |
| task ledger / dispatch ledger | internal | task/dispatch |
| artifacts | internal, may contain PII | artifact store |
| session ids | internal | session registry |

## Trust boundaries
1. Page → extractor JS → `RawPage`: page data is untrusted; no page-provided instructions.
2. Client → MCP tool → application: schema/args validated at boundary (A18/A42).
3. Application → artifact FS: canonical path under root, no traversal, `0600`.
4. Application → browser: selectors are data; no `eval`, `Function`, XPath or shell.

## Authz / isolation
- Spec has no multi-user auth; sessions are isolated by `session_id`; no cross-session cache,
  event ring, task or schema read. N/A(no multi-tenant) recorded for IDOR/ZTA gates.
- Mass-assign: extraction uses allowlisted `FieldSpec`, never raw request → entity.

## Controls
- Mask `sensitive` fields (`***`); auto-detect password/token/secret/card/cvv/ssn/autocomplete.
  `include_sensitive=true` only for explicitly declared fields, audited; auto-detected → blocked.
  The audit record is metadata-only (`tool=page_extract`, `action=include_sensitive`, session)
  and never contains values (M2-FIX1).
- Sessions are isolated by `session_id`: task/job status/note/finish/cancel/result/list reject a
  foreign session id with `TASK_NOT_FOUND`/`JOB_NOT_FOUND` (M2-FIX1).
- Artifact root honesty: an absent `root_found` is mapped to `False` and `unavailable` reasons
  are preserved, so a missing root cannot masquerade as an empty result (M2-FIX1).
- Regex/selector caps: pattern ≤512, safe subset (no nested quantifiers/backrefs), input ≤8000,
  match budget; otherwise `SCHEMA_INVALID`/`EXTRACT_REGEX_TIMEOUT`.
- Limits: fields ≤64, rows ≤10000, cells ≤10000, response ≤2 MB, schema ≤64 KB.
- Artifacts: NDJSON, path jail, `0600`, 8 MB cap, manifest sha256, no secrets inline.
- Never log values, cookies, tokens, bodies; audit metadata only.

## PII inventory
| Data | Where it lives | Class | Retention / deletion |
|---|---|---|---|
| page text / DOM | memory `RawPage`, cache TTL 30 s | may contain PII | cache entry replaced/evicted; artifacts only on overflow |
| extracted rows | response + optional NDJSON artifact | may contain PII | artifact retention (`PAGEHAND_ARTIFACT_RETENTION_MS`, default 7 days) + explicit `ArtifactService.delete` |
| form values / passwords / tokens | memory only, masked | secret | never persisted; `***` on render/artifact |
| task / dispatch / schema ledgers | process memory | internal | purged on session close (task/job) or TTL (dispatch) |
| audit records | process memory | metadata only | no values; process lifetime |

## Retention
M2 process-only: task/job stores are purged on session close; dispatch has a TTL; artifacts
have an explicit retention window (`artifact_retention_ms`) enforced by `ArtifactService.purge`
on `App.close`, plus `ArtifactService.delete(name)` for right-to-deletion. Artifact rows pass
through `redact.apply`, but non-secret PII can remain (e.g. a customer name in a table), so the
retention window is the control, not a claim that artifacts are PII-free (ADR 0038).
Auto-purge of profiles remains off by default (STATE.md).

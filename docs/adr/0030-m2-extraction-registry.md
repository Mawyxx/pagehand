# ADR 0030 — M2 typed extraction and the schema registry surface

## CONTEXT

`EXTRACT.md` defines typed schema extraction, but the M1 stub only ran a table
`PageHandle.extract_table` and returned untyped strings. M2-S3 must add
table/grid/list/form/page kinds, typed coercion, policies, masking, limits, a
reusable schema registry and an action+extract one-call path — without growing the
fixed 16-tool surface and without a second in-page pass on a cache hit.

## OPTIONS

1. **Return per-row dicts of typed values (`{"title":"…"}`) and add a 17th
   `page_schema` tool.** Rejected: the contract loses row/cell links (the agent cannot
   act on a row), and a 17th tool breaks TOOLSETS-1/2.
2. **Keep `extract_table` and add schema validation only on top.** Rejected: string
   coercion silently lies about money/date/boolean and cannot express policies; the
   one-pass/cache oracle cannot be proven.
3. **Chosen: one ordered pipeline in `ExtractService` with a generic in-page
   `extract_rows` pass, server-side coercion/policy/mask/limits, a content-addressed
   per-session registry reachable via `page_extract(action=save|get|list|delete)`, and
   a result cache keyed by `(session, tab, revision, schema_hash, root, frame)`.**

## CHOICE

- `domain.extraction` owns the DTO, canonical JSON SHA-256 and version rules;
  validation is fail-closed (`SCHEMA_INVALID`, unknown keys rejected).
- `domain.regex.SafeRegex` bounds pattern/input/work and raises
  `EXTRACT_REGEX_TIMEOUT` deterministically (no wall-clock sleeps).
- `application.extract_rows` owns coercion/policy/mask/limit and deterministic
  `ex_` row/cell ids; `ExtractionIndex` maps id → selector/frame/revision and raises
  `SNAPSHOT_STALE` for another revision.
- `page_extract` keeps its name; `action` is a registry verb or an action-spec object
  (object → run it first, then extract).

## REASON

Typed values plus links are what the agent needs to act on a row. A generic in-page
pass gives one query per extraction; the cache checks ids against the revision before
serving a hit, so a stale id is a named error, not silent data. Keeping the registry
inside `page_extract` preserves the tool surface and the trust boundary order
(validate → ready → scope → read → policy → bound).

## TRADE-OFF

- M2 registry is process/session-only (`durability=process`); M3 moves it to SQLite.
- Form fields without a selector default to `[name="<field>"]`; pages that use
  non-standard attributes must pass an explicit selector.
- The response is trimmed by whole-row suffix when it exceeds 2 MB, so a single
  oversized row is a hard `EXTRACT_LIMIT` rather than a lossy field truncation.

## REVISIT-IF

- M3 introduces durable schemas (move the store adapter, keep the DTO/hash owner).
- A real browser gains a cheap row-count preview (then `rows_seen` can be reported
  before the full pass).
- `page_act(extract=…)` is requested as a separate one-call API (reuse
  `ExtractService.extract`; do not fork coercion or masking).

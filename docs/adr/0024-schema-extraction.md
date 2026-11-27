# ADR 0024 — Schema-driven extraction instead of reading/LLM parsing

## CONTEXT
The agent often needs 5 fields from a 100 KB page or a table. Sending the whole text is
expensive; asking an LLM to parse it inside the server is non-deterministic and forbidden
by ADR-0023. Arbitrary JS extraction is unsafe.

## OPTIONS
1. **Full page text + let the client LLM parse.** Rejected: expensive, imprecise, not
   deterministic.
2. **Arbitrary JS/`eval` extraction.** Rejected: code injection, CSP, security.
3. **Declarative JSON schema + typed transforms + element links (chosen).** The page runs
   only `querySelectorAll`/text/attribute reads; the server validates and types values.

## CHOICE
- `page_extract(schema | schema_name)` for table/list/grid/form/page.
- Fields: selector/column, `from`, `type`, `required`, regex/transform, enum, money/date/
  url/boolean/string[], missing/invalid policy.
- Output: typed `rows[]`, `row.element_id`, `links{field: cell_id}`, warnings, coverage,
  `schema_hash`; no full page text.
- Schema registry (`extract_schema_*`), per profile, versioned, no page data.
- `page_act`/`page_invoke` accept `extract` → post-action rows in the same response.
- Regex/transforms run server-side with timeout; selectors bounded; no eval/JS.
- Sensitive fields masked/blocked unless explicitly allowed; caps on rows/cells/chars.

## REASON
A schema is a precise, testable contract; typed JSON is cheaper than text and safer than
ad-hoc parsing. Element links keep actions possible without a second read. Deterministic
rules satisfy the no-LLM boundary.

## TRADE-OFF
The caller must write/maintain a schema for each page shape. Dynamic tables may need a new
schema or discovery; invalid data surfaces as policy errors instead of silent guesses.

## REVISIT-IF
Schemas become reusable across sites via a shared registry, or a standard extraction
schema (e.g. schema.org) covers most targets. Then add import/export, keep the contract.

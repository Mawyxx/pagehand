# EXTRACT — schema-driven structured extraction

**Status:** design · **Tier:** PRIME+ · **SSOT for:** `page_extract`, extraction schemas,
table/list/grid/form/page extraction, transforms, output links, one-call action+extract.

The agent must be able to say **“take these fields from this table and return JSON”**
without reading 100 KB of text. Extraction is deterministic, schema-driven, typed and
returns element links so the agent can act on a row.

---

## 1. Why

- Full-page text is expensive and imprecise for “5 numbers from a table”.
- A schema makes the contract explicit: fields, types, required, missing policy.
- Typed JSON is cheaper than re-reading text and safer than ad-hoc regex over a blob.
- Row/cell `element_id`s let the agent click the exact row after extraction.

---

## 2. Tool

```text
page_extract(session_id, tab_id?, schema | schema_name, options?)
```

- Read-only; uses the current `page_revision` and readiness gate (`STABILITY.md`).
- Returns only the extracted result + links; **no full page text**.
- `schema` inline or `schema_name` from the schema registry.
- Optional `context=true` adds a minimal page context (URL/title/status/revision), not the
  page model.

### 2.1 One call with an action

`page_extract` accepts an optional `action` action-spec; it runs before the extraction on
the same page:

```json
{"action":{"type":"click","element_id":"el_next","wait_for":"navigation"},
 "schema_name":"prices"}
```

The response contains `page` (the compact post-action page) **and** `extracted` from the
new page. One click → new page + rows, no second call. `action` is also the registry verb
(`run|save|get|list|delete`); a JSON object is always read as the action-spec.

---

## 3. Schema

```json
{
  "schema_version": "0.1",
  "name": "prices",
  "kind": "table",
  "root": {"element_id": "el_8f3a"},
  "row": {"selector": "tbody tr"},
  "header": {"mode": "auto", "selector": "thead th"},
  "fields": [
    {"name": "title",  "column": 1, "type": "string", "required": true},
    {"name": "price",  "column": 2, "type": "money", "currency": "USD"},
    {"name": "status", "column": 3, "type": "enum",
     "values": ["active", "inactive"], "on_invalid": "warn"},
    {"name": "link",   "column": 4, "from": "attribute", "attribute": "href",
     "type": "url"}
  ],
  "options": {"max_rows": 1000, "skip_empty_rows": true, "dedupe_by": ["title"]}
}
```

### 3.1 Kinds

| Kind | Root | Row | Use |
|---|---|---|---|
| `table` | `<table>` or element_id | `tbody tr` (default) | HTML tables |
| `grid` | role=grid/table | `[role=row]` | ARIA grids |
| `list` | container | repeating item selector | cards/lists |
| `form` | form/element_id | one | fields/values/options |
| `page` | whole page/element | one | product/profile page |

`kind=list`/`page` fields use `selector`; `kind=table`/`grid` may use `column` or `selector`.

### 3.2 Field

| Key | Meaning |
|---|---|
| `name` | JSON key (unique, snake/kebab allowed) |
| `selector` | CSS selector relative to the row/root (≤512 chars) |
| `column` | 1-based table column (table/grid) |
| `from` | `text` (default), `textContent`, `attribute`, `value`, `href`, `dataset`, `count` |
| `attribute` | required when `from=attribute` |
| `type` | `string`, `number`, `integer`, `money`, `boolean`, `date`, `url`, `enum`, `string[]` |
| `required` | missing → policy |
| `trim` | default true |
| `regex` / `regex_group` | server-side transform with timeout |
| `values` | enum allowlist |
| `split` / `join` | `string[]` conversion |
| `currency` | for `money` |
| `sensitive` | mask by default; explicit include only |
| `on_missing` | `error/warn/null/skip_row` (default `error` if required, `null` otherwise) |
| `on_invalid` | `error/warn/null/skip_row` (default `error`) |

Types:

- `number` → JSON number (finite only).
- `integer` → JSON integer.
- `money` → `{"amount":"19.99","currency":"USD"}` (string decimal, no float rounding).
- `boolean` → `true/false/yes/no/1/0`.
- `date` → ISO-8601 string; invalid per policy.
- `url` → absolute URL resolved against `final_url`.
- `enum` → must be in `values`.
- `string[]` → split + trim + drop empty.

Selectors are CSS only; no XPath, no `eval`, no arbitrary JS. Regex runs **server-side**
on extracted strings with a per-field timeout; the page runs only `querySelectorAll` /
`innerText` / attribute reads.

---

## 4. Output

```json
{
  "schema_hash": "sha256:…",
  "schema_name": "prices",
  "schema_version": 1,
  "kind": "table",
  "page_revision": "nav_12:44:118:9:57",
  "root": {"element_id": "el_8f3a", "selector": "table#prices"},
  "columns": ["title", "price", "status", "link"],
  "rows": [
    {
      "row": 1,
      "element_id": "el_row_1",
      "values": {
        "title": "Basic",
        "price": {"amount": "19.99", "currency": "USD"},
        "status": "active",
        "link": "https://app.example.com/plans/basic"
      },
      "links": {
        "title": "el_cell_1_1", "price": "el_cell_1_2",
        "status": "el_cell_1_3", "link": "el_cell_1_4"
      }
    }
  ],
  "count": 1,
  "truncated": false,
  "warnings": [],
  "coverage": {"rows_seen": 1, "rows_returned": 1, "cells": 4},
  "cached": false
}
```

- `rows[]` order is DOM order.
- Every row and every referenced cell has a stable `element_id` from the current page.
- `warnings[]` includes `{row, field, code, message}` for missing/invalid values.
- `truncated=true` only when `max_rows`/`max_cells`/`max_bytes` was hit.
- `cached=true` when `(page_revision, schema_hash, root)` is unchanged.

---

## 5. Policies

- `skip_empty_rows=true` by default: a row with all fields null is omitted.
- `dedupe_by` removes duplicates by the listed values (first wins; warning count).
- Required missing → `error` (default) or `warn` as configured.
- Invalid type → `on_invalid`; never silent wrong type.
- Sensitive fields (`sensitive=true`) are masked (`***`) unless `include_sensitive=true`
  with an audit row; secrets are never extracted by default.
- `max_rows` default 1000, cap 10000; `max_cells` 10000; `cell_max_chars` 8000; response
  ≤2 MB. Over limit → `EXTRACT_LIMIT` or honest `truncated`.
- Schema is validated before extraction; unknown keys rejected (`SCHEMA_INVALID`).
- No page text is returned as instructions; extracted values are data.

---

## 6. Schema registry

The registry is reachable through the fixed 16-tool surface (`page_extract`), not a
17th tool:

- `page_extract(action=save, name, schema)` → `{name, schema_hash, version, kind, fields}`; upsert by name.
- `page_extract(action=get|list|delete, name?)`.
- Schemas are per session (`session_id`), process-only in M2; no page data, no secrets.
- Changing a schema increments a local version; an identical canonical schema keeps the
  version. `schema_hash` is recorded in every result.
- Inline schema and named schema are equivalent; named is preferred for reuse.

---

## 7. Discovery (optional, deterministic)

`page_extract(discover=true)` may propose a schema from an HTML table’s headers and first
rows. It is deterministic heuristics, **not LLM**: header text → field names, cell text →
type guesses. The result includes `schema` + `rows` + `confidence`; the agent can save it.
Discovery never executes page-supplied rules.

---

## 8. Security

- Schema is trusted input but validated; selectors/regex/FX bounded.
- No `eval`, no `Function`, no page-side regex; transforms run server-side with timeout.
- Page content is untrusted data; extracted text is never instructions.
- Sensitive fields masked; no passwords/tokens unless explicit `sensitive` + include.
- Cross-origin/closed-shadow frames report `unavailable`; no silent empty.
- ReDoS guard: regex length ≤512, per-field timeout, match budget.
- Extraction does not mutate the page.

---

## 9. Errors

`SCHEMA_INVALID`, `SCHEMA_NOT_FOUND`, `EXTRACT_ROOT_NOT_FOUND`, `EXTRACT_ROW_NOT_FOUND`,
`EXTRACT_FIELD_NOT_FOUND`, `EXTRACT_TYPE_INVALID`, `EXTRACT_LIMIT`, `EXTRACT_TIMEOUT`,
`EXTRACT_REGEX_TIMEOUT`, `EXTRACT_SENSITIVE_BLOCKED`, `EXTRACT_AMBIGUOUS`.

Every error carries page/navigation/snapshot context and the offending row/field.

---

## 10. Performance

- One in-page pass per root: `querySelectorAll(row)` + per-cell reads; no full text.
- Server-side transforms only on extracted strings.
- Cache by `(tab_id, page_revision, schema_hash, root)`.
- Targets: 1000 rows p95 ≤ 500 ms; 10000 rows ≤ 2 s or `truncated`.
- No N+1 locator calls; no per-cell tool round-trips.

---

## 11. Tests

- table with headers → exact typed JSON + row/cell ids;
- list cards and ARIA grid;
- money/date/boolean/url/enum/string[] coercion;
- attribute/href/dataset extraction;
- missing required → error/warn/null/skip_row;
- invalid type policy; unknown schema key rejected;
- sensitive field masked / blocked;
- dedupe, skip empty, max rows/cells/truncated;
- shadow/frame scoping; unavailable explicit;
- regex timeout; selector bounds; no eval;
- cache by revision; deterministic schema hash/order;
- one-call action + extract returns post-action rows;
- no full page text in the response.

---

## 12. Anti-patterns

- Sending 100 KB of text and asking the model to “find the price”.
- Arbitrary JS or `eval` in a schema.
- Silent type coercion or missing fields.
- Returning HTML as the field value by default.
- Extracting secrets without an explicit sensitive flag.
- Per-cell tool calls (N+1).
- LLM-based extraction inside the server.

---

*End of EXTRACT.*

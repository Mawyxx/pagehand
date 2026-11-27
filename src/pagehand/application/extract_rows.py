"""Row building — coercion, policies, masking, limits and stable `ex_` ids."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from pagehand.application.extract_index import IndexEntry
from pagehand.domain.coerce import (
    coerce,
    invalid_policy,
    is_auto_sensitive,
    missing_policy,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.extraction import ExtractSchema, FieldSpec
from pagehand.domain.redact import mask_value
from pagehand.ports.browser import CellRaw, RowRaw, RowsRaw


@dataclass(frozen=True, slots=True)
class RowsOutcome:
    rows: tuple[dict[str, object], ...]
    warnings: tuple[dict[str, object], ...]
    rows_seen: int
    cells: int
    truncated: bool
    unavailable: tuple[str, ...]
    entries: tuple[IndexEntry, ...]


def _digest(*parts: object) -> str:
    payload = "|".join(str(part) for part in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def row_element_id(revision: str, frame_id: str, selector: str, index: int) -> str:
    return f"ex_row_{_digest('row', revision, frame_id, selector, index)}"


def cell_element_id(
    revision: str,
    frame_id: str,
    row_selector: str,
    field: FieldSpec,
    cell_selector: str,
) -> str:
    return f"ex_cell_{_digest('cell', revision, frame_id, row_selector, field.name, cell_selector)}"


def _warning(row: int, field: str | None, code: str, message: str) -> dict[str, object]:
    return {"row": row, "field": field, "code": code, "message": message}


def _sensitive_value(
    schema: ExtractSchema,
    field: FieldSpec,
    value: object,
) -> object:
    explicit = field.sensitive
    auto = is_auto_sensitive(field.name, field.selector or "")
    if not explicit and not auto:
        return value
    if schema.include_sensitive and explicit:
        return value
    if schema.include_sensitive and auto:
        raise PageHandError(
            ErrorCode.EXTRACT_SENSITIVE_BLOCKED,
            "auto-detected sensitive field cannot be included",
            details={"field": field.name},
        )
    return mask_value(value)


def _apply_policy(
    field: FieldSpec,
    reason: str,
) -> tuple[str, dict[str, object] | None]:
    policy = missing_policy(field) if reason == "missing" else invalid_policy(field)
    if policy == "error":
        raise PageHandError(
            ErrorCode.EXTRACT_TYPE_INVALID,
            "extracted value is missing or invalid",
            details={"field": field.name, "reason": reason, "required": field.required},
        )
    if policy == "skip_row":
        return policy, _warning(0, field.name, "SKIP_ROW", f"{field.name} is {reason}")
    if policy == "warn":
        return policy, _warning(0, field.name, "FIELD_INVALID", f"{field.name} is {reason}")
    return policy, None


def _field_value(
    schema: ExtractSchema,
    field: FieldSpec,
    cell: object,
    base_url: str,
) -> tuple[object, dict[str, object] | None, bool, bool]:
    raw = None if cell is None else getattr(cell, "value", None)
    coerced = coerce(field, raw, base_url=base_url)
    if not coerced.ok:
        policy, warning = _apply_policy(field, coerced.reason)
        return None, warning, policy == "skip_row", False
    value = _sensitive_value(schema, field, coerced.value)
    if isinstance(value, str) and len(value) > schema.cell_max_chars:
        warning = _warning(0, field.name, "CELL_TRUNCATED", "cell exceeded cell_max_chars")
        return value[: schema.cell_max_chars], warning, False, True
    return value, None, False, False


def _cell_selector(cell: CellRaw | None) -> str:
    if cell is None or cell.selector is None:
        return ""
    return cell.selector


def _is_empty_row(schema: ExtractSchema, values: dict[str, object]) -> bool:
    return schema.skip_empty_rows and all(item is None for item in values.values())


def _process_row(
    schema: ExtractSchema,
    row: RowRaw,
    revision: str,
    frame_id: str,
    base_url: str,
) -> tuple[dict[str, object] | None, list[dict[str, object]], bool, list[IndexEntry]]:
    cells = {cell.name: cell for cell in row.cells}
    row_selector = row.selector or ""
    row_id = row_element_id(revision, frame_id, row_selector, row.index)
    values: dict[str, object] = {}
    links: dict[str, str] = {}
    warnings: list[dict[str, object]] = []
    entries: list[IndexEntry] = [
        IndexEntry(element_id=row_id, selector=row_selector, frame_id=frame_id, revision=revision)
    ]
    clipped = False
    for field in schema.fields:
        cell = cells.get(field.name)
        value, warning, skip, was_clipped = _field_value(schema, field, cell, base_url)
        clipped = clipped or was_clipped
        if skip:
            warnings.append(_with_row(warning, row.index))
            return None, warnings, clipped, []
        if warning is not None:
            warnings.append(_with_row(warning, row.index))
        values[field.name] = value
        cell_selector = _cell_selector(cell)
        cell_id = cell_element_id(revision, frame_id, row_selector, field, cell_selector)
        links[field.name] = cell_id
        entries.append(
            IndexEntry(
                element_id=cell_id,
                selector=cell_selector or row_selector,
                frame_id=frame_id,
                revision=revision,
            )
        )
    if _is_empty_row(schema, values):
        return None, warnings, clipped, []
    payload: dict[str, object] = {
        "row": row.index + 1,
        "element_id": row_id,
        "values": values,
        "links": links,
    }
    return payload, warnings, clipped, entries


def _with_row(warning: dict[str, object] | None, index: int) -> dict[str, object]:
    if warning is None:
        return _warning(index, None, "FIELD_INVALID", "value is missing or invalid")
    return {**warning, "row": index}


def _dedupe_key(values: dict[str, object], names: tuple[str, ...]) -> str:
    return "|".join(str(values.get(name)) for name in names)


def _assert_sensitive_declarations(schema: ExtractSchema) -> None:
    if not schema.include_sensitive:
        return
    for field in schema.fields:
        if field.sensitive:
            continue
        if is_auto_sensitive(field.name, field.selector or ""):
            raise PageHandError(
                ErrorCode.EXTRACT_SENSITIVE_BLOCKED,
                "auto-detected sensitive field cannot be included",
                details={"field": field.name},
            )


def build_rows(
    schema: ExtractSchema,
    raw: RowsRaw,
    revision: str,
    *,
    frame_id: str,
    base_url: str = "",
) -> RowsOutcome:
    _assert_sensitive_declarations(schema)
    field_count = len(schema.fields)
    row_cap = min(schema.max_rows, schema.max_cells // field_count)
    rows_seen = len(raw.rows)
    truncated = rows_seen > row_cap
    warnings: list[dict[str, object]] = []
    if truncated:
        warnings.append(_warning(row_cap, None, "ROWS_TRUNCATED", "rows exceed max_rows/max_cells"))
    kept: list[dict[str, object]] = []
    entries: list[IndexEntry] = []
    seen: set[str] = set()
    deduped = 0
    clipped = False
    for row in raw.rows[:row_cap]:
        payload, row_warnings, row_clipped, row_entries = _process_row(
            schema, row, revision, frame_id, base_url
        )
        warnings.extend(row_warnings)
        clipped = clipped or row_clipped
        if payload is None:
            continue
        values = payload["values"]
        if not isinstance(values, dict):
            continue
        if schema.dedupe_by:
            key = _dedupe_key(values, schema.dedupe_by)
            if key in seen:
                deduped += 1
                continue
            seen.add(key)
        kept.append(payload)
        entries.extend(row_entries)
    if deduped:
        warnings.append(_warning(0, None, "DEDUPED", f"{deduped} duplicate rows removed"))
    return RowsOutcome(
        rows=tuple(kept),
        warnings=tuple(warnings),
        rows_seen=rows_seen,
        cells=len(kept) * field_count,
        truncated=truncated or clipped,
        unavailable=raw.unavailable,
        entries=tuple(entries),
    )

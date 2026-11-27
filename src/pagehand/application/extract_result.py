"""Result assembly — coverage, warnings, index verification and byte budget."""

from __future__ import annotations

import json

from pagehand.application.extract_index import ExtractionIndex
from pagehand.application.extract_rows import RowsOutcome
from pagehand.application.session import Session
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.extraction import ExtractSchema, SchemaRecord


async def assemble_result(
    session: Session,
    parsed: ExtractSchema,
    record: SchemaRecord | None,
    revision: str,
    outcome: RowsOutcome,
) -> dict[str, object]:
    warnings = list(outcome.warnings)
    for reason in outcome.unavailable:
        warnings.append({"row": 0, "field": None, "code": "FRAME_UNAVAILABLE", "message": reason})
    warnings.extend(await _shadow_warnings(session))
    rows = list(outcome.rows)
    return {
        "schema_hash": parsed.schema_hash,
        "schema_name": parsed.name,
        "schema_version": 0 if record is None else record.version,
        "kind": parsed.kind,
        "page_revision": revision,
        "columns": [field.name for field in parsed.fields],
        "rows": rows,
        "count": len(rows),
        "truncated": outcome.truncated,
        "warnings": warnings,
        "coverage": {
            "rows_seen": outcome.rows_seen,
            "rows_returned": len(rows),
            "cells": outcome.cells,
            "unavailable": list(outcome.unavailable),
        },
        "cached": False,
    }


async def _shadow_warnings(session: Session) -> list[dict[str, object]]:
    counts = await session.page.shadow_counts()
    warnings: list[dict[str, object]] = []
    if counts.closed:
        warnings.append(
            {
                "row": 0,
                "field": None,
                "code": "SHADOW_CLOSED",
                "message": f"SHADOW_CLOSED {counts.closed} root(s) are not accessible",
            }
        )
    if counts.degraded:
        warnings.append(
            {
                "row": 0,
                "field": None,
                "code": "SHADOW_CENSUS_UNAVAILABLE",
                "message": "SHADOW_CENSUS_UNAVAILABLE closed-root count is partial",
            }
        )
    return warnings


def verify_cached(
    cached: dict[str, object],
    index: ExtractionIndex,
    revision: str,
) -> bool:
    rows = cached.get("rows")
    if not isinstance(rows, list):
        return False
    ids: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            return False
        row_id = row.get("element_id")
        if isinstance(row_id, str):
            ids.append(row_id)
        links = row.get("links")
        if isinstance(links, dict):
            ids.extend(str(value) for value in links.values())
    try:
        index.verify(ids, revision=revision)
    except PageHandError as exc:
        if exc.code is not ErrorCode.SNAPSHOT_STALE:
            raise
        return False
    return True


def fit_result(result: dict[str, object], max_bytes: int) -> dict[str, object]:
    if _size(result) <= max_bytes:
        return result
    rows = result.get("rows")
    coverage = result.get("coverage")
    if not isinstance(rows, list) or not isinstance(coverage, dict):
        raise PageHandError(ErrorCode.EXTRACT_LIMIT, "extraction result is not serialisable")
    while rows and _size(result) > max_bytes:
        keep = len(rows) * 9 // 10
        if keep < 1:
            break
        rows[:] = rows[:keep]
    if rows and _size(result) > max_bytes:
        raise PageHandError(
            ErrorCode.EXTRACT_LIMIT,
            "extraction response exceeds 2 MB",
            details={"max_bytes": max_bytes},
        )
    if not rows:
        raise PageHandError(ErrorCode.EXTRACT_LIMIT, "extraction response exceeds 2 MB")
    result["count"] = len(rows)
    result["truncated"] = True
    coverage["rows_returned"] = len(rows)
    return result


def _size(result: dict[str, object]) -> int:
    payload = json.dumps(result, separators=(",", ":"), ensure_ascii=False)
    return len(payload.encode("utf-8"))

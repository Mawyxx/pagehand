"""Mapping the adapter's in-page row payload to port DTOs (no page logic)."""

from __future__ import annotations

from pagehand.ports.browser import CellRaw, RowRaw, RowsRaw


def _row(item: dict[str, object], fallback_index: int) -> RowRaw:
    cells: list[CellRaw] = []
    raw_cells = item.get("cells")
    if isinstance(raw_cells, list):
        for cell in raw_cells:
            if not isinstance(cell, dict):
                continue
            name = cell.get("name")
            value = cell.get("value")
            cell_selector = cell.get("selector")
            cells.append(
                CellRaw(
                    name=name if isinstance(name, str) else "",
                    value=None if value is None else str(value),
                    selector=cell_selector if isinstance(cell_selector, str) else None,
                )
            )
    index = item.get("index")
    selector = item.get("selector")
    return RowRaw(
        index=(index if isinstance(index, int) and not isinstance(index, bool) else fallback_index),
        selector=selector if isinstance(selector, str) else None,
        cells=tuple(cells),
    )


def _unavailable(payload: dict[str, object]) -> tuple[str, ...]:
    raw = payload.get("unavailable")
    if not isinstance(raw, list):
        return ()
    return tuple(str(item) for item in raw if isinstance(item, str) and item)


def to_rows_raw(payload: dict[str, object]) -> RowsRaw:
    raw_rows = payload.get("rows")
    rows: list[RowRaw] = []
    if isinstance(raw_rows, list):
        for item in raw_rows:
            if isinstance(item, dict):
                rows.append(_row(item, len(rows)))
    # Absent proof is not proof of presence: only an explicit True means found.
    return RowsRaw(
        rows=tuple(rows),
        root_found=payload.get("root_found") is True,
        unavailable=_unavailable(payload),
    )

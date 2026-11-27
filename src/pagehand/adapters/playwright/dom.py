"""DOM helpers — shadow-piercing selectors for table extraction and ID marking."""

from __future__ import annotations

from typing import Any, cast

from pagehand.adapters.playwright.frames import FrameRegistry
from pagehand.domain.errors import map_exception
from pagehand.ports.browser import RowsQuery

_RESOLVE = """
  const resolveWithin = (scope, selector) => {
    const parts = String(selector).split('>>').map((part) => part.trim());
    let root = scope;
    let node = scope;
    for (const part of parts) {
      node = root.querySelector(part);
      if (!node) return null;
      root = node.shadowRoot || node;
    }
    return node;
  };
  const resolve = (selector) => resolveWithin(document, selector);
"""

_TABLE = (
    "({root, row, fields}) => {"
    + _RESOLVE
    + """
  const base = resolve(root) || document;
  const rows = Array.from(base.querySelectorAll(row));
  return rows.map((item) => {
    const out = {};
    for (const field of fields) {
      const el = field.selector ? resolveWithin(item, field.selector) : item;
      if (!el) { out[field.name] = null; continue; }
      out[field.name] = field.attribute
        ? el.getAttribute(field.attribute)
        : (el.innerText || '').trim();
    }
    return out;
  });
}
"""
)

_ROWS = (
    "({root, row, kind, fields}) => {"
    + _RESOLVE
    + """
  const base = root ? resolve(root) : document;
  if (!base) return {root_found: false, rows: []};
  let items = null;
  if (row) items = Array.from(base.querySelectorAll(row));
  else if (kind === 'table') {
    const body = Array.from(base.querySelectorAll('tbody tr'));
    items = body.length ? body : [base];
  } else if (kind === 'grid') {
    items = Array.from(base.querySelectorAll('[role=row]'));
  } else {
    items = [base];
  }
  const rows = items.map((item, index) => {
    const cells = fields.map((field) => {
      let el = null;
      if (field.column) {
        const list = item.cells || item.children || [];
        el = list[field.column - 1] || null;
      } else if (field.selector) {
        el = resolveWithin(item, field.selector);
      } else {
        el = item;
      }
      if (!el) return {name: field.name, value: null, selector: field.selector || null};
      let value = null;
      switch (field.source) {
        case 'attribute': value = el.getAttribute(field.attribute); break;
        case 'value': value = el.value; break;
        case 'href': value = el.getAttribute('href'); break;
        case 'dataset': value = field.attribute ? el.dataset[field.attribute] : null; break;
        case 'count': value = String(el.querySelectorAll(field.selector || '*').length); break;
        case 'textContent': value = el.textContent; break;
        default: value = el.innerText;
      }
      if (value === undefined || value === null) value = null;
      else value = String(value).trim();
      return {name: field.name, value, selector: field.selector || null};
    });
    return {index, selector: row ? `${row}:nth-of-type(${index + 1})` : null, cells};
  });
  return {root_found: true, rows};
}
"""
)

_MARK = (
    "(mapping) => {"
    + _RESOLVE
    + """
  for (const [id, selector] of Object.entries(mapping)) {
    const el = resolve(selector);
    if (el) el.setAttribute('data-pagehand-id', id);
  }
}
"""
)

_MUTATION = """
() => new Promise((resolve) => {
  const observer = new MutationObserver(() => { observer.disconnect(); resolve(true); });
  observer.observe(document.body, {subtree: true, childList: true, attributes: true});
  setTimeout(() => { observer.disconnect(); resolve(false); }, __TIMEOUT__);
})
"""


class DomOps:
    def __init__(self, page: Any, frames: FrameRegistry) -> None:
        self._page = page
        self._frames = frames

    async def extract_table(
        self,
        root: str,
        row: str,
        fields: list[dict[str, str]],
        frame_id: str = "f0",
    ) -> list[dict[str, str]]:
        target = self._frames.get(frame_id)
        try:
            return cast(
                list[dict[str, str]],
                await target.evaluate(_TABLE, {"root": root, "row": row, "fields": fields}),
            )
        except Exception as exc:
            raise map_exception(
                exc, context={"root": root, "row": row, "frame_id": frame_id}
            ) from exc

    async def extract_rows(self, query: RowsQuery, frame_id: str = "f0") -> dict[str, object]:
        target = self._frames.get(frame_id)
        payload = {
            "root": query.root or "",
            "row": query.row or "",
            "kind": query.kind,
            "fields": [
                {
                    "name": field.name,
                    "selector": field.selector,
                    "column": field.column,
                    "source": field.source,
                    "attribute": field.attribute,
                }
                for field in query.fields
            ],
        }
        try:
            return cast(dict[str, object], await target.evaluate(_ROWS, payload))
        except Exception as exc:
            raise map_exception(exc, context={"root": query.root, "frame_id": frame_id}) from exc

    async def mark_ids(self, mapping: dict[str, str], frame_id: str = "f0") -> None:
        target = self._frames.get(frame_id)
        try:
            await target.evaluate(_MARK, mapping)
        except Exception as exc:
            raise map_exception(exc, context={"ids": len(mapping), "frame_id": frame_id}) from exc

    async def wait_for_mutation(self, timeout_ms: int) -> None:
        script = _MUTATION.replace("__TIMEOUT__", str(timeout_ms))
        try:
            await self._page.wait_for_function(script, timeout=timeout_ms)
        except Exception as exc:
            raise map_exception(exc, context={"wait": "mutation"}) from exc

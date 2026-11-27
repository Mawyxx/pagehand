"""Accessibility projection — bounded, honest, never synthesized.

Why: a role/name tree derived from the DOM is not the accessibility tree. When
the engine exposes no accessibility snapshot, this service says so explicitly
instead of inventing nodes (T-253).
"""

from __future__ import annotations

from typing import cast

from pagehand.application.session import Session
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import PageHandError, map_exception

CAPABILITY = "accessibility_snapshot"


class AxService:
    def __init__(self, bounds: Bounds | None = None) -> None:
        self._bounds = bounds or Bounds()

    async def snapshot(
        self,
        session: Session,
        *,
        max_nodes: int | None = None,
        page_revision: str = "",
    ) -> dict[str, object]:
        cap = self._bounds.ax_nodes if max_nodes is None else max_nodes
        self._bounds.check_range("max_nodes", cap, low=1, high=self._bounds.ax_nodes_max)
        provider = getattr(session.page, CAPABILITY, None)
        if not callable(provider):
            return _unavailable(cap, page_revision, "engine exposes no accessibility snapshot")
        try:
            raw = await provider()
        except PageHandError:
            raise
        except Exception as exc:  # adapter boundary; one mapper
            raise map_exception(exc, context={"capability": CAPABILITY}) from exc
        return _payload(raw, cap, page_revision)


def _payload(raw: object, cap: int, page_revision: str) -> dict[str, object]:
    if not isinstance(raw, list):
        return _unavailable(cap, page_revision, "accessibility snapshot has unexpected shape")
    nodes: list[dict[str, object]] = []
    _collect(raw, 1, nodes, cap)
    return {
        "available": True,
        "unavailable_reason": None,
        "page_revision": page_revision,
        "nodes": nodes,
        "node_count": len(nodes),
        "cap": cap,
        "truncated": len(nodes) >= cap,
    }


def _collect(raw: list[object], depth: int, out: list[dict[str, object]], cap: int) -> None:
    for item in raw:
        if len(out) >= cap:
            return
        if not isinstance(item, dict):
            continue
        node = cast(dict[str, object], item)
        role = node.get("role")
        name = node.get("name")
        out.append(
            {
                "role": role if isinstance(role, str) else "generic",
                "name": name if isinstance(name, str) else "",
                "depth": depth,
            }
        )
        children = node.get("children")
        if isinstance(children, list):
            _collect(children, depth + 1, out, cap)
        if len(out) >= cap:
            return


def _unavailable(cap: int, page_revision: str, reason: str) -> dict[str, object]:
    return {
        "available": False,
        "unavailable_reason": reason,
        "page_revision": page_revision,
        "nodes": [],
        "node_count": 0,
        "cap": cap,
        "truncated": False,
    }

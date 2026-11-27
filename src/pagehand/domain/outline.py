"""Outline projection — cheap orientation over a large page.

Why: headings, landmarks and forms give an agent the shape of a page without a
full model; ids stay stable and the tree depth is bounded (ERG-4/T-252).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from pagehand.domain.model import Element, PageModel

_LANDMARK_ROLES = {
    "banner",
    "navigation",
    "main",
    "complementary",
    "contentinfo",
    "search",
    "region",
    "form",
}


@dataclass(frozen=True, slots=True)
class OutlineNode:
    id: str
    kind: str
    label: str
    depth: int
    children: tuple[OutlineNode, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "depth": self.depth,
            "children": [child.to_dict() for child in self.children],
        }


@dataclass(frozen=True, slots=True)
class Outline:
    page_revision: str
    nodes: tuple[OutlineNode, ...]
    max_depth: int
    node_count: int
    truncated: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "page_revision": self.page_revision,
            "nodes": [node.to_dict() for node in self.nodes],
            "max_depth": self.max_depth,
            "node_count": self.node_count,
            "truncated": self.truncated,
        }


def build_outline(
    model: PageModel,
    *,
    max_depth: int = 3,
    max_nodes: int = 200,
) -> Outline:
    """Deterministic tree: headings first, then landmarks, then forms."""
    depth = max(1, max_depth)
    headings = _heading_nodes(model, depth)
    landmarks = _landmark_nodes(model, depth)
    forms = _form_nodes(model, depth)
    all_nodes = (*headings, *landmarks, *forms)
    nodes = _trim(all_nodes, max_nodes)
    return Outline(
        page_revision=model.page_revision,
        nodes=nodes,
        max_depth=depth,
        node_count=_count(nodes),
        truncated=_count(nodes) < _count(all_nodes),
    )


def _heading_nodes(model: PageModel, depth: int) -> tuple[OutlineNode, ...]:
    roots: list[dict[str, object]] = []
    stack: list[dict[str, object]] = []
    for block in model.text.blocks:
        if block.kind != "heading":
            continue
        node_depth = min(block.level or _tag_level(block.tag), depth)
        node: dict[str, object] = {
            "id": block.id,
            "kind": "heading",
            "label": block.text,
            "depth": node_depth,
            "children": [],
        }
        while stack and cast(int, stack[-1]["depth"]) >= node_depth:
            stack.pop()
        if stack:
            cast(list[dict[str, object]], stack[-1]["children"]).append(node)
        else:
            roots.append(node)
        stack.append(node)
    return tuple(_freeze(node) for node in roots)


def _landmark_nodes(model: PageModel, depth: int) -> tuple[OutlineNode, ...]:
    nodes = [_element_node(element, depth) for element in model.elements if _is_landmark(element)]
    return tuple(nodes)


def _form_nodes(model: PageModel, depth: int) -> tuple[OutlineNode, ...]:
    return tuple(
        OutlineNode(
            id=form.id,
            kind="form",
            label=form.name or form.action or form.id,
            depth=min(2, depth),
        )
        for form in model.forms
    )


def _element_node(element: Element, depth: int) -> OutlineNode:
    label = element.name or element.attributes.aria_label or element.text
    return OutlineNode(
        id=element.id,
        kind="landmark",
        label=label,
        depth=min(2, depth),
    )


def _is_landmark(element: Element) -> bool:
    return (element.role or "").lower() in _LANDMARK_ROLES


def _tag_level(tag: str) -> int:
    if len(tag) == 2 and tag[0].lower() == "h" and tag[1].isdigit():
        return int(tag[1])
    return 2


def _freeze(node: dict[str, object]) -> OutlineNode:
    children = cast(list[dict[str, object]], node["children"])
    return OutlineNode(
        id=cast(str, node["id"]),
        kind=cast(str, node["kind"]),
        label=cast(str, node["label"]),
        depth=cast(int, node["depth"]),
        children=tuple(_freeze(child) for child in children),
    )


def _count(nodes: tuple[OutlineNode, ...]) -> int:
    return sum(1 + _count(node.children) for node in nodes)


def _trim(nodes: tuple[OutlineNode, ...], max_nodes: int) -> tuple[OutlineNode, ...]:
    kept: list[OutlineNode] = []
    budget = max(0, max_nodes)
    for node in nodes:
        if budget <= 0:
            break
        kept.append(node)
        budget -= 1 + _count(node.children)
    return tuple(kept)

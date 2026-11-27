"""Stable element identity — the single owner of the anchor ladder."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

_GENERATED_ID = re.compile(
    r"^(?::r[0-9a-z]+:|ember[0-9]+|[0-9a-f]{8,}|[0-9a-f]{8}-[0-9a-f-]{27,})$",
    re.IGNORECASE,
)

_STABILITY = {
    "id": "high",
    "testid": "high",
    "name": "high",
    "aria-label": "medium",
    "label": "medium",
    "href": "medium",
    "placeholder": "medium",
    "text": "medium",
    "path": "low",
}


@dataclass(frozen=True, slots=True)
class ElementDescriptor:
    tag: str
    role: str | None = None
    anchor_kind: str = "path"
    anchor_value: str = ""
    frame_path: str = "f0"
    shadow_path: str = ""
    occurrence: int = 0
    form_scope: str = ""


def canonical_anchor(desc: ElementDescriptor) -> str:
    return "|".join(
        (
            desc.frame_path,
            desc.shadow_path,
            desc.tag,
            desc.role or "",
            desc.anchor_kind,
            desc.anchor_value,
            str(desc.occurrence),
            desc.form_scope,
        )
    )


def element_id(desc: ElementDescriptor) -> str:
    """Why: identity must survive DOM reorder; render order is not identity."""
    digest = hashlib.sha256(canonical_anchor(desc).encode("utf-8")).hexdigest()[:12]
    return f"el_{digest}"


def stability_for(anchor_kind: str) -> str:
    return _STABILITY.get(anchor_kind, "low")


def is_generated_id(value: str) -> bool:
    return bool(_GENERATED_ID.match(value))


def resolve_collisions(ids: list[str]) -> list[str]:
    """Why: collisions are deterministic; random suffixes would break identity."""
    used: dict[str, int] = {}
    result: list[str] = []
    for element_id_value in ids:
        count = used.get(element_id_value, 0)
        used[element_id_value] = count + 1
        result.append(element_id_value if count == 0 else f"{element_id_value}#{count + 1}")
    return result

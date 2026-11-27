"""Context budget — deterministic degradation, never drop truth.

Why: an agent's context is the scarce resource (A48). Degrade in a fixed order
(text → elements → optional sections) and keep revision/errors/navigation
always, so a truncated read is still a truthful read (T-398).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace

from pagehand.domain.bounds import Bounds
from pagehand.domain.model import Element, PageModel, TextModel

OPTIONAL_SECTIONS = ("warnings", "frames", "form_details", "diff", "suggested_actions")


@dataclass(frozen=True, slots=True)
class ContextBudget:
    chars: int
    elements: int

    @classmethod
    def observe(cls, bounds: Bounds) -> ContextBudget:
        return cls(chars=bounds.observe_text_chars, elements=bounds.observe_elements)

    @classmethod
    def snapshot(cls, bounds: Bounds) -> ContextBudget:
        return cls(chars=bounds.snapshot_text_chars, elements=bounds.snapshot_elements)


@dataclass(frozen=True, slots=True)
class Fit:
    """A bounded projection plus the exact degradation that was applied."""

    text: TextModel
    elements: tuple[Element, ...]
    text_truncated: bool
    elements_truncated: bool
    degraded: tuple[str, ...]
    budget_chars: int
    budget_elements: int


def fit(model: PageModel, budget: ContextBudget) -> Fit:
    text = clip_text(model.text, budget.chars)
    elements = tuple(model.elements[: budget.elements])
    text_truncated = text.total_chars < model.text.total_chars
    elements_truncated = len(elements) < len(model.elements)
    degraded: list[str] = []
    if text_truncated:
        degraded.append("text")
    if elements_truncated:
        degraded.append("elements")
    return Fit(
        text=text,
        elements=elements,
        text_truncated=text_truncated,
        elements_truncated=elements_truncated,
        degraded=tuple(degraded),
        budget_chars=budget.chars,
        budget_elements=budget.elements,
    )


def clip_text(text: TextModel, limit: int) -> TextModel:
    """Keep whole blocks until the last one that fits; clip that block once."""
    if text.total_chars <= limit:
        return text
    remaining = max(0, limit)
    kept = []
    for block in text.blocks:
        if remaining <= 0:
            break
        if len(block.text) <= remaining:
            kept.append(block)
            remaining -= len(block.text)
        else:
            kept.append(replace(block, text=block.text[:remaining]))
            remaining = 0
    return TextModel(
        blocks=tuple(kept),
        total_chars=sum(len(block.text) for block in kept),
        unavailable_reason=text.unavailable_reason,
        empty=text.empty,
    )


def summary(text: TextModel, limit: int) -> tuple[str, bool]:
    """Outline-shaped summary: deterministic order, clipped once."""
    if text.unavailable_reason:
        return f"TEXT_UNAVAILABLE({text.unavailable_reason})", False
    lines = [f"{block.kind}: {block.text}" for block in text.blocks]
    joined = "\n".join(lines)
    if len(joined) <= limit:
        return joined, False
    return joined[:limit], True


def measure(payload: dict[str, object]) -> int:
    """Honest response size: canonical JSON, deterministic ordering."""
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return len(blob)


def degrade(
    payload: dict[str, object],
    budget: int,
    optional: tuple[str, ...] = OPTIONAL_SECTIONS,
) -> tuple[dict[str, object], tuple[str, ...]]:
    """Drop optional sections in fixed order until the payload fits."""
    trimmed = dict(payload)
    dropped: list[str] = []
    for key in optional:
        if measure(trimmed) <= budget:
            break
        if key in trimmed:
            trimmed.pop(key)
            dropped.append(key)
    return trimmed, tuple(dropped)

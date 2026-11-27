"""Observation projection — compact and snapshot payloads from one model.

Why: `observe` and `page_act(observe=auto)` must return the same shape and the
same revision; a single projector prevents two drifting payload builders (A39).
"""

from __future__ import annotations

from dataclasses import asdict

from pagehand.application.project import (
    bounded_full_elements,
    compact_forms,
    compact_page,
    key_elements,
    next_cursor,
    offsets,
    text_slice,
)
from pagehand.domain.bounds import Bounds
from pagehand.domain.context_budget import ContextBudget, clip_text, fit, measure, summary
from pagehand.domain.diff import suggested_actions
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Navigation, PageModel

OBSERVE_MODES = ("auto", "compact", "snapshot", "none")

_METADATA_RESERVE = 2_048
_OBSERVE_RESERVE = 1_536


def resolve_observe(value: str) -> str:
    if value not in OBSERVE_MODES:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "unknown observe mode",
            details={"observe": value, "allowed": list(OBSERVE_MODES)},
        )
    return value


def auto_mode(mode: str, navigation: Navigation | None, partial: bool) -> str:
    """auto → compact for edits; snapshot whenever navigation/partial is seen."""
    if mode != "auto":
        return mode
    return "snapshot" if navigation is not None or partial else "compact"


class ObservationProjector:
    """Bounded, deterministic projections; revision and errors never dropped."""

    def __init__(self, bounds: Bounds | None = None) -> None:
        self._bounds = bounds or Bounds()

    def compact(
        self, model: PageModel, *, delta: dict[str, object] | None = None
    ) -> dict[str, object]:
        budget = ContextBudget.observe(self._bounds)
        share = max(0, budget.chars - _OBSERVE_RESERVE) // 3
        fitted = fit(model, budget)
        text_summary, summary_truncated = summary(clip_text(model.text, share), share)
        page = compact_page(model, share, budget.elements, text_summary)
        payload: dict[str, object] = {
            "page_revision": model.page_revision,
            "revision": model.revision,
            "snapshot_id": model.snapshot_id,
            "url": model.url,
            "final_url": model.final_url,
            "title": model.title,
            "http_status": model.http_status,
            "ready_state": model.ready_state,
            "navigation": asdict(model.navigation) if model.navigation else None,
            "counts": asdict(model.counts),
            "forms": compact_forms(model.forms),
            "key_elements": key_elements(model.elements, budget.elements, share),
            "text_summary": text_summary,
            "text_cursor": None,
            "console": asdict(model.console),
            "page_errors": [asdict(error) for error in model.page_errors],
            "suggested_actions": suggested_actions(model),
            "cached": model.cached,
            "cache_reason": model.cache_reason,
            "budget": {
                "text_truncated": fitted.text_truncated or summary_truncated,
                "elements_truncated": fitted.elements_truncated,
                "degraded": list(fitted.degraded),
            },
            "page": page,
        }
        if delta is not None:
            payload["delta"] = delta
        return _finish(payload, budget.chars)

    def snapshot_page(self, model: PageModel, *, cursor: str | None = None) -> dict[str, object]:
        budget = ContextBudget.snapshot(self._bounds)
        element_offset, text_offset = offsets(model, cursor)
        share = max(0, budget.chars - _METADATA_RESERVE) // 2
        elements, next_element = bounded_full_elements(
            model.elements, element_offset, budget.elements, share
        )
        text, next_text, text_truncated = text_slice(model, text_offset, share)
        page = asdict(model)
        page["elements"] = elements
        page["text"] = asdict(text)
        cursor_value = next_cursor(
            model,
            next_element,
            next_text,
            more_elements=next_element < len(model.elements),
            text_truncated=text_truncated,
        )
        payload: dict[str, object] = {
            "page": page,
            "page_revision": model.page_revision,
            "revision": model.revision,
            "snapshot_id": model.snapshot_id,
            "cached": model.cached,
            "cache_reason": model.cache_reason,
            "next_cursor": cursor_value,
            "element_offset": element_offset,
            "text_offset": text_offset,
            "text_total_chars": model.text.total_chars,
            "elements_total": len(model.elements),
        }
        return _finish(payload, budget.chars)


def _finish(payload: dict[str, object], budget: int) -> dict[str, object]:
    """Degrade text → elements → optional until the honest size fits.

    URL redaction is applied once at the MCP envelope boundary
    (`application.envelope`), so every payload shape shares it (T-401).
    """
    result = dict(payload)
    dropped: list[str] = []
    _set_context(result, budget)
    while measure(result) > budget:
        if _shrink_text(result):
            continue
        if _pop_elements(result):
            continue
        if _drop_optional(result, dropped):
            continue
        break
    _set_context(result, budget)
    if dropped:
        result["degraded_sections"] = dropped
    return result


def _shrink_text(result: dict[str, object]) -> bool:
    summary_value = result.get("text_summary")
    if isinstance(summary_value, str) and summary_value:
        result["text_summary"] = summary_value[: len(summary_value) // 2]
        return True
    page = result.get("page")
    if isinstance(page, dict):
        text = page.get("text")
        if isinstance(text, dict):
            inner = text.get("summary")
            if isinstance(inner, str) and inner:
                text["summary"] = inner[: len(inner) // 2]
                return True
    return False


def _pop_elements(result: dict[str, object]) -> bool:
    keys = result.get("key_elements")
    if isinstance(keys, list) and keys:
        keys.pop()
        return True
    page = result.get("page")
    if isinstance(page, dict):
        elements = page.get("elements")
        if isinstance(elements, list) and elements:
            elements.pop()
            return True
    return False


def _drop_optional(result: dict[str, object], dropped: list[str]) -> bool:
    for key in ("warnings", "frames", "form_details", "diff", "suggested_actions"):
        if key in result:
            result.pop(key)
            dropped.append(key)
            return True
    return False


def _set_context(payload: dict[str, object], budget: int) -> None:
    body = {
        key: value
        for key, value in payload.items()
        if key not in {"context_chars", "context_budget"}
    }
    payload["context_chars"] = measure(body)
    payload["context_budget"] = budget

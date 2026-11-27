"""Handoff result payloads — redacted snapshot, diff and terminal details.

Why: the same builders serve the blocking call, attach replay and the audit
metadata, so the shape cannot drift between them. URLs are redacted here; the
human note is returned to the caller but only its length is audited.
"""

from __future__ import annotations

from pagehand.domain.diff import diff_models
from pagehand.domain.model import Navigation, PageModel
from pagehand.domain.redact import redact_url


def empty_diff() -> dict[str, object]:
    return {"added": [], "removed": [], "changed": []}


def snapshot_payload(model: PageModel | None, error: str | None = None) -> dict[str, object]:
    if model is None:
        payload: dict[str, object] = {"snapshot_id": None, "url": ""}
        if error is not None:
            payload["error"] = error
        return payload
    return {
        "snapshot_id": model.snapshot_id,
        "url": redact_url(model.url),
        "final_url": redact_url(model.final_url),
        "title": model.title[:200],
        "http_status": model.http_status,
        "ready_state": model.ready_state,
        "console": {
            "errors": model.console.errors,
            "warnings": model.console.warnings,
        },
        "page_errors": len(model.page_errors),
    }


def navigation_payload(navigation: Navigation | None) -> dict[str, object] | None:
    if navigation is None:
        return None
    return {
        "navigation_id": navigation.navigation_id,
        "from": redact_url(navigation.from_url),
        "to": redact_url(navigation.to_url),
        "status": navigation.status,
        "duration_ms": navigation.duration_ms,
    }


def diff_payload(before: PageModel | None, after: PageModel | None) -> dict[str, object]:
    if before is None or after is None:
        return empty_diff()
    return diff_models(before, after).to_dict()


def completed_payload(
    *,
    handoff_id: str,
    session_id: str,
    tab_id: str,
    reason: str,
    transport: str,
    duration_ms: int,
    checkpoint_seq: int,
    consistent: bool,
    note: str,
    checklist: tuple[str, ...],
    checked: tuple[bool, ...],
    snapshot: dict[str, object],
    navigation: dict[str, object] | None,
    diff: dict[str, object],
) -> dict[str, object]:
    return {
        "status": "completed",
        "handoff_id": handoff_id,
        "session_id": session_id,
        "tab_id": tab_id,
        "reason": reason,
        "transport": transport,
        "duration_ms": duration_ms,
        "checkpoint": {"checkpoint_seq": checkpoint_seq, "consistent": consistent},
        "human_note": note,
        "checklist": [
            {"item": item, "checked": bool(checked[index]) if index < len(checked) else False}
            for index, item in enumerate(checklist)
        ],
        "navigation": navigation,
        "snapshot": snapshot,
        "diff": diff,
        "state": "resumed",
        "resumed": True,
    }


__all__ = [
    "empty_diff",
    "completed_payload",
    "diff_payload",
    "navigation_payload",
    "snapshot_payload",
]

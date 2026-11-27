"""Per-item plan derivation — target merge and stable idempotency key."""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError


def action_spec(
    step: dict[str, object] | None,
    item: object,
) -> dict[str, object] | None:
    if not isinstance(step, dict):
        return None
    raw = step.get("action") or step.get("invoke")
    action = raw if isinstance(raw, dict) else (step if "type" in step else None)
    if not isinstance(action, dict):
        return None
    merged = dict(action)
    target_values = target(item)
    for key in ("element_id", "ref", "snapshot_id"):
        if key not in merged and key in target_values:
            merged[key] = target_values[key]
    field = merged.pop("element_id_field", None)
    if isinstance(field, str) and isinstance(item, dict) and field in item:
        merged["element_id"] = item[field]
    return merged


def target(item: object) -> dict[str, object]:
    if not isinstance(item, dict):
        return {}
    result: dict[str, object] = {}
    for key in ("element_id", "ref", "snapshot_id"):
        if key in item:
            result[key] = item[key]
    return result


def idempotency_key(template: str | None, task_id: str, index: int, item: object) -> str:
    if not template:
        return f"{task_id}:{index}"
    row_key = item.get("row_key") if isinstance(item, dict) else None
    try:
        return template.format(task_id=task_id, index=index, row_key=row_key or index)
    except (KeyError, IndexError, ValueError) as exc:
        raise PageHandError(
            ErrorCode.TASK_INVALID,
            "idempotency template is invalid",
            details={"template": template},
        ) from exc

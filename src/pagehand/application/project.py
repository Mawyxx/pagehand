"""Bounded page projections — element/text slices used by observe and snapshot.

Why: one owner for element summaries, form summaries and cursor offsets keeps
`observe`, `snapshot` and `page_act` from growing three slightly different
payload builders (A39).
"""

from __future__ import annotations

from dataclasses import asdict

from pagehand.domain.bounds import Cursor
from pagehand.domain.context_budget import measure
from pagehand.domain.model import Element, Form, PageModel, TextBlock, TextModel

_MAX_FORMS = 10
_MAX_FIELDS = 10
_MAX_NAME = 80


def compact_page(
    model: PageModel, element_chars: int, element_count: int, text_summary: str
) -> dict[str, object]:
    return {
        "snapshot_id": model.snapshot_id,
        "url": model.url,
        "final_url": model.final_url,
        "title": model.title,
        "http_status": model.http_status,
        "ready_state": model.ready_state,
        "stable": model.stable,
        "counts": asdict(model.counts),
        "frames": [asdict(frame) for frame in model.frames],
        "elements": bounded_elements(model.elements, 0, element_count, element_chars)[0],
        "forms": compact_forms(model.forms),
        "text": {
            "blocks": [],
            "total_chars": model.text.total_chars,
            "unavailable_reason": model.text.unavailable_reason,
            "empty": model.text.empty,
            "summary": text_summary,
        },
        "console": asdict(model.console),
        "page_errors": [asdict(error) for error in model.page_errors],
        "warnings": list(model.warnings),
        "trace_seq": model.trace_seq,
        "untrusted": model.untrusted,
    }


def compact_forms(forms: tuple[Form, ...]) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for form in forms[:_MAX_FORMS]:
        fields = [
            {
                "name": field.name,
                "type": field.type,
                "required": field.required,
                "element_id": field.element_id,
            }
            for field in form.fields[:_MAX_FIELDS]
        ]
        result.append(
            {
                "id": form.id,
                "name": form.name,
                "action": form.action,
                "method": form.method,
                "field_count": len(form.fields),
                "fields": fields,
                "submit": list(form.submit),
            }
        )
    return result


def key_elements(
    elements: tuple[Element, ...], count: int, char_budget: int
) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    used = 0
    for element in elements:
        if len(result) >= count:
            break
        name = element.name or element.text
        item: dict[str, object] = {
            "id": element.id,
            "kind": element.kind,
            "role": element.role,
            "name": name[:_MAX_NAME],
            "stability": element.stability,
        }
        size = measure(item)
        if result and used + size > char_budget:
            break
        result.append(item)
        used += size
    return result


def bounded_elements(
    elements: tuple[Element, ...],
    offset: int,
    count: int,
    char_budget: int,
) -> tuple[list[dict[str, object]], int]:
    result: list[dict[str, object]] = []
    used = 0
    index = max(0, offset)
    while index < len(elements) and len(result) < count:
        item = element_summary(elements[index])
        size = measure(item)
        if result and used + size > char_budget:
            break
        result.append(item)
        used += size
        index += 1
    return result, index


def bounded_full_elements(
    elements: tuple[Element, ...],
    offset: int,
    count: int,
    char_budget: int,
) -> tuple[list[dict[str, object]], int]:
    result: list[dict[str, object]] = []
    used = 0
    index = max(0, offset)
    while index < len(elements) and len(result) < count:
        item = asdict(elements[index])
        size = measure(item)
        if result and used + size > char_budget:
            break
        result.append(item)
        used += size
        index += 1
    return result, index


def element_summary(element: Element) -> dict[str, object]:
    attributes = element.attributes
    return {
        "id": element.id,
        "ref": element.ref,
        "kind": element.kind,
        "role": element.role,
        "tag": element.tag,
        "name": (element.name or "")[:_MAX_NAME],
        "text": element.text[:_MAX_NAME],
        "stability": element.stability,
        "frame_id": element.frame_id,
        "state": asdict(element.state),
        "bindings": {"form_id": element.bindings.form_id},
        "attributes": {
            "id": attributes.id,
            "name": attributes.name,
            "type": attributes.type,
            "href": attributes.href,
            "role": attributes.role,
            "label": attributes.label,
            "testid": attributes.testid,
            "aria_label": attributes.aria_label,
        },
    }


def text_slice(model: PageModel, offset: int, limit: int) -> tuple[TextModel, int, bool]:
    full = "\n".join(block.text for block in model.text.blocks)
    start = max(0, min(offset, len(full)))
    chunk = full[start : start + max(0, limit)]
    block = TextBlock(id=f"tx_slice_{start}", kind="text", tag="#text", text=chunk)
    text = TextModel(
        blocks=(block,) if chunk else (),
        total_chars=len(chunk),
        unavailable_reason=model.text.unavailable_reason,
        empty=model.text.empty,
    )
    return text, start + len(chunk), start + len(chunk) < len(full)


def offsets(model: PageModel, cursor: str | None) -> tuple[int, int]:
    if cursor is None:
        return 0, 0
    parsed = Cursor.decode(cursor)
    parsed.check_revision(model.page_revision)
    full_text = "\n".join(block.text for block in model.text.blocks)
    parsed.check_position(max_block=len(model.elements), text_length=len(full_text))
    return parsed.block_index, parsed.char_offset


def next_cursor(
    model: PageModel,
    element_offset: int,
    text_offset: int,
    *,
    more_elements: bool,
    text_truncated: bool,
) -> str | None:
    if not more_elements and not text_truncated:
        return None
    return Cursor(
        page_revision=model.page_revision,
        block_index=element_offset,
        char_offset=text_offset,
    ).encode()

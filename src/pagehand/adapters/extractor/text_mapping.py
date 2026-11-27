"""Text-block mapping — frame-namespaced, deterministic block IDs."""

from __future__ import annotations

from typing import Any

from pagehand.domain.model import TextBlock, TextModel

_TEXT_KIND = {
    "h1": "heading",
    "h2": "heading",
    "h3": "heading",
    "h4": "heading",
    "h5": "heading",
    "h6": "heading",
    "li": "list_item",
    "td": "cell",
    "th": "cell",
    "label": "label",
    "caption": "caption",
    "pre": "code",
    "code": "code",
    "blockquote": "quote",
    "small": "form_hint",
}


def text_kind(tag: str) -> str:
    return _TEXT_KIND.get(tag, "paragraph")


def int_or_none(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def build_text(
    raw_blocks: list[dict[str, Any]],
    max_chars: int,
    *,
    frame_id: str = "f0",
    start: int = 0,
) -> TextModel:
    blocks: list[TextBlock] = []
    seen: dict[str, str] = {}
    total = 0
    for item in raw_blocks:
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        key = text.lower()
        duplicate_of = seen.get(key)
        block_id = f"tx_{start + len(blocks):04d}"
        if duplicate_of is None:
            seen[key] = block_id
        blocks.append(
            TextBlock(
                id=block_id,
                kind=text_kind(str(item.get("tag", ""))),
                tag=str(item.get("tag", "")),
                text=text,
                frame_id=frame_id,
                order=int(item.get("order", len(blocks))),
                duplicate_of=duplicate_of,
                level=int_or_none(item.get("level")),
                rowspan=int_or_none(item.get("rowspan")),
                colspan=int_or_none(item.get("colspan")),
            )
        )
        total += len(text)
        if total >= max_chars:
            break
    return TextModel(blocks=tuple(blocks), total_chars=total, empty=not blocks)

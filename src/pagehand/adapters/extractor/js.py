"""Versioned extractor bundle loader — frames/shadow merge, mapping in `mapping.py`."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, cast

from pagehand.adapters.extractor.mapping import (
    build_elements,
    build_form_descriptors,
)
from pagehand.adapters.extractor.text_mapping import build_text
from pagehand.domain.errors import ErrorCode, PageHandError, map_exception
from pagehand.domain.forms import build_forms
from pagehand.domain.model import (
    ConsoleSummary,
    Counts,
    Element,
    Form,
    FormDescriptor,
    Frame,
    TextBlock,
    TextModel,
)
from pagehand.ports.browser import FrameRaw, PageHandle, ShadowCounts
from pagehand.ports.extractor import ExtractOptions, RawPage

BUNDLE_VERSION = "0.2.0"
_BUNDLE_DIR = Path(__file__).parent / "bundle"
_BUNDLE_FILE = _BUNDLE_DIR / f"extractor@{BUNDLE_VERSION}.js"
_MANIFEST_FILE = _BUNDLE_DIR / "manifest.json"
_BUNDLE = _BUNDLE_FILE.read_text(encoding="utf-8")
BUNDLE_SHA256 = hashlib.sha256(_BUNDLE.encode("utf-8")).hexdigest()


def _verify_bundle() -> None:
    try:
        manifest = json.loads(_MANIFEST_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PageHandError(
            ErrorCode.PAGE_SNAPSHOT_FAILED,
            "extractor manifest missing",
        ) from exc
    if manifest.get("sha256") != BUNDLE_SHA256 or manifest.get("version") != BUNDLE_VERSION:
        raise PageHandError(
            ErrorCode.PAGE_SNAPSHOT_FAILED,
            "extractor bundle integrity check failed",
            details={"expected": manifest.get("sha256"), "actual": BUNDLE_SHA256},
        )


_verify_bundle()


class PlaywrightExtractor:
    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        try:
            frames = await page.evaluate_frames(_BUNDLE)
            shadow = await page.shadow_counts()
        except PageHandError:
            raise
        except Exception as exc:
            raise map_exception(exc) from exc
        return await _merge(page, frames, options, shadow)


async def _merge(
    page: PageHandle,
    frames: list[FrameRaw],
    options: ExtractOptions,
    shadow: ShadowCounts,
) -> RawPage:
    acc = _Accumulator()
    text_start = 0
    for frame in frames:
        acc.frames.append(_frame_meta(frame))
        text_start = await _merge_frame(page, frame, options, acc, text_start)
    shadow_closed = shadow.closed or acc.shadow_closed
    if shadow_closed:
        acc.warnings.append(f"SHADOW_CLOSED {shadow_closed} root(s) are not accessible")
    if shadow.degraded:
        acc.warnings.append("SHADOW_CENSUS_UNAVAILABLE closed-root count is partial")
    main = _main_raw(frames)
    return RawPage(
        url=str(main.get("url", page.url)),
        title=str(main.get("title", "")),
        http_status=0,
        ready_state=str(main.get("ready_state", "complete")),
        elements=tuple(acc.elements),
        forms=tuple(acc.forms),
        form_descriptors=tuple(acc.descriptors),
        text=TextModel(
            blocks=tuple(acc.text_blocks),
            total_chars=sum(len(block.text) for block in acc.text_blocks),
            empty=not acc.text_blocks,
        ),
        frames=tuple(acc.frames),
        console=ConsoleSummary(),
        counts=Counts(
            elements=len(acc.elements),
            text_blocks=len(acc.text_blocks),
            frames=len(frames),
            shadow_open=acc.shadow_open,
            shadow_closed=shadow_closed,
        ),
        warnings=tuple(acc.warnings),
    )


class _Accumulator:
    def __init__(self) -> None:
        self.elements: list[Element] = []
        self.forms: list[Form] = []
        self.descriptors: list[FormDescriptor] = []
        self.text_blocks: list[TextBlock] = []
        self.frames: list[Frame] = []
        self.warnings: list[str] = []
        self.shadow_open = 0
        self.shadow_closed = 0


def _frame_meta(frame: FrameRaw) -> Frame:
    return Frame(
        id=frame.frame_id,
        url=frame.url,
        name=frame.name,
        status=frame.status,
        parent_id=frame.parent_id,
        reason=frame.reason,
    )


async def _merge_frame(
    page: PageHandle,
    frame: FrameRaw,
    options: ExtractOptions,
    acc: _Accumulator,
    text_start: int,
) -> int:
    raw = frame.raw
    if frame.status != "ok" or not isinstance(raw, dict):
        acc.warnings.append(f"FRAME_UNAVAILABLE {frame.frame_id}: {frame.reason or 'extraction'}")
        return text_start
    remaining = max(options.max_elements - len(acc.elements), 0)
    frame_elements = build_elements(
        cast(list[dict[str, Any]], raw.get("elements") or []),
        remaining,
        frame.frame_id,
        start_ref=len(acc.elements),
    )
    descriptors = build_form_descriptors(
        cast(list[dict[str, Any]], raw.get("forms") or []),
        frame.frame_id,
    )
    acc.elements.extend(frame_elements)
    acc.forms.extend(build_forms(tuple(frame_elements), descriptors))
    acc.descriptors.extend(descriptors)
    text = build_text(
        cast(list[dict[str, Any]], raw.get("text_blocks") or []),
        options.max_chars,
        frame_id=frame.frame_id,
        start=text_start,
    )
    acc.text_blocks.extend(text.blocks)
    acc.shadow_open += _int(raw.get("shadow_open"))
    acc.shadow_closed += _int(raw.get("shadow_closed"))
    await _mark(page, frame.frame_id, frame_elements)
    return text_start + len(text.blocks)


def _main_raw(frames: list[FrameRaw]) -> dict[str, object]:
    for frame in frames:
        if frame.frame_id == "f0" and isinstance(frame.raw, dict):
            return frame.raw
    return {}


async def _mark(page: PageHandle, frame_id: str, elements: list[Element]) -> None:
    mapping = {element.id: element.selector for element in elements if element.selector}
    if mapping:
        await page.mark_ids(mapping, frame_id)


def _int(value: object) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0

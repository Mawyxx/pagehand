"""Fake browser and extractor — deterministic test doubles for ports."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import (
    ConsoleSummary,
    Counts,
    Element,
    Form,
    FormDescriptor,
    Frame,
    Navigation,
    PageError,
    TextBlock,
    TextModel,
)
from pagehand.domain.readiness import WaitPolicy
from pagehand.domain.signature import PageSignature
from pagehand.ports.browser import (
    BrowserOptions,
    CellRaw,
    FrameRaw,
    PageHandle,
    RowRaw,
    RowsQuery,
    RowsRaw,
    ShadowCounts,
)
from pagehand.ports.extractor import ExtractOptions, RawPage


@dataclass
class FakePage:
    url: str = "about:blank"
    title: str = "Fake"
    http_status: int = 200
    retry_after: str | None = None
    ready_state: str = "complete"
    body: bool = True
    text_blocks: tuple[TextBlock, ...] = ()
    elements: tuple[Element, ...] = ()
    forms: tuple[Form, ...] = ()
    form_descriptors: tuple[FormDescriptor, ...] = ()
    selectors: set[str] | None = None
    texts: set[str] | None = None
    urls: set[str] | None = None
    console: ConsoleSummary = ConsoleSummary()
    page_errors: tuple[PageError, ...] = ()
    text_unavailable_reason: str | None = None
    closed: bool = False
    evaluate_calls: int = 0
    actions: list[str] = field(default_factory=list)
    table_rows: list[dict[str, str]] = field(default_factory=list)
    click_failures: int = 0
    click_navigates_to: str | None = None
    marked_ids: dict[str, str] = field(default_factory=dict)
    marked_frames: dict[str, dict[str, str]] = field(default_factory=dict)
    frames_raw: tuple[FrameRaw, ...] = ()
    shadow_open: int = 0
    shadow_closed: int = 0
    warnings: tuple[str, ...] = ()
    rows_data: list[dict[str, str]] | None = None
    roots: set[str] | None = None
    extract_calls: int = 0
    extract_failures: int = 0
    extract_failure_code: ErrorCode = ErrorCode.EXECUTION_CONTEXT_DESTROYED
    extract_timeouts: int = 0
    click_rows: list[dict[str, str]] | None = None
    cookies_state: list[dict[str, object]] = field(default_factory=list)
    local_storage: dict[str, dict[str, str]] = field(default_factory=dict)
    session_storage: dict[str, str] = field(default_factory=dict)
    idb_names: list[str] = field(default_factory=list)
    cache_names: list[str] = field(default_factory=list)
    restored_state: dict[str, object] | None = None
    restored_navigate: bool | None = None
    pending_local: dict[str, dict[str, str]] = field(default_factory=dict)
    _nav: int = 0

    async def page_signature(self) -> PageSignature:
        """Full-page fake signature: independent of the view budgets."""
        payload = {
            "url": self.url,
            "title": self.title,
            "ready": self.ready_state,
            "elements": [
                [
                    element.id,
                    element.tag,
                    element.name,
                    element.value.current,
                    element.state.checked,
                    element.state.selected,
                    element.text,
                    asdict(element.attributes),
                    asdict(element.value),
                    asdict(element.constraints),
                ]
                for element in self.elements
            ],
            "frames": [
                [frame.frame_id, frame.url, frame.name, frame.status, frame.parent_id]
                for frame in self.frames_raw
            ],
            "rows": self.table_rows if self.rows_data is None else self.rows_data,
            "shadow": [self.shadow_open, self.shadow_closed],
            "text": [[block.id, block.text] for block in self.text_blocks],
            "forms": [
                [form.name, form.action, [[fld.name, fld.value.current] for fld in form.fields]]
                for form in self.forms
            ],
        }
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return PageSignature(
            url=self.url,
            ready_state=self.ready_state,
            element_count=len(self.elements),
            text_length=sum(len(block.text) for block in self.text_blocks),
            console_errors=self.console.errors,
            console_warnings=self.console.warnings,
            page_errors=len(self.page_errors),
            navigation_epoch=self._nav,
            content_digest=hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16],
        )

    async def goto(self, url: str, wait: WaitPolicy) -> Navigation:
        before = self.url
        self.url = url
        self._apply_pending_local()
        self._nav += 1
        return Navigation(
            navigation_id=f"nav_{self._nav}",
            from_url=before,
            to_url=url,
            status=self.http_status,
            duration_ms=1,
            retry_after=self.retry_after,
        )

    async def reload(self, wait: WaitPolicy) -> Navigation:
        self._apply_pending_local()
        self._nav += 1
        return Navigation(
            navigation_id=f"nav_{self._nav}",
            from_url=self.url,
            to_url=self.url,
            status=self.http_status,
            duration_ms=1,
            retry_after=self.retry_after,
        )

    async def go_back(self, wait: WaitPolicy) -> Navigation:
        return await self.reload(wait)

    async def go_forward(self, wait: WaitPolicy) -> Navigation:
        return await self.reload(wait)

    async def evaluate(self, script: str) -> object:
        self.evaluate_calls += 1
        if "ready_state" in script:
            result: dict[str, object] = {"ready_state": self.ready_state}
            if "body" in script:
                result["body"] = self.body
            return result
        if "sessionStorage" in script:
            parts = urlsplit(self.url)
            origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme else ""
            return {"origin": origin, "items": dict(self.session_storage)}
        if "indexedDB" in script:
            return list(self.idb_names)
        if "caches" in script:
            return list(self.cache_names)
        return {"url": self.url, "title": self.title}

    async def storage_state(self) -> dict[str, object]:
        return {
            "cookies": [dict(cookie) for cookie in self.cookies_state],
            "origins": [
                {"origin": origin, "localStorage": dict(entries)}
                for origin, entries in self.local_storage.items()
            ],
        }

    async def evaluate_arg(self, script: str, arg: object) -> object:
        self.evaluate_calls += 1
        if "sessionStorage" in script:
            origin = _origin(self.url)
            requested = arg.get("origin") if isinstance(arg, dict) else None
            if requested not in (None, origin):
                return {"error": "origin_mismatch"}
            return {"origin": origin, "items": dict(self.session_storage)}
        if "localStorage" in script:
            origin = _origin(self.url)
            requested = arg.get("origin") if isinstance(arg, dict) else None
            if requested not in (None, origin):
                return {"error": "origin_mismatch"}
            return {"origin": origin, "items": dict(self.local_storage.get(origin, {}))}
        return {"error": "unsupported_script"}

    async def cookies(self) -> list[dict[str, object]]:
        return [dict(cookie) for cookie in self.cookies_state]

    async def add_cookies(self, cookies: list[dict[str, object]]) -> None:
        by_key = {
            (str(item.get("name")), str(item.get("domain")), str(item.get("path", "/"))): item
            for item in self.cookies_state
        }
        for item in cookies:
            key = (str(item.get("name")), str(item.get("domain")), str(item.get("path", "/")))
            by_key[key] = item
        self.cookies_state = list(by_key.values())

    async def clear_cookies(self) -> None:
        self.cookies_state = []

    async def restore_state(self, state: dict[str, object], *, navigate: bool = True) -> None:
        self.restored_state = dict(state)
        self.restored_navigate = navigate
        cookies = state.get("cookies")
        if isinstance(cookies, list):
            await self.add_cookies([item for item in cookies if isinstance(item, dict)])
        origins = state.get("origins")
        if not isinstance(origins, list):
            return
        current = _origin(self.url)
        for item in origins:
            if not isinstance(item, dict):
                continue
            origin = item.get("origin")
            entries = item.get("localStorage")
            if not isinstance(origin, str) or not isinstance(entries, dict):
                continue
            bucket = {str(key): str(value) for key, value in entries.items()}
            if navigate or origin == current:
                self.local_storage.setdefault(origin, {}).update(bucket)
            else:
                self.pending_local.setdefault(origin, {}).update(bucket)

    def _apply_pending_local(self) -> None:
        current = _origin(self.url)
        entries = self.pending_local.pop(current, None) if current else None
        if entries:
            self.local_storage.setdefault(current, {}).update(entries)

    async def evaluate_frames(self, script: str) -> list[FrameRaw]:
        self.evaluate_calls += 1
        if self.frames_raw:
            return list(self.frames_raw)
        return [
            FrameRaw(
                frame_id="f0",
                url=self.url,
                raw={
                    "url": self.url,
                    "title": self.title,
                    "ready_state": self.ready_state,
                    "body": self.body,
                    "elements": [],
                    "text_blocks": [],
                    "forms": [],
                    "shadow_open": self.shadow_open,
                    "shadow_closed": self.shadow_closed,
                },
            )
        ]

    async def shadow_counts(self) -> ShadowCounts:
        return ShadowCounts(open=self.shadow_open, closed=self.shadow_closed)

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Navigation | None:
        if self.click_failures > 0:
            self.click_failures -= 1
            raise PageHandError(ErrorCode.ACTION_TIMEOUT, "click timed out")
        self.actions.append(f"click:{_tag(selector, frame_id)}")
        if self.click_navigates_to:
            before = self.url
            self.url = self.click_navigates_to
            if self.click_rows is not None:
                self.table_rows = list(self.click_rows)
                self.rows_data = list(self.click_rows)
            self._nav += 1
            return Navigation(
                navigation_id=f"nav_{self._nav}",
                from_url=before,
                to_url=self.url,
                status=self.http_status,
                duration_ms=1,
                retry_after=self.retry_after,
            )
        return None

    async def fill(self, selector: str, value: str, *, frame_id: str = "f0") -> None:
        self.actions.append(f"fill:{_tag(selector, frame_id)}:{value}")

    async def press(self, key: str) -> None:
        self.actions.append(f"press:{key}")

    async def scroll(self, delta_y: int) -> None:
        self.actions.append(f"scroll:{delta_y}")

    async def select(self, selector: str, value: str, *, frame_id: str = "f0") -> None:
        self.actions.append(f"select:{_tag(selector, frame_id)}:{value}")

    async def check(self, selector: str, *, frame_id: str = "f0") -> None:
        self.actions.append(f"check:{_tag(selector, frame_id)}")

    async def uncheck(self, selector: str, *, frame_id: str = "f0") -> None:
        self.actions.append(f"uncheck:{_tag(selector, frame_id)}")

    async def hover(self, selector: str, *, frame_id: str = "f0") -> None:
        self.actions.append(f"hover:{_tag(selector, frame_id)}")

    async def upload(self, selector: str, path: str, *, frame_id: str = "f0") -> None:
        self.actions.append(f"upload:{_tag(selector, frame_id)}:{path}")

    async def dialog(self, action: str, prompt_text: str | None = None) -> None:
        self.actions.append(f"dialog:{action}:{prompt_text or ''}")

    async def extract_table(
        self,
        root: str,
        row: str,
        fields: list[dict[str, str]],
        *,
        frame_id: str = "f0",
    ) -> list[dict[str, str]]:
        self.actions.append(f"extract:{_tag(root, frame_id)}:{row}")
        return list(self.table_rows)

    async def extract_rows(self, query: RowsQuery, *, frame_id: str = "f0") -> RowsRaw:
        self.extract_calls += 1
        self.actions.append(f"extract:{_tag(query.root or '', frame_id)}:{query.row or ''}")
        if self.extract_failures > 0:
            self.extract_failures -= 1
            raise PageHandError(self.extract_failure_code, "extract failed")
        if self.extract_timeouts > 0:
            self.extract_timeouts -= 1
            raise TimeoutError("extract timed out")
        unavailable = _frame_unavailable(self, frame_id)
        if unavailable is not None:
            return RowsRaw(rows=(), root_found=True, unavailable=(unavailable,))
        if self.roots is not None and (query.root or "") not in self.roots:
            return RowsRaw(rows=(), root_found=False)
        source = self.rows_data if self.rows_data is not None else self.table_rows
        rows: list[RowRaw] = []
        for index, item in enumerate(source):
            cells: list[CellRaw] = []
            for field_spec in query.fields:
                raw_value = item.get(field_spec.name)
                cell_selector = field_spec.selector
                if cell_selector is None and field_spec.column is not None:
                    cell_selector = f":nth-child({field_spec.column})"
                cells.append(
                    CellRaw(
                        name=field_spec.name,
                        value=None if raw_value is None else str(raw_value),
                        selector=cell_selector,
                    )
                )
            rows.append(
                RowRaw(
                    index=index,
                    selector=f"{query.row or query.root or 'row'}:nth-child({index + 1})",
                    cells=tuple(cells),
                )
            )
        return RowsRaw(rows=tuple(rows), root_found=True)

    async def mark_ids(self, mapping: dict[str, str], frame_id: str = "f0") -> None:
        self.marked_ids.update(mapping)
        self.marked_frames.setdefault(frame_id, {}).update(mapping)

    async def wait_for_selector(
        self, selector: str, timeout_ms: int, *, frame_id: str = "f0"
    ) -> None:
        if self.selectors is not None and selector not in self.selectors:
            raise PageHandError(
                ErrorCode.ACTION_TIMEOUT,
                "selector not found",
                details={"selector": selector},
            )

    async def wait_for_text(self, text: str, timeout_ms: int, *, frame_id: str = "f0") -> None:
        if self.texts is not None and text not in self.texts:
            raise PageHandError(ErrorCode.ACTION_TIMEOUT, "text not found", details={"text": text})

    async def wait_for_url(self, pattern: str, timeout_ms: int) -> None:
        if self.urls is not None and pattern not in self.urls and pattern not in self.url:
            raise PageHandError(
                ErrorCode.ACTION_TIMEOUT, "url not found", details={"pattern": pattern}
            )

    async def wait_for_network_idle(self, quiet_ms: int, timeout_ms: int) -> None:
        return None

    async def wait_for_mutation(self, timeout_ms: int) -> None:
        return None

    async def screenshot(self, *, full_page: bool = False) -> bytes:
        return b"PNG"

    async def close(self) -> None:
        self.closed = True

    def raw_page(self, options: ExtractOptions) -> RawPage:
        text = TextModel(
            blocks=self.text_blocks[: options.max_elements],
            total_chars=sum(len(block.text) for block in self.text_blocks),
            unavailable_reason=self.text_unavailable_reason if self.body else "page_loading",
            empty=not self.text_blocks and self.body,
        )
        frames = (
            tuple(
                Frame(
                    id=item.frame_id,
                    url=item.url,
                    name=item.name,
                    parent_id=item.parent_id,
                    status=item.status,
                    reason=item.reason,
                )
                for item in self.frames_raw
            )
            if self.frames_raw
            else (Frame(id="f0", url=self.url),)
        )
        return RawPage(
            url=self.url,
            title=self.title,
            http_status=self.http_status,
            ready_state=self.ready_state,
            elements=self.elements[: options.max_elements],
            forms=self.forms,
            form_descriptors=self.form_descriptors,
            text=text,
            frames=frames,
            console=self.console,
            page_errors=self.page_errors,
            counts=Counts(
                elements=len(self.elements),
                text_blocks=len(self.text_blocks),
                frames=len(frames),
                shadow_open=self.shadow_open,
                shadow_closed=self.shadow_closed,
            ),
            warnings=self.warnings,
        )


def _tag(selector: str, frame_id: str) -> str:
    return selector if frame_id in {"", "f0"} else f"{selector}@{frame_id}"


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme else ""


class FakeBrowserDriver:
    def __init__(self, page: FakePage | None = None) -> None:
        self.page = page or FakePage()
        self.opened = 0
        self.closed = False
        self.last_options: BrowserOptions | None = None

    async def open_page(self, options: BrowserOptions) -> PageHandle:
        self.opened += 1
        self.last_options = options
        return self.page

    async def close(self) -> None:
        self.closed = True


def _frame_unavailable(page: FakePage, frame_id: str) -> str | None:
    if not page.frames_raw:
        return None
    for frame in page.frames_raw:
        if frame.frame_id != frame_id:
            continue
        if frame.status == "ok":
            return None
        return f"FRAME_UNAVAILABLE {frame_id}: {frame.reason or frame.status}"
    if frame_id == "f0":
        return None
    return f"FRAME_UNAVAILABLE {frame_id}: unknown frame"

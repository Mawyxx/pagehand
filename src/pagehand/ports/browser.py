"""Browser port — the only contract application uses for page I/O."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pagehand.domain.model import Navigation, Viewport
from pagehand.domain.readiness import WaitPolicy
from pagehand.domain.signature import PageSignature


@dataclass(frozen=True, slots=True)
class BrowserOptions:
    engine: str = "chromium"
    headless: bool = True
    viewport: Viewport = Viewport()
    locale: str = "en-US"
    timezone: str = "UTC"
    cdp_fallback: bool = True
    persistent: bool = False
    user_data_dir: str = ""
    # Transport policy is applied when the context is created; Playwright
    # cannot mutate proxy/auth/cert on a live context (TRANSPORT §1–§3).
    proxy: dict[str, object] | None = None
    http_credentials: dict[str, object] | None = None
    client_certificates: tuple[dict[str, object], ...] = ()
    tls_min_version: str = "TLSv1.2"
    # Download capture is opt-in: the engine default is ``accept_downloads=true``,
    # so the adapter always passes the field explicitly (ADR 0072 / ARCH §4.1).
    accept_downloads: bool = False
    # Persistent contexts only (Playwright 1.61 has no ``downloads_path`` on
    # ``Browser.new_context``); an ephemeral context uses the engine temp dir.
    downloads_path: str = ""


@dataclass(frozen=True, slots=True)
class ShadowCounts:
    open: int = 0
    closed: int = 0
    degraded: bool = False


@dataclass(frozen=True, slots=True)
class FrameRaw:
    """One frame's raw extraction result, namespaced by a stable frame path."""

    frame_id: str
    url: str = ""
    name: str = ""
    parent_id: str | None = None
    status: str = "ok"
    reason: str | None = None
    raw: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class FieldQuery:
    """One in-page field read; the adapter returns a raw string only."""

    name: str
    selector: str | None = None
    column: int | None = None
    source: str = "text"
    attribute: str | None = None


@dataclass(frozen=True, slots=True)
class RowsQuery:
    kind: str
    root: str | None = None
    row: str | None = None
    fields: tuple[FieldQuery, ...] = ()


@dataclass(frozen=True, slots=True)
class CellRaw:
    name: str
    value: str | None = None
    selector: str | None = None


@dataclass(frozen=True, slots=True)
class RowRaw:
    index: int
    selector: str | None = None
    cells: tuple[CellRaw, ...] = ()


@dataclass(frozen=True, slots=True)
class RowsRaw:
    rows: tuple[RowRaw, ...] = ()
    root_found: bool = False
    unavailable: tuple[str, ...] = ()


class PageHandle(Protocol):
    @property
    def url(self) -> str: ...

    async def page_signature(self) -> PageSignature: ...

    async def title(self) -> str: ...

    async def goto(self, url: str, wait: WaitPolicy) -> Navigation: ...

    async def reload(self, wait: WaitPolicy) -> Navigation: ...

    async def go_back(self, wait: WaitPolicy) -> Navigation: ...

    async def go_forward(self, wait: WaitPolicy) -> Navigation: ...

    async def evaluate(self, script: str) -> object: ...

    async def evaluate_arg(self, script: str, arg: object) -> object: ...

    async def cookies(self) -> list[dict[str, object]]: ...

    async def add_cookies(self, cookies: list[dict[str, object]]) -> None: ...

    async def clear_cookies(self) -> None: ...

    async def storage_state(self) -> dict[str, object]: ...

    async def restore_state(self, state: dict[str, object], *, navigate: bool = True) -> None: ...

    async def evaluate_frames(self, script: str) -> list[FrameRaw]: ...

    async def shadow_counts(self) -> ShadowCounts: ...

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Navigation | None: ...

    async def fill(self, selector: str, value: str, *, frame_id: str = "f0") -> None: ...

    async def press(self, key: str) -> None: ...

    async def scroll(self, delta_y: int) -> None: ...

    async def select(self, selector: str, value: str, *, frame_id: str = "f0") -> None: ...

    async def check(self, selector: str, *, frame_id: str = "f0") -> None: ...

    async def uncheck(self, selector: str, *, frame_id: str = "f0") -> None: ...

    async def hover(self, selector: str, *, frame_id: str = "f0") -> None: ...

    async def upload(self, selector: str, path: str, *, frame_id: str = "f0") -> None: ...

    async def dialog(self, action: str, prompt_text: str | None = None) -> None: ...

    async def extract_table(
        self,
        root: str,
        row: str,
        fields: list[dict[str, str]],
        *,
        frame_id: str = "f0",
    ) -> list[dict[str, str]]: ...

    async def extract_rows(self, query: RowsQuery, *, frame_id: str = "f0") -> RowsRaw: ...

    async def mark_ids(self, mapping: dict[str, str], frame_id: str = "f0") -> None: ...

    async def wait_for_selector(
        self, selector: str, timeout_ms: int, *, frame_id: str = "f0"
    ) -> None: ...

    async def wait_for_text(self, text: str, timeout_ms: int, *, frame_id: str = "f0") -> None: ...

    async def wait_for_url(self, pattern: str, timeout_ms: int) -> None: ...

    async def wait_for_network_idle(self, quiet_ms: int, timeout_ms: int) -> None: ...

    async def wait_for_mutation(self, timeout_ms: int) -> None: ...

    async def screenshot(self, *, full_page: bool = False) -> bytes: ...

    async def close(self) -> None: ...


class BrowserDriver(Protocol):
    async def open_page(self, options: BrowserOptions) -> PageHandle: ...

    async def close(self) -> None: ...

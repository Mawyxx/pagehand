"""M2-FIX4 — the whole-page signature covers frames, attributes and rows (A34)."""

from __future__ import annotations

from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.domain.redact import redact_url
from pagehand.ports.browser import FrameRaw
from tests.fakes.browser import FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator


def _element(attributes: Attributes) -> Element:
    return Element(
        id="el_0",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Go",
        state=ElementState(),
        attributes=attributes,
    )


async def test_fake_signature_changes_with_child_frames() -> None:
    page = FakePage(url="https://example.com/", elements=(_element(Attributes()),))
    first = (await page.page_signature()).digest()
    page.frames_raw = (FrameRaw(frame_id="f0.1", url="https://example.com/child", name="child"),)
    second = (await page.page_signature()).digest()
    assert second != first


async def test_fake_signature_changes_with_title_alt_and_class() -> None:
    page = FakePage(
        url="https://example.com/",
        elements=(_element(Attributes(title="one", alt="one", class_name="one")),),
    )
    before = (await page.page_signature()).digest()
    page.elements = (_element(Attributes(title="two", alt="one", class_name="one")),)
    assert (await page.page_signature()).digest() != before
    page.elements = (_element(Attributes(title="two", alt="two", class_name="one")),)
    after_alt = (await page.page_signature()).digest()
    assert after_alt != before
    page.elements = (_element(Attributes(title="two", alt="two", class_name="two")),)
    assert (await page.page_signature()).digest() != after_alt


async def test_fake_signature_changes_with_rows() -> None:
    page = FakePage(url="https://example.com/", table_rows=[{"title": "A"}])
    before = (await page.page_signature()).digest()
    page.table_rows = [{"title": "B"}]
    assert (await page.page_signature()).digest() != before
    page.rows_data = [{"title": "C"}]
    assert (await page.page_signature()).digest() != before


def test_redact_url_strips_userinfo_but_keeps_host_and_port() -> None:
    redacted = redact_url("https://student:secret@example.com:8443/cb?code=abc&ok=1")
    assert "student" not in redacted
    assert "secret" not in redacted
    assert redacted.startswith("https://example.com:8443/cb")
    assert "code=***" in redacted
    assert "ok=1" in redacted


def test_redact_url_keeps_ipv6_host_without_userinfo() -> None:
    redacted = redact_url("http://[::1]:8080/path?token=abc")
    assert redacted.startswith("http://[::1]:8080/path")
    assert "token=***" in redacted


def test_redact_url_strips_userinfo_from_ipv6_host() -> None:
    redacted = redact_url("http://user:pass@[::1]:8080/path")
    assert redacted.startswith("http://[::1]:8080/path")
    assert "user" not in redacted


def test_redact_url_leaves_unparseable_url_unchanged() -> None:
    assert redact_url("http://[::1/path") == "http://[::1/path"
    assert redact_url("http://user:pass@example.com:bad/path") == (
        "http://user:pass@example.com:bad/path"
    )


def test_cursor_position_rejects_negative_offsets_directly() -> None:
    import pytest

    from pagehand.domain.bounds import Cursor
    from pagehand.domain.errors import ErrorCode, PageHandError

    with pytest.raises(PageHandError) as block:
        Cursor(page_revision="rev", block_index=-1).check_position(max_block=3, text_length=9)
    assert block.value.code is ErrorCode.CURSOR_INVALID
    with pytest.raises(PageHandError) as char:
        Cursor(page_revision="rev", char_offset=-1).check_position(max_block=3, text_length=9)
    assert char.value.code is ErrorCode.CURSOR_INVALID


class _FakeFrame:
    def __init__(
        self,
        *,
        url: str,
        name: str = "",
        digest: str = "d0",
        parent: _FakeFrame | None = None,
        fail: bool = False,
    ) -> None:
        self.url = url
        self.name = name
        self.digest = digest
        self.parent_frame = parent
        self.child_frames: list[_FakeFrame] = []
        self.fail = fail

    async def evaluate(self, script: str) -> dict[str, object]:
        if self.fail:
            raise RuntimeError("frame detached")
        return {"content_digest": self.digest, "url": self.url}


class _FakePlaywrightPage:
    def __init__(self, main: _FakeFrame, child: _FakeFrame) -> None:
        self.main_frame = main
        self.frames = [main, child]
        self.url = "https://example.com/top"

    def on(self, event: str, handler: object) -> None:
        return None

    async def evaluate(self, script: str) -> dict[str, object]:
        return {"content_digest": "main", "url": self.url}


async def test_playwright_signature_folds_child_frames() -> None:
    from pagehand.adapters.playwright.driver import PlaywrightPage

    main = _FakeFrame(url="https://example.com/top", digest="main")
    child = _FakeFrame(url="https://frame.example/child", name="child", digest="one", parent=main)
    main.child_frames = [child]
    page = PlaywrightPage(_FakePlaywrightPage(main, child), FakeClock(), SeqIdGenerator())
    first = (await page.page_signature()).content_digest
    child.digest = "two"
    second = (await page.page_signature()).content_digest
    assert second != first


async def test_playwright_signature_marks_unavailable_frames() -> None:
    from pagehand.adapters.playwright.driver import PlaywrightPage

    main = _FakeFrame(url="https://example.com/top", digest="main")
    child = _FakeFrame(url="https://frame.example/child", parent=main, fail=True)
    main.child_frames = [child]
    page = PlaywrightPage(_FakePlaywrightPage(main, child), FakeClock(), SeqIdGenerator())
    digest = (await page.page_signature()).content_digest
    assert digest

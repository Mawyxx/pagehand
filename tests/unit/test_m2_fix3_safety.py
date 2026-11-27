"""M2-FIX3 — upload path jail and navigation scheme allowlist (A18/A41/A61)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.domain.safety import check_navigation_url, check_upload_path
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _button(selector: str = "#file") -> Element:
    return Element(
        id="el_file",
        ref=1,
        kind="button",
        role="button",
        tag="input",
        name="Upload",
        text="Upload",
        state=ElementState(),
        attributes=Attributes(),
        selector=selector,
    )


def _code(exc: pytest.ExceptionInfo[PageHandError]) -> ErrorCode:
    return exc.value.code


def test_navigation_allowlist_rejects_file_and_javascript() -> None:
    assert check_navigation_url("https://example.com/a") == "https://example.com/a"
    assert check_navigation_url("http://example.com/") == "http://example.com/"
    assert check_navigation_url("about:blank") == "about:blank"
    assert check_navigation_url("data:text/html,<h1>x</h1>").startswith("data:text/html")
    for blocked in ("file:///etc/passwd", "javascript:alert(1)", "vbscript:x", "chrome://x"):
        with pytest.raises(PageHandError) as exc:
            check_navigation_url(blocked)
        assert _code(exc) is ErrorCode.POLICY_BLOCKED
    with pytest.raises(PageHandError) as exc:
        check_navigation_url("data:text/plain,hello")
    assert _code(exc) is ErrorCode.POLICY_BLOCKED
    with pytest.raises(PageHandError) as exc:
        check_navigation_url("about:blank#fragment")
    assert _code(exc) is ErrorCode.POLICY_BLOCKED
    with pytest.raises(PageHandError) as exc:
        check_navigation_url("https://")
    assert _code(exc) is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as exc:
        check_navigation_url("")
    assert _code(exc) is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as exc:
        check_navigation_url("https://example.com/" + "a" * 3_000)
    assert _code(exc) is ErrorCode.TOOL_ACTION_INVALID


def test_upload_path_rejects_empty_bad_cap_and_unresolvable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "uploads"
    root.mkdir()
    with pytest.raises(PageHandError) as empty:
        check_upload_path("   ", root=root)
    assert empty.value.code is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as cap:
        check_upload_path("x.csv", root=root, max_bytes=0)
    assert cap.value.code is ErrorCode.CONFIG_INVALID

    real_resolve = Path.resolve

    def explode(self: Path, *args: object, **kwargs: object) -> Path:
        if self.name == "x.csv":
            raise RuntimeError("loop")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", explode)
    with pytest.raises(PageHandError) as unresolvable:
        check_upload_path(str(root / "x.csv"), root=root)
    assert unresolvable.value.code is ErrorCode.POLICY_BLOCKED
    monkeypatch.setattr(Path, "resolve", real_resolve)


def test_upload_path_is_jailed_to_root_and_allowlist(tmp_path: Path) -> None:
    root = tmp_path / "uploads"
    root.mkdir()
    good = root / "data.csv"
    good.write_text("a,b", encoding="utf-8")
    assert check_upload_path(str(good), root=root) == str(good.resolve())
    assert check_upload_path("data.csv", root=root) == str(good.resolve())

    outside = tmp_path / "outside.csv"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(PageHandError) as exc:
        check_upload_path(str(outside), root=root)
    assert _code(exc) is ErrorCode.POLICY_BLOCKED

    bad_ext = root / "payload.exe"
    bad_ext.write_text("MZ", encoding="utf-8")
    # extension allowlist: .exe is not an image/document upload
    with pytest.raises(PageHandError) as exc:
        check_upload_path(str(bad_ext), root=root)
    assert _code(exc) is ErrorCode.POLICY_BLOCKED

    with pytest.raises(PageHandError) as exc:
        check_upload_path(str(root / "missing.csv"), root=root)
    assert _code(exc) is ErrorCode.TOOL_ACTION_INVALID

    with pytest.raises(PageHandError) as exc:
        check_upload_path(str(good), root=root, max_bytes=1)
    assert _code(exc) is ErrorCode.LIMIT_EXCEEDED


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_page_nav_rejects_file_scheme(tmp_path: Path) -> None:
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False, artifact_root=tmp_path / "a", upload_root=tmp_path / "u"),
        driver=FakeBrowserDriver(FakePage()),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session = await _open(app)
        result = await app.tools.dispatch(
            "page_nav", {"action": "goto", "session_id": session, "url": "file:///etc/passwd"}
        )
        assert result.ok is False
        assert result.error is not None
        assert result.error["code"] == ErrorCode.POLICY_BLOCKED
    finally:
        await app.close()


async def test_page_act_upload_path_is_enforced(tmp_path: Path) -> None:
    root = tmp_path / "uploads"
    root.mkdir()
    (root / "ok.txt").write_text("ok", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("no", encoding="utf-8")
    page = FakePage(url="https://example.com/", elements=(_button(),))
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False, artifact_root=tmp_path / "a", upload_root=root),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session = await _open(app)
        blocked = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [{"type": "upload", "element_id": "el_file", "file_ref": str(outside)}],
            },
        )
        assert blocked.ok is True, blocked.error
        assert blocked.data is not None
        assert blocked.data["results"][0]["status"] == "error"
        assert blocked.data["results"][0]["code"] == ErrorCode.POLICY_BLOCKED
        good = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [
                    {"type": "upload", "element_id": "el_file", "file_ref": str(root / "ok.txt")}
                ],
            },
        )
        assert good.ok is True, good.error
        assert good.data is not None
        assert good.data["results"][0]["status"] == "ok"
        assert any(str(item).startswith("upload:") for item in page.actions)
    finally:
        await app.close()

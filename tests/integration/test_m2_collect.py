"""M2 integration — real pagination, first-wins dedupe, honest truncation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pagehand.application.artifacts import ArtifactService
from pagehand.application.collect import CollectService
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Navigation
from pagehand.ports.artifacts import ArtifactRef
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _schema() -> dict[str, object]:
    return {
        "kind": "table",
        "root": "table#items",
        "row": "tr",
        "fields": [{"name": "title", "selector": "td:nth-child(1)"}],
    }


async def _app(page: FakePage, root: Path) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=root),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "collect"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def _collect(app: App, session: str, **extra: object) -> Any:
    payload: dict[str, object] = {
        "session_id": session,
        "schema": _schema(),
        "next": {"selector": "a.next"},
    }
    payload.update(extra)
    return await app.tools.dispatch("page_collect", payload)


def _paged() -> _PagedPage:
    return _PagedPage(
        [
            [{"title": "A"}, {"title": "B"}, {"title": "A"}],
            [{"title": "C"}, {"title": "B"}],
            [{"title": "D"}],
            [{"title": "E"}, {"title": "C"}],
            [{"title": "F"}],
        ],
        url="https://shop.example/catalog?page=1",
    )


async def test_t371_five_pages_dedupe_and_no_next(tmp_path: Path) -> None:
    page = _paged()
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        result = await _collect(app, session, dedupe_by=["title"])
        assert result.ok is True, result.error
        data = result.data
        assert data["pages"] == 5
        assert data["unique"] == 6
        assert data["duplicates"] == 3
        assert data["truncated"] is False
        assert data["stop_reason"] == "no_next"
        assert [row["values"]["title"] for row in data["items"]] == [
            "A",
            "B",
            "C",
            "D",
            "E",
            "F",
        ]
        assert page.clicked == ["a.next"] * 4
        assert page.extract_calls == 5
    finally:
        await app.close()


async def test_t371_max_pages_and_max_items_are_honest(tmp_path: Path) -> None:
    app = await _app(_paged(), tmp_path)
    try:
        session = await _open(app)
        pages = await _collect(app, session, dedupe_by=["title"], max_pages=2)
        assert pages.data["pages"] == 2
        assert pages.data["truncated"] is True
        assert pages.data["stop_reason"] == "max_pages"
        assert pages.data["unique"] == 3
    finally:
        await app.close()

    app = await _app(_paged(), tmp_path)
    try:
        session = await _open(app)
        items = await _collect(app, session, dedupe_by=["title"], max_items=3)
        assert items.data["unique"] == 3
        assert items.data["truncated"] is True
        assert items.data["stop_reason"] == "max_items"
    finally:
        await app.close()


async def test_first_wins_dedupe_keeps_the_first_row_payload(tmp_path: Path) -> None:
    page = _PagedPage(
        [[{"title": "A", "price": "1"}, {"title": "A", "price": "2"}]],
        url="https://shop.example/one",
    )
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        schema = _schema()
        schema["fields"] = [
            {"name": "title", "selector": "td:nth-child(1)"},
            {"name": "price", "selector": "td:nth-child(2)"},
        ]
        result = await app.tools.dispatch(
            "page_collect",
            {"session_id": session, "schema": schema, "dedupe_by": ["title"]},
        )
        assert result.ok is True, result.error
        assert result.data["unique"] == 1
        assert result.data["duplicates"] == 1
        assert result.data["items"][0]["values"]["price"] == "1"
    finally:
        await app.close()


async def test_extract_error_on_a_later_page_stops_honestly(tmp_path: Path) -> None:
    page = _FailingPage(
        [[{"title": "A"}], [{"title": "B"}], [{"title": "C"}]],
        url="https://shop.example/catalog?page=1",
    )
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        result = await _collect(app, session, dedupe_by=["title"], max_pages=10)
        assert result.ok is True, result.error
        assert result.data["pages"] == 1
        assert result.data["stop_reason"] == "error"
        assert result.data["error"] == ErrorCode.PAGE_SNAPSHOT_FAILED
        assert result.data["truncated"] is True
        assert [row["values"]["title"] for row in result.data["items"]] == ["A"]
    finally:
        await app.close()


async def test_t373_thousand_rows_go_to_an_artifact(tmp_path: Path) -> None:
    rows = [{"title": f"row-{index}"} for index in range(1000)]
    page = FakePage(url="https://shop.example/all", rows_data=rows)
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        result = await app.tools.dispatch(
            "page_collect",
            {
                "session_id": session,
                "schema": _schema(),
                "max_pages": 1,
                "max_items": 1000,
            },
        )
        assert result.ok is True, result.error
        data = result.data
        assert data["unique"] == 1000
        assert data["items"] is None
        assert data["context_chars"] <= 4096
        manifest = data["artifact"]
        assert manifest["rows"] == 1000
        assert manifest["bytes"] > 0
        assert Path(str(manifest["path"])).is_file()
        assert len(Path(str(manifest["path"])).read_text(encoding="utf-8").splitlines()) == 1000
    finally:
        await app.close()


async def test_t512_artifact_failure_is_a_hard_error(tmp_path: Path) -> None:
    rows = [{"title": f"row-{index}"} for index in range(1000)]
    page = FakePage(url="https://shop.example/all", rows_data=rows)
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        failing = ArtifactService(_FailingStore())
        collects = CollectService(app.extracts, app.actions, failing, bounds=app.config.bounds)
        try:
            await collects.collect(app.sessions.get(session), _schema(), max_pages=1)
        except PageHandError as exc:
            assert exc.code is ErrorCode.ARTIFACT_WRITE_FAILED
        else:
            raise AssertionError("artifact failure fell back to inline rows")
    finally:
        await app.close()


class _PagedPage(FakePage):
    def __init__(self, pages: list[list[dict[str, str]]], **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.pages = pages
        self.index = 0
        self.rows_data = pages[0]
        self.clicked: list[str] = []

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Navigation:
        if self.index + 1 >= len(self.pages):
            raise PageHandError(ErrorCode.ELEMENT_NOT_FOUND, "no next link")
        self.index += 1
        self.clicked.append(selector)
        self.rows_data = self.pages[self.index]
        before = self.url
        self.url = f"https://shop.example/catalog?page={self.index + 1}"
        self._nav += 1
        return Navigation(
            navigation_id=f"nav_{self._nav}",
            from_url=before,
            to_url=self.url,
            status=200,
            duration_ms=1,
        )


class _FailingPage(_PagedPage):
    def __init__(self, pages: list[list[dict[str, str]]], **kwargs: object) -> None:
        super().__init__(pages, **kwargs)
        self.extracts = 0

    async def extract_rows(self, query: object, *, frame_id: str = "f0") -> object:
        self.extracts += 1
        if self.extracts >= 2:
            raise PageHandError(ErrorCode.PAGE_SNAPSHOT_FAILED, "extract failed")
        return await super().extract_rows(query, frame_id=frame_id)  # type: ignore[arg-type]


class _FailingStore:
    def write(self, name: str, rows: list[dict[str, object]]) -> ArtifactRef:
        raise PageHandError(ErrorCode.ARTIFACT_WRITE_FAILED, "store unavailable")

    def delete(self, name: str) -> bool:
        return False

    def purge(self, *, older_than_ms: int, now_ms: int) -> int:
        return 0

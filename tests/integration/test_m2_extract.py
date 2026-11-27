"""S3 integration — page_extract pipeline, kinds, policies, limits, cache, actions."""

from __future__ import annotations

from typing import Any

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.ports.browser import FrameRaw
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _button(element_id: str = "el_next", name: str = "Next") -> Element:
    return Element(
        id=element_id,
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name=name,
        text=name,
        state=ElementState(),
        attributes=Attributes(),
        selector="#next",
    )


def _page(rows: list[dict[str, str]] | None = None, **overrides: object) -> FakePage:
    page = FakePage(
        url="https://shop.example/catalog",
        title="Catalog",
        elements=(_button(),),
        table_rows=rows or [],
    )
    for key, value in overrides.items():
        setattr(page, key, value)
    return page


async def _app(page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App, profile: str = "default") -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _schema(**overrides: object) -> dict[str, object]:
    schema: dict[str, object] = {
        "kind": "table",
        "root": "table#prices",
        "row": "tbody tr",
        "fields": [
            {"name": "title", "selector": "td:nth-child(1)"},
            {"name": "price", "selector": "td:nth-child(2)", "type": "money", "currency": "USD"},
            {
                "name": "status",
                "selector": "td:nth-child(3)",
                "type": "enum",
                "values": ["active", "inactive"],
            },
        ],
    }
    schema.update(overrides)
    return schema


async def _extract(app: App, session_id: str, schema: dict[str, object], **extra: object) -> Any:
    payload: dict[str, object] = {"session_id": session_id, "schema": schema}
    payload.update(extra)
    return await app.tools.dispatch("page_extract", payload)


def _error_code(result: Any) -> str:
    assert result.ok is False
    assert result.error is not None
    return str(result.error["code"])


async def test_t355_table_returns_typed_rows_and_ids() -> None:
    page = _page(
        rows=[
            {"title": "Basic", "price": "$19.99", "status": "active"},
            {"title": "Pro", "price": "$49.00", "status": "inactive"},
        ]
    )
    app = await _app(page)
    try:
        session = await _open(app)
        result = await _extract(app, session, _schema())
        assert result.ok is True, result.error
        data = result.data
        assert data is not None
        assert data["kind"] == "table"
        assert data["columns"] == ["title", "price", "status"]
        assert data["count"] == 2
        assert data["rows"][0]["values"] == {
            "title": "Basic",
            "price": {"amount": "19.99", "currency": "USD"},
            "status": "active",
        }
        assert data["rows"][1]["values"]["price"] == {"amount": "49.00", "currency": "USD"}
        assert data["rows"][0]["row"] == 1
        assert str(data["rows"][0]["element_id"]).startswith("ex_")
        assert str(data["rows"][0]["links"]["title"]).startswith("ex_")
        assert data["coverage"]["rows_returned"] == 2
        assert "text" not in data and "text_summary" not in data
    finally:
        await app.close()


async def test_t356_list_and_grid_kinds_keep_dom_order() -> None:
    page = _page(rows=[{"title": "A"}, {"title": "B"}, {"title": "C"}])
    app = await _app(page)
    try:
        session = await _open(app)
        for kind, root, row in (
            ("list", "ul#items", "li.card"),
            ("grid", "[role=grid]", "[role=row]"),
        ):
            schema = {
                "kind": kind,
                "root": root,
                "row": row,
                "fields": [{"name": "title", "selector": "a"}],
            }
            result = await _extract(app, session, schema)
            assert result.ok is True, result.error
            assert result.data is not None
            assert [item["values"]["title"] for item in result.data["rows"]] == ["A", "B", "C"]
            assert [item["row"] for item in result.data["rows"]] == [1, 2, 3]
            first_ids = [item["element_id"] for item in result.data["rows"]]
            again = await _extract(app, session, schema)
            assert [item["element_id"] for item in again.data["rows"]] == first_ids
    finally:
        await app.close()


async def test_t359_sensitive_masked_and_auto_detected_blocked() -> None:
    page = _page(rows=[{"password": "hunter2", "title": "Basic"}])
    app = await _app(page)
    try:
        session = await _open(app)
        masked = await _extract(
            app,
            session,
            {
                "kind": "form",
                "root": "form#login",
                "fields": [{"name": "password"}, {"name": "title", "selector": "h1"}],
            },
        )
        assert masked.ok is True, masked.error
        assert masked.data is not None
        assert masked.data["rows"][0]["values"]["password"] == "***"
        assert "hunter2" not in str(masked.data)

        explicit = await _extract(
            app,
            session,
            {
                "kind": "form",
                "root": "form#login",
                "include_sensitive": True,
                "fields": [{"name": "password", "sensitive": True}],
            },
        )
        assert explicit.ok is True, explicit.error
        assert explicit.data["rows"][0]["values"]["password"] == "hunter2"

        blocked = await _extract(
            app,
            session,
            {
                "kind": "form",
                "root": "form#login",
                "include_sensitive": True,
                "fields": [{"name": "access_token"}],
            },
        )
        assert _error_code(blocked) == ErrorCode.EXTRACT_SENSITIVE_BLOCKED
    finally:
        await app.close()


async def test_t360_and_t502_rows_truncate_honestly() -> None:
    rows = [{"title": f"row-{index}"} for index in range(2000)]
    page = _page(rows=rows)
    app = await _app(page)
    try:
        session = await _open(app)
        capped = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "options": {"max_rows": 1000},
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert capped.ok is True, capped.error
        assert capped.data["truncated"] is True
        assert capped.data["coverage"]["rows_seen"] == 2000
        assert capped.data["coverage"]["rows_returned"] == 1000
        assert capped.data["count"] == 1000
    finally:
        await app.close()

    many = _page(rows=[{"title": str(index)} for index in range(10_001)])
    app = await _app(many)
    try:
        session = await _open(app, "many")
        capped = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "options": {"max_rows": 10_000},
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert capped.ok is True, capped.error
        assert capped.data["truncated"] is True
        assert capped.data["coverage"]["rows_seen"] == 10_001
        assert capped.data["coverage"]["rows_returned"] == 10_000
    finally:
        await app.close()


async def test_t362_frame_scope_and_closed_shadow_are_explicit() -> None:
    frames = (
        FrameRaw(frame_id="f0", url="https://shop.example/catalog", raw={}),
        FrameRaw(
            frame_id="f0.1",
            url="https://other.example/widget",
            status="unavailable",
            reason="cross-origin",
        ),
    )
    page = _page(rows=[{"title": "A"}], frames_raw=frames)
    app = await _app(page)
    try:
        session = await _open(app)
        unavailable = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "frame_id": "f0.1",
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert unavailable.ok is True, unavailable.error
        assert unavailable.data["rows"] == []
        assert unavailable.data["coverage"]["unavailable"]
        assert any(
            "unavailable" in item["message"].lower() for item in unavailable.data["warnings"]
        )
    finally:
        await app.close()

    open_frame = _page(rows=[{"title": "A"}], frames_raw=frames[:1], shadow_closed=2)
    app = await _app(open_frame)
    try:
        session = await _open(app, "shadow")
        result = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert result.ok is True, result.error
        assert result.data["rows"][0]["values"]["title"] == "A"
        assert any("SHADOW_CLOSED" in item["message"] for item in result.data["warnings"])
    finally:
        await app.close()


async def test_t363_regex_timeout_is_a_named_error() -> None:
    page = _page(rows=[{"title": "x" * 8000}])
    app = await _app(page)
    try:
        session = await _open(app)
        result = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "fields": [{"name": "title", "selector": "td", "regex": "a" * 512}],
            },
        )
        assert _error_code(result) == ErrorCode.EXTRACT_REGEX_TIMEOUT
    finally:
        await app.close()


async def test_t364_cache_hit_keeps_ids_and_skips_second_pass() -> None:
    page = _page(rows=[{"title": "A"}, {"title": "B"}])
    app = await _app(page)
    try:
        session = await _open(app)
        first = await _extract(app, session, _schema(fields=[{"name": "title", "selector": "td"}]))
        assert first.ok is True, first.error
        assert first.data["cached"] is False
        calls_after_first = page.extract_calls
        second = await _extract(app, session, _schema(fields=[{"name": "title", "selector": "td"}]))
        assert second.ok is True, second.error
        assert second.data["cached"] is True
        assert page.extract_calls == calls_after_first
        assert second.data["schema_hash"] == first.data["schema_hash"]
        assert [item["element_id"] for item in second.data["rows"]] == [
            item["element_id"] for item in first.data["rows"]
        ]
        assert [item["values"] for item in second.data["rows"]] == [
            item["values"] for item in first.data["rows"]
        ]
    finally:
        await app.close()


async def test_t365_and_t506_action_then_extract_uses_new_revision() -> None:
    page = _page(rows=[{"title": "Old"}])
    page.click_navigates_to = "https://shop.example/catalog?page=2"
    page.click_rows = [{"title": "Next page"}]
    app = await _app(page)
    try:
        session = await _open(app)
        before = app.snapshots.current_revision(app.sessions.get(session))
        result = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "fields": [{"name": "title", "selector": "td"}],
            },
            action={"type": "click", "element_id": "el_next"},
        )
        assert result.ok is True, result.error
        data = result.data
        assert data is not None
        assert data["page"] is not None
        assert data["extracted"]["rows"][0]["values"]["title"] == "Next page"
        assert data["extracted"]["page_revision"] != before
        assert page.url.endswith("?page=2")
    finally:
        await app.close()


async def test_t510_missing_root_differs_from_empty_rows() -> None:
    page = _page(rows=[])
    page.roots = set()
    app = await _app(page)
    try:
        session = await _open(app)
        missing = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table#absent",
                "row": "tr",
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert _error_code(missing) == ErrorCode.EXTRACT_ROOT_NOT_FOUND
    finally:
        await app.close()

    empty = _page(rows=[])
    app = await _app(empty)
    try:
        session = await _open(app, "empty")
        result = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert result.ok is True, result.error
        assert result.data["count"] == 0
        assert result.data["coverage"]["rows_seen"] == 0
    finally:
        await app.close()


async def test_t503_deleted_schema_cannot_be_used() -> None:
    page = _page(rows=[{"title": "A"}])
    app = await _app(page)
    try:
        session = await _open(app)
        saved = await app.tools.dispatch(
            "page_extract",
            {
                "action": "save",
                "session_id": session,
                "name": "prices",
                "schema": _schema(fields=[{"name": "title", "selector": "td"}]),
            },
        )
        assert saved.ok is True, saved.error
        deleted = await app.tools.dispatch(
            "page_extract", {"action": "delete", "session_id": session, "name": "prices"}
        )
        assert deleted.ok is True, deleted.error
        assert deleted.data["deleted"] is True
        ghost = await app.tools.dispatch(
            "page_extract", {"action": "run", "session_id": session, "schema_name": "prices"}
        )
        assert _error_code(ghost) == ErrorCode.SCHEMA_NOT_FOUND
    finally:
        await app.close()


async def test_t513_navigation_during_extract_retries_once() -> None:
    page = _page(rows=[{"title": "A"}])
    page.extract_failures = 1
    app = await _app(page)
    try:
        session = await _open(app)
        result = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert result.ok is True, result.error
        assert result.data["rows"][0]["values"]["title"] == "A"
    finally:
        await app.close()

    broken = _page(rows=[{"title": "A"}])
    broken.extract_failures = 2
    app = await _app(broken)
    try:
        session = await _open(app, "broken")
        result = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert _error_code(result) == ErrorCode.UNSTABLE_PAGE
    finally:
        await app.close()


async def test_extract_timeout_is_named() -> None:
    page = _page(rows=[{"title": "A"}])
    page.extract_timeouts = 1
    app = await _app(page)
    try:
        session = await _open(app)
        result = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "fields": [{"name": "title", "selector": "td"}],
            },
        )
        assert _error_code(result) == ErrorCode.EXTRACT_TIMEOUT
    finally:
        await app.close()


async def test_t358_required_missing_is_extract_type_invalid() -> None:
    page = _page(rows=[{"title": "A"}])
    app = await _app(page)
    try:
        session = await _open(app)
        result = await _extract(
            app,
            session,
            {
                "kind": "table",
                "root": "table",
                "row": "tr",
                "fields": [
                    {"name": "title", "selector": "td"},
                    {"name": "price", "selector": "td.price", "required": True},
                ],
            },
        )
        assert _error_code(result) == ErrorCode.EXTRACT_TYPE_INVALID
    finally:
        await app.close()

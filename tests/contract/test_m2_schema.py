"""S3 contract — page_extract action surface, registry hash/version, result shape."""

from __future__ import annotations

from typing import Any

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import TOOLS, tools_for
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor

RESULT_KEYS = {
    "schema_hash",
    "schema_name",
    "schema_version",
    "kind",
    "page_revision",
    "columns",
    "rows",
    "count",
    "truncated",
    "warnings",
    "coverage",
    "cached",
}


async def _app(rows: list[dict[str, str]] | None = None) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(FakePage(table_rows=rows or [{"title": "A"}])),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "c"})
    assert opened.ok is True
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _schema() -> dict[str, object]:
    return {
        "kind": "table",
        "root": "table",
        "row": "tr",
        "fields": [{"name": "title", "selector": "td"}],
    }


def _error(result: Any) -> str:
    assert result.ok is False
    assert result.error is not None
    return str(result.error["code"])


async def test_t361_registry_crud_round_trip() -> None:
    app = await _app()
    try:
        session = await _open(app)
        saved = await app.tools.dispatch(
            "page_extract",
            {"action": "save", "session_id": session, "name": "prices", "schema": _schema()},
        )
        assert saved.ok is True, saved.error
        assert saved.data["name"] == "prices"
        assert saved.data["version"] == 1
        assert str(saved.data["schema_hash"]).startswith("sha256:")

        loaded = await app.tools.dispatch(
            "page_extract", {"action": "get", "session_id": session, "name": "prices"}
        )
        assert loaded.ok is True, loaded.error
        assert loaded.data["schema"]["kind"] == "table"
        assert loaded.data["schema_hash"] == saved.data["schema_hash"]

        listed = await app.tools.dispatch("page_extract", {"action": "list", "session_id": session})
        assert listed.ok is True, listed.error
        assert [item["name"] for item in listed.data["schemas"]] == ["prices"]

        run = await app.tools.dispatch(
            "page_extract", {"action": "run", "session_id": session, "schema_name": "prices"}
        )
        assert run.ok is True, run.error
        assert run.data["schema_name"] == "prices"
        assert run.data["schema_version"] == 1
    finally:
        await app.close()


async def test_t504_save_is_content_addressed() -> None:
    app = await _app()
    try:
        session = await _open(app)
        first = await app.tools.dispatch(
            "page_extract",
            {"action": "save", "session_id": session, "name": "prices", "schema": _schema()},
        )
        reordered = {
            "fields": [{"selector": "td", "name": "title"}],
            "row": "tr",
            "root": "table",
            "kind": "table",
        }
        second = await app.tools.dispatch(
            "page_extract",
            {"action": "save", "session_id": session, "name": "prices", "schema": reordered},
        )
        assert second.ok is True, second.error
        assert second.data["schema_hash"] == first.data["schema_hash"]
        assert second.data["version"] == first.data["version"]

        changed = await app.tools.dispatch(
            "page_extract",
            {
                "action": "save",
                "session_id": session,
                "name": "prices",
                "schema": {
                    "kind": "table",
                    "root": "table",
                    "row": "tr",
                    "fields": [
                        {"name": "title", "selector": "td"},
                        {"name": "price", "column": 2},
                    ],
                },
            },
        )
        assert changed.ok is True, changed.error
        assert changed.data["version"] == first.data["version"] + 1
    finally:
        await app.close()


async def test_t505_bad_schema_is_rejected_at_save() -> None:
    app = await _app()
    try:
        session = await _open(app)
        bad_selector = await app.tools.dispatch(
            "page_extract",
            {
                "action": "save",
                "session_id": session,
                "name": "bad",
                "schema": {
                    "kind": "table",
                    "root": "table",
                    "row": "tr",
                    "fields": [{"name": "title", "selector": "x" * 513}],
                },
            },
        )
        assert _error(bad_selector) == ErrorCode.SCHEMA_INVALID

        bad_regex = await app.tools.dispatch(
            "page_extract",
            {
                "action": "save",
                "session_id": session,
                "name": "bad-regex",
                "schema": {
                    "kind": "table",
                    "root": "table",
                    "row": "tr",
                    "fields": [{"name": "title", "selector": "td", "regex": "(a+)+"}],
                },
            },
        )
        assert _error(bad_regex) == ErrorCode.SCHEMA_INVALID
    finally:
        await app.close()


async def test_t366_result_never_contains_page_text() -> None:
    app = await _app(rows=[{"title": "A"}, {"title": "B"}])
    try:
        session = await _open(app)
        result = await app.tools.dispatch(
            "page_extract", {"session_id": session, "schema": _schema()}
        )
        assert result.ok is True, result.error
        assert set(result.data) == RESULT_KEYS
        assert "text" not in result.data
        assert "text_summary" not in result.data
        row = result.data["rows"][0]
        assert set(row) == {"row", "element_id", "values", "links"}
        assert set(row["values"]) == {"title"}
        assert set(result.data["coverage"]) == {
            "rows_seen",
            "rows_returned",
            "cells",
            "unavailable",
        }
    finally:
        await app.close()


async def test_unknown_extract_action_is_rejected() -> None:
    app = await _app()
    try:
        session = await _open(app)
        result = await app.tools.dispatch(
            "page_extract", {"action": "bogus", "session_id": session, "schema": _schema()}
        )
        assert _error(result) == ErrorCode.TOOL_ACTION_INVALID
        assert result.error["details"]["allowed"] == ["run", "save", "get", "list", "delete"]
    finally:
        await app.close()


async def test_missing_named_schema_is_not_found() -> None:
    app = await _app()
    try:
        session = await _open(app)
        result = await app.tools.dispatch(
            "page_extract", {"action": "get", "session_id": session, "name": "absent"}
        )
        assert _error(result) == ErrorCode.SCHEMA_NOT_FOUND
    finally:
        await app.close()


async def test_tool_surface_stays_sixteen() -> None:
    assert len(tools_for("core")) == 16
    assert "page_extract" in TOOLS
    assert "page_profile" not in tools_for("core")

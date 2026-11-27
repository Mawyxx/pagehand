"""M2-FIX3 — cover the critical_scope failure paths (A25 honesty)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from pagehand.adapters.fs.artifacts import FsArtifactStore
from pagehand.adapters.system.ids import SystemIdGenerator
from pagehand.application.dispatch import COMMITTED
from pagehand.application.extract_index import ExtractionIndex
from pagehand.application.extract_result import fit_result, verify_cached
from pagehand.application.extract_rows import _field_value, _with_row, build_rows
from pagehand.application.job_store import JobStore
from pagehand.application.reconcile import ReconcileService
from pagehand.application.session import Session
from pagehand.application.task_store import TaskStore
from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.extraction import ExtractSchema, FieldSpec
from pagehand.domain.job import Job
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.domain.redact import apply, redact_url
from pagehand.interfaces.mcp.extract_tool import _optional_bool
from pagehand.ports.browser import CellRaw, RowRaw, RowsRaw, ShadowCounts
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _schema(**extra: object) -> ExtractSchema:
    fields = (FieldSpec(name="title", selector="td"),)
    return ExtractSchema(kind="table", fields=fields, **extra)  # type: ignore[arg-type]


def _rows() -> RowsRaw:
    return RowsRaw(
        rows=(
            RowRaw(
                index=0,
                selector="tr",
                cells=(CellRaw(name="title", value="A", selector="td"),),
            ),
        )
    )


def test_artifact_store_rejects_bad_cap_and_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(PageHandError) as bad:
        FsArtifactStore(tmp_path, max_bytes=0)
    assert bad.value.code is ErrorCode.CONFIG_INVALID

    store = FsArtifactStore(tmp_path, max_bytes=100)
    real_fsync = os.fsync

    def boom(fd: int) -> None:
        raise OSError("disk is on fire")

    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(PageHandError) as failed:
        store.write("x.ndjson", [{"a": 1}])
    assert failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert not list(tmp_path.glob(".artifact-*"))
    monkeypatch.setattr(os, "fsync", real_fsync)


def test_extract_index_rejects_bad_capacity() -> None:
    with pytest.raises(ValueError):
        ExtractionIndex(max_entries=0)


def test_fit_result_trims_and_rejects_unserialisable() -> None:
    payload: dict[str, object] = {
        "rows": [{"value": "x" * 100}, {"value": "y" * 100}],
        "coverage": {"rows_returned": 2},
    }
    trimmed = fit_result(payload, max_bytes=200)
    assert trimmed["truncated"] is True
    assert int(str(trimmed["count"])) <= 2

    with pytest.raises(PageHandError) as bad:
        fit_result({"rows": "not-a-list", "coverage": {}, "blob": "x" * 100}, max_bytes=10)
    assert bad.value.code is ErrorCode.EXTRACT_LIMIT

    with pytest.raises(PageHandError) as empty:
        fit_result({"rows": [], "coverage": {}, "blob": "x" * 100}, max_bytes=10)
    assert empty.value.code is ErrorCode.EXTRACT_LIMIT


class _NonStaleIndex:
    def verify(self, ids: object, *, revision: str) -> None:
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "not stale")


def test_verify_cached_branches() -> None:
    index = ExtractionIndex()
    assert verify_cached({"rows": "x"}, index, "r") is False
    assert verify_cached({"rows": ["not-a-dict"]}, index, "r") is False
    assert verify_cached({"rows": [{"element_id": 5, "links": []}]}, index, "r") is True
    with pytest.raises(PageHandError) as exc:
        verify_cached({"rows": [{"element_id": "x"}]}, _NonStaleIndex(), "r")  # type: ignore[arg-type]
    assert exc.value.code is ErrorCode.TOOL_ACTION_INVALID


def test_rows_sensitive_and_warning_edges() -> None:
    auto = FieldSpec(name="password", selector="input")
    schema = _schema(include_sensitive=True)
    from pagehand.ports.browser import CellRaw as Cell

    with pytest.raises(PageHandError) as exc:
        _field_value(schema, auto, Cell(name="password", value="hunter2"), "")
    assert exc.value.code is ErrorCode.EXTRACT_SENSITIVE_BLOCKED
    assert _with_row(None, 3) == {
        "row": 3,
        "field": None,
        "code": "FIELD_INVALID",
        "message": "value is missing or invalid",
    }


def test_rows_non_dict_values_are_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    import pagehand.application.extract_rows as rows_module

    def fake_process(
        schema: ExtractSchema,
        row: RowRaw,
        revision: str,
        frame_id: str,
        base_url: str,
    ) -> tuple[dict[str, object] | None, list[dict[str, object]], bool, list[object]]:
        return {"values": "not-a-dict"}, [], False, []

    monkeypatch.setattr(rows_module, "_process_row", fake_process)
    outcome = build_rows(_schema(), _rows(), "rev", frame_id="f0")
    assert outcome.rows == ()


def test_redact_walks_sequences_and_invalid_url() -> None:
    assert apply({"token": "abc", "nested": [{"password": "p"}], "tuple": (1, "x")}) == {
        "token": "***",
        "nested": [{"password": "***"}],
        "tuple": (1, "x"),
    }
    assert redact_url("http://[::1") == "http://[::1"


def test_store_missing_session_branches(tmp_path: Path) -> None:
    clock = FakeClock()
    generator = SystemIdGenerator()
    tasks = TaskStore(generator, clock)
    jobs = JobStore(generator, clock)
    for call in (
        lambda: tasks.start("g", ""),
        lambda: tasks.list(""),
        lambda: tasks.claim("", "t"),
        lambda: jobs.list(""),
    ):
        with pytest.raises(PageHandError):
            call()


def test_job_summary_without_result() -> None:
    job = Job.queued(job_id="j", kind="noop", session_id="s", total=0, now_ms=1)
    summary = job.summary(include_result=False)
    assert "result" not in summary


async def test_shadow_degraded_warning_and_extract_tool_branches(tmp_path: Path) -> None:
    class DegradedPage(FakePage):
        async def shadow_counts(self) -> ShadowCounts:
            return ShadowCounts(open=1, closed=0, degraded=True)

    clock = FakeClock()
    app = await build_app(
        Config(real_io=False, artifact_root=tmp_path / "a", upload_root=tmp_path / "u"),
        driver=FakeBrowserDriver(DegradedPage(url="https://example.com/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session = str(opened.data["session"]["session_id"])
        schema = {
            "kind": "table",
            "fields": [{"name": "title", "selector": "td"}],
        }
        result = await app.tools.dispatch("page_extract", {"session_id": session, "schema": schema})
        assert result.ok is True, result.error
        assert result.data is not None
        assert any("SHADOW_CENSUS_UNAVAILABLE" in str(item) for item in result.data["warnings"])

        missing = await app.tools.dispatch(
            "page_extract", {"session_id": session, "action": "get", "name": None}
        )
        assert missing.ok is False
        assert missing.error is not None
        assert missing.error["code"] == ErrorCode.SCHEMA_INVALID

        save = await app.tools.dispatch("page_extract", {"session_id": session, "action": "save"})
        assert save.ok is False
        assert save.error is not None
        assert save.error["code"] == ErrorCode.SCHEMA_INVALID

        bad_spec = await app.tools.dispatch(
            "page_extract", {"session_id": session, "action": "run", "action_spec": 5}
        )
        assert bad_spec.ok is False
        assert bad_spec.error is not None
        assert bad_spec.error["code"] == ErrorCode.TOOL_ACTION_INVALID

        bad_bool = await app.tools.dispatch(
            "page_extract",
            {"session_id": session, "schema": schema, "include_sensitive": "yes"},
        )
        assert bad_bool.ok is False
        assert bad_bool.error is not None
        assert bad_bool.error["code"] == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


def test_optional_bool_and_route_extract_private_edges(tmp_path: Path) -> None:
    with pytest.raises(PageHandError) as exc:
        _optional_bool({"flag": "yes"}, "flag")
    assert exc.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert _optional_bool({}, "flag") is None
    assert _optional_bool({"flag": True}, "flag") is True


async def test_reconcile_service_direct_branches(tmp_path: Path) -> None:
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False, artifact_root=tmp_path / "a", upload_root=tmp_path / "u"),
        driver=FakeBrowserDriver(FakePage(url="https://example.com/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        service: ReconcileService = app.reconcile
        with pytest.raises(PageHandError):
            service.handle("d", "")

        session = app.sessions.get(session_id)
        claim = app.dispatch.claim("manual:empty", "digest")
        assert claim.record.session_id == ""
        result = service.handle(claim.record.dispatch_id, session_id)
        assert result["outcome"] == "unknown"
        assert result["evidence"]["reason"] == "dispatch_session_mismatch"

        live = app.dispatch.claim(
            "manual:applied",
            "digest2",
            session_id=session.session_id,
            revision_before="r0",
        )
        app.dispatch.commit(
            "manual:applied",
            "ok",
            dispatched=True,
            revision_after="r2",
            diff={"added": 1},
        )
        applied = ReconcileService(app.dispatch, app.sessions, app.snapshots).handle(
            live.record.dispatch_id, session.session_id
        )
        assert applied["redispatched"] is False
        assert applied["evidence"]["ledger_state"] == COMMITTED

        closed = app.dispatch.claim("manual:closed", "digest3", session_id="s_gone")
        app.dispatch.commit("manual:closed", "ok", dispatched=True, diff={"added": 1})
        gone = service.handle(closed.record.dispatch_id, "s_gone")
        assert gone["evidence"]["current_revision"] is None

        empty = app.dispatch.get(claim.record.dispatch_id)
        assert empty is not None
        assert service._current_revision(empty) is None

        class BrokenSessions:
            def get(self, session_id: str) -> Session:
                raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "no")

        broken = ReconcileService(app.dispatch, BrokenSessions(), app.snapshots)  # type: ignore[arg-type]
        with pytest.raises(PageHandError) as broken_exc:
            broken._current_revision(app.dispatch.get(live.record.dispatch_id))  # type: ignore[arg-type]
        assert broken_exc.value.code is ErrorCode.TOOL_ACTION_INVALID

        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session.session_id})
        unknown_claim = app.dispatch.claim(
            "manual:unknown", "digest4", session_id=session.session_id, revision_before="old"
        )
        app.dispatch.commit(
            "manual:unknown",
            "unknown",
            dispatched=True,
            revision_after="new",
            diff={"added": 1},
        )
        unknown = service.handle(unknown_claim.record.dispatch_id, session.session_id)
        assert unknown["outcome"] == "applied"
        app.jobs._store.create("noop", session_id, 0)
        purged = await app.jobs.purge_session(session_id)
        assert purged >= 1
    finally:
        await app.close()


async def test_tools_remaining_validation_branches(tmp_path: Path) -> None:
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False, artifact_root=tmp_path / "a", upload_root=tmp_path / "u"),
        driver=FakeBrowserDriver(
            FakePage(
                url="https://example.com/",
                elements=(
                    Element(
                        id="el_0",
                        ref=1,
                        kind="button",
                        role="button",
                        tag="button",
                        name="Go",
                        text="Go",
                        state=ElementState(),
                        attributes=Attributes(),
                        selector="#go",
                    ),
                ),
            )
        ),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session = str(opened.data["session"]["session_id"])
        nav = await app.tools.dispatch("page_nav", {"action": "dance", "session_id": session})
        assert nav.ok is False
        assert nav.error is not None
        assert nav.error["code"] == ErrorCode.TOOL_ACTION_INVALID

        foreach = await app.tools.dispatch(
            "page_foreach", {"session_id": session, "task_id": "t", "items": "nope"}
        )
        assert foreach.ok is False
        assert foreach.error is not None
        assert foreach.error["code"] == ErrorCode.TOOL_ACTION_INVALID

        collect = await app.tools.dispatch("page_collect", {"session_id": session})
        assert collect.ok is False
        assert collect.error is not None
        assert collect.error["code"] == ErrorCode.SCHEMA_INVALID

        health = await app.tools.dispatch("page_meta", {"mode": "health"})
        assert health.ok is True
        assert health.data is not None and health.data["degraded"] is False

        unknown = await app.tools.dispatch("page_meta", {"mode": "nope"})
        assert unknown.ok is False
        assert unknown.error is not None
        assert unknown.error["code"] == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()

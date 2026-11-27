"""M2-FIX1 edge coverage — every named failure branch proven, never fake-green."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path

import pytest

from pagehand.adapters.playwright.rows import to_rows_raw
from pagehand.application.artifacts import ArtifactService
from pagehand.application.cache import (
    CacheKey,
    ExtractionCache,
    ExtractionKey,
    SingleFlight,
    SnapshotCache,
    _Flight,
)
from pagehand.application.cancel import cancelled
from pagehand.application.delta import DeltaService
from pagehand.application.dispatch import ClaimOutcome, DispatchLedger, digest_payload
from pagehand.application.events import EventService, record_model_delta
from pagehand.application.extract import ExtractService
from pagehand.application.revision import RevisionService
from pagehand.application.snapshot import SnapshotService
from pagehand.application.task_item import action_spec, idempotency_key, target
from pagehand.application.task_sweep import SweepPlan, TaskRunner, run_sweep
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.bounds import Bounds
from pagehand.domain.coerce import coerce
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.events import EventCursor, EventRing
from pagehand.domain.extraction import FieldSpec, parse_schema
from pagehand.domain.model import (
    Attributes,
    Element,
    ElementState,
    PageModel,
    Scroll,
    Viewport,
)
from pagehand.domain.regex import SafeRegex
from pagehand.domain.task import Task, TaskStatus
from pagehand.ports.browser import PageHandle
from pagehand.ports.extractor import ExtractOptions, RawPage
from tests.fakes.artifacts import InMemoryArtifactStore
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor


def _element(index: int = 0) -> Element:
    return Element(
        id=f"el_{index}",
        ref=index + 1,
        kind="button",
        role="button",
        tag="button",
        name=f"Item {index}",
        text=f"Item {index}",
        state=ElementState(),
        attributes=Attributes(),
        selector=f"#el_{index}",
    )


def _schema(**extra: object) -> dict[str, object]:
    schema: dict[str, object] = {
        "kind": "table",
        "root": "table",
        "row": "tr",
        "fields": [{"name": "title", "selector": "td"}],
    }
    schema.update(extra)
    return schema


def _session(page: FakePage, *, session_id: str = "s_1") -> object:
    from pagehand.application.session import Session

    return Session(
        session_id=session_id,
        profile_id="p",
        owner_id="agent",
        page=page,
        tab_id="t_1",
        created_ms=0,
        last_seen_ms=0,
    )


async def _app(page: FakePage, *, root: Path | None = None) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=root or Path("runtime/artifacts")),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _cache_key(name: str = "s") -> CacheKey:
    return CacheKey(
        session_id=name,
        tab_id="t",
        revision_key="rev_x",
        viewport=Viewport(),
        scroll=Scroll(),
        include_hidden=False,
        text_policy_hash="p",
    )


def test_cache_constructor_and_extraction_cache_edges() -> None:
    clock = FakeClock()
    with pytest.raises(ValueError):
        SnapshotCache(clock, ttl_ms=0)
    with pytest.raises(ValueError):
        SnapshotCache(clock, max_entries=0)
    with pytest.raises(ValueError):
        ExtractionCache(max_entries=0)

    extraction = ExtractionCache(max_entries=1)
    first = ExtractionKey("s", "t", "r", "h", "root", "f0")
    second = ExtractionKey("s", "t", "r", "h2", "root", "f0")
    assert extraction.get(first) is None
    extraction.put(first, {"rows": []})
    extraction.put(first, {"rows": [1]})
    assert extraction.get(first) == {"rows": [1]}
    extraction.put(second, {"rows": []})
    assert len(extraction) == 1
    assert extraction.get(first) is None
    extraction.clear()
    assert len(extraction) == 0


async def test_single_flight_seeded_error_and_empty_result() -> None:
    flights = SingleFlight()
    key = _cache_key("seeded")
    failed = _Flight(event=asyncio.Event(), error=RuntimeError("leader failed"))
    failed.event.set()
    flights._flights[key] = failed
    with pytest.raises(RuntimeError):
        await flights.run(key, _never)

    empty = _Flight(event=asyncio.Event(), raw=None)
    empty.event.set()
    flights._flights[key] = empty
    with pytest.raises(PageHandError) as error:
        await flights.run(key, _never)
    assert error.value.code is ErrorCode.INTERNAL_ERROR


async def _never() -> RawPage:
    raise AssertionError("seeded flights must not call the factory")


def test_delta_and_dispatch_edge_contracts() -> None:
    with pytest.raises(ValueError):
        DeltaService(0)
    with pytest.raises(ValueError):
        DeltaService(2, max_revision_chars=0)

    clock = FakeClock()
    ledger = DispatchLedger(clock, SeqIdGenerator())
    with pytest.raises(PageHandError) as empty:
        ledger.claim("", "digest")
    assert empty.value.code is ErrorCode.INTERNAL_ERROR

    claim = ledger.claim("k1", "d1")
    assert claim.outcome is ClaimOutcome.NEW
    again = ledger.claim("k1", "d1")
    assert again.outcome is ClaimOutcome.IN_FLIGHT
    ledger.commit("k1", "ok")
    done = ledger.claim("k1", "d1")
    assert done.outcome is ClaimOutcome.EXISTING
    assert ledger.commit("k1", "ok").outcome == "ok"
    with pytest.raises(PageHandError) as missing:
        ledger.commit("absent", "ok")
    assert missing.value.code is ErrorCode.INTERNAL_ERROR
    assert ledger.by_key("k1") is not None
    assert ledger.by_key("absent") is None


class _Sink:
    def __init__(self) -> None:
        self.events: list[object] = []

    def push(self, event: object) -> None:
        self.events.append(event)


def test_event_service_subscribe_pull_and_seeded_sink() -> None:
    clock = FakeClock()
    bounds = Bounds()
    session = _session(FakePage())
    assert cancelled(None) is False
    record_model_delta(
        None,
        session,
        PageModel(session_id="s", snapshot_id="x", url="u", final_url="u"),
        PageModel(session_id="s", snapshot_id="y", url="u", final_url="u"),
    )

    events = EventService(clock, bounds)
    assert events.unsubscribe("w_missing") is False
    watch = events.subscribe(session, _Sink())
    assert events.unsubscribe(watch) is True
    assert events.unsubscribe(watch) is False

    seeded = _Sink()
    service = EventService(clock, bounds, sinks=(seeded,))
    service.record_console(session, errors=1, warnings=0, delta=1)
    assert seeded.events
    service.subscribe_sink(session.session_id, seeded)
    service.record_console(session, errors=2, warnings=0, delta=1)
    assert len(seeded.events) >= 2

    service.record_dom(session, revision="rev", added=0, removed=0, changed=1)
    pulled = service.pull(session.session_id, None, 10)
    assert [event.kind.value for event in pulled] == ["console", "console", "dom_mutation"]


def test_event_cursor_and_ring_bounds() -> None:
    for payload in ({"s": True}, {"s": -1}, {"x": 1}):
        encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
        with pytest.raises(PageHandError) as error:
            EventCursor.decode(encoded)
        assert error.value.code is ErrorCode.CURSOR_INVALID
    with pytest.raises(PageHandError):
        EventCursor.decode("not-base64")

    with pytest.raises(ValueError):
        EventRing(settle_ms=-1)
    ring = EventRing(capacity=2, settle_ms=10)
    assert ring.capacity == 2
    ring.append("console", {"x": 1}, at_ms=1)
    with pytest.raises(PageHandError) as cursor:
        ring.pull(99, 10, at_ms=2)
    assert cursor.value.code is ErrorCode.CURSOR_INVALID


async def test_extract_service_missing_schema_and_action_wiring() -> None:
    page = FakePage(url="https://example.com/")
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        with pytest.raises(PageHandError) as missing:
            await app.extracts.extract(session)
        assert missing.value.code is ErrorCode.SCHEMA_INVALID

        unwired = ExtractService(app.snapshots, app.navigation, app.schemas)
        with pytest.raises(PageHandError) as no_actions:
            await unwired.extract(session, _schema(), action={"type": "press", "key": "Tab"})
        assert no_actions.value.code is ErrorCode.TOOL_ACTION_INVALID
        plain = await unwired.extract(session, _schema())
        assert plain["rows"] == []
    finally:
        await app.close()


async def test_extract_resolve_indexes_a_known_row() -> None:
    page = FakePage(
        url="https://example.com/table",
        rows_data=[{"title": "row"}],
        roots={"table"},
    )
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        result = await app.tools.dispatch(
            "page_extract", {"session_id": session.session_id, "schema": _schema()}
        )
        assert result.ok is True, result.error
        assert result.data is not None
        row_id = result.data["rows"][0]["element_id"]
        entry = await app.extracts.resolve(session, row_id)
        assert entry.element_id == row_id
    finally:
        await app.close()


class _RaisingExtractor(FakeExtractor):
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.calls = 0

    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        self.calls += 1
        raise self.error


async def _snapshot_service(extractor: object, clock: FakeClock) -> SnapshotService:
    return SnapshotService(
        extractor,  # type: ignore[arg-type]
        clock,
        SeqIdGenerator(),
        Bounds(),
        FakeSleeper(clock),
        revisions=RevisionService(),
        cache=SnapshotCache(clock),
        deltas=DeltaService(),
    )


async def test_snapshot_retry_budget_and_mapped_failure() -> None:
    clock = FakeClock()
    session = _session(FakePage())
    named = _RaisingExtractor(PageHandError(ErrorCode.EXECUTION_CONTEXT_DESTROYED, "destroyed"))
    service = await _snapshot_service(named, clock)
    with pytest.raises(PageHandError) as exhausted:
        await service.observe(session)
    assert exhausted.value.code is ErrorCode.RETRY_BUDGET_EXCEEDED
    assert named.calls == 4

    clock = FakeClock()
    timeout = _RaisingExtractor(TimeoutError("timed out"))
    service = await _snapshot_service(timeout, clock)
    with pytest.raises(PageHandError) as timed:
        await service.observe(session)
    assert timed.value.code is ErrorCode.ACTION_TIMEOUT
    assert timeout.calls == 1

    clock = FakeClock()
    destroyed = _RaisingExtractor(RuntimeError("execution context was destroyed"))
    service = await _snapshot_service(destroyed, clock)
    with pytest.raises(PageHandError) as mapped_exhausted:
        await service.observe(session)
    assert mapped_exhausted.value.code is ErrorCode.RETRY_BUDGET_EXCEEDED
    assert destroyed.calls == 4

    clock = FakeClock()
    broken = _RaisingExtractor(ValueError("bad"))
    service = await _snapshot_service(broken, clock)
    with pytest.raises(PageHandError) as internal:
        await service.observe(session)
    assert internal.value.code is ErrorCode.INTERNAL_ERROR
    assert broken.calls == 1


async def test_snapshot_cache_hit_without_a_revision_is_a_miss() -> None:
    page = FakePage(url="https://example.com/cache")
    clock = FakeClock()
    shared = SnapshotCache(clock)
    first = SnapshotService(
        FakeExtractor(),
        clock,
        SeqIdGenerator(),
        Bounds(),
        FakeSleeper(clock),
        revisions=RevisionService(),
        cache=shared,
        deltas=DeltaService(),
    )
    session = _session(page)
    initial = await first.observe(session)
    assert initial.cached is False

    second = SnapshotService(
        FakeExtractor(),
        clock,
        SeqIdGenerator(),
        Bounds(),
        FakeSleeper(clock),
        revisions=RevisionService(),
        cache=shared,
        deltas=DeltaService(),
    )
    observed = await second.observe(session)
    assert observed.cached is False
    assert observed.cache_reason == "miss"


def _task(items: int = 2, task_id: str = "task_x") -> Task:
    return Task.start(task_id=task_id, session_id="s_1", goal="g", now_ms=0, items=items)


class _StubExtracts:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload
        self.calls: list[tuple[object, object]] = []

    async def extract(
        self,
        session: object,
        schema: object = None,
        *,
        schema_name: object = None,
    ) -> dict[str, object]:
        self.calls.append((schema, schema_name))
        return self.payload


async def test_task_runner_skip_and_missing_dispatch_ledger() -> None:
    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        runner = TaskRunner(
            actions=app.actions,
            extracts=None,
            artifacts=None,
            dispatch=None,
            bounds=Bounds(),
            clock=app.clock,
        )
        skipped = await runner.run_item(
            session,
            _task(),
            0,
            {"element_id": "el_0"},
            SweepPlan(items=({},), step=None, template=None),
        )
        assert skipped == ("skipped", None)
        with pytest.raises(PageHandError) as unwired:
            await runner.run_item(
                session,
                _task(),
                0,
                {"element_id": "el_0"},
                SweepPlan(items=({},), step={"action": {"type": "click"}}, template=None),
            )
        assert unwired.value.code is ErrorCode.TASK_INVALID
    finally:
        await app.close()


async def test_task_runner_pre_dispatch_release_and_cancel_commit() -> None:
    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        runner = app.tasks._runner
        plan = SweepPlan(
            items=({"element_id": "missing"},), step={"action": {"type": "click"}}, template=None
        )
        outcome, extracted = await runner.run_item(
            session, _task(1), 0, {"element_id": "missing"}, plan
        )
        assert outcome == "failed"
        assert extracted is None
        key = idempotency_key(None, "task_x", 0, {"element_id": "missing"})
        assert app.dispatch.by_key(key) is None
    finally:
        await app.close()


class _CancelPage(FakePage):
    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> None:
        raise asyncio.CancelledError


async def test_task_runner_cancellation_commits_unknown() -> None:
    page = _CancelPage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        runner = app.tasks._runner
        plan = SweepPlan(
            items=({"element_id": "el_0"},), step={"action": {"type": "click"}}, template=None
        )
        with pytest.raises(asyncio.CancelledError):
            await runner.run_item(session, _task(1), 0, {"element_id": "el_0"}, plan)
        key = idempotency_key(None, "task_x", 0, {"element_id": "el_0"})
        record = app.dispatch.by_key(key)
        assert record is not None and record.outcome == "unknown"
    finally:
        await app.close()


async def test_task_runner_extract_spec_variants() -> None:
    payload = {"rows": [{"values": {"title": "x"}}]}
    stub = _StubExtracts(payload)
    runner = TaskRunner(
        actions=None,  # type: ignore[arg-type]
        extracts=stub,  # type: ignore[arg-type]
        artifacts=None,
        dispatch=None,
        bounds=Bounds(),
        clock=FakeClock(),
    )
    session = _session(FakePage())
    assert await runner._extract(session, None) is None
    assert await runner._extract(session, {"extract": "named"}) == payload
    assert (
        await runner._extract(session, {"extract": {"schema": _schema(), "schema_name": "named"}})
        == payload
    )
    assert await runner._extract(session, {"extract": 42}) is None
    assert stub.calls == [(None, "named"), (_schema(), "named")]


async def test_run_sweep_skips_pauses_stops_and_rows() -> None:
    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        stub = _StubExtracts({"rows": [{"values": {"title": "x"}}]})
        runner = TaskRunner(
            actions=app.actions,
            extracts=stub,  # type: ignore[arg-type]
            artifacts=None,
            dispatch=app.dispatch,
            bounds=Bounds(),
            clock=app.clock,
        )
        task = _task(1)
        final, payload = await run_sweep(
            runner,
            session,
            task,
            SweepPlan(
                items=({"element_id": "el_0"},),
                step={
                    "action": {"type": "click"},
                    "extract": {"schema": _schema()},
                },
                template=None,
            ),
        )
        assert final.status is TaskStatus.DONE
        assert payload["done"] == 1
        assert payload["rows"] == [{"item_index": 0, "row": {"values": {"title": "x"}}}]

        paused = _task(1, "task_paused").with_ledger(
            _task(1, "task_paused").ledger, 0, status=TaskStatus.PAUSED
        )
        paused_final, paused_payload = await run_sweep(
            runner,
            session,
            paused,
            SweepPlan(
                items=({"element_id": "el_0"},), step={"action": {"type": "click"}}, template=None
            ),
        )
        assert paused_payload["stop_reason"] == "paused"
        assert paused_final.status is TaskStatus.ACTIVE

        error_final, error_payload = await run_sweep(
            runner,
            session,
            _task(1, "task_err"),
            SweepPlan(
                items=({"element_id": "missing"},),
                step={"action": {"type": "click"}},
                template=None,
                stop_on_error=True,
            ),
        )
        assert error_payload["stop_reason"] == "error"
        assert error_final.status is TaskStatus.FAILED
    finally:
        await app.close()


def test_payload_rows_from_non_list_and_artifact_overflow_without_store() -> None:
    from pagehand.application.task_sweep import _rows_from

    assert _rows_from({"value": 1}, 3) == [{"item_index": 3, "value": {"value": 1}}]

    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = asyncio.run(_app(page))
    try:
        session = app.sessions.get(asyncio.run(_open(app)))
        stub = _StubExtracts({"rows": [{"values": {"title": "x"}} for _ in range(150)]})
        runner = TaskRunner(
            actions=app.actions,
            extracts=stub,  # type: ignore[arg-type]
            artifacts=None,
            dispatch=app.dispatch,
            bounds=Bounds(),
            clock=app.clock,
        )
        with pytest.raises(PageHandError) as overflow:
            asyncio.run(
                run_sweep(
                    runner,
                    session,
                    _task(1),
                    SweepPlan(
                        items=({"element_id": "el_0"},),
                        step={
                            "action": {"type": "click"},
                            "extract": {"schema": _schema()},
                        },
                        template=None,
                    ),
                )
            )
        assert overflow.value.code is ErrorCode.ARTIFACT_TOO_LARGE
    finally:
        asyncio.run(app.close())


async def test_run_sweep_in_flight_stops_and_stays_active() -> None:
    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        key = idempotency_key(None, "task_x", 0, {"element_id": "el_0"})
        step = {"action": {"type": "click"}}
        action = action_spec(step, {"element_id": "el_0"})
        app.dispatch.claim(
            key,
            digest_payload({"action": action, "item": target({"element_id": "el_0"})}),
        )
        runner = app.tasks._runner
        final, payload = await run_sweep(
            runner,
            session,
            _task(1),
            SweepPlan(
                items=({"element_id": "el_0"},), step={"action": {"type": "click"}}, template=None
            ),
        )
        assert payload["stop_reason"] == "in_flight"
        assert final.status is TaskStatus.ACTIVE
    finally:
        await app.close()


async def test_run_sweep_artifacts_overflow_to_manifest(tmp_path: Path) -> None:
    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page, root=tmp_path)
    try:
        session = app.sessions.get(await _open(app))
        stub = _StubExtracts({"rows": [{"values": {"title": "x"}} for _ in range(150)]})
        artifacts = ArtifactService(InMemoryArtifactStore(), app.config.bounds)
        runner = TaskRunner(
            actions=app.actions,
            extracts=stub,  # type: ignore[arg-type]
            artifacts=artifacts,
            dispatch=app.dispatch,
            bounds=app.config.bounds,
            clock=app.clock,
        )
        final, payload = await run_sweep(
            runner,
            session,
            _task(1),
            SweepPlan(
                items=({"element_id": "el_0"},),
                step={
                    "action": {"type": "click"},
                    "extract": {"schema": _schema()},
                },
                template=None,
            ),
        )
        assert final.status is TaskStatus.DONE
        assert payload["artifact"]["rows"] == 150
        assert payload["summary"]["rows"] == 150
    finally:
        await app.close()


def test_coercion_edge_values() -> None:
    integer = coerce(FieldSpec(name="n", type="integer"), "1.5")
    assert integer.ok is False and integer.reason == "invalid"
    comma = coerce(FieldSpec(name="m", type="money"), "1,234.56")
    assert comma.ok is True and comma.value == {"amount": "1234.56", "currency": "USD"}
    short = coerce(FieldSpec(name="m", type="money"), "1234,56")
    assert short.ok is True and short.value == {"amount": "1234.56", "currency": "USD"}
    too_big = coerce(FieldSpec(name="m", type="money"), "$1,000,000,000,000,000.99")
    assert too_big.ok is False and "out of range" in too_big.message
    too_long = coerce(FieldSpec(name="u", type="url"), "a" * 2_050)
    assert too_long.ok is False
    enum = coerce(FieldSpec(name="e", type="enum", values=("a",)), "b")
    assert enum.ok is False
    empty_regex = coerce(FieldSpec(name="r", type="string", regex=r"\s+", trim=True), "a b")
    assert empty_regex.ok is False and empty_regex.reason == "missing"


def test_schema_validation_and_field_edges() -> None:
    def rejected(schema: dict[str, object]) -> PageHandError:
        with pytest.raises(PageHandError) as error:
            parse_schema(schema)
        return error.value

    values = _schema(fields=[{"name": "f", "selector": "td", "type": "enum", "values": "x"}])
    assert rejected(values).code is ErrorCode.SCHEMA_INVALID
    many_values = _schema(
        fields=[
            {
                "name": "f",
                "selector": "td",
                "type": "enum",
                "values": [str(index) for index in range(65)],
            }
        ]
    )
    assert rejected(many_values).code is ErrorCode.SCHEMA_INVALID
    bad_value = _schema(fields=[{"name": "f", "selector": "td", "type": "enum", "values": [""]}])
    assert rejected(bad_value).code is ErrorCode.SCHEMA_INVALID
    bad_column = _schema(fields=[{"name": "f", "column": 0}])
    assert rejected(bad_column).code is ErrorCode.SCHEMA_INVALID
    list_column = _schema(kind="list", fields=[{"name": "f", "column": 1}])
    assert rejected(list_column).code is ErrorCode.SCHEMA_INVALID
    bad_group = _schema(fields=[{"name": "f", "selector": "td", "regex_group": 100}])
    assert rejected(bad_group).code is ErrorCode.SCHEMA_INVALID
    no_target = _schema(fields=[{"name": "f"}])
    assert rejected(no_target).code is ErrorCode.SCHEMA_INVALID
    js_selector = _schema(fields=[{"name": "f", "selector": "javascript:alert(1)"}])
    assert rejected(js_selector).code is ErrorCode.SCHEMA_INVALID
    xpath = _schema(fields=[{"name": "f", "selector": "xpath=//div"}])
    assert rejected(xpath).code is ErrorCode.SCHEMA_INVALID
    bad_bool = _schema(options={"skip_empty_rows": "yes"})
    assert rejected(bad_bool).code is ErrorCode.SCHEMA_INVALID
    bad_root = _schema(root={"selector": "table", "element_id": "el_1"})
    assert rejected(bad_root).code is ErrorCode.SCHEMA_INVALID
    bad_dedupe = _schema(options={"dedupe_by": "title"})
    assert rejected(bad_dedupe).code is ErrorCode.SCHEMA_INVALID
    too_many = _schema(fields=[{"name": f"f{index}", "selector": "td"} for index in range(65)])
    assert rejected(too_many).code is ErrorCode.SCHEMA_INVALID


def test_regex_scanner_edges_and_legitimate_bounded_groups() -> None:
    assert SafeRegex("(a{x})").search("a{x}") == "a{x}"
    assert SafeRegex("((ab){2})").search("abab") == "abab"
    assert SafeRegex("(a{2,})").search("aaaa") == "aaaa"
    assert SafeRegex(r"[a\]b]+").search("a]b") == "a]b"
    with pytest.raises(PageHandError):
        SafeRegex("[abc")


def test_row_mapping_keeps_unavailable_and_absent_is_false() -> None:
    mapped = to_rows_raw(
        {
            "rows": [{"index": 0, "selector": "#r", "cells": [{"name": "a", "value": 1}]}],
            "root_found": True,
            "unavailable": ["FRAME"],
        }
    )
    assert mapped.root_found is True
    assert mapped.rows[0].cells[0].value == "1"
    assert mapped.unavailable == ("FRAME",)
    assert to_rows_raw({"rows": []}).root_found is False


async def test_m2fix1_extract_second_attempt_timeout_is_named() -> None:
    """A retryable first failure then a timeout maps to the named timeout error."""
    page = FakePage(
        url="https://example.com/retry",
        rows_data=[{"title": "row"}],
        roots={"table"},
        extract_failures=1,
        extract_timeouts=1,
    )
    app = await _app(page)
    try:
        session = await _open(app)
        with pytest.raises(PageHandError) as error:
            await app.extracts.extract(app.sessions.get(session), _schema())
        assert error.value.code is ErrorCode.EXTRACT_TIMEOUT
        assert page.extract_calls == 2
    finally:
        await app.close()


def test_m2fix1_small_owner_edge_contracts() -> None:
    clock = FakeClock()
    with pytest.raises(PageHandError) as ttl:
        DispatchLedger(clock, SeqIdGenerator(), ttl_ms=0)
    assert ttl.value.code is ErrorCode.CONFIG_INVALID

    events = EventService(clock, Bounds())
    session = _session(FakePage())
    watch = events.subscribe(session, _Sink())
    events._sinks.pop(session.session_id)
    assert events.unsubscribe(watch) is False

    from pagehand.application.task_sweep import _rows_from
    from pagehand.domain.coerce import _money_amount

    assert _money_amount("not-a-number") is None
    assert _rows_from({"value": 1}, 0)[0]["value"] == {"value": 1}


async def test_m2fix1_cache_entry_without_revision_is_a_miss() -> None:
    page = FakePage(url="https://example.com/seed")
    clock = FakeClock()
    service = await _snapshot_service(FakeExtractor(), clock)
    session = _session(page)
    signature = await page.page_signature()
    key = service._cache_key(session, signature, False)
    service._cache.put(
        key,
        RawPage(url=page.url, title="seed", http_status=200, ready_state="complete"),
    )
    observed = await service.observe(session)
    assert observed.cached is False
    assert observed.cache_reason == "miss"


async def test_m2fix1_snapshot_non_retryable_named_failure() -> None:
    clock = FakeClock()
    session = _session(FakePage())
    failure = _RaisingExtractor(PageHandError(ErrorCode.ELEMENT_NOT_FOUND, "gone"))
    service = await _snapshot_service(failure, clock)
    with pytest.raises(PageHandError) as error:
        await service.observe(session)
    assert error.value.code is ErrorCode.ELEMENT_NOT_FOUND
    assert failure.calls == 1


async def test_m2fix1_run_sweep_without_a_step_marks_skipped() -> None:
    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        assert app.tasks._runner.dispatch is app.dispatch
        final, payload = await run_sweep(
            app.tasks._runner,
            session,
            _task(1, "task_skip"),
            SweepPlan(items=(None,), step=None, template=None),
        )
        assert final.status is TaskStatus.DONE
        assert payload["skipped"] == [0]
    finally:
        await app.close()


def test_m2fix1_schema_root_and_required_text_edges() -> None:
    parse_schema(_schema(root={}))
    with pytest.raises(PageHandError) as missing_name:
        parse_schema(_schema(fields=[{"selector": "td"}]))
    assert missing_name.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as wrong_type:
        parse_schema(_schema(root={"element_id": 123}))
    assert wrong_type.value.code is ErrorCode.SCHEMA_INVALID

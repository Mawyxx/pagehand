"""M2-FIX5 — non-critical rest coverage for pure/glue branches (A25)."""

from __future__ import annotations

import asyncio

import pytest

from pagehand.adapters.extractor.text_mapping import build_text, int_or_none, text_kind
from pagehand.adapters.memory.schemas import MemorySchemaStore
from pagehand.adapters.playwright.primitives import frame_name, frame_url, wait_until
from pagehand.adapters.playwright.rows import to_rows_raw
from pagehand.adapters.system.clock import SystemClock, SystemSleeper
from pagehand.adapters.system.ids import SystemIdGenerator
from pagehand.application.act_helpers import required, wait_condition
from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.ax import AxService
from pagehand.application.project import key_elements
from pagehand.application.resolve import ElementResolver
from pagehand.application.retry import RetryBudget
from pagehand.application.schemas import SchemaRegistry
from pagehand.application.session import Session
from pagehand.application.tabs import TabService
from pagehand.domain.actions import ActionSpec, ActionType
from pagehand.domain.diff import diff_models, suggested_actions
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import (
    Attributes,
    Element,
    ElementState,
    PageModel,
    TextBlock,
    TextModel,
)
from pagehand.domain.readiness import WaitKind, WaitPolicy
from pagehand.domain.trace import TraceEntry, TraceJournal
from tests.fakes.browser import FakePage
from tests.fakes.clock import FakeClock


def _session(page: FakePage) -> Session:
    return Session(
        session_id="s_1",
        profile_id="p",
        owner_id="agent",
        page=page,
        tab_id="t_1",
        created_ms=0,
        last_seen_ms=0,
    )


def _element(element_id: str = "el_0", **kwargs: object) -> Element:
    data: dict[str, object] = {
        "id": element_id,
        "ref": 1,
        "kind": "button",
        "role": "button",
        "tag": "button",
        "name": "Go",
        "text": "Go",
        "state": ElementState(),
        "attributes": Attributes(),
        "selector": "#go",
    }
    data.update(kwargs)
    return Element(**data)  # type: ignore[arg-type]


class _Snapshots:
    def __init__(self, model: PageModel | None) -> None:
        self.model = model
        self.observed = 0

    def last_model_for(self, session: Session) -> PageModel | None:
        return self.model

    async def observe(self, session: Session, refresh: bool = False) -> PageModel:
        self.observed += 1
        if self.model is None:
            self.model = _model()
        return self.model


def _model() -> PageModel:
    return PageModel(
        session_id="s_1",
        snapshot_id="snap_1",
        url="https://example.com/",
        final_url="https://example.com/",
        elements=(_element(),),
        text=TextModel(
            blocks=(TextBlock(id="tx_0", kind="paragraph", tag="p", text="Hello"),),
            total_chars=5,
        ),
    )


def test_playwright_primitives_cover_every_wait_kind() -> None:
    assert wait_until(WaitPolicy(kind=WaitKind.DOMCONTENTLOADED)) == "domcontentloaded"
    assert wait_until(WaitPolicy(kind=WaitKind.LOAD)) == "load"
    assert wait_until(WaitPolicy(kind=WaitKind.NETWORKIDLE)) == "networkidle"
    assert wait_until(WaitPolicy(kind=WaitKind.AUTO)) == "load"
    assert frame_url(object()) == ""
    assert frame_name(object()) == ""
    assert frame_url(type("F", (), {"url": "https://x/"})()) == "https://x/"


def test_system_clock_and_sleeper() -> None:
    clock = SystemClock()
    assert clock.now_ms() > 0
    assert clock.monotonic_ms() >= 0

    async def run() -> None:
        await SystemSleeper().sleep_ms(0)
        with pytest.raises(ValueError):
            await SystemSleeper().sleep_ms(-1)

    asyncio.run(run())


def test_system_ids_are_prefixed_and_monotonic() -> None:
    ids = SystemIdGenerator()
    assert ids.session() == "s_1"
    assert ids.tab() == "tab_1"
    assert ids.snapshot() == "snap_1"
    assert ids.navigation() == "nav_1"
    assert ids.request() == "req_1"
    assert ids.watch() == "w_1"
    assert ids.task() == "task_1"
    assert ids.job() == "job_1"
    assert ids.handoff() == "h_1"
    assert ids.dispatch() == "d_1"
    assert ids.session() == "s_2"


def test_text_mapping_kinds_duplicates_and_bounds() -> None:
    assert text_kind("h2") == "heading"
    assert text_kind("unknown") == "paragraph"
    assert int_or_none(None) is None
    assert int_or_none("") is None
    assert int_or_none("7") == 7
    assert int_or_none("x") is None
    model = build_text(
        [
            {"text": "Title", "tag": "h1", "level": "2", "order": 0},
            {"text": "Title", "tag": "p"},
            {"text": "", "tag": "p"},
            {"text": "Cell", "tag": "td", "rowspan": "2", "colspan": "3"},
        ],
        max_chars=100,
        frame_id="f1",
        start=3,
    )
    assert [block.id for block in model.blocks] == ["tx_0003", "tx_0004", "tx_0005"]
    assert model.blocks[1].duplicate_of == "tx_0003"
    assert model.blocks[0].level == 2
    assert model.blocks[2].rowspan == 2
    truncated = build_text([{"text": "abcdefgh"}, {"text": "second"}], max_chars=3)
    assert len(truncated.blocks) == 1


def test_act_helpers_required_and_wait_condition() -> None:
    with pytest.raises(PageHandError):
        required(None, "key")
    with pytest.raises(PageHandError):
        required("", "key")
    assert required("Tab", "key") == "Tab"
    spec = ActionSpec(type=ActionType.CLICK, element_id="el_0", wait_for="mutation")
    assert wait_condition(spec) == "mutation"
    value_spec = ActionSpec(type=ActionType.WAIT, value=".ready")
    assert wait_condition(value_spec) == "selector=.ready"
    ms_spec = ActionSpec(type=ActionType.WAIT, ms=10)
    assert wait_condition(ms_spec) == "ms=10"
    with pytest.raises(PageHandError):
        wait_condition(ActionSpec(type=ActionType.WAIT))


async def test_resolver_refs_and_missing_targets() -> None:
    model = _model()
    resolver = ElementResolver(_Snapshots(model))  # type: ignore[arg-type]
    session = _session(FakePage())
    by_ref = await resolver.resolve_spec(
        session, ActionSpec(type=ActionType.CLICK, ref=1, snapshot_id="snap_1")
    )
    assert by_ref.id == "el_0"
    with pytest.raises(PageHandError) as element_id:
        await resolver.resolve_spec(session, ActionSpec(type=ActionType.CLICK))
    assert element_id.value.code is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as stale:
        await resolver.resolve_ref(session, 1, "old")
    assert stale.value.code is ErrorCode.SNAPSHOT_STALE
    with pytest.raises(PageHandError) as missing:
        await resolver.resolve_ref(session, 9)
    assert missing.value.code is ErrorCode.ELEMENT_NOT_FOUND
    with pytest.raises(PageHandError):
        await resolver.resolve_dict(session, {})


async def test_resolver_observes_when_no_model_is_cached() -> None:
    snapshots = _Snapshots(None)
    resolver = ElementResolver(snapshots)  # type: ignore[arg-type]
    element = await resolver.resolve_id(_session(FakePage()), "el_0")
    assert element.id == "el_0"
    assert snapshots.observed == 1


def test_tabs_actions_exhaustive() -> None:
    service = TabService()
    session = _session(FakePage())
    listed = service.handle("list", session, {})
    assert listed["tabs"]
    assert service.handle("switch", session, {"tab_id": "t_1"})["active"] is True
    for action, code in (
        ("switch", ErrorCode.SESSION_NOT_FOUND),
        ("close", ErrorCode.POLICY_BLOCKED),
        ("open", ErrorCode.TOOL_DISABLED),
        ("bogus", ErrorCode.TOOL_ACTION_INVALID),
    ):
        with pytest.raises(PageHandError) as error:
            service.handle(action, session, {"tab_id": "other"})
        assert error.value.code is code


def test_schema_registry_requires_a_name_and_delete_truth() -> None:
    registry = SchemaRegistry(MemorySchemaStore(), FakeClock())
    session = _session(FakePage())
    with pytest.raises(PageHandError) as missing_name:
        registry.save(session, None, {"fields": []})
    assert missing_name.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as missing_delete:
        registry.delete(session, "nope")
    assert missing_delete.value.code is ErrorCode.SCHEMA_NOT_FOUND


def test_audit_and_handoff_branches() -> None:
    audit = AuditLog(capacity=1)
    record = AuditRecord(0, "page_act", "act", None, None, None, 1, "ok")
    audit.record(record)
    audit.record(record)
    assert len(audit.tail()) == 1


def test_retry_budget_remaining_and_delay() -> None:
    clock = FakeClock()
    budget = RetryBudget(clock, max_attempts=2, deadline_ms=10)
    clock.advance(50)
    assert budget.remaining_ms() == 0
    assert budget.exhausted() is True
    assert budget.delay_ms() >= 50


def test_diff_and_suggested_actions_branches() -> None:
    after = _model()
    added = diff_models(None, after)
    assert added.added == ("el_0",)
    changed_element = Element(
        id="el_0",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Different",
        state=ElementState(checked=True),
        attributes=Attributes(),
        selector="#go",
    )
    before = PageModel(
        session_id="s_1",
        snapshot_id="snap_0",
        url="https://example.com/",
        final_url="https://example.com/",
        elements=(_element(),),
        text=TextModel(
            blocks=(TextBlock(id="tx_old", kind="paragraph", tag="p", text="Old"),),
            total_chars=3,
        ),
    )
    after_changed = PageModel(
        session_id="s_1",
        snapshot_id="snap_2",
        url="https://example.com/",
        final_url="https://example.com/",
        elements=(changed_element,),
        text=TextModel(
            blocks=(TextBlock(id="tx_0", kind="paragraph", tag="p", text="Hello"),),
            total_chars=5,
        ),
    )
    diff = diff_models(before, after_changed)
    assert diff.changed
    assert diff.text_added == ("tx_0",)
    assert diff.text_removed == ("tx_old",)
    hidden = _element(state=ElementState(visible=False))
    assert suggested_actions(_model_with(hidden)) == []


def _model_with(element: Element) -> PageModel:
    return PageModel(
        session_id="s_1",
        snapshot_id="snap_1",
        url="https://example.com/",
        final_url="https://example.com/",
        elements=(element,),
    )


def test_trace_journal_capacity_and_tail() -> None:
    with pytest.raises(ValueError):
        TraceJournal(capacity=0)
    journal = TraceJournal(capacity=2)
    for index in range(3):
        journal.append(
            TraceEntry(
                seq=0,
                tool="page_act",
                action="click",
                element_id=None,
                url_before="a",
                url_after="b",
                status="ok",
                navigation_id=None,
                snapshot_id=None,
                duration_ms=index,
                result="ok",
            )
        )
    assert journal.seq == 3
    assert len(journal.tail(10)) == 2


def test_rows_mapping_tolerates_bad_shapes() -> None:
    payload = {
        "rows": [
            {
                "cells": [
                    "not-a-dict",
                    {"name": 1, "value": None, "selector": 5},
                ],
                "index": True,
                "selector": 7,
            }
        ],
        "root_found": "yes",
        "unavailable": ["FRAME", 1, ""],
    }
    rows = to_rows_raw(payload)
    assert rows.root_found is False
    assert rows.unavailable == ("FRAME",)
    assert rows.rows[0].index == 0
    assert rows.rows[0].selector is None
    assert rows.rows[0].cells[0].name == ""
    assert to_rows_raw({}).root_found is False


def test_memory_schema_delete_and_clear_absent_buckets() -> None:
    store = MemorySchemaStore()
    assert store.delete("none", "x") is False
    store.clear("none")


async def test_ax_service_shapes_and_failures() -> None:
    service = AxService()

    class NoCapability:
        pass

    unavailable = await service.snapshot(_session(NoCapability()))  # type: ignore[arg-type]
    assert unavailable["available"] is False

    class BadShape:
        async def accessibility_snapshot(self) -> object:
            return {"not": "a list"}

    assert (await service.snapshot(_session(BadShape())))["available"] is False  # type: ignore[arg-type]

    class Nodes:
        async def accessibility_snapshot(self) -> object:
            return [
                {"role": "button", "name": "Go", "children": [{"role": "text"}]},
                "skip",
                {"name": 1},
            ]

    payload = await service.snapshot(_session(Nodes()), page_revision="r1")  # type: ignore[arg-type]
    assert payload["available"] is True
    assert payload["node_count"] == 3

    class DomainError:
        async def accessibility_snapshot(self) -> object:
            raise PageHandError(ErrorCode.INTERNAL_ERROR, "boom")

    with pytest.raises(PageHandError):
        await service.snapshot(_session(DomainError()))  # type: ignore[arg-type]

    class Crash:
        async def accessibility_snapshot(self) -> object:
            raise RuntimeError("crash")

    with pytest.raises(PageHandError) as mapped:
        await service.snapshot(_session(Crash()))  # type: ignore[arg-type]
    assert mapped.value.code is ErrorCode.INTERNAL_ERROR


def test_project_key_elements_respects_budget() -> None:
    elements = (_element("el_0"), _element("el_1", name=""))
    limited = key_elements(elements, count=2, char_budget=1)
    assert len(limited) == 1
    full = key_elements(elements, count=2, char_budget=100_000)
    assert len(full) == 2

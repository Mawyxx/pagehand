"""M2-FIX2 branch coverage + defensive-path oracles (critical scope 100%)."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import cast

import pytest

from pagehand.adapters.fs.artifacts import FsArtifactStore
from pagehand.application.action import ActionService
from pagehand.application.dispatch import DispatchLedger
from pagehand.application.idempotency import IdempotencyStore
from pagehand.application.snapshot import SnapshotService
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.actions import ActionSpec, ActionType
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.extraction import FieldSpec, parse_schema
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.domain.regex import SafeRegex
from pagehand.ports.browser import RowsRaw
from pagehand.ports.extractor import ExtractOptions
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor


def _element(index: int) -> Element:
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


def _schema() -> dict[str, object]:
    return {
        "kind": "table",
        "root": "table",
        "row": "tr",
        "fields": [{"name": "title", "selector": "td"}],
    }


async def _app(page: FakePage | None = None) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=Path("runtime/artifacts")),
        driver=FakeBrowserDriver(page or FakePage(url="https://example.com/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def test_residual_redos_patterns_fail_fast_at_8000_chars() -> None:
    """Both engines are bounded: reject or timeout in well under 200 ms."""
    stacked = "(a|a?)" * 20 + "$"
    for pattern in (r"(a{1,3})+$", stacked):
        started = time.perf_counter()
        with pytest.raises(PageHandError) as rejected:
            SafeRegex(pattern).search("a" * 8_000)
        elapsed = time.perf_counter() - started
        assert rejected.value.code in {
            ErrorCode.SCHEMA_INVALID,
            ErrorCode.EXTRACT_REGEX_TIMEOUT,
        }
        assert elapsed < 0.2, f"{pattern} took {elapsed:.3f}s"


def test_legitimate_alternation_is_allowed() -> None:
    assert SafeRegex("(a|b)+").search("abab") == "abab"
    assert SafeRegex("(cat|dog)+").search("catdog") == "catdog"
    assert SafeRegex("(a)+").search("aa") == "aa"
    assert SafeRegex("a|b").search("xxb") == "b"
    assert SafeRegex("a").find_all("aaaa", limit=2) == ("a", "a")


def test_rows_raw_root_found_defaults_to_false() -> None:
    assert RowsRaw().root_found is False


def test_dispatch_reused_key_with_new_digest_is_a_named_conflict() -> None:
    clock = FakeClock()
    ledger = DispatchLedger(clock, SeqIdGenerator())
    assert ledger.claim("k", "d1").record.digest == "d1"
    with pytest.raises(PageHandError) as in_flight:
        ledger.claim("k", "d2")
    assert in_flight.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    ledger.commit("k", "ok")
    with pytest.raises(PageHandError) as committed:
        ledger.claim("k", "d3")
    assert committed.value.code is ErrorCode.IDEMPOTENCY_CONFLICT


def test_path_escape_that_passes_the_leaf_regex_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    root.mkdir()
    store = FsArtifactStore(root)
    assert re.fullmatch(r"[A-Za-z0-9_.-]+", "..")
    with pytest.raises(PageHandError) as escaped:
        store.write("..", [{"a": 1}])
    assert escaped.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "leak"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        return
    with pytest.raises(PageHandError) as linked:
        store.write("leak", [{"a": 1}])
    assert linked.value.code is ErrorCode.ARTIFACT_WRITE_FAILED


def test_coercion_without_trim_keeps_the_selector_value() -> None:
    from pagehand.domain.coerce import coerce

    field = FieldSpec(name="raw", trim=False)
    assert coerce(field, " 5 ").value == " 5 "
    parsed = parse_schema(
        {
            "kind": "list",
            "row": "li",
            "fields": [{"name": "raw", "selector": "td", "trim": False}],
        }
    )
    assert parsed.fields[0].trim is False


def test_event_dom_merge_tolerates_a_non_integer_count() -> None:
    from pagehand.domain.events import EventKind, EventRing

    ring = EventRing()
    ring.append(EventKind.DOM_MUTATION, {"count": "many", "tag": "a"}, 0)
    ring.append(EventKind.DOM_MUTATION, {"count": 99, "tag": "b"}, 1)
    flushed = ring.flush()
    assert flushed is not None
    assert flushed.payload["count"] == 2
    assert flushed.payload["tag"] == "b"


class _FlakyExtractor:
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.calls = 0

    async def extract(self, page: object, options: object) -> object:
        self.calls += 1
        raise self.error


async def test_snapshot_retry_without_a_sleeper_never_hangs() -> None:
    app = await _app()
    try:
        session = app.sessions.get(await _open(app))
        options = ExtractOptions(include_hidden=False, max_elements=10, max_chars=100)
        named = SnapshotService(
            _FlakyExtractor(PageHandError(ErrorCode.EXECUTION_CONTEXT_DESTROYED, "gone")),
            app.clock,
            SeqIdGenerator(),
        )
        with pytest.raises(PageHandError) as retry:
            await named._extract_with_retry(session, options)
        assert retry.value.code is ErrorCode.RETRY_BUDGET_EXCEEDED
        generic = SnapshotService(
            _FlakyExtractor(RuntimeError("execution context was destroyed")),
            app.clock,
            SeqIdGenerator(),
        )
        with pytest.raises(PageHandError) as mapped:
            await generic._extract_with_retry(session, options)
        assert mapped.value.code is ErrorCode.RETRY_BUDGET_EXCEEDED
    finally:
        await app.close()


async def test_action_requires_a_dispatch_ledger() -> None:
    app = await _app()
    try:
        with pytest.raises(ValueError):
            ActionService(
                app.snapshots,
                app.waits,
                app.navigation,
                IdempotencyStore(b"x" * 32),
                dispatch=None,
            )
    finally:
        await app.close()


async def test_action_continue_on_error_wait_and_click_edges() -> None:
    page = FakePage(url="https://example.com/", elements=(_element(0),), selectors={"#x", ".ready"})
    app = await _app(page)
    try:
        session_id = await _open(app)
        mixed = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {"type": "click", "element_id": "missing"},
                    {"type": "wait", "value": ".ready", "timeout_ms": 5},
                    {"type": "click", "element_id": "el_0", "wait_for": "selector=.ready"},
                ],
                "continue_on_error": True,
                "observe": "none",
            },
        )
        assert mixed.ok is True, mixed.error
        assert mixed.data is not None
        assert [item["status"] for item in mixed.data["results"]] == [
            "error",
            "ok",
            "ok",
        ]
        navigated = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {"type": "navigate", "url": "https://example.com/a"},
                    {"type": "navigate", "url": "https://example.com/b"},
                ],
                "stop_on_navigation": False,
                "observe": "none",
            },
        )
        assert navigated.ok is True, navigated.error
        assert navigated.data is not None
        assert navigated.data["page"] is None
        # Two navigation results prove the second one did not overwrite the first.
        assert len(navigated.data["results"]) == 2

        session = app.sessions.get(session_id)

        class _BogusType:
            value = "bogus"

        bogus = ActionSpec(type=cast(ActionType, _BogusType()), element_id="el_0")
        with pytest.raises(PageHandError) as unsupported:
            await app.actions.execute(session, bogus)
        assert unsupported.value.code is ErrorCode.TOOL_ACTION_INVALID

        assert await app.actions.click_selector(session, "#x") is None
    finally:
        await app.close()


class _StubTasks:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def foreach(self, *args: object, **kwargs: object) -> object:
        raise self.error


class _StubCollects:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def collect(self, *args: object, **kwargs: object) -> object:
        raise self.error

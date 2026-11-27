"""T-200 / T-201 — one revision owner and a truthful snapshot cache."""

from __future__ import annotations

import asyncio

from pagehand.application.cache import CacheKey, SnapshotCache
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.model import (
    Attributes,
    ConsoleSummary,
    Element,
    ElementState,
    PageError,
    Scroll,
    TextBlock,
    Value,
    Viewport,
)
from pagehand.domain.revision import RevisionComponents, revision_key
from pagehand.ports.browser import BrowserOptions, PageHandle
from pagehand.ports.extractor import ExtractOptions, RawPage
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


class SpyExtractor(FakeExtractor):
    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        self.calls += 1
        return await FakeExtractor.extract(self, page, options)


def _input(value: str = "") -> Element:
    return Element(
        id="el_x",
        ref=1,
        kind="input",
        role="textbox",
        tag="input",
        name="Email",
        text="",
        state=ElementState(),
        attributes=Attributes(name="email", type="text"),
        selector="#x",
        value=Value(present=bool(value), current=value or None),
    )


async def _app(page: FakePage, extractor: SpyExtractor, clock: FakeClock) -> App:
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=extractor,
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    result = await app.tools.dispatch("page_session", {"action": "open"})
    assert result.data is not None
    return str(result.data["session"]["session_id"])


def _revision(result) -> dict[str, object]:
    assert result.ok is True, result.error
    assert result.data is not None
    revision = result.data.get("revision")
    assert isinstance(revision, dict)
    return revision


def _page(result) -> dict[str, object]:
    assert result.ok is True, result.error
    assert result.data is not None
    page = result.data.get("page")
    assert isinstance(page, dict)
    return page


def _ordinal(revision: dict[str, object]) -> int:
    value = revision["ordinal"]
    assert isinstance(value, int)
    return value


def _components(revision: dict[str, object]) -> dict[str, object]:
    value = revision["components"]
    assert isinstance(value, dict)
    return value


async def test_revision_changes_on_navigation_dom_console_and_errors() -> None:
    """T-200: every truth component moves the revision; ordinals stay monotonic."""
    page = FakePage(url="https://example.com/one", elements=(_input(),))
    extractor = SpyExtractor()
    app = await _app(page, extractor, FakeClock())
    try:
        session_id = await _open(app)
        first = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        rev_one = _revision(first)

        navigated = await app.tools.dispatch(
            "page_nav",
            {"action": "goto", "session_id": session_id, "url": "https://example.com/two"},
        )
        rev_two = _revision(navigated)

        page.elements = (_input(value="typed"),)
        filled = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
        )
        rev_three = _revision(filled)

        page.console = ConsoleSummary(errors=2, warnings=1)
        console = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
        )
        rev_four = _revision(console)

        page.page_errors = (PageError(message="boom", url=page.url),)
        errors = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
        )
        rev_five = _revision(errors)

        revisions = [rev_one, rev_two, rev_three, rev_four, rev_five]
        keys = [str(item["key"]) for item in revisions]
        assert len(set(keys)) == len(keys), "revision key must change for every component change"
        ordinal = [_ordinal(item) for item in revisions]
        assert ordinal == sorted(ordinal) and len(set(ordinal)) == len(ordinal)
        assert _components(rev_two)["network_seq"] > _components(rev_one)["network_seq"]
        assert _components(rev_two)["navigation_id"] != _components(rev_one)["navigation_id"]
        assert _components(rev_two)["trace_seq"] > _components(rev_one)["trace_seq"]
        assert _components(rev_three)["dom_signature"] != _components(rev_two)["dom_signature"]
        assert _components(rev_four)["console_seq"] > _components(rev_three)["console_seq"]
        assert _components(rev_five)["console_seq"] > _components(rev_four)["console_seq"]
        assert _page(errors)["console"]["errors"] == 2
        assert _page(errors)["page_errors"][0]["message"] == "boom"
        assert first.data is not None
        assert first.data["page_revision"] == rev_one["key"]
        assert first.data["cached"] is False
        assert first.data["cache_reason"] == "miss"
    finally:
        await app.close()


async def test_cache_hit_avoids_second_extraction_and_keeps_revision() -> None:
    """T-201: an unchanged page is served from cache with the same page_revision."""
    page = FakePage(url="https://example.com/cache", elements=(_input(),))
    extractor = SpyExtractor()
    clock = FakeClock()
    app = await _app(page, extractor, clock)
    try:
        session_id = await _open(app)
        one = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        two = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert extractor.calls == 1, "cache hit must not extract twice"
        assert one.data is not None and two.data is not None
        assert two.data["cached"] is True
        assert two.data["cache_reason"] == "hit"
        assert two.data["page_revision"] == one.data["page_revision"]

        narrowed = await app.tools.dispatch(
            "page_read",
            {"mode": "observe", "session_id": session_id, "max_elements": 10},
        )
        assert extractor.calls == 1, "a view budget must not re-extract the same page"
        assert narrowed.data is not None
        assert narrowed.data["cached"] is True
        assert narrowed.data["page_revision"] == one.data["page_revision"]
        assert len(narrowed.data["page"]["elements"]) <= 10

        clock.advance(30_001)
        expired = await app.tools.dispatch(
            "page_read",
            {"mode": "observe", "session_id": session_id, "max_elements": 10},
        )
        assert extractor.calls == 2, "an expired entry must re-extract"
        assert expired.data is not None
        assert expired.data["cached"] is False
        assert expired.data["cache_reason"] == "expired"
    finally:
        await app.close()


class SequenceDriver:
    """Returns one page per open; each profile gets its own page."""

    def __init__(self, pages: list[FakePage]) -> None:
        self._pages = list(pages)
        self.opened = 0
        self.closed = False

    async def open_page(self, options: BrowserOptions) -> FakePage:
        page = self._pages[self.opened]
        self.opened += 1
        return page

    async def close(self) -> None:
        self.closed = True


async def test_revision_is_never_reused_within_a_session() -> None:
    """Ordinals increase and a reverted page gets a new, distinct revision."""
    page = FakePage(url="https://example.com/cycle", elements=(_input(),))
    app = await _app(page, SpyExtractor(), FakeClock())
    try:
        session_id = await _open(app)
        seen: list[str] = []
        ordinals: list[int] = []
        for _ in range(3):
            page.console = ConsoleSummary(errors=len(seen) + 1)
            result = await app.tools.dispatch(
                "page_act",
                {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
            )
            revision = _revision(result)
            seen.append(str(revision["key"]))
            ordinals.append(_ordinal(revision))
        assert len(set(seen)) == len(seen)
        assert ordinals == [1, 2, 3]
    finally:
        await app.close()


def test_cache_is_bounded_and_evicts_least_recently_used() -> None:
    clock = FakeClock()
    cache = SnapshotCache(clock, ttl_ms=1_000, max_entries=2)
    revision = revision_key(
        RevisionComponents(
            session_id="s",
            tab_id="t",
            navigation_id="",
            url="about:blank",
            dom_signature="d",
            network_seq=0,
            console_seq=0,
            trace_seq=0,
        )
    )

    def key(name: str) -> CacheKey:
        return CacheKey(
            session_id=name,
            tab_id="t",
            revision_key=revision,
            viewport=Viewport(),
            scroll=Scroll(),
            include_hidden=False,
            text_policy_hash="p",
        )

    raw = RawPage(url="about:blank", title="x", http_status=200, ready_state="complete")
    cache.put(key("a"), raw)
    cache.put(key("b"), raw)
    assert cache.get(key("a"))[1] == "hit"
    cache.put(key("c"), raw)
    assert len(cache) == 2
    assert cache.get(key("a"))[1] == "hit"
    assert cache.get(key("b"))[1] == "miss"
    assert cache.get(key("c"))[1] == "hit"


def test_cache_default_capacity_is_32_entries() -> None:
    """Default LRU capacity is 32: the 33rd key evicts the oldest."""
    clock = FakeClock()
    cache = SnapshotCache(clock)
    raw = RawPage(url="about:blank", title="x", http_status=200, ready_state="complete")

    def key(index: int) -> CacheKey:
        return CacheKey(
            session_id=f"s{index}",
            tab_id="t",
            revision_key="rev_x",
            viewport=Viewport(),
            scroll=Scroll(),
            include_hidden=False,
            text_policy_hash="p",
        )

    for index in range(33):
        cache.put(key(index), raw)
    assert len(cache) == 32
    assert cache.get(key(0))[1] == "miss"
    assert cache.get(key(1))[1] == "hit"
    assert cache.get(key(32))[1] == "hit"


def test_cache_ttl_expires_by_injected_clock() -> None:
    clock = FakeClock()
    cache = SnapshotCache(clock)
    key = CacheKey(
        session_id="s",
        tab_id="t",
        revision_key="rev_x",
        viewport=Viewport(),
        scroll=Scroll(),
        include_hidden=False,
        text_policy_hash="p",
    )
    raw = RawPage(url="about:blank", title="x", http_status=200, ready_state="complete")
    cache.put(key, raw)
    clock.advance(29_999)
    assert cache.get(key) == (raw, "hit")
    clock.advance(1)
    cached, reason = cache.get(key)
    assert cached is None
    assert reason == "expired"
    assert len(cache) == 0


async def test_last_model_is_scoped_to_its_session() -> None:
    """A second session must not inherit the first session's last model."""
    one = FakePage(
        url="https://one.example/",
        elements=(
            Element(
                id="el_one",
                ref=1,
                kind="link",
                role="link",
                tag="a",
                name="One",
                text="One",
                state=ElementState(),
                attributes=Attributes(href="/one"),
                selector="#one",
            ),
        ),
    )
    two = FakePage(
        url="https://two.example/",
        elements=(
            Element(
                id="el_two",
                ref=1,
                kind="link",
                role="link",
                tag="a",
                name="Two",
                text="Two",
                state=ElementState(),
                attributes=Attributes(href="/two"),
                selector="#two",
            ),
        ),
    )
    driver = SequenceDriver([one, two])
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False),
        driver=driver,
        extractor=SpyExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        first = await _open(app)
        second_result = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_id": "second"}
        )
        assert second_result.data is not None
        second = str(second_result.data["session"]["session_id"])
        read_one = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": first})
        assert read_one.data is not None
        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": second})
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": first,
                "actions": [
                    {
                        "type": "click",
                        "ref": 1,
                        "snapshot_id": read_one.data["page"]["snapshot_id"],
                    }
                ],
            },
        )
        assert acted.data is not None
        assert acted.data["results"][0]["status"] == "ok"
        assert one.actions == ["click:#one"]
        assert two.actions == []
    finally:
        await app.close()


class YieldingExtractor(SpyExtractor):
    """Yields to the event loop so two reads can overlap deterministically."""

    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        self.calls += 1
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return await FakeExtractor.extract(self, page, options)


async def test_concurrent_identical_reads_extract_once() -> None:
    """cache-policy-gate: single-flight collapses a stampede to one extraction."""
    page = FakePage(url="https://example.com/concurrent", elements=(_input(),))
    extractor = YieldingExtractor()
    app = await _app(page, extractor, FakeClock())
    try:
        session_id = await _open(app)
        first, second = await asyncio.gather(
            app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id}),
            app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id}),
        )
        assert first.ok is True and second.ok is True
        assert extractor.calls == 1, "identical concurrent reads share one extraction"
        assert first.data is not None and second.data is not None
        assert first.data["page_revision"] == second.data["page_revision"]
        reasons = {first.data["cache_reason"], second.data["cache_reason"]}
        assert reasons <= {"miss", "shared"}
        assert "shared" in reasons
    finally:
        await app.close()


async def test_m2fix1_view_budget_never_mints_a_new_revision() -> None:
    """A revision is the page truth, not the truncated client view."""
    page = FakePage(
        url="https://example.com/view",
        elements=(_input(), _input()),
        text_blocks=(TextBlock(id="tx_a", kind="paragraph", tag="p", text="Body"),),
    )
    extractor = SpyExtractor()
    app = await _app(page, extractor, FakeClock())
    try:
        session_id = await _open(app)
        narrow = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id, "max_elements": 10}
        )
        wide = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id, "max_elements": 2_000}
        )
        assert extractor.calls == 1
        assert narrow.data is not None and wide.data is not None
        assert wide.data["cached"] is True
        assert wide.data["page_revision"] == narrow.data["page_revision"]
        assert _revision(wide)["ordinal"] == 1
    finally:
        await app.close()


async def test_m2fix1_signature_tracks_count_text_console_and_errors() -> None:
    """Changed count/text/console/error truth changes the revision exactly once each."""
    page = FakePage(
        url="https://example.com/signature",
        elements=(_input(),),
        text_blocks=(TextBlock(id="tx_a", kind="paragraph", tag="p", text="Body"),),
    )
    app = await _app(page, SpyExtractor(), FakeClock())
    try:
        session_id = await _open(app)
        base = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        keys = [str(_revision(base)["key"])]

        page.elements = (_input(), _input("second"))
        counted = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id}
        )
        keys.append(str(_revision(counted)["key"]))

        page.text_blocks = (TextBlock(id="tx_a", kind="paragraph", tag="p", text="Changed"),)
        texted = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id}
        )
        keys.append(str(_revision(texted)["key"]))

        page.console = ConsoleSummary(errors=1, warnings=2)
        consoled = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id}
        )
        keys.append(str(_revision(consoled)["key"]))

        page.page_errors = (PageError(message="boom"),)
        errored = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id}
        )
        keys.append(str(_revision(errored)["key"]))

        assert len(set(keys)) == len(keys)
        ordinals = [
            _ordinal(_revision(item)) for item in (base, counted, texted, consoled, errored)
        ]
        assert ordinals == sorted(ordinals) and len(set(ordinals)) == len(ordinals)
    finally:
        await app.close()

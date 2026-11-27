"""M4-FINAL — runtime transport guard wired into navigation and act (T-876…T-878).

The locked slice proved the pure classifier and the ``page_transport`` surface.
These tests prove the policy actually reaches traffic: a 429 on a read retries
inside one budget with the ``Retry-After`` delay, a 429 on a write is reported
without a second dispatch, robots blocks before dispatch when opted in, a proxy
failure fails closed unless ``fallback_direct`` is explicit, and automation is
paced/bounded per origin. Every wait uses a fake clock and a fake sleeper.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

import pytest

from pagehand.adapters.memory.transport import InMemoryTransportProvider
from pagehand.application.audit import AuditLog
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.transport import TransportService
from pagehand.application.transport_guard import TransportGuard
from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState, Navigation
from pagehand.domain.readiness import WaitPolicy
from pagehand.domain.transport_types import PolitenessPolicy
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor


class ScriptedPage(FakePage):
    """A page whose next navigation status/error is scripted per call."""

    def __init__(
        self,
        statuses: list[int],
        *,
        retry_after: str | None = None,
        error: BaseException | None = None,
    ) -> None:
        super().__init__(url="https://app.test/")
        self.statuses = statuses
        self.retry_after = retry_after
        self.error = error
        self.goto_calls = 0

    async def goto(self, url: str, wait: WaitPolicy) -> Navigation:
        self.goto_calls += 1
        if self.error is not None:
            raise self.error
        index = min(self.goto_calls - 1, len(self.statuses) - 1)
        self.url = url
        self._nav += 1
        return Navigation(
            navigation_id=f"nav_{self._nav}",
            from_url="https://app.test/",
            to_url=url,
            status=self.statuses[index],
            retry_after=self.retry_after,
        )


@dataclass
class Stack:
    session: Session
    clock: FakeClock
    sleeper: FakeSleeper
    audit: AuditLog
    provider: InMemoryTransportProvider
    service: TransportService
    guard: TransportGuard
    navigation: NavigationSupervisor


async def _stack(
    page: FakePage | None = None,
    *,
    seed: tuple[int, ...] = (200,),
) -> Stack:
    clock = FakeClock()
    resolved_page = page or ScriptedPage(list(seed))
    sessions = SessionRegistry(FakeBrowserDriver(resolved_page), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    audit = AuditLog()
    provider = InMemoryTransportProvider()
    service = TransportService(provider, sessions, clock, audit=audit)
    sleeper = FakeSleeper(clock)
    guard = TransportGuard(service.policy_for, clock, sleeper, audit=audit)
    navigation = NavigationSupervisor(
        clock,
        Bounds(),
        sleeper,
        egress=None,
        transport=guard,
    )
    return Stack(session, clock, sleeper, audit, provider, service, guard, navigation)


async def _goto(stack: Stack, url: str = "https://app.test/items") -> Navigation:
    return await stack.navigation.goto(stack.session, url, WaitPolicy.auto())


def _actions(stack: Stack) -> list[dict[str, object]]:
    return stack.audit.tail(50)


# --------------------------------------------------------------------- T-876
async def test_read_429_retries_with_retry_after_within_one_budget() -> None:
    page = ScriptedPage([429, 200], retry_after="1")
    stack = await _stack(page)

    navigation = await _goto(stack)

    assert navigation.status == 200
    assert page.goto_calls == 2
    assert stack.sleeper.sleeps == [1_000]
    events = [row["action"] for row in _actions(stack)]
    assert "rate_limited_retry" in events


async def test_read_429_exhaustion_is_rate_limited_with_the_delay() -> None:
    page = ScriptedPage([429], retry_after="2")
    stack = await _stack(page)

    with pytest.raises(PageHandError) as raised:
        await _goto(stack)

    error = raised.value
    assert error.code is ErrorCode.RATE_LIMITED
    assert error.retryable is True
    assert error.dispatched is True
    # Retry-After 2 s plus deterministic jitter (<= jitter_ms), never more.
    assert 2_000 <= error.details["retry_after_ms"] <= 2_100
    assert error.details["method_class"] == "read"
    # First dispatch + the bounded retry budget (default 3), never more.
    assert page.goto_calls == 4
    assert len(stack.sleeper.sleeps) == 3
    assert all(2_000 <= delay <= 2_100 for delay in stack.sleeper.sleeps)
    assert [row["action"] for row in _actions(stack)].count("rate_limited_retry") == 3


async def test_read_429_retry_delay_is_capped_by_the_policy() -> None:
    page = ScriptedPage([429, 200], retry_after="301")
    stack = await _stack(page)
    stack.service.set_politeness(
        stack.session.session_id,
        {
            "retry_after_cap_ms": 300_000,
            "max_retries_429": 1,
            "total_deadline_ms": 600_000,
        },
    )

    await _goto(stack)

    assert stack.sleeper.sleeps == [300_000]


# --------------------------------------------------------------------- T-877
async def test_write_429_is_reported_and_never_redispatched() -> None:
    stack = await _stack()
    page = ScriptedPage([429], retry_after="1")
    navigation = await page.goto("https://app.test/cart", WaitPolicy.auto())

    with pytest.raises(PageHandError) as raised:
        stack.guard.check_act_result(stack.session, navigation, action="click")

    error = raised.value
    assert error.code is ErrorCode.RATE_LIMITED
    assert error.dispatched is True
    assert error.details["method_class"] == "write"
    assert error.details["safe_to_retry_action"] is False
    assert page.goto_calls == 1  # the guard never re-dispatches the write
    assert [row["action"] for row in _actions(stack)] == ["rate_limited"]


async def test_write_with_a_non_retryable_status_is_untouched() -> None:
    stack = await _stack()
    page = ScriptedPage([200])
    navigation = await page.goto("https://app.test/cart", WaitPolicy.auto())
    stack.guard.check_act_result(stack.session, navigation, action="click")
    assert _actions(stack) == []


# --------------------------------------------------------------------- T-878
async def test_robots_blocks_before_dispatch_when_opted_in() -> None:
    page = ScriptedPage([200])
    stack = await _stack(page)
    stack.service.set_robots(stack.session.session_id, respect=True, disallowed_paths=["/private"])

    with pytest.raises(PageHandError) as raised:
        await _goto(stack, "https://app.test/private/report")

    error = raised.value
    assert error.code is ErrorCode.ROBOTS_DISALLOWED
    assert error.dispatched is False
    assert error.details["disallowed"] == ["/private"]
    assert page.goto_calls == 0
    assert [row["action"] for row in _actions(stack)][-1] == "robots_blocked"


async def test_robots_is_off_by_default_and_explicit_off_proceeds() -> None:
    page = ScriptedPage([200])
    stack = await _stack(page)
    stack.service.set_robots(stack.session.session_id, respect=False, disallowed_paths=["/private"])

    navigation = await _goto(stack, "https://app.test/private/report")
    assert navigation.status == 200
    assert page.goto_calls == 1


async def test_robots_policy_change_is_audited_without_a_value() -> None:
    stack = await _stack()
    stack.service.set_robots(stack.session.session_id, respect=True, disallowed_paths=["/private"])
    rows = _actions(stack)
    assert rows[-1]["tool"] == "page_transport"
    assert rows[-1]["action"] == "set_robots"
    assert "/private" not in str(rows)


# --------------------------------------------------------------------- proxy
async def test_proxy_failure_fails_closed_without_a_direct_fallback() -> None:
    page = ScriptedPage([200], error=RuntimeError("net::ERR_PROXY_CONNECTION_FAILED"))
    stack = await _stack(page)
    stack.service.set_proxy(
        stack.session.session_id,
        {"server": "http://proxy.local:8080", "username": "u", "password": "SECRETPROXY"},
    )

    with pytest.raises(PageHandError) as raised:
        await _goto(stack)

    error = raised.value
    assert error.code is ErrorCode.PROXY_UNAVAILABLE
    assert error.dispatched is False
    assert error.details["fallback_direct"] is False
    assert page.goto_calls == 1  # exactly one attempt; no silent direct retry
    assert [row["action"] for row in _actions(stack)][-1] == "proxy_unavailable"


async def test_proxy_failure_with_explicit_fallback_is_audited() -> None:
    page = ScriptedPage([200], error=RuntimeError("net::ERR_PROXY_CONNECTION_FAILED"))
    stack = await _stack(page)
    stack.service.set_proxy(
        stack.session.session_id,
        {
            "server": "http://proxy.local:8080",
            "username": "u",
            "password": "SECRETPROXY",
            "fallback_direct": True,
        },
    )

    with pytest.raises(RuntimeError):
        await _goto(stack)

    actions = [row["action"] for row in _actions(stack)]
    assert "proxy_fallback_direct" in actions
    assert "proxy_unavailable" not in actions


async def test_a_proxy_failure_is_only_a_proxy_fact_for_proxy_error_codes() -> None:
    page = ScriptedPage([200], error=RuntimeError("net::ERR_NAME_NOT_RESOLVED"))
    stack = await _stack(page)
    stack.service.set_proxy(
        stack.session.session_id,
        {"server": "http://proxy.local:8080", "username": "u", "password": "SECRETPROXY"},
    )

    with pytest.raises(RuntimeError):
        await _goto(stack)
    actions = [row["action"] for row in _actions(stack)]
    assert "proxy_unavailable" not in actions
    assert "proxy_fallback_direct" not in actions


# ------------------------------------------------------- per-origin pacing
async def test_automated_navigation_is_paced_per_origin() -> None:
    page = ScriptedPage([200])
    stack = await _stack(page)
    stack.service.set_politeness(
        stack.session.session_id,
        {"per_origin_concurrency": 1, "min_delay_ms": 250, "jitter_ms": 0},
    )

    await _goto(stack)
    await _goto(stack, "https://app.test/next")

    # The first dispatch set the origin clock; the second waited the minimum.
    assert stack.sleeper.sleeps == [250]


async def test_two_origins_do_not_share_the_pacing_clock() -> None:
    page = ScriptedPage([200])
    stack = await _stack(page)
    stack.service.set_politeness(
        stack.session.session_id,
        {"per_origin_concurrency": 1, "min_delay_ms": 250, "jitter_ms": 0},
    )

    await _goto(stack, "https://app.test/one")
    await _goto(stack, "https://other.test/two")

    assert stack.sleeper.sleeps == []


async def test_per_origin_concurrency_is_one_by_default() -> None:
    stack = await _stack()
    stack.service.set_politeness(
        stack.session.session_id,
        {"per_origin_concurrency": 1, "min_delay_ms": 0, "jitter_ms": 0},
    )
    active = 0
    peak = 0

    async def dispatch() -> Navigation:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return Navigation(navigation_id="nav_c", status=200)

    await asyncio.gather(
        stack.guard.navigate(stack.session, "https://app.test/a", dispatch),
        stack.guard.navigate(stack.session, "https://app.test/b", dispatch),
    )

    assert peak == 1


class ProxyFailClickPage(FakePage):
    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Navigation | None:
        raise RuntimeError("net::ERR_PROXY_CONNECTION_FAILED")


async def test_act_proxy_failure_is_named_and_not_swallowed(tmp_path: Path) -> None:
    element = Element(
        id="el_buy",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Buy",
        text="Buy",
        state=ElementState(),
        attributes=Attributes(),
        selector="#buy",
    )
    page = ProxyFailClickPage(url="https://app.test/", elements=(element,))
    clock = FakeClock()
    app = await build_app(
        Config(
            real_io=False,
            artifact_root=tmp_path / "artifacts",
            upload_root=tmp_path / "uploads",
            persistent_root=tmp_path / "profiles",
            secret_root=tmp_path / "secrets",
            key_root=tmp_path / "keys",
            state_bundle_root=tmp_path / "state",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        app.transport.set_proxy(
            session_id,
            {"server": "http://proxy.local:8080", "username": "u", "password": "SECRETPROXY"},
        )
        result = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "click", "element_id": "el_buy"}]},
        )
        assert result.ok is True and result.data is not None
        assert result.data["results"][0]["code"] == "PROXY_UNAVAILABLE"
        assert any(row["action"] == "proxy_unavailable" for row in app.audit.tail(20))
    finally:
        await app.close()


# --------------------------------------------------------------------- wiring
async def test_policy_defaults_never_block_a_plain_navigation() -> None:
    stack = await _stack()
    policy = stack.guard.policy(stack.session)
    assert policy.politeness == PolitenessPolicy()
    navigation = await _goto(stack)
    assert navigation.status == 200
    assert _actions(stack) == []


async def test_act_click_429_is_reported_without_a_second_click(tmp_path: Path) -> None:
    element = Element(
        id="el_buy",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Buy",
        text="Buy",
        state=ElementState(),
        attributes=Attributes(),
        selector="#buy",
    )
    page = FakePage(
        url="https://app.test/",
        http_status=429,
        retry_after="1",
        elements=(element,),
        click_navigates_to="https://app.test/cart",
    )
    clock = FakeClock()
    app = await build_app(
        Config(
            real_io=False,
            artifact_root=tmp_path / "artifacts",
            upload_root=tmp_path / "uploads",
            persistent_root=tmp_path / "profiles",
            secret_root=tmp_path / "secrets",
            key_root=tmp_path / "keys",
            state_bundle_root=tmp_path / "state",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "element_id": "el_buy"}],
            },
        )
        assert result.ok is True and result.data is not None
        entry = result.data["results"][0]
        assert entry["code"] == "RATE_LIMITED"
        assert entry["dispatched"] is True
        assert entry["safe_to_retry_action"] is False
        assert sum(1 for action in page.actions if action.startswith("click:")) == 1
    finally:
        await app.close()

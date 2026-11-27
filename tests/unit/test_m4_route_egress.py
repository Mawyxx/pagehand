"""M4-FINAL — redirect DNS SSRF, apply-time revalidation and session release.

T-895 proved only a literal-IP check. A rule like ``to=http://evil.test/`` passed
validation and then answered the browser with a ``Location`` header whose host
could resolve to ``169.254.169.254``. These tests prove the add-time and
apply-time guard resolves the host through the one egress owner, refuses an
unallowlisted cross-origin target, and drops session/tab rules on close while a
profile rule survives. No real DNS: the resolver is a declared port.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from pagehand.adapters.memory.routes import InMemoryRouteStore
from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.adapters.playwright.route_bridge import PlaywrightRouteBridge
from pagehand.application.audit import AuditLog
from pagehand.application.egress import EgressGuard
from pagehand.application.events import EventService
from pagehand.application.network_ingest import NetworkIngest
from pagehand.application.route_egress import RouteTargetGuard
from pagehand.application.routes import RouteService
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.route import RouteRequest, matches
from pagehand.domain.route_parse import build_rule
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.network import InMemoryNetworkRecorder

PUBLIC = ("93.184.216.34",)


class Resolver:
    def __init__(self, mapping: dict[str, tuple[str, ...]] | None = None) -> None:
        self.mapping = dict(mapping or {})
        self.calls: list[str] = []

    async def resolve(self, host: str) -> tuple[str, ...]:
        self.calls.append(host)
        return self.mapping.get(host, PUBLIC)


@dataclass
class Stack:
    session: Session
    sessions: SessionRegistry
    store: InMemoryRouteStore
    service: RouteService
    guard: RouteTargetGuard
    audit: AuditLog
    resolver: Resolver


async def _stack(
    *,
    allowed_origins: tuple[str, ...] = (),
    mapping: dict[str, tuple[str, ...]] | None = None,
    allow_private: bool = False,
) -> Stack:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    audit = AuditLog()
    resolver = Resolver(mapping)
    egress = EgressGuard(resolver, audit=audit, allow_private=allow_private)
    guard = RouteTargetGuard(egress, allowed_origins=allowed_origins)
    store = InMemoryRouteStore()
    service = RouteService(
        store,
        sessions,
        audit=audit,
        allowed_origins=allowed_origins,
        targets=guard,
    )
    return Stack(session, sessions, store, service, guard, audit, resolver)


def _raise(error: pytest.ExceptionInfo[PageHandError]) -> PageHandError:
    return error.value


# --------------------------------------------------------------------- T-895
async def test_redirect_hostname_resolving_to_metadata_is_blocked_at_add() -> None:
    stack = await _stack(
        allowed_origins=("http://evil.test",),
        mapping={"evil.test": ("169.254.169.254",)},
    )

    with pytest.raises(PageHandError) as caught:
        await stack.service.add(
            stack.session.session_id,
            {"id": "r1", "mode": "redirect", "to": "http://evil.test/latest/meta-data"},
        )

    error = _raise(caught)
    assert error.code is ErrorCode.POLICY_BLOCKED
    assert error.details["reason"] == "metadata"
    assert error.details["host"] == "evil.test"
    assert stack.resolver.calls == ["evil.test"]
    assert (await stack.service.list(stack.session.session_id))["rules"] == []
    rows = [row for row in stack.audit.tail(20) if row["action"] == "egress_block"]
    assert len(rows) == 1
    assert rows[0]["mode"] == "POLICY_BLOCKED"
    assert rows[0]["target_id"].startswith("o_")


async def test_redirect_hostname_resolving_to_private_is_blocked_at_add() -> None:
    stack = await _stack(
        allowed_origins=("https://internal.test",),
        mapping={"internal.test": ("10.0.0.7",)},
    )

    with pytest.raises(PageHandError) as caught:
        await stack.service.add(
            stack.session.session_id,
            {"id": "r1", "mode": "redirect", "to": "https://internal.test/admin"},
        )

    assert _raise(caught).details["reason"] == "private"


async def test_redirect_rebinding_is_checked_on_every_resolved_address() -> None:
    stack = await _stack(
        allowed_origins=("https://mixed.test",),
        mapping={"mixed.test": ("93.184.216.34", "192.168.1.9")},
    )

    with pytest.raises(PageHandError) as caught:
        await stack.service.add(
            stack.session.session_id,
            {"id": "r1", "mode": "redirect", "to": "https://mixed.test/x"},
        )

    assert _raise(caught).details["reason"] == "private"


async def test_absolute_redirect_requires_an_allowlisted_origin() -> None:
    stack = await _stack(mapping={"public.test": PUBLIC})

    with pytest.raises(PageHandError) as caught:
        await stack.service.add(
            stack.session.session_id,
            {"id": "r1", "mode": "redirect", "to": "https://public.test/next"},
        )

    error = _raise(caught)
    assert error.code is ErrorCode.ORIGIN_NOT_ALLOWED
    assert error.details["allowed"] == []
    # The origin decision happens before any DNS lookup can be abused.
    assert stack.resolver.calls == []


async def test_allowlisted_public_redirect_is_accepted_and_resolved() -> None:
    stack = await _stack(
        allowed_origins=("https://public.test",),
        mapping={"public.test": PUBLIC},
    )

    accepted = await stack.service.add(
        stack.session.session_id,
        {"id": "r1", "mode": "redirect", "to": "https://public.test/next"},
    )

    assert accepted["to"] == "https://public.test/next"
    assert stack.resolver.calls == ["public.test"]


async def test_relative_redirect_needs_no_dns_proof() -> None:
    stack = await _stack()

    accepted = await stack.service.add(
        stack.session.session_id,
        {"id": "r1", "mode": "redirect", "to": "/next", "match": {"url_glob": "*/old"}},
    )

    assert accepted["to"] == "/next"
    assert stack.resolver.calls == []


async def test_explicit_private_opt_in_allows_and_audits() -> None:
    stack = await _stack(
        allowed_origins=("http://internal.test",),
        mapping={"internal.test": ("169.254.169.254",)},
        allow_private=True,
    )

    accepted = await stack.service.add(
        stack.session.session_id,
        {"id": "r1", "mode": "redirect", "to": "http://internal.test/meta"},
    )

    assert accepted["accepted"] is True
    actions = [row["action"] for row in stack.audit.tail(20)]
    assert "egress_allow_private" in actions


# ------------------------------------------------------------ apply-time guard
@dataclass
class FakeRequest:
    url: str
    method: str = "GET"
    resource_type: str = "xhr"
    headers: dict[str, str] = field(default_factory=lambda: {"X-Trace": "1"})
    frame: Any = None
    post_data_buffer: bytes | None = None


@dataclass
class FakeRoute:
    request: FakeRequest
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    async def continue_(self, **kwargs: object) -> None:
        self.calls.append(("continue", dict(kwargs)))

    async def abort(self, reason: str) -> None:
        self.calls.append(("abort", {"reason": reason}))

    async def fulfill(self, **kwargs: object) -> None:
        self.calls.append(("fulfill", dict(kwargs)))


class FakeContext:
    def __init__(self) -> None:
        self.routes: list[tuple[str, Any]] = []

    async def route(self, pattern: str, handler: Any) -> None:
        self.routes.append((pattern, handler))

    async def unroute(self, pattern: str, handler: Any) -> None:
        return None


async def _bridge_stack(
    stack: Stack,
) -> tuple[PlaywrightRouteBridge, InMemoryNetworkRecorder, AuditLog]:
    clock = FakeClock()
    recorder = InMemoryNetworkRecorder(clock=clock, bounds=NetworkBounds())
    events = EventService(clock)
    ingest = NetworkIngest(recorder, stack.sessions, events, InMemoryStreamStore())
    audit = AuditLog()

    async def check_target(target: str, current_url: str | None) -> None:
        await stack.guard.check(target, current_url=current_url, action="route_apply")

    def note_block(origin: str, code: str) -> None:
        from pagehand.application.audit import AuditRecord

        audit.record(
            AuditRecord(
                seq=0,
                tool="page_route",
                action="egress_block",
                session_id=stack.session.session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result="blocked",
                target_id=origin,
                mode=code,
                scope="redirect",
            )
        )

    bridge = PlaywrightRouteBridge(
        stack.service,
        ingest,
        stack.session,
        lambda request: "req_apply",
        sleeper=FakeSleeper(clock),
        bounds=NetworkBounds(),
        allowed_origins=stack.guard.allowed_origins,
        target_check=check_target,
        on_blocked=note_block,
    )
    return bridge, recorder, audit


async def _hit(bridge: PlaywrightRouteBridge, request: FakeRequest) -> FakeRoute:
    context = FakeContext()
    await bridge.attach(SimpleNamespace(context=context))
    route = FakeRoute(request)
    await context.routes[0][1](route)
    return route


async def test_apply_time_dns_change_aborts_before_the_location_header() -> None:
    stack = await _stack(
        allowed_origins=("https://public.test",),
        mapping={"public.test": PUBLIC},
    )
    await stack.service.add(
        stack.session.session_id,
        {"id": "r1", "mode": "redirect", "to": "https://public.test/next"},
    )
    # DNS now points at the metadata service (rebinding after the add).
    stack.resolver.mapping["public.test"] = ("169.254.169.254",)
    bridge, _, audit = await _bridge_stack(stack)

    route = await _hit(bridge, FakeRequest("https://app.test/old"))

    assert route.calls == [("abort", {"reason": "blockedbyclient"})]
    assert bridge.failures == 1
    rows = [row for row in audit.tail(20) if row["action"] == "egress_block"]
    assert len(rows) == 1
    assert rows[0]["mode"] == "POLICY_BLOCKED"
    assert "169.254" not in str(rows)


async def test_apply_time_cross_origin_redirect_without_allowlist_aborts() -> None:
    stack = await _stack(mapping={"evil.test": PUBLIC})

    class ForgedRoutes:
        def select(
            self, session_id: str, request: object, *, tab_id: str | None = None
        ) -> dict[str, object]:
            return {"mode": "redirect", "rule_id": "r_forged", "to": "https://evil.test/x"}

    clock = FakeClock()
    recorder = InMemoryNetworkRecorder(clock=clock, bounds=NetworkBounds())
    ingest = NetworkIngest(recorder, stack.sessions, EventService(clock), InMemoryStreamStore())

    async def check_target(target: str, current_url: str | None) -> None:
        await stack.guard.check(target, current_url=current_url, action="route_apply")

    bridge = PlaywrightRouteBridge(
        ForgedRoutes(),  # type: ignore[arg-type]
        ingest,
        stack.session,
        lambda request: "req_forged",
        sleeper=FakeSleeper(clock),
        target_check=check_target,
    )

    route = await _hit(bridge, FakeRequest("https://app.test/old"))

    assert route.calls == [("abort", {"reason": "blockedbyclient"})]


# ---------------------------------------------------------------- route release
async def test_release_drops_session_rules_and_preserves_profile_rules() -> None:
    stack = await _stack()
    await stack.service.add(
        stack.session.session_id,
        {"id": "r_tab", "mode": "block", "match": {"url_glob": "*/tab"}},
    )
    await stack.service.add(
        stack.session.session_id,
        {"id": "r_session", "mode": "block", "scope": "session", "match": {"url_glob": "*/s"}},
    )
    await stack.service.add(
        stack.session.session_id,
        {
            "id": "r_profile",
            "mode": "block",
            "scope": "profile",
            "persist": True,
            "match": {"url_glob": "*/p"},
        },
    )

    stack.service.release_session(stack.session.session_id)

    listed = await stack.service.list(stack.session.session_id)
    assert [rule["id"] for rule in listed["rules"]] == ["r_profile"]
    rows = [row for row in stack.audit.tail(20) if row["action"] == "release"]
    assert len(rows) == 1
    assert rows[0]["count"] == 2
    # Idempotent: a second close has nothing left to drop and adds no row.
    stack.service.release_session(stack.session.session_id)
    assert len([row for row in stack.audit.tail(20) if row["action"] == "release"]) == 1


async def test_release_is_wired_into_the_session_close_hook() -> None:
    stack = await _stack()
    await stack.service.add(
        stack.session.session_id,
        {"id": "r_tab", "mode": "block", "match": {"url_glob": "*/tab"}},
    )
    stack.sessions.add_close_hook(stack.service.release_session)

    await stack.sessions.close(stack.session.session_id)

    assert (
        stack.store.active(
            session_id=stack.session.session_id,
            tab_id=stack.session.tab_id,
            profile_id=stack.session.profile_id,
        )
        == ()
    )
    assert [row["action"] for row in stack.audit.tail(20)].count("release") == 1


# ------------------------------------------------------------- regex compile
def test_route_regex_is_compiled_once_per_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    import pagehand.domain.regex as regex_module

    calls = {"count": 0}
    original = regex_module.SafeRegex.__init__

    def counted(self: object, pattern: str, *, group: int = 0) -> None:
        calls["count"] += 1
        original(self, pattern, group=group)  # type: ignore[arg-type]

    monkeypatch.setattr(regex_module.SafeRegex, "__init__", counted)
    rule = build_rule({"id": "r1", "mode": "block", "match": {"url_regex": r"/api/\d+"}})
    assert calls["count"] == 1
    for _ in range(5):
        assert matches(rule, RouteRequest("https://app.test/api/42"))
    assert calls["count"] == 1


def test_route_regex_still_matches_and_rejects_the_same_way() -> None:
    rule = build_rule({"id": "r1", "mode": "block", "match": {"url_regex": r"/api/\d+"}})
    assert matches(rule, RouteRequest("https://app.test/api/42"))
    assert not matches(rule, RouteRequest("https://app.test/api/abc"))

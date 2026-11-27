"""M4 route rules — locked slice T-834…T-851.

Each test maps to a frozen entry in ``design/TDD-LOCK-M4.md`` section B. The
locked T-840 example lists equal-priority ties in an order that contradicts its
own ``fails_first`` ("last-added wins" is a failure) and ARCH-M4 §5/§19
(``stable sort (-priority, insertion)``); these tests assert the documented
stable-insertion property, which is the accepted decision.
"""

from __future__ import annotations

import asyncio
import os
import subprocess

import pytest

from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.adapters.memory.routes import InMemoryRouteStore
from pagehand.application.audit import AuditLog
from pagehand.application.network import NetworkService
from pagehand.application.routes import RouteService
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.route import (
    RouteRequest,
    RouteRule,
    matches,
    rank,
    select,
)
from pagehand.domain.route_parse import build_rule
from pagehand.domain.route_policy import validate_target
from pagehand.domain.route_validate import validate_rule
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.network import allocate, make_record


async def _stack(
    *,
    rule_limit: int = 100,
    allowed_origins: tuple[str, ...] = (),
) -> tuple[Session, SessionRegistry, InMemoryRouteStore, RouteService, AuditLog]:
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    store = InMemoryRouteStore(rule_limit=rule_limit)
    audit = AuditLog()
    return (
        session,
        sessions,
        store,
        RouteService(store, sessions, audit=audit, allowed_origins=allowed_origins),
        audit,
    )


def _raise(error: pytest.ExceptionInfo[PageHandError]) -> PageHandError:
    return error.value


def _append(
    recorder: InMemoryNetworkRecorder,
    session: Session,
    request_id: str,
) -> None:
    record = make_record(request_id, tab_id=session.tab_id)
    recorder.record(session.session_id, record, seq=allocate(session))


# --------------------------------------------------------------------------- T-834
async def test_t834_default_allow_and_explicit_allow() -> None:
    session, _, _, service, _ = await _stack()
    request = RouteRequest("https://app.test/api/items")
    assert service.select(session.session_id, request) == {"mode": "allow", "rule_id": None}

    accepted = await service.add(
        session.session_id,
        {"id": "r1", "mode": "allow", "match": {"url_glob": "*/api/items"}},
    )
    winner = service.select(session.session_id, request)
    assert winner["rule_id"] == "r1"
    assert winner["mode"] == "allow"
    assert accepted["accepted"] is True
    assert (
        service.select(session.session_id, RouteRequest("https://app.test/other"))["rule_id"]
        is None
    )


# --------------------------------------------------------------------------- T-835
async def test_t835_block_wins_and_names_the_rule() -> None:
    session, _, _, service, _ = await _stack()
    await service.add(
        session.session_id,
        {"id": "r1", "mode": "block", "match": {"url_glob": "*/analytics.js"}},
    )
    blocked = service.select(session.session_id, RouteRequest("https://app.test/analytics.js"))
    assert blocked["mode"] == "block"
    assert blocked["rule_id"] == "r1"
    allowed = service.select(session.session_id, RouteRequest("https://app.test/app.js"))
    assert allowed["mode"] == "allow" and allowed["rule_id"] is None


# --------------------------------------------------------------------------- T-836
async def test_t836_fulfill_returns_declared_status_headers_and_body() -> None:
    session, _, _, service, _ = await _stack()
    body = '{"variant":"A"}'
    await service.add(
        session.session_id,
        {
            "id": "r1",
            "mode": "fulfill",
            "match": {"url_glob": "/api/experiments"},
            "status": 200,
            "headers": {"content-type": "application/json"},
            "body": body,
        },
    )
    winner = service.select(session.session_id, RouteRequest("https://app.test/api/experiments"))
    assert winner["mode"] == "fulfill"
    assert winner["status"] == 200
    assert winner["headers"] == {"content-type": "application/json"}
    assert winner["body"] == body


# --------------------------------------------------------------------------- T-837
async def test_t837_redirect_reports_the_rewritten_target() -> None:
    session, _, _, service, _ = await _stack()
    await service.add(
        session.session_id,
        {"id": "r1", "mode": "redirect", "to": "/new", "match": {"url_glob": "/old"}},
    )
    winner = service.select(session.session_id, RouteRequest("https://app.test/old"))
    assert winner["mode"] == "redirect"
    assert winner["to"] == "/new"


# --------------------------------------------------------------------------- T-838
async def test_t838_header_rules_are_origin_scoped_and_credential_headers_fail() -> None:
    session, _, _, service, audit = await _stack()
    await service.add(
        session.session_id,
        {
            "id": "r1",
            "mode": "header",
            "match": {"url_glob": "https://a.test/*"},
            "headers": {"X-Flag": "1"},
        },
    )
    on_a = service.select(session.session_id, RouteRequest("https://a.test/page"))
    on_b = service.select(session.session_id, RouteRequest("https://b.test/page"))
    assert on_a["headers"] == {"X-Flag": "1"}
    assert on_b == {"mode": "allow", "rule_id": None}

    for header in ("Authorization", "Cookie", "Proxy-Authorization"):
        with pytest.raises(PageHandError) as caught:
            await service.add(
                session.session_id,
                {
                    "id": f"bad-{header}",
                    "mode": "header",
                    "match": {"url_glob": "https://a.test/*"},
                    "headers": {header: "secret"},
                },
            )
        assert _raise(caught).code is ErrorCode.ROUTE_HEADER_FORBIDDEN
    assert len((await service.list(session.session_id))["rules"]) == 1
    assert "secret" not in str(audit.tail())


async def test_t838_header_rule_without_a_url_matcher_is_rejected() -> None:
    session, _, _, service, _ = await _stack()
    with pytest.raises(PageHandError) as caught:
        await service.add(
            session.session_id,
            {"id": "r1", "mode": "header", "headers": {"X-Flag": "1"}},
        )
    assert _raise(caught).code is ErrorCode.SCHEMA_INVALID
    assert (await service.list(session.session_id))["rules"] == []


# --------------------------------------------------------------------------- T-839
async def test_t839_delay_is_capped_at_five_seconds() -> None:
    session, _, _, service, _ = await _stack()
    for index, (delay, url) in enumerate(
        ((0, "https://app.test/zero"), (500, "https://app.test/five"))
    ):
        await service.add(
            session.session_id,
            {
                "id": f"r{index}",
                "mode": "delay",
                "delay_ms": delay,
                "match": {"url_glob": url},
            },
        )
        winner = service.select(session.session_id, RouteRequest(url))
        assert winner["delay_ms"] == delay
    with pytest.raises(PageHandError) as caught:
        await service.add(
            session.session_id,
            {"id": "r3", "mode": "delay", "delay_ms": 5001},
        )
    error = _raise(caught)
    assert error.code is ErrorCode.LIMIT_EXCEEDED
    assert error.details["max"] == 5000


# --------------------------------------------------------------------------- T-840
def test_t840_precedence_is_priority_then_insertion_order() -> None:
    r1 = build_rule({"id": "r1", "priority": 10, "mode": "block"})
    r2 = build_rule({"id": "r2", "priority": 20, "mode": "fulfill", "status": 200})
    r3 = build_rule({"id": "r3", "priority": 20, "mode": "allow"})
    assert [rule.id for rule in rank([r3, r1, r2])] == ["r3", "r2", "r1"]
    assert [rule.id for rule in rank([r2, r1, r3])] == ["r2", "r3", "r1"]
    request = RouteRequest("https://app.test/anything")
    assert select([r3, r1, r2], request) is r3
    assert select([r2, r1, r3], request) is r2


# --------------------------------------------------------------------------- T-841
def test_t841_match_is_and_across_fields_and_or_inside_a_list() -> None:
    rule = build_rule(
        {
            "id": "r1",
            "mode": "block",
            "match": {
                "url_glob": "/api/*",
                "method": ["GET", "POST"],
                "resource_type": ["xhr", "fetch"],
                "frame_id": "f_2",
            },
        }
    )
    assert matches(rule, RouteRequest("https://app.test/api/items", "GET", "xhr", "f_2"))
    assert matches(rule, RouteRequest("https://app.test/api/items?q=1", "POST", "fetch", "f_2"))
    assert not matches(rule, RouteRequest("https://app.test/api/items", "GET", "document", "f_2"))
    assert not matches(rule, RouteRequest("https://app.test/api/items", "GET", "stylesheet", "f_2"))
    assert not matches(rule, RouteRequest("https://app.test/api/items", "GET", "xhr", "f_1"))
    assert not matches(rule, RouteRequest("https://app.test/api/items", "PUT", "xhr", "f_2"))
    assert not matches(rule, RouteRequest("https://app.test/other", "GET", "xhr", "f_2"))


# --------------------------------------------------------------------------- T-842
async def test_t842_scopes_isolate_and_profile_rules_survive_a_new_session() -> None:
    session, sessions, _, service, _ = await _stack()
    await service.add(
        session.session_id,
        {"id": "tab", "mode": "block", "match": {"url_glob": "*/tab.js"}},
        scope="tab",
        tab_id="t_1",
    )
    await service.add(
        session.session_id,
        {"id": "sess", "mode": "block", "match": {"url_glob": "*/session.js"}},
        scope="session",
    )
    profile = await service.add(
        session.session_id,
        {"id": "prof", "mode": "block", "match": {"url_glob": "*/profile.js"}},
        scope="profile",
        persist=True,
    )
    assert profile["persist"] is True

    tab_request = RouteRequest("https://app.test/tab.js")
    assert service.select(session.session_id, tab_request, tab_id="t_1")["rule_id"] == "tab"
    assert service.select(session.session_id, tab_request, tab_id="t_2")["rule_id"] is None
    session_request = RouteRequest("https://app.test/session.js")
    for tab in ("t_1", "t_2"):
        assert service.select(session.session_id, session_request, tab_id=tab)["rule_id"] == "sess"
    profile_request = RouteRequest("https://app.test/profile.js")
    assert service.select(session.session_id, profile_request, tab_id="t_2")["rule_id"] == "prof"

    await sessions.close(session.session_id)
    reopened = await sessions.open(profile_id="default")
    assert reopened.session_id != session.session_id
    assert service.select(reopened.session_id, profile_request)["rule_id"] == "prof"


# --------------------------------------------------------------------------- T-843
async def test_t843_profile_requires_persist_and_unknown_scopes_fail() -> None:
    session, _, _, service, _ = await _stack()
    rule = {"id": "r1", "mode": "block"}
    with pytest.raises(PageHandError) as profile:
        await service.add(session.session_id, rule, scope="profile")
    assert _raise(profile).code is ErrorCode.ROUTE_SCOPE_INVALID
    assert _raise(profile).details["persist_required"] is True

    with pytest.raises(PageHandError) as global_scope:
        await service.add(session.session_id, rule, scope="global")
    assert _raise(global_scope).code is ErrorCode.ROUTE_SCOPE_INVALID

    with pytest.raises(PageHandError) as tab_persist:
        await service.add(session.session_id, rule, scope="tab", persist=True)
    assert _raise(tab_persist).code is ErrorCode.ROUTE_SCOPE_INVALID
    assert (await service.list(session.session_id))["rules"] == []


# --------------------------------------------------------------------------- T-844
async def test_t844_rule_count_is_bounded_per_scope() -> None:
    session, _, _, service, _ = await _stack(rule_limit=100)
    for index in range(100):
        await service.add(
            session.session_id,
            {"id": f"r{index:03d}", "mode": "block", "match": {"url_glob": f"*/{index}"}},
        )
    with pytest.raises(PageHandError) as caught:
        await service.add(session.session_id, {"id": "r100", "mode": "block"})
    assert _raise(caught).code is ErrorCode.LIMIT_EXCEEDED
    assert _raise(caught).details["max"] == 100

    capped, _, _, capped_service, _ = await _stack(rule_limit=500)
    for index in range(500):
        await capped_service.add(
            capped.session_id,
            {"id": f"c{index:03d}", "mode": "block"},
        )
    with pytest.raises(PageHandError) as caught_cap:
        await capped_service.add(capped.session_id, {"id": "c500", "mode": "block"})
    assert _raise(caught_cap).code is ErrorCode.LIMIT_EXCEEDED
    assert _raise(caught_cap).details["max"] == 500


def test_t844_regex_length_is_bounded() -> None:
    for pattern in ("a" * 513, "a" * 2049):
        with pytest.raises(PageHandError) as caught:
            build_rule(
                {
                    "id": "r1",
                    "mode": "block",
                    "match": {"url_regex": pattern},
                }
            )
        assert _raise(caught).code is ErrorCode.LIMIT_EXCEEDED
        assert _raise(caught).details["max"] == 512


def test_t844_rule_limit_outside_the_cap_is_rejected() -> None:
    for limit in (0, 501):
        with pytest.raises(PageHandError) as caught:
            InMemoryRouteStore(rule_limit=limit)
        assert _raise(caught).code is ErrorCode.LIMIT_EXCEEDED


# --------------------------------------------------------------------------- T-845
async def test_t845_remove_and_clear_resolve_ids_and_scopes() -> None:
    session, _, _, service, _ = await _stack()
    await service.add(
        session.session_id,
        {"id": "r1", "mode": "block"},
        scope="session",
    )
    await service.add(
        session.session_id,
        {"id": "r2", "mode": "block"},
        scope="tab",
        tab_id="t_1",
    )
    with pytest.raises(PageHandError) as duplicate:
        await service.add(session.session_id, {"id": "r1", "mode": "allow"})
    assert _raise(duplicate).code is ErrorCode.ROUTE_DUPLICATE

    with pytest.raises(PageHandError) as missing:
        await service.remove(session.session_id, "missing")
    assert _raise(missing).code is ErrorCode.ROUTE_NOT_FOUND

    removed = await service.remove(session.session_id, "all", scope="tab", tab_id="t_1")
    assert removed["removed"] == 1
    listed = await service.list(session.session_id, tab_id="t_1")
    assert [rule["id"] for rule in listed["rules"]] == ["r1"]

    cleared = await service.clear(session.session_id, scope="session", tab_id="t_1")
    assert cleared["cleared"] == 1
    assert (await service.list(session.session_id))["rules"] == []


async def test_t845_remove_all_requires_an_explicit_scope() -> None:
    session, _, _, service, _ = await _stack()
    with pytest.raises(PageHandError) as caught:
        await service.remove(session.session_id, "all")
    assert _raise(caught).code is ErrorCode.SCHEMA_INVALID


# --------------------------------------------------------------------------- T-846
def test_t846_rule_payloads_are_literal_and_never_executed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("route rules must never execute a payload")

    monkeypatch.setattr(os, "system", boom)
    monkeypatch.setattr(subprocess, "run", boom)
    rule = build_rule(
        {
            "id": "r1",
            "mode": "fulfill",
            "match": {"url_glob": "`id`"},
            "body": "$(touch pwned)",
        }
    )
    assert rule.body == "$(touch pwned)"
    assert rule.match.url_glob == "`id`"
    assert matches(rule, RouteRequest("`id`"))
    with pytest.raises(PageHandError) as caught:
        build_rule({"id": "r2", "mode": "redirect", "to": "javascript:alert(1)"})
    assert _raise(caught).code is ErrorCode.POLICY_BLOCKED


# --------------------------------------------------------------------------- T-847
async def test_t847_redirect_outside_the_origin_allowlist_is_refused() -> None:
    session, _, _, service, _ = await _stack(allowed_origins=("https://app.example",))
    with pytest.raises(PageHandError) as caught:
        await service.add(
            session.session_id,
            {"id": "evil", "mode": "redirect", "to": "https://evil.example/"},
        )
    error = _raise(caught)
    assert error.code is ErrorCode.ORIGIN_NOT_ALLOWED
    assert error.details["allowed"] == ["https://app.example"]
    accepted = await service.add(
        session.session_id,
        {"id": "ok", "mode": "redirect", "to": "https://app.example/new"},
    )
    assert accepted["to"] == "https://app.example/new"
    relative = await service.add(
        session.session_id,
        {"id": "rel", "mode": "redirect", "to": "/new"},
    )
    assert relative["to"] == "/new"


# --------------------------------------------------------------------------- T-848
async def test_t848_redirect_cannot_target_private_or_metadata_addresses() -> None:
    session, _, _, service, _ = await _stack()
    targets = {
        "http://169.254.169.254/latest/meta-data": "metadata",
        "http://127.0.0.1:8080/": "loopback",
        "http://10.0.0.5/": "private",
        "http://localhost/": "hostname",
    }
    for index, (target, reason) in enumerate(targets.items()):
        with pytest.raises(PageHandError) as caught:
            await service.add(
                session.session_id,
                {"id": f"r{index}", "mode": "redirect", "to": target},
            )
        error = _raise(caught)
        assert error.code is ErrorCode.POLICY_BLOCKED
        assert error.details["reason"] == reason
    assert (await service.list(session.session_id))["rules"] == []


# --------------------------------------------------------------------------- T-849
async def test_t849_audit_carries_ids_mode_and_scope_but_never_values() -> None:
    session, _, _, service, audit = await _stack()
    await service.add(
        session.session_id,
        {
            "id": "r1",
            "mode": "fulfill",
            "body": "SECRET123",
            "headers": {"x-secret": "SECRET123"},
        },
    )
    await service.remove(session.session_id, "r1")
    await service.add(session.session_id, {"id": "r2", "mode": "block"})
    await service.clear(session.session_id, scope="tab")

    rows = [row for row in audit.tail() if row["tool"] == "page_route"]
    assert {row["action"] for row in rows} == {"add", "remove", "clear"}
    added = [row for row in rows if row["action"] == "add"]
    assert {row["target_id"] for row in added} == {"r1", "r2"}
    assert {row["mode"] for row in added} == {"fulfill", "block"}
    assert {row["scope"] for row in added} == {"tab"}
    assert [row["count"] for row in rows if row["action"] == "clear"] == [1]
    assert "SECRET123" not in str(rows)


# --------------------------------------------------------------------------- T-850
async def test_t850_parallel_adds_respect_the_bound_and_lose_nothing() -> None:
    session, _, _, service, audit = await _stack(rule_limit=100)
    calls = [
        service.add(session.session_id, {"id": f"r{index:03d}", "mode": "block"})
        for index in range(120)
    ]
    results = await asyncio.gather(*calls, return_exceptions=True)
    accepted = [item for item in results if isinstance(item, dict)]
    rejected = [item for item in results if isinstance(item, PageHandError)]
    assert len(accepted) == 100
    assert len(rejected) == 20
    assert all(error.code is ErrorCode.LIMIT_EXCEEDED for error in rejected)

    listed = (await service.list(session.session_id, scope="tab"))["rules"]
    assert len(listed) == 100
    assert len({rule["id"] for rule in listed}) == 100
    assert len([row for row in audit.tail(200) if row["action"] == "add"]) == 100


# --------------------------------------------------------------------------- T-823
async def test_t823_clearing_records_does_not_clear_rules() -> None:
    session, sessions, _, service, _ = await _stack()
    recorder = InMemoryNetworkRecorder()
    network = NetworkService(recorder, sessions)
    _append(recorder, session, "req_1")
    _append(recorder, session, "req_2")
    await service.add(session.session_id, {"id": "r1", "mode": "block"})

    cleared = network.clear(session.session_id)
    assert cleared["cleared"] == 2
    assert network.list(session.session_id)["records"] == []
    assert [rule["id"] for rule in (await service.list(session.session_id))["rules"]] == ["r1"]


# --------------------------------------------------------------------------- T-851
async def test_t851_route_and_record_lifecycles_are_independent() -> None:
    session, sessions, _, service, _ = await _stack()
    recorder = InMemoryNetworkRecorder()
    network = NetworkService(recorder, sessions)
    _append(recorder, session, "req_1")
    _append(recorder, session, "req_2")
    await service.add(session.session_id, {"id": "r1", "mode": "block"})

    cleared = await service.clear(session.session_id, scope="tab")
    assert cleared["cleared"] == 1
    assert len(network.list(session.session_id)["records"]) == 2

    await service.add(session.session_id, {"id": "r2", "mode": "block"})
    network.clear(session.session_id)
    assert [rule["id"] for rule in (await service.list(session.session_id))["rules"]] == ["r2"]


# --------------------------------------------------------------- rule shape edges
@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"id": "r1", "mode": "block", "unknown": 1}, ErrorCode.SCHEMA_INVALID),
        ({"id": "r1", "mode": "block", "match": {"method": ["TRACE"]}}, ErrorCode.SCHEMA_INVALID),
        (
            {"id": "r1", "mode": "block", "match": {"resource_type": ["beacon"]}},
            ErrorCode.SCHEMA_INVALID,
        ),
        (
            {
                "id": "r1",
                "mode": "header",
                "match": {"url_glob": "*"},
                "headers": {"x": "a\r\nb"},
            },
            ErrorCode.SCHEMA_INVALID,
        ),
        ({"id": "r1", "mode": "redirect", "to": "//evil.example"}, ErrorCode.POLICY_BLOCKED),
        ({"id": "r1", "priority": 10_001, "mode": "block"}, ErrorCode.LIMIT_EXCEEDED),
        ({"id": "r1", "mode": "fulfill", "status": 700}, ErrorCode.SCHEMA_INVALID),
        ({"id": "r1", "mode": "block", "delay_ms": True}, ErrorCode.SCHEMA_INVALID),
        ({"id": "x" * 65, "mode": "block"}, ErrorCode.LIMIT_EXCEEDED),
        ({"id": "r1", "mode": "block", "body": "not-for-block"}, ErrorCode.SCHEMA_INVALID),
    ],
)
def test_route_rule_shape_fails_closed(payload: dict[str, object], code: ErrorCode) -> None:
    with pytest.raises(PageHandError) as caught:
        build_rule(payload)
    assert _raise(caught).code is code


def test_profile_rule_direct_construction_requires_persist() -> None:
    rule = RouteRule(id="r1", mode="block", scope="profile")
    with pytest.raises(PageHandError) as caught:
        build_rule(rule.to_dict())
    assert _raise(caught).code is ErrorCode.ROUTE_SCOPE_INVALID


async def test_clear_rejects_an_unknown_scope() -> None:
    session, _, _, service, _ = await _stack()
    with pytest.raises(PageHandError) as caught:
        await service.clear(session.session_id, scope="global")
    assert _raise(caught).code is ErrorCode.ROUTE_SCOPE_INVALID


# ------------------------------------------------------ coverage of shape branches
def test_route_text_and_token_fields_fail_closed() -> None:
    with pytest.raises(PageHandError) as empty:
        build_rule({"id": "r1", "mode": "block", "match": {"url_glob": ""}})
    assert _raise(empty).code is ErrorCode.SCHEMA_INVALID

    scalar = build_rule({"id": "r1", "mode": "block", "match": {"method": "get"}})
    assert scalar.match.methods == ("GET",)
    duplicate = build_rule({"id": "r1", "mode": "block", "match": {"method": ["GET", "GET"]}})
    assert duplicate.match.methods == ("GET",)

    for match, code in (
        ({"method": 42}, ErrorCode.SCHEMA_INVALID),
        ({"method": [""]}, ErrorCode.SCHEMA_INVALID),
        ({"method": ["GET"] * 17}, ErrorCode.LIMIT_EXCEEDED),
        ([], ErrorCode.SCHEMA_INVALID),
        ({"nope": 1}, ErrorCode.SCHEMA_INVALID),
    ):
        with pytest.raises(PageHandError) as caught:
            build_rule({"id": "r1", "mode": "block", "match": match})
        assert _raise(caught).code is code

    for payload in (
        {"id": "r1", "mode": 42},
        {"id": "r1", "mode": "block", "body": 123},
        {"id": "r1", "mode": "block", "to": 123},
        {"id": "r1", "mode": "block", "priority": "1"},
    ):
        with pytest.raises(PageHandError) as caught:
            build_rule(payload)
        assert _raise(caught).code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as not_mapping:
        build_rule("not-a-rule")  # type: ignore[arg-type]
    assert _raise(not_mapping).code is ErrorCode.SCHEMA_INVALID


def test_route_scope_and_persist_conflicts_fail_closed() -> None:
    for payload, overrides in (
        ({"id": "r1", "mode": "block", "scope": "tab"}, {"scope": "session"}),
        ({"id": "r1", "mode": "block", "persist": True}, {"persist": False}),
        ({"id": "r1", "mode": "block", "scope": 42}, {}),
        ({"id": "r1", "mode": "block", "persist": "yes"}, {}),
    ):
        with pytest.raises(PageHandError) as caught:
            build_rule(payload, **overrides)  # type: ignore[arg-type]
        assert _raise(caught).code is ErrorCode.SCHEMA_INVALID


def test_header_pair_lists_are_accepted_and_malformed_values_rejected() -> None:
    rule = build_rule(
        {
            "id": "r1",
            "mode": "header",
            "match": {"url_glob": "https://a.test/*"},
            "headers": [["X-Flag", "1"], ["X-Two", "2"]],
        }
    )
    assert rule.headers == (("X-Flag", "1"), ("X-Two", "2"))

    for headers in ("not-a-map", [["only-name"]], [[1, "value"]]):
        with pytest.raises(PageHandError) as caught:
            build_rule(
                {
                    "id": "r1",
                    "mode": "header",
                    "match": {"url_glob": "*"},
                    "headers": headers,
                }
            )
        assert _raise(caught).code is ErrorCode.SCHEMA_INVALID

    many = {f"x-{index}": "1" for index in range(101)}
    with pytest.raises(PageHandError) as too_many:
        build_rule({"id": "r1", "mode": "header", "match": {"url_glob": "*"}, "headers": many})
    assert _raise(too_many).code is ErrorCode.LIMIT_EXCEEDED

    with pytest.raises(PageHandError) as bad_name:
        build_rule(
            {
                "id": "r1",
                "mode": "header",
                "match": {"url_glob": "*"},
                "headers": {"bad name": "1"},
            }
        )
    assert _raise(bad_name).code is ErrorCode.SCHEMA_INVALID


def test_direct_rule_validation_covers_every_bound() -> None:
    invalid: list[RouteRule] = [
        RouteRule(id="", mode="block"),
        RouteRule(id="x" * 65, mode="block"),
        RouteRule(id="bad id", mode="block"),
        RouteRule(id="r1", mode="block", priority="high"),  # type: ignore[arg-type]
        RouteRule(id="r1", mode="execute"),
        RouteRule(id="r1", mode="delay", delay_ms="fast"),  # type: ignore[arg-type]
        RouteRule(id="r1", mode="delay", delay_ms=-1),
        RouteRule(id="r1", mode="fulfill", status=200, body="a" * 262_145),
        RouteRule(id="r1", mode="redirect"),
        RouteRule(id="r1", mode="redirect", to="https://" + "a" * 8_000),
        RouteRule(id="r1", mode="header", headers=(("x", "1"),)),
    ]
    for rule in invalid:
        with pytest.raises(PageHandError):
            validate_rule(rule)
    with pytest.raises(PageHandError) as empty_target:
        validate_target("")
    assert _raise(empty_target).code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as long_target:
        validate_target("https://" + "a" * 8_000)
    assert _raise(long_target).code is ErrorCode.LIMIT_EXCEEDED


def test_url_regex_rules_match_full_url_and_path() -> None:
    rule = build_rule({"id": "r1", "mode": "block", "match": {"url_regex": r"^/api/[0-9]+$"}})
    assert matches(rule, RouteRequest("https://app.test/api/42"))
    assert not matches(rule, RouteRequest("https://app.test/other/42"))
    with pytest.raises(PageHandError) as empty_url:
        matches(rule, RouteRequest(""))
    assert _raise(empty_url).code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as long_url:
        matches(rule, RouteRequest("https://app.test/" + "a" * 8_000))
    assert _raise(long_url).code is ErrorCode.LIMIT_EXCEEDED


def test_redirect_and_header_modes_require_their_payload() -> None:
    for payload in (
        {"id": "r1", "mode": "redirect"},
        {"id": "r1", "mode": "header", "match": {"url_glob": "*"}},
    ):
        with pytest.raises(PageHandError) as caught:
            build_rule(payload)
        assert _raise(caught).code is ErrorCode.SCHEMA_INVALID


async def test_service_rejects_empty_ids_and_unbounded_tabs() -> None:
    session, _, _, service, _ = await _stack()
    with pytest.raises(PageHandError) as empty_id:
        await service.remove(session.session_id, "")
    assert _raise(empty_id).code is ErrorCode.SCHEMA_INVALID
    for tab_id in ("", "t" * 257):
        with pytest.raises(PageHandError) as bad_tab:
            await service.list(session.session_id, tab_id=tab_id)
        assert _raise(bad_tab).code is ErrorCode.SCHEMA_INVALID


async def test_service_accepts_rule_objects_and_rejects_conflicts() -> None:
    session, _, _, service, _ = await _stack()
    rule = build_rule({"id": "r1", "mode": "block"})
    accepted = await service.add(session.session_id, rule)
    assert accepted["id"] == "r1"
    accepted_profile = build_rule(
        {"id": "r2", "mode": "block", "scope": "profile", "persist": True}
    )
    await service.add(session.session_id, accepted_profile)
    with pytest.raises(PageHandError) as conflict:
        await service.add(session.session_id, rule, scope="session")
    assert _raise(conflict).code is ErrorCode.SCHEMA_INVALID


async def test_service_without_an_audit_sink_still_works() -> None:
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    session = await sessions.open(profile_id="quiet")
    service = RouteService(InMemoryRouteStore(), sessions)
    await service.add(session.session_id, {"id": "r1", "mode": "block"})
    assert (await service.clear(session.session_id, scope="tab"))["cleared"] == 1


async def test_list_returns_rules_ranked_by_priority_and_insertion() -> None:
    session, _, _, service, _ = await _stack()
    for rule_id, priority in (("r3", 20), ("r1", 10), ("r2", 20)):
        await service.add(
            session.session_id,
            {"id": rule_id, "priority": priority, "mode": "block"},
        )
    listed = await service.list(session.session_id)
    assert [rule["id"] for rule in listed["rules"]] == ["r3", "r2", "r1"]


def test_domain_route_reexports_the_documented_api() -> None:
    import pagehand.domain.route as route_api

    rule = route_api.build_rule({"id": "r1", "mode": "block"})
    assert rule.id == "r1"
    route_api.validate_rule(rule)
    route_api.validate_headers((("x-flag", "1"),))
    route_api.validate_target("/new")
    assert route_api.validate_scope("tab") == "tab"
    with pytest.raises(AttributeError):
        _ = route_api.no_such_route_api


def test_store_default_limit_is_the_configured_default() -> None:
    store = InMemoryRouteStore()
    owner = {"session_id": "s", "tab_id": "t", "profile_id": "p"}
    for index in range(100):
        store.add(build_rule({"id": f"r{index:03d}", "mode": "block"}), **owner)
    with pytest.raises(PageHandError) as caught:
        store.add(build_rule({"id": "r100", "mode": "block"}), **owner)
    assert _raise(caught).code is ErrorCode.LIMIT_EXCEEDED
    assert _raise(caught).details["max"] == 100

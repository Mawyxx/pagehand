"""M3-S4 — egress policy (T-393/T-388): scheme, private, metadata, rebinding."""

from __future__ import annotations

from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import pytest

from pagehand.application.audit import AuditLog
from pagehand.application.egress import EgressGuard
from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.storage import FakeStorageOps

PUBLIC = ("93.184.216.34",)


class Resolver:
    def __init__(self, mapping: dict[str, tuple[str, ...]] | None = None) -> None:
        self.mapping = dict(mapping or {})
        self.calls: list[str] = []

    async def resolve(self, host: str) -> tuple[str, ...]:
        self.calls.append(host)
        return self.mapping.get(host, PUBLIC)


async def _error(coro: Coroutine[Any, Any, object]) -> ErrorCode:
    with pytest.raises(PageHandError) as exc:
        await coro
    return exc.value.code


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "ftp://example.com/x",
        "https://user:pass@example.com/",
        "http://127.0.0.1/",
        "http://10.1.2.3/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "http://[fd00:ec2::254]/",
        "http://[fe80::1]/",
        "http://localhost/",
    ],
)
async def test_t393_scheme_userinfo_private_and_metadata_are_blocked(url: str) -> None:
    guard = EgressGuard(Resolver())
    assert await _error(guard.check(url)) is ErrorCode.POLICY_BLOCKED


async def test_t393_all_resolved_addresses_are_checked_for_rebinding() -> None:
    guard = EgressGuard(
        Resolver({"rebind.test": ("93.184.216.34", "10.0.0.7"), "private.test": ("10.0.0.8",)})
    )
    assert await _error(guard.check("https://rebind.test/")) is ErrorCode.POLICY_BLOCKED
    assert await _error(guard.check("https://private.test/")) is ErrorCode.POLICY_BLOCKED


async def test_t393_public_host_and_literal_are_allowed() -> None:
    guard = EgressGuard(Resolver({"public.test": ("93.184.216.34", "2606:2800::1")}))
    assert await guard.check("https://public.test/path?q=1") == "https://public.test/path?q=1"
    assert await guard.check("https://93.184.216.34/") == "https://93.184.216.34/"


async def test_t393_unresolved_host_fails_closed() -> None:
    guard = EgressGuard(Resolver({"missing.test": ()}))
    assert await _error(guard.check("https://missing.test/")) is ErrorCode.POLICY_BLOCKED


async def test_t393_allow_private_is_explicit_and_audited() -> None:
    audit = AuditLog()
    guard = EgressGuard(Resolver(), audit=audit, allow_private=True)
    assert await guard.check("http://10.0.0.5/") == "http://10.0.0.5/"
    tail = audit.tail()
    assert tail and tail[-1]["action"] == "egress_allow_private"
    assert "10.0.0.5" in str(tail[-1]["result"])


async def test_t393_private_opt_in_is_not_a_tool_argument() -> None:
    guard = EgressGuard(Resolver())
    with pytest.raises(TypeError):
        await guard.check("http://10.0.0.5/", allow_private=True)  # type: ignore[call-arg]


def _link_page() -> FakePage:
    return FakePage(
        url="https://app.test/",
        elements=(
            Element(
                id="el_bad",
                ref=1,
                kind="link",
                role="link",
                tag="a",
                name="Bad",
                text="Bad",
                state=ElementState(),
                attributes=Attributes(href="http://10.9.9.9/admin"),
                selector="a.bad",
            ),
        ),
    )


async def _app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            autonomy=Autonomy.ASSISTED,
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        resolver=Resolver(),
    )


async def _open(app: App) -> str:
    result = await app.tools.dispatch("page_session", {"action": "open"})
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def test_t388_nav_action_and_extract_action_use_the_same_guard(tmp_path: Path) -> None:
    page = _link_page()
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        nav = await app.tools.dispatch(
            "page_nav",
            {"action": "goto", "session_id": session, "url": "http://10.0.0.5/"},
        )
        assert nav.error is not None and nav.error["code"] == ErrorCode.POLICY_BLOCKED
        assert page.url == "https://app.test/"
        act = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [{"type": "navigate", "url": "http://169.254.169.254/"}],
            },
        )
        assert act.data is not None
        assert act.data["results"][0]["code"] == ErrorCode.POLICY_BLOCKED.value
        assert page.url == "https://app.test/"
        extract = await app.tools.dispatch(
            "page_extract",
            {
                "session_id": session,
                "schema": {"kind": "list", "root": "ul", "row": "li", "fields": []},
                "action": {"type": "navigate", "url": "http://10.1.1.1/"},
            },
        )
        assert extract.error is not None or "POLICY_BLOCKED" in str(extract.to_dict())
    finally:
        await app.close()


async def test_t388_link_invoke_checks_the_target_before_click(tmp_path: Path) -> None:
    page = _link_page()
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session})
        assert read.ok is True
        invoke = await app.tools.dispatch(
            "page_invoke",
            {"session_id": session, "element_id": "el_bad"},
        )
        assert invoke.error is not None and invoke.error["code"] == ErrorCode.POLICY_BLOCKED
        assert page.actions == []
    finally:
        await app.close()

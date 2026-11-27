"""M3-FIX1 — server signatures, unknown args and documented handoff forwarding."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from scripts import prime_check as pc

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _error(result: ToolResult) -> str:
    assert result.ok is False
    assert result.error is not None
    return str(result.error["code"])


def test_openapi_input_properties_match_real_server_signatures() -> None:
    spec = yaml.safe_load(
        (Path(pc.ROOT) / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8")
    )
    signatures = pc._server_signatures()  # noqa: SLF001 - contract under test
    from pagehand.interfaces.mcp.contract import TOOLS

    assert set(signatures) >= set(TOOLS)
    for name in sorted(TOOLS):
        properties = (spec["tools"][name].get("input") or {}).get("properties", {})
        declared = set(properties) if isinstance(properties, dict) else set()
        assert signatures[name] == declared, name


async def test_unknown_session_and_handoff_args_fail_invalid(app: App) -> None:
    session = await app.tools.dispatch(
        "page_session", {"action": "open", "profile_id": "p1", "bogus": True}
    )
    assert _error(session) == ErrorCode.TOOL_ACTION_INVALID
    handoff = await app.tools.dispatch("page_handoff", {"action": "status", "bogus": True})
    assert _error(handoff) == ErrorCode.TOOL_ACTION_INVALID


async def test_profile_name_open_does_not_fall_back_to_default(app: App) -> None:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_name": "alpha"})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    session = opened.data["session"]
    assert session["profile_name"] == "alpha"
    assert session["profile_id"] != "default"
    sessions = await app.tools.dispatch("page_session", {"action": "list"})
    assert sessions.ok is True
    assert sessions.data is not None
    assert [row["profile_id"] for row in sessions.data["sessions"]] == [session["profile_id"]]


async def test_handoff_forwards_every_documented_argument(tmp_path: Path) -> None:
    clock = FakeClock()
    app = await build_app(
        Config(
            real_io=False,
            autonomy=Autonomy.ASSISTED,
            db_path=tmp_path / "pagehand.db",
            persistent_root=tmp_path / "profiles",
            state_bundle_root=tmp_path / "bundles",
            secret_root=tmp_path / "secrets",
        ),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_id": "handoff"}
        )
        assert opened.ok is True, opened.error
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        requested = await app.tools.dispatch(
            "page_handoff",
            {
                "action": "request",
                "session_id": session_id,
                "reason": "auth",
                "instructions": "sign in with the test account",
                "checklist": ["mfa", "consent"],
                "timeout_ms": 1_234,
                "result_ttl_ms": 2_345,
                "transport": "url_fallback",
                "wait": False,
                "attach": False,
            },
        )
        assert requested.ok is True, requested.error
        assert requested.data is not None
        handoff_id = str(requested.data["handoff_id"])
        spec = app.handoff._handoffs[handoff_id].spec  # noqa: SLF001
        assert spec.instructions == "sign in with the test account"
        assert spec.checklist == ("mfa", "consent")
        assert spec.timeout_ms == 1_234
        assert spec.result_ttl_ms == 2_345
        assert spec.transport == "url_fallback"
    finally:
        await app.close()


@pytest.mark.parametrize("action", ["status", "events"])
async def test_handoff_read_actions_stay_available(app: App, action: str) -> None:
    result = await app.tools.dispatch("page_handoff", {"action": action})
    assert result.ok is True, result.error

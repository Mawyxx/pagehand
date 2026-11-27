"""M3-S3 contract — core stays 16, state adds exactly three tools, spec parity."""

from __future__ import annotations

from pathlib import Path

import yaml

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import (
    CORE_TOOLS,
    NETWORK_TOOLS,
    STATE_TOOLS,
    TOOL_GROUPS,
    TOOLS,
    ToolResult,
    tools_for,
)
from pagehand.interfaces.mcp.server import build_server
from pagehand.interfaces.mcp.tools import ToolRouter  # noqa: F401 - route registry owner
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps

ROOT = Path(__file__).resolve().parents[2]


def _error(result: ToolResult) -> str:
    assert result.ok is False
    error = result.error
    assert error is not None
    return str(error["code"])


async def _app(tmp_path: Path, toolset: Toolset) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            toolset=toolset,
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            persistent_root=tmp_path / "profiles",
            state_bundle_root=tmp_path / "bundles",
            secret_root=tmp_path / "secrets",
        ),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )


def test_core_is_sixteen_and_state_adds_exactly_three() -> None:
    assert len(CORE_TOOLS) == 16
    assert len(STATE_TOOLS) == 3
    assert len(tools_for("state")) == 19
    assert tools_for("core") == CORE_TOOLS
    # T-898 (M4) extends the previously placeholder network profile; T-1057 (M5-D4)
    # adds the one capture tool: network stays 23, capture/full expose 24, and the
    # 30 target is never claimed.
    assert tools_for("network") == CORE_TOOLS | STATE_TOOLS | NETWORK_TOOLS
    assert len(tools_for("full")) == 24
    assert tools_for("full") == tools_for("capture")
    assert tools_for("network") != tools_for("full")
    assert {"page_profile", "page_storage", "page_secret"} == STATE_TOOLS
    covered = [tool for group in TOOL_GROUPS.values() for tool in group]
    assert sorted(covered) == sorted(TOOLS)


def test_openapi_and_docs_agree_with_the_registry() -> None:
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    assert contract["tool_count"] == 24
    assert contract["core_tool_count"] == 16
    assert contract["state_tool_count"] == 19
    assert contract["network_tool_count"] == 23
    assert contract["capture_tool_count"] == 24
    assert contract["capture_target_count"] == 26
    assert contract["full_tool_count"] == 30
    assert set(contract["tools"]) == set(TOOLS)
    api_m2 = (ROOT / "docs" / "API-M2.md").read_text(encoding="utf-8")
    api_m3 = (ROOT / "docs" / "API-M3.md").read_text(encoding="utf-8")
    for name in CORE_TOOLS:
        assert f"`{name}`" in api_m2
    for name in STATE_TOOLS:
        assert f"`{name}`" in api_m3
    toolsets = (ROOT / "docs" / "TOOLSETS.md").read_text(encoding="utf-8")
    assert "`state`" in toolsets and "| 19 |" in toolsets
    assert "`network`" in toolsets and "| 23 |" in toolsets


async def test_toolset_filter_is_closed_and_hinted(tmp_path: Path) -> None:
    core = await _app(tmp_path, Toolset.CORE)
    try:
        for name in sorted(STATE_TOOLS):
            result = await core.tools.dispatch(name, {"action": "list"})
            assert _error(result) == ErrorCode.TOOL_DISABLED
            assert result.error["details"]["group"] == "state"
            assert "hint" in result.error["details"]
    finally:
        await core.close()


async def test_server_registers_only_the_enabled_profile(tmp_path: Path) -> None:
    core = await _app(tmp_path, Toolset.CORE)
    try:
        names = {tool.name for tool in await build_server(core).list_tools()}
        assert names == set(CORE_TOOLS)
    finally:
        await core.close()
    state = await _app(tmp_path, Toolset.STATE)
    try:
        names = {tool.name for tool in await build_server(state).list_tools()}
        assert names == set(tools_for("state"))
    finally:
        await state.close()


async def test_every_registered_state_tool_invokes_through_the_server(tmp_path: Path) -> None:
    app = await _app(tmp_path, Toolset.STATE)
    try:
        server = build_server(app)
        opened = await server.call_tool("page_session", {"action": "open", "profile_id": "srv"})
        session = opened.structured_content["data"]["session"]["session_id"]
        calls = [
            ("page_nav", {"action": "goto", "session_id": session, "url": "https://app.test/"}),
            ("page_read", {"mode": "observe", "session_id": session}),
            ("page_act", {"session_id": session, "actions": [{"type": "press", "key": "Tab"}]}),
            ("page_invoke", {"session_id": session}),
            ("page_wait_for", {"session_id": session, "condition": "ms=1"}),
            (
                "page_extract",
                {
                    "session_id": session,
                    "schema": {
                        "kind": "list",
                        "root": "ul",
                        "row": "li",
                        "fields": [{"name": "t", "selector": "a"}],
                    },
                },
            ),
            ("page_task", {"action": "start", "session_id": session, "goal": "g"}),
            ("page_foreach", {"session_id": session, "task_id": "t1", "items": []}),
            (
                "page_collect",
                {
                    "session_id": session,
                    "schema": {
                        "kind": "list",
                        "root": "ul",
                        "row": "li",
                        "fields": [{"name": "t", "selector": "a"}],
                    },
                },
            ),
            ("page_job", {"action": "list"}),
            ("page_reconcile", {"session_id": session, "dispatch_id": "d_1"}),
            ("page_tabs", {"action": "list", "session_id": session}),
            ("page_handoff", {"action": "status"}),
            ("page_meta", {"mode": "health"}),
            ("page_capabilities", {}),
            ("page_profile", {"action": "list"}),
            ("page_storage", {"action": "cookie_list", "session_id": session}),
            ("page_secret", {"action": "status", "handle": "sec_missing"}),
        ]
        for name, arguments in calls:
            result = await server.call_tool(name, arguments)
            assert result.is_error is False, name
            assert isinstance(result.structured_content, dict), name
            assert "ok" in result.structured_content, name
    finally:
        await app.close()


def test_spec_parity_gate_passes_on_the_live_contract() -> None:
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import prime_check  # noqa: PLC0415 - checker is a script, not a package

    result = prime_check.check_spec_parity()
    assert result.status == "PASS", result.detail

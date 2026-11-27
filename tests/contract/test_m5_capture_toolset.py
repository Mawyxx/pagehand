"""M5-D4 capture surface — registration, strict args, bounds and parity.

Frozen lock: ``design/TDD-LOCK-DOWNLOADS.md`` T-1000…T-1004, T-1054, T-1056 and
the D4 count amendment T-1057. Every oracle is observable at the MCP boundary:
the registered tool list, a named error with its details, the audit tail, the
session registry or the openapi/TOOLSETS counts. No adapter internals are read.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import (
    CAPTURE_TOOLS,
    COMPLETE_VALUE_TOOLS,
    CORE_TOOLS,
    NETWORK_TOOLS,
    STATE_TOOLS,
    TOOL_GROUPS,
    TOOLS,
    ToolResult,
    tools_for,
)
from pagehand.interfaces.mcp.routes_capture import _CAPTURE_ACTIONS
from pagehand.interfaces.mcp.server import build_server
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps

ROOT = Path(__file__).resolve().parents[2]
NETWORK = frozenset({"page_net", "page_route", "page_ws", "page_transport"})


def _error(result: ToolResult) -> str:
    assert result.ok is False and result.error is not None
    return str(result.error["code"])


async def _app(
    tmp_path: Path,
    toolset: Toolset = Toolset.CAPTURE,
    *,
    downloads_enabled: bool = True,
) -> App:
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
            artifact_root=tmp_path / "artifacts",
            download_root=tmp_path / "downloads",
            downloads_enabled=downloads_enabled,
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


async def _session(app: App, profile: str = "dl") -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.ok is True and opened.data is not None
    session = opened.data["session"]
    assert isinstance(session, dict)
    return str(session["session_id"])


# ------------------------------------------------------------- T-1000 (contract)


async def test_t_1000_capture_is_opt_in_and_exposes_only_page_capture(tmp_path: Path) -> None:
    capture = await _app(tmp_path)
    try:
        names = {tool.name for tool in await build_server(capture).list_tools()}
    finally:
        await capture.close()
    assert "page_capture" in names
    assert frozenset({"page_capture"}) == CAPTURE_TOOLS
    assert len(tools_for("capture")) == 24
    assert len(tools_for("full")) == 24
    assert "page_capture" not in tools_for("network")
    assert "page_capture" not in tools_for("core")
    assert "page_capture" not in tools_for("state")
    assert len(tools_for("trace")) == len(tools_for("scenario")) == len(tools_for("custom")) == 23
    assert list(TOOL_GROUPS["capture"]) == ["page_capture"]


# --------------------------------------------------------------- T-1001 (negative)


async def test_t_1001b_every_capture_action_is_callable_through_the_mcp_server(
    tmp_path: Path,
) -> None:
    """Transport-level regression: the flat handler must not forward another action's fields."""
    app = await _app(tmp_path)
    try:
        server = build_server(app)
        session = await _session(app)
        downloads = await server.call_tool(
            "page_capture", {"action": "downloads", "session_id": session}
        )
        assert downloads.is_error is False
        assert downloads.structured_content["ok"] is True

        policy = await server.call_tool(
            "page_capture", {"action": "download_policy", "session_id": session}
        )
        assert policy.is_error is False
        assert policy.structured_content["ok"] is True

        save = await server.call_tool(
            "page_capture",
            {"action": "download_save", "session_id": session, "download_id": "dl_missing"},
        )
        assert save.structured_content["ok"] is False
        assert save.structured_content["error"]["code"] == "DOWNLOAD_NOT_FOUND"

        delete = await server.call_tool(
            "page_capture",
            {"action": "download_delete", "session_id": session, "download_id": "dl_missing"},
        )
        assert delete.structured_content["ok"] is False
        assert delete.structured_content["error"]["code"] == "DOWNLOAD_NOT_FOUND"
    finally:
        await app.close()


async def test_t_1001_foreign_and_unknown_fields_fail_before_any_claim(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        for arguments in (
            {
                "action": "download_save",
                "session_id": session,
                "download_id": "d_1",
                "path": "/tmp/x",
            },
            {"action": "downloads", "session_id": session, "url": "https://evil.test/x"},
            {"action": "downloads", "session_id": session, "owner": "admin"},
        ):
            result = await app.tools.dispatch("page_capture", arguments)
            assert _error(result) == ErrorCode.TOOL_ACTION_INVALID
            assert result.error is not None
            details = result.error["details"]
            assert details["param"] in {"path", "url", "owner"}
            assert details["allowed"]
            assert details["tool"] == "page_capture"
        listed = await app.tools.dispatch(
            "page_capture", {"action": "downloads", "session_id": session}
        )
        assert listed.ok is True and listed.data is not None
        assert listed.data["downloads"] == [] and listed.data["count"] == 0
    finally:
        await app.close()


# ---------------------------------------------------------- T-1002 (unknown action)


async def test_t_1002_unknown_capture_action_names_the_implemented_list(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        for action in ("pdf", "screenshot", "permissions"):
            result = await app.tools.dispatch(
                "page_capture", {"action": action, "session_id": session}
            )
            assert _error(result) == ErrorCode.TOOL_ACTION_INVALID
            assert result.error is not None
            details = result.error["details"]
            assert details["allowed"] == _CAPTURE_ACTIONS
            assert _CAPTURE_ACTIONS == [
                "downloads",
                "download_save",
                "download_delete",
                "download_policy",
            ]
            assert details["param"] == "action"
    finally:
        await app.close()


# ------------------------------------------------------- T-1003 (toolset gating)


async def test_t_1003_disabled_core_toolset_cannot_touch_the_jail(tmp_path: Path) -> None:
    keep = tmp_path / "downloads" / "profile" / "s_1" / "keep.txt"
    keep.parent.mkdir(parents=True)
    keep.write_bytes(b"keep")
    app = await _app(tmp_path, Toolset.CORE)
    try:
        result = await app.tools.dispatch(
            "page_capture", {"action": "download_delete", "session_id": "s_1", "all": True}
        )
        assert _error(result) == ErrorCode.TOOL_DISABLED
        assert result.error is not None
        details = result.error["details"]
        assert details["group"] == "capture"
        assert "PAGEHAND_TOOLSET=capture" in details["hint"]
        assert keep.exists()
        # No download lifecycle row (the generic dispatch row is allowed).
        assert [row for row in app.audit.tail() if row["action"] == "download"] == []
    finally:
        await app.close()


# ----------------------------------------------------------- T-1004 (bounds)


async def test_t_1004_limit_name_and_timeout_bounds_are_explicit(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        for limit in (0, 201):
            result = await app.tools.dispatch(
                "page_capture", {"action": "downloads", "session_id": session, "limit": limit}
            )
            assert _error(result) == ErrorCode.LIMIT_EXCEEDED
            assert result.error is not None
            assert result.error["details"]["param"] == "limit"
        long_name = "a" * 201
        result = await app.tools.dispatch(
            "page_capture",
            {
                "action": "download_save",
                "session_id": session,
                "download_id": "d_1",
                "name": long_name,
            },
        )
        assert _error(result) == ErrorCode.SCHEMA_INVALID
        assert result.error is not None
        assert result.error["details"] == {"param": "name", "max_chars": 180, "length": 201}
        for timeout in (0, 10**9):
            waited = await app.tools.dispatch(
                "page_wait_for",
                {"session_id": session, "condition": "download", "timeout_ms": timeout},
            )
            assert _error(waited) == ErrorCode.LIMIT_EXCEEDED
    finally:
        await app.close()


# ---------------------------------------------------- T-1054 / T-1056 / T-1057


def test_t_1054_spec_parity_across_openapi_docs_and_registry() -> None:
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    assert contract["contract_version"] == "M5"
    assert contract["tool_count"] == len(TOOLS) == 24
    assert contract["capture_tool_count"] == 24
    assert contract["capture_target_count"] == 26
    assert contract["full_tool_count"] == 30
    assert set(contract["tools"]) == set(TOOLS)
    entry = contract["tools"]["page_capture"]
    assert entry["input"]["additionalProperties"] is False
    assert {"result", "errors", "example"} <= set(entry)
    assert entry["input"]["properties"]["action"]["enum"] == _CAPTURE_ACTIONS
    assert "page_capture" in COMPLETE_VALUE_TOOLS
    toolsets = (ROOT / "docs" / "TOOLSETS.md").read_text(encoding="utf-8")
    assert "| `capture`" in toolsets and "| 24 |" in toolsets
    assert "24 of 26 target" in toolsets
    api = (ROOT / "docs" / "API-DOWNLOADS.md").read_text(encoding="utf-8")
    for action in _CAPTURE_ACTIONS:
        assert f"`{action}`" in api
    assert "screenshot" not in entry["description"] and "pdf" not in entry["description"]
    sys.path.insert(0, str(ROOT / "scripts"))
    import prime_check  # noqa: PLC0415 - checker is a script, not a package

    result = prime_check.check_spec_parity()
    assert result.status == "PASS", result.detail
    assert "capture=24/24(of 26 target)" in result.detail
    assert "network=23/23" in result.detail


async def test_t_1056_network_and_state_surfaces_are_unchanged(tmp_path: Path) -> None:
    network = await _app(tmp_path, Toolset.NETWORK)
    try:
        names = {tool.name for tool in await build_server(network).list_tools()}
        assert names == set(tools_for("network"))
        assert len(names) == 23 and names >= NETWORK
        assert "page_capture" not in names
        session = await _session(network, "regress")
        waited = await network.tools.dispatch(
            "page_wait_for", {"session_id": session, "condition": "ms=1", "timeout_ms": 100}
        )
        assert waited.ok is True and waited.data is not None
        assert waited.data["condition"] == "ms=1"
    finally:
        await network.close()
    core = await _app(tmp_path, Toolset.CORE)
    try:
        assert {tool.name for tool in await build_server(core).list_tools()} == set(CORE_TOOLS)
    finally:
        await core.close()
    state = await _app(tmp_path, Toolset.STATE)
    try:
        assert {tool.name for tool in await build_server(state).list_tools()} == set(
            tools_for("state")
        )
    finally:
        await state.close()


def test_t_1057_capture_counts_are_the_four_pinned_equalities() -> None:
    implemented = CORE_TOOLS | STATE_TOOLS | NETWORK_TOOLS | CAPTURE_TOOLS
    assert len(TOOLS) == len(implemented) == 24
    assert len(tools_for("capture")) == 24
    assert len(tools_for("network")) == 23
    assert len(tools_for("full")) == 24
    assert len(tools_for("core")) == 16 and len(tools_for("state")) == 19
    for profile in ("trace", "scenario", "custom"):
        assert tools_for(profile) == CORE_TOOLS | STATE_TOOLS | NETWORK_TOOLS
    assert tools_for("full") == tools_for("capture") == implemented
    assert tools_for("network") != tools_for("capture")

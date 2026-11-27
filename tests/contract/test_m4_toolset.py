"""M4 registration contract — four network tools, counts, strict schemas, one journal.

Maps to the frozen ``design/TDD-LOCK-M4.md`` entries T-884…T-890 and T-898/T-899
(contract level) plus AC-061/AC-062 in ``design/ARCH-M4.md``. The service owners
already have unit/integration coverage; this file proves the MCP surface wires
them without adding behaviour.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest
import yaml

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.errors import ErrorCode
from pagehand.domain.network_ingest_types import (
    IngestFrame,
    IngestRequest,
    IngestResponse,
    IngestStream,
)
from pagehand.interfaces.mcp.contract import (
    CAPTURE_TOOLS,
    CORE_TOOLS,
    NETWORK_TOOLS,
    STATE_TOOLS,
    TOOL_GROUPS,
    TOOLS,
    ToolResult,
    tools_for,
)
from pagehand.interfaces.mcp.routes_network import (
    _NET_ACTIONS,
    _ROUTE_ACTIONS,
    _TRANSPORT_ACTIONS,
    _WS_ACTIONS,
)
from pagehand.interfaces.mcp.server import build_server
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps
from tests.fakes.streams import FakeTransmitter

ROOT = Path(__file__).resolve().parents[2]
NETWORK = frozenset({"page_net", "page_route", "page_ws", "page_transport"})


def _error(result: ToolResult) -> str:
    assert result.ok is False
    assert result.error is not None
    return str(result.error["code"])


async def _app(tmp_path: Path, toolset: Toolset = Toolset.NETWORK) -> App:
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
            key_root=tmp_path / "keys",
            artifact_root=tmp_path / "artifacts",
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


async def _session(app: App, profile: str = "net") -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.ok is True and opened.data is not None
    session = opened.data["session"]
    assert isinstance(session, dict)
    return str(session["session_id"])


def _ingest_request(
    app: App,
    session_id: str,
    request_id: str,
    url: str,
    *,
    navigation_id: str = "",
) -> None:
    session = app.sessions.get(session_id)
    app.network_ingest.request_started(
        session,
        IngestRequest(
            request_id=request_id,
            method="GET",
            url=url,
            resource_type="document",
            navigation_id=navigation_id,
            headers=(("authorization", "Bearer SECRET123"),),
        ),
    )
    app.network_ingest.response_received(
        session,
        request_id,
        IngestResponse(
            status=200,
            mime_type="text/html",
            headers=(("set-cookie", "a=1"), ("set-cookie", "b=2")),
            body=b"hello",
        ),
    )


# ---------------------------------------------------------------- counts (T-898)


def test_network_profile_is_23_and_full_is_not_claimed() -> None:
    """T-898/T-1057: core 16, state 19, network 23, capture/full 24; 30 UNMET."""
    assert len(CORE_TOOLS) == 16
    assert len(STATE_TOOLS) == 3
    assert len(tools_for("core")) == 16
    assert len(tools_for("state")) == 19
    assert len(tools_for("network")) == 23
    assert tools_for("network") == CORE_TOOLS | STATE_TOOLS | NETWORK_TOOLS
    assert NETWORK_TOOLS == NETWORK
    assert len(TOOLS) == 24
    assert len(set(TOOLS)) == 24
    # `full` exposes only what is implemented today (24); the 30 target stays UNMET.
    assert tools_for("full") == CORE_TOOLS | STATE_TOOLS | NETWORK_TOOLS | CAPTURE_TOOLS
    assert len(tools_for("full")) == 24
    assert "page_capture" not in tools_for("network")
    covered = [tool for group in TOOL_GROUPS.values() for tool in group]
    assert sorted(covered) == sorted(TOOLS)
    assert list(TOOL_GROUPS["network"]) == [
        "page_net",
        "page_route",
        "page_ws",
        "page_transport",
    ]
    assert list(TOOL_GROUPS["capture"]) == ["page_capture"]


async def test_capabilities_report_implemented_network_and_pending_full(tmp_path: Path) -> None:
    app = await _app(tmp_path, Toolset.CAPTURE)
    try:
        result = await app.tools.dispatch("page_capabilities", {})
        assert result.ok is True and result.data is not None
        profiles = result.data["profiles"]
        assert profiles["core"] == 16
        assert profiles["state"] == 19
        assert profiles["network"] == 23
        assert profiles["capture"] == 24
        assert profiles["capture_target"] == 26
        assert profiles["capture_status"] == "PARTIAL"
        assert profiles["full"] == 30
        assert profiles["full_implemented"] == 24
        assert profiles["network_status"] == "IMPLEMENTED"
        assert profiles["full_status"] == "INVESTIGATE"
        assert len(result.data["tools"]) == 24
        assert set(result.data["tools"]) >= NETWORK
    finally:
        await app.close()


async def test_server_registers_the_enabled_network_profile(tmp_path: Path) -> None:
    state = await _app(tmp_path, Toolset.STATE)
    try:
        names = {tool.name for tool in await build_server(state).list_tools()}
        assert names == set(tools_for("state"))
        assert not NETWORK & names
    finally:
        await state.close()
    network = await _app(tmp_path, Toolset.NETWORK)
    try:
        names = {tool.name for tool in await build_server(network).list_tools()}
        assert names == set(tools_for("network"))
        assert names >= NETWORK
        assert "page_capture" not in names
    finally:
        await network.close()


def test_openapi_matches_the_live_registry() -> None:
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    assert contract["tool_count"] == 24
    assert contract["core_tool_count"] == 16
    assert contract["state_tool_count"] == 19
    assert contract["network_tool_count"] == 23
    assert contract["capture_tool_count"] == 24
    assert contract["capture_target_count"] == 26
    assert contract["full_tool_count"] == 30
    assert set(contract["tools"]) == set(TOOLS)
    for name in sorted(NETWORK):
        entry = contract["tools"][name]
        assert entry["input"]["additionalProperties"] is False
        assert entry["input"]["properties"]
        assert {"result", "errors", "example"} <= set(entry)
        assert entry["title"]


def test_export_result_schema_publishes_security_not_a_bare_mode() -> None:
    """F-003: the spec's export result mirrors ``security{mechanism,verified,mode|aces}``."""
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    properties = contract["tools"]["page_net"]["result"]["properties"]
    assert "mode" not in properties
    security = properties["security"]
    assert set(security["required"]) == {"mechanism", "verified"}
    assert {"mechanism", "verified", "mode", "aces", "reason"} <= set(security["properties"])
    api = (ROOT / "docs" / "API-M4.md").read_text(encoding="utf-8")
    assert "`mechanism`, `verified`" in api
    assert "`aces` on Windows" in api


def test_page_net_documents_the_fail_closed_artifact_code() -> None:
    """F-009/F-010: the export branch raises a code the spec and docs both publish."""
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in contract["tools"]["page_net"]["errors"]
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in contract["tools"]["page_collect"]["errors"]
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in (ROOT / "docs" / "API-M4.md").read_text(
        encoding="utf-8"
    )
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in (ROOT / "docs" / "API-M2.md").read_text(
        encoding="utf-8"
    )
    reason = contract["tools"]["page_net"]["result"]["properties"]["security"]["properties"][
        "reason"
    ]["description"]
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in reason
    assert "no result" in reason


def test_net_stats_result_schema_publishes_the_recording_facts() -> None:
    """F-009: every key ``page_net(action=stats)`` returns is declared, no more, no less."""
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    properties = contract["tools"]["page_net"]["result"]["properties"]
    assert properties["recording"]["enum"] == ["on", "interrupted", "degraded"]
    assert set(properties["recovery"]["properties"]) == {"tail_repaired", "scan_truncated"}
    assert set(properties["recovery"]["required"]) == {"tail_repaired", "scan_truncated"}
    for key in (
        "recording_owner",
        "interrupted_records",
        "interrupted_at_ms",
        "recovery",
        "recording",
    ):
        assert key in properties, key


async def test_net_stats_result_matches_the_declared_schema(tmp_path: Path) -> None:
    """F-009: the runtime stats payload is a subset of the spec, including recovery."""
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    declared = set(contract["tools"]["page_net"]["result"]["properties"])
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        stats = await app.tools.dispatch("page_net", {"action": "stats", "session_id": session})
        assert stats.ok is True and stats.data is not None
        assert set(stats.data) <= declared, sorted(set(stats.data) - declared)
        assert {"recording", "recording_owner", "interrupted_records", "recovery"} <= set(
            stats.data
        )
        assert stats.data["recording"] in {"on", "interrupted", "degraded"}
        assert set(stats.data["recovery"]) == {"tail_repaired", "scan_truncated"}
    finally:
        await app.close()


async def test_export_result_matches_the_declared_schema(tmp_path: Path) -> None:
    """The runtime export result declares every key the spec promises, and no dead ones."""
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    declared = set(contract["tools"]["page_net"]["result"]["properties"])
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        _ingest_request(app, session, "r_1", "https://app.test/a")
        exported = await app.tools.dispatch(
            "page_net", {"action": "export", "session_id": session, "format": "ndjson"}
        )
        assert exported.ok is True and exported.data is not None
        assert set(exported.data) <= declared
        assert {"security", "sensitive", "local_only", "records", "truncated"} <= set(exported.data)
        security = exported.data["security"]
        assert set(security) <= set(
            contract["tools"]["page_net"]["result"]["properties"]["security"]["properties"]
        )
        assert {"mechanism", "verified"} <= set(security)
        assert ("mode" in security) ^ ("aces" in security)
    finally:
        await app.close()


def test_spec_parity_gate_passes_on_the_live_network_contract() -> None:
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import prime_check  # noqa: PLC0415 - checker is a script, not a package

    result = prime_check.check_spec_parity()
    assert result.status == "PASS", result.detail
    assert "network=23/23" in result.detail


# ------------------------------------------------- strict schema (T-899/AC-062)


async def test_every_network_tool_rejects_unknown_actions_and_fields(tmp_path: Path) -> None:
    """T-899/AC-062: unknown action -> TOOL_ACTION_INVALID with the allowed list, no side effect."""
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        cases = [
            ("page_net", {"action": "bogus", "session_id": session}, ["list", "get", "export"]),
            ("page_route", {"action": "bogus", "session_id": session}, ["add", "list", "clear"]),
            ("page_ws", {"action": "bogus", "session_id": session}, ["connections", "frames"]),
            (
                "page_transport",
                {"action": "bogus", "session_id": session},
                ["status", "set_proxy"],
            ),
            ("page_net", {"action": "list", "session_id": session, "format": "har"}, []),
            ("page_route", {"action": "list", "session_id": session, "unknown_field": 1}, []),
            (
                "page_ws",
                {"action": "send", "session_id": session, "headers": {"x": "1"}},
                [],
            ),
            (
                "page_transport",
                {"action": "status", "session_id": session, "proxy": {}},
                [],
            ),
        ]
        for name, arguments, allowed in cases:
            result = await app.tools.dispatch(name, arguments)
            assert _error(result) == ErrorCode.TOOL_ACTION_INVALID, name
            assert result.error is not None
            details = result.error["details"]
            assert details["tool"] == name, name
            if allowed:
                assert set(details["allowed"]) >= set(allowed), name
            else:
                assert details["unknown"], name
        stats = await app.tools.dispatch("page_net", {"action": "stats", "session_id": session})
        assert stats.ok is True and stats.data is not None
        assert stats.data["appended"] == 0
    finally:
        await app.close()


async def test_dispatch_and_schema_errors_are_strict(tmp_path: Path) -> None:
    app = await _app(tmp_path, Toolset.CORE)
    try:
        result = await app.tools.dispatch("page_net", {"action": "list", "session_id": "s_1"})
        assert _error(result) == ErrorCode.TOOL_DISABLED
        assert result.error is not None
        assert result.error["details"]["group"] == "network"
    finally:
        await app.close()
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        missing = await app.tools.dispatch("page_net", {"action": "list", "session_id": session})
        assert missing.ok is True
        no_rule = await app.tools.dispatch("page_route", {"action": "add", "session_id": session})
        assert _error(no_rule) == ErrorCode.TOOL_ACTION_INVALID
        not_object = await app.tools.dispatch(
            "page_net", {"action": "list", "session_id": session, "filters": 5}
        )
        assert _error(not_object) == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


# ------------------------------------------------------------- page_net (T-884…)


async def test_page_net_list_get_summary_stats_clear_export(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        _ingest_request(app, session, "r_1", "https://app.test/a")
        _ingest_request(app, session, "r_2", "https://app.test/b")

        listed = await app.tools.dispatch(
            "page_net", {"action": "list", "session_id": session, "limit": 10}
        )
        assert listed.ok is True and listed.data is not None
        records = listed.data["records"]
        assert isinstance(records, list) and len(records) == 2
        assert [record["request_id"] for record in records] == ["r_1", "r_2"]
        assert listed.data["network_seq"] == 2

        got = await app.tools.dispatch(
            "page_net", {"action": "get", "session_id": session, "request_id": "r_1"}
        )
        assert got.ok is True and got.data is not None
        assert got.data["response_header_list"] == [["set-cookie", "a=1"], ["set-cookie", "b=2"]]
        assert got.data["request_headers"]["authorization"] == "Bearer SECRET123"
        assert got.data["body_b64"] == "aGVsbG8="
        assert "***" not in json.dumps(got.to_dict())  # ADR 0060: complete values

        summary = await app.tools.dispatch("page_net", {"action": "summary", "session_id": session})
        assert summary.ok is True and summary.data is not None
        assert summary.data["total"] == 2
        assert summary.data["by_host"] == {"app.test": 2}

        stats = await app.tools.dispatch("page_net", {"action": "stats", "session_id": session})
        assert stats.ok is True and stats.data is not None
        assert stats.data["appended"] == 2
        assert stats.data["ring_size"] == 2

        exported = await app.tools.dispatch(
            "page_net",
            {"action": "export", "session_id": session, "format": "ndjson", "path": "cap.ndjson"},
        )
        assert exported.ok is True and exported.data is not None
        assert exported.data["local_only"] is True
        security = exported.data["security"]
        assert isinstance(security, dict)
        assert security["verified"] is True
        if os.name == "posix":
            assert security["mechanism"] == "posix_mode"
            assert security["mode"] == "0600"
        else:
            assert security["mechanism"] == "windows_acl"
            assert any(str(label).startswith("S-1-5-18:") for label in security["aces"])
        path = Path(str(exported.data["path"]))
        assert path.name == "cap.ndjson" and path.exists()
        assert "SECRET123" in path.read_text(encoding="utf-8")

        cleared = await app.tools.dispatch("page_net", {"action": "clear", "session_id": session})
        assert cleared.ok is True and cleared.data is not None
        assert cleared.data["cleared"] == 2
        after = await app.tools.dispatch("page_net", {"action": "stats", "session_id": session})
        assert after.data is not None
        assert after.data["ring_size"] == 0
        assert after.data["appended"] == 2
    finally:
        await app.close()


async def test_page_net_get_rejects_unknown_record(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        result = await app.tools.dispatch(
            "page_net", {"action": "get", "session_id": session, "request_id": "r_missing"}
        )
        assert _error(result) == ErrorCode.NETWORK_RECORD_NOT_FOUND
    finally:
        await app.close()


# ----------------------------------------------------------- page_route (T-853)


async def test_page_route_add_list_remove_clear(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        rule = {"id": "r_1", "match": {"url_glob": "*/analytics*"}, "mode": "block"}
        added = await app.tools.dispatch(
            "page_route", {"action": "add", "session_id": session, "rule": rule}
        )
        assert added.ok is True and added.data is not None
        assert added.data["id"] == "r_1"
        assert added.data["accepted"] is True

        listed = await app.tools.dispatch("page_route", {"action": "list", "session_id": session})
        assert listed.ok is True and listed.data is not None
        assert [item["id"] for item in listed.data["rules"]] == ["r_1"]

        removed = await app.tools.dispatch(
            "page_route", {"action": "remove", "session_id": session, "rule_id": "r_1"}
        )
        assert removed.ok is True and removed.data is not None
        assert removed.data["removed"] == 1

        again = await app.tools.dispatch(
            "page_route", {"action": "add", "session_id": session, "rule": rule}
        )
        assert again.ok is True
        cleared = await app.tools.dispatch(
            "page_route", {"action": "clear", "session_id": session, "scope": "tab"}
        )
        assert cleared.ok is True and cleared.data is not None
        assert cleared.data["cleared"] == 1
        audit = [
            row
            for row in app.audit.tail()
            if row["tool"] == "page_route" and row["scope"] is not None
        ]
        assert [row["action"] for row in audit] == ["add", "remove", "add", "clear"]
    finally:
        await app.close()


async def test_page_route_rejects_credential_headers_and_bad_scope(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        forbidden = await app.tools.dispatch(
            "page_route",
            {
                "action": "add",
                "session_id": session,
                "rule": {
                    "id": "r_auth",
                    "match": {"url_glob": "*/api/*"},
                    "mode": "header",
                    "headers": {"authorization": "Bearer x"},
                },
            },
        )
        assert _error(forbidden) == ErrorCode.ROUTE_HEADER_FORBIDDEN
        bad_scope = await app.tools.dispatch(
            "page_route",
            {
                "action": "add",
                "session_id": session,
                "rule": {"id": "r_prof", "match": {"url_glob": "*/x*"}, "mode": "block"},
                "scope": "profile",
            },
        )
        assert _error(bad_scope) == ErrorCode.ROUTE_SCOPE_INVALID
        unknown = await app.tools.dispatch(
            "page_route", {"action": "remove", "session_id": session, "rule_id": "r_none"}
        )
        assert _error(unknown) == ErrorCode.ROUTE_NOT_FOUND
    finally:
        await app.close()


# -------------------------------------------------------------- page_ws (T-855)


async def test_page_ws_connections_frames_send_close(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session_id = await _session(app)
        session = app.sessions.get(session_id)
        # T-949: the MCP surface uses the session's outbound edge (ADR 0067);
        # the port double stands in for the Playwright route bridge.
        transmitter = FakeTransmitter()
        app.transmitters.bind(session_id, transmitter)
        app.network_ingest.stream_open(
            session,
            IngestStream(connection_id="c_1", url="wss://app.test/socket", kind="ws", opened_ms=10),
        )
        app.network_ingest.stream_frame(
            session,
            IngestFrame(
                connection_id="c_1",
                size=5,
                direction="received",
                opcode="text",
                payload=b"hello",
                at_ms=11,
            ),
        )

        connections = await app.tools.dispatch(
            "page_ws", {"action": "connections", "session_id": session_id}
        )
        assert connections.ok is True and connections.data is not None
        assert connections.data["count"] == 1
        assert connections.data["connections"][0]["connection_id"] == "c_1"

        frames = await app.tools.dispatch(
            "page_ws", {"action": "frames", "session_id": session_id, "connection_id": "c_1"}
        )
        assert frames.ok is True and frames.data is not None
        row = frames.data["frames"][0]
        assert row["payload"] == "hello"
        assert row["payload_encoding"] == "utf8"

        sent = await app.tools.dispatch(
            "page_ws",
            {"action": "send", "session_id": session_id, "connection_id": "c_1", "text": "ping"},
        )
        assert sent.ok is True and sent.data is not None
        assert sent.data["recorded"] is True
        assert sent.data["transmitted"] is True
        assert sent.data["socket_closed"] is False
        assert sent.data["delivery"] == "transmitted"
        assert sent.data["transport"] == "browser_route"
        assert sent.data["bytes"] == 4
        assert "sent" not in sent.data
        assert transmitter.frames == [(session_id, "c_1", b"ping", "text")]

        closed = await app.tools.dispatch(
            "page_ws",
            {"action": "close", "session_id": session_id, "connection_id": "c_1", "code": 1000},
        )
        assert closed.ok is True and closed.data is not None
        assert closed.data["closed"] is True and closed.data["already_closed"] is False
        assert closed.data["socket_closed"] is True
        assert closed.data["delivery"] == "socket_closed"
        assert transmitter.closes == [(session_id, "c_1", 1000, "")]

        again = await app.tools.dispatch(
            "page_ws",
            {"action": "send", "session_id": session_id, "connection_id": "c_1", "text": "x"},
        )
        assert _error(again) == ErrorCode.NETWORK_STREAM_CLOSED
        audit = [
            row
            for row in app.audit.tail(20)
            if row["tool"] == "page_ws" and row["target_id"] == "c_1"
        ]
        assert [row["action"] for row in audit] == ["send", "close"]
        assert "hello" not in json.dumps(audit)
        assert "ping" not in json.dumps(audit)
    finally:
        await app.close()


async def test_page_ws_unknown_connection_and_sse_send(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session_id = await _session(app)
        session = app.sessions.get(session_id)
        app.network_ingest.stream_open(
            session, IngestStream(connection_id="e_1", url="https://app.test/sse", kind="sse")
        )
        missing = await app.tools.dispatch(
            "page_ws", {"action": "frames", "session_id": session_id, "connection_id": "nope"}
        )
        assert _error(missing) == ErrorCode.NETWORK_STREAM_NOT_FOUND
        sse_send = await app.tools.dispatch(
            "page_ws",
            {"action": "send", "session_id": session_id, "connection_id": "e_1", "text": "x"},
        )
        assert _error(sse_send) == ErrorCode.TOOL_ACTION_INVALID
        both = await app.tools.dispatch(
            "page_ws",
            {
                "action": "send",
                "session_id": session_id,
                "connection_id": "e_1",
                "text": "x",
                "base64": "eA==",
            },
        )
        assert _error(both) == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


async def test_page_ws_sse_response_registers_a_capture_unavailable_connection(
    tmp_path: Path,
) -> None:
    """T-857 production path: the response observer registers an honest SSE stream."""
    app = await _app(tmp_path)
    try:
        session_id = await _session(app)
        session = app.sessions.get(session_id)
        app.network_ingest.request_started(
            session,
            IngestRequest(request_id="ev_1", method="GET", url="https://app.test/events"),
        )
        app.network_ingest.response_received(
            session,
            "ev_1",
            IngestResponse(status=200, mime_type="text/event-stream; charset=utf-8"),
        )

        listed = await app.tools.dispatch(
            "page_ws", {"action": "connections", "session_id": session_id, "kind": "sse"}
        )
        assert listed.ok is True and listed.data is not None
        assert listed.data["count"] == 1
        connection = listed.data["connections"][0]
        assert connection["connection_id"] == "ev_1"
        assert connection["capture"] == "unavailable"
        assert connection["capture_reason"] == "no_event_source_producer"

        frames = await app.tools.dispatch(
            "page_ws", {"action": "frames", "session_id": session_id, "connection_id": "ev_1"}
        )
        assert frames.ok is True and frames.data is not None
        assert frames.data["frames"] == []
        assert frames.data["events"] == []
        assert frames.data["capture"] == "unavailable"
        assert frames.data["capture_reason"] == "no_event_source_producer"

        rejected = await app.tools.dispatch(
            "page_ws",
            {"action": "send", "session_id": session_id, "connection_id": "ev_1", "text": "x"},
        )
        assert _error(rejected) == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


async def test_page_ws_sse_capture_promotion_is_the_one_named_store_fact(
    tmp_path: Path,
) -> None:
    """T-951/T-971 at the MCP edge: a verified link promotes, nothing is invented."""
    app = await _app(tmp_path)
    try:
        session_id = await _session(app)
        session = app.sessions.get(session_id)
        app.network_ingest.request_started(
            session,
            IngestRequest(request_id="ev_2", method="GET", url="https://app.test/events"),
        )
        app.network_ingest.response_received(
            session,
            "ev_2",
            IngestResponse(status=200, mime_type="text/event-stream"),
        )
        promoted = app.network_ingest.stream_capture(session, "ev_2", "available", None)
        assert promoted["capture"] == "available"
        assert promoted["capture_reason"] is None
        app.network_ingest.stream_frame(
            session,
            IngestFrame(
                connection_id="ev_2",
                size=7,
                direction="received",
                opcode="text",
                payload=b'{"n":1}',
                at_ms=5,
                event="update",
                event_id="42",
                uid="sse:ev_2:1",
                wire="sse",
            ),
        )

        listed = await app.tools.dispatch(
            "page_ws", {"action": "connections", "session_id": session_id, "kind": "sse"}
        )
        assert listed.ok is True and listed.data is not None
        connection = listed.data["connections"][0]
        assert connection["capture"] == "available"
        assert connection["total_frames"] == 1
        assert connection["events"] == 1
        assert connection["capped"] == 0

        frames = await app.tools.dispatch(
            "page_ws", {"action": "frames", "session_id": session_id, "connection_id": "ev_2"}
        )
        assert frames.ok is True and frames.data is not None
        assert frames.data["has_more"] is False
        row = frames.data["frames"][0]
        assert row["wire"] == "sse"
        assert row["uid"] == "sse:ev_2:1"
        assert row["event"] == "update" and row["id"] == "42"
        assert row["payload"] == '{"n":1}'
        assert row["payload_cap_exceeded"] is False
        assert frames.data["events"] == [{"seq": 1, "id": "42", "event": "update", "data_bytes": 7}]

        spec = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
        properties = spec["tools"]["page_ws"]["result"]["properties"]
        for field in ("has_more", "capture", "capture_reason", "events"):
            assert field in properties
        frame_fields = properties["frames"]
        assert frame_fields["type"] == "array"
    finally:
        await app.close()


# ------------------------------------------------------- page_transport (T-869…)


async def test_page_transport_status_set_and_clear(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        status = await app.tools.dispatch(
            "page_transport", {"action": "status", "session_id": session}
        )
        assert status.ok is True and status.data is not None
        assert status.data["scope"] == "browser_context"
        assert status.data["proxy"] is None
        assert status.data["tls"]["verify"] is True
        assert status.data["tls"]["min_version"] == "TLSv1.2"

        proxy = await app.tools.dispatch(
            "page_transport",
            {
                "action": "set_proxy",
                "session_id": session,
                "proxy": {
                    "server": "http://proxy.test:8080",
                    "username": "u",
                    "password": "SECRET123",
                },
            },
        )
        assert proxy.ok is True and proxy.data is not None
        assert proxy.data["proxy"]["host"] == "proxy.test"
        assert proxy.data["proxy"]["password"] == "SECRET123"  # ADR 0060
        assert "***" not in json.dumps(proxy.to_dict())
        audit = [row for row in app.audit.tail(20) if row["tool"] == "page_transport"]
        assert "SECRET123" not in json.dumps(audit)

        cleared = await app.tools.dispatch(
            "page_transport", {"action": "clear_proxy", "session_id": session}
        )
        assert cleared.ok is True and cleared.data is not None
        assert cleared.data["proxy"] is None

        basic = await app.tools.dispatch(
            "page_transport",
            {
                "action": "set_basic_auth",
                "session_id": session,
                "auth": {
                    "origin": "https://app.test",
                    "username": "u",
                    "password": "SECRET123",
                },
            },
        )
        assert basic.ok is True and basic.data is not None
        assert basic.data["basic_auth"]["https://app.test"]["password"] == "SECRET123"

        removed = await app.tools.dispatch(
            "page_transport",
            {"action": "clear_basic_auth", "session_id": session, "origin": "all"},
        )
        assert removed.ok is True and removed.data is not None
        assert removed.data["basic_auth"] == {}
        assert removed.data["cleared"] == 1
    finally:
        await app.close()


async def test_page_transport_rejects_insecure_proxy_and_bad_cert(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        userinfo = await app.tools.dispatch(
            "page_transport",
            {
                "action": "set_proxy",
                "session_id": session,
                "proxy": {"server": "http://u:p@proxy.test:8080"},
            },
        )
        assert _error(userinfo) == ErrorCode.TOOL_ACTION_INVALID
        file_url = await app.tools.dispatch(
            "page_transport",
            {
                "action": "set_proxy",
                "session_id": session,
                "proxy": {"server": "file:///etc/passwd"},
            },
        )
        assert _error(file_url) == ErrorCode.TOOL_ACTION_INVALID
        pac = await app.tools.dispatch(
            "page_transport",
            {
                "action": "set_proxy",
                "session_id": session,
                "proxy": {"server": "http://proxy.test:8080", "pac_url": "http://evil/pac"},
            },
        )
        assert _error(pac) == ErrorCode.POLICY_BLOCKED
        cert = await app.tools.dispatch(
            "page_transport",
            {
                "action": "set_client_cert",
                "session_id": session,
                "cert": {"cert": "client.pem", "key_ref": "client-key"},
            },
        )
        assert _error(cert) == ErrorCode.TLS_CLIENT_CERT_INVALID
        ntlm = await app.tools.dispatch(
            "page_transport",
            {
                "action": "set_basic_auth",
                "session_id": session,
                "auth": {
                    "origin": "https://app.test",
                    "username": "u",
                    "password": "p",
                    "scheme": "ntlm",
                },
            },
        )
        assert _error(ntlm) == ErrorCode.HTTP_AUTH_UNSUPPORTED
    finally:
        await app.close()


async def test_transport_ref_files_fail_closed_when_protection_is_unproven(
    tmp_path: Path,
) -> None:
    """F-004: a non-private ``password_ref`` yields the documented fail-closed code."""
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        secrets = tmp_path / "secrets"
        secrets.mkdir(parents=True, exist_ok=True)
        loose = secrets / "loose-pw.txt"
        loose.write_text("proxy-secret", encoding="utf-8")
        if os.name != "nt":
            loose.chmod(0o644)
        result = await app.tools.dispatch(
            "page_transport",
            {
                "action": "set_basic_auth",
                "session_id": session,
                "auth": {
                    "origin": "https://app.test",
                    "username": "u",
                    "password_ref": "loose-pw.txt",
                },
            },
        )
        assert _error(result) == ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
        assert "proxy-secret" not in json.dumps(result.to_dict())
        status = await app.tools.dispatch(
            "page_transport", {"action": "status", "session_id": session}
        )
        assert status.ok is True and status.data is not None
        assert status.data["basic_auth"] == {}
    finally:
        await app.close()
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in contract["tools"]["page_transport"]["errors"]
    api = (ROOT / "docs" / "API-M4.md").read_text(encoding="utf-8")
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in api


# ------------------------------------- page tools stay seq-only (T-884…T-890)


async def test_page_tools_expose_seq_only_and_events_share_the_journal(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        _ingest_request(app, session, "r_1", "https://app.test/a?code=SECRET123")

        act = await app.tools.dispatch(
            "page_act", {"session_id": session, "actions": [{"type": "press", "key": "Tab"}]}
        )
        assert act.ok is True and act.data is not None
        assert isinstance(act.data["network_seq"], int)
        assert "records" not in act.data and "bodies" not in json.dumps(act.data)

        after = await app.tools.dispatch(
            "page_net",
            {"action": "list", "session_id": session, "since_seq": act.data["network_seq"]},
        )
        assert after.ok is True and after.data is not None
        assert after.data["records"] == []

        events = await app.tools.dispatch("page_read", {"mode": "events", "session_id": session})
        assert events.ok is True and events.data is not None
        kinds = [event["kind"] for event in events.data["events"]]
        assert kinds.index("request") < kinds.index("response")
        request_ids = [
            event["payload"]["request_id"]
            for event in events.data["events"]
            if event["kind"] == "request"
        ]
        assert request_ids == ["r_1"]
        response = next(event for event in events.data["events"] if event["kind"] == "response")
        assert response["payload"]["request_id"] == "r_1"
        assert response["payload"]["status"] == 200
        assert events.data["components"]["request"] == "available"
        assert events.data["components"]["response"] == "available"

        listed = await app.tools.dispatch("page_net", {"action": "list", "session_id": session})
        assert listed.data is not None
        assert len(listed.data["records"]) == len(request_ids)

        nav = await app.tools.dispatch(
            "page_nav", {"action": "goto", "session_id": session, "url": "https://app.test/b"}
        )
        assert nav.ok is True and nav.data is not None
        navigation = nav.data["navigation"]
        assert navigation["navigation_id"]
        navigation_id = navigation["navigation_id"]
        _ingest_request(app, session, "r_2", "https://app.test/c", navigation_id=navigation_id)
        scoped = await app.tools.dispatch(
            "page_net",
            {"action": "list", "session_id": session, "filters": {"navigation_id": navigation_id}},
        )
        assert scoped.ok is True and scoped.data is not None
        assert [record["request_id"] for record in scoped.data["records"]] == ["r_2"]
        assert all(record["navigation_id"] == navigation_id for record in scoped.data["records"])
    finally:
        await app.close()


# ------------------------------------------------ no hidden proxy (T-896/T-852)

_FORBIDDEN_TOOLS = frozenset(
    {"page_http", "page_scope", "page_findings", "page_replay", "page_raw"}
)
_HTTP_CLIENT_PREFIXES = (
    "httpx",
    "requests",
    "aiohttp",
    "urllib3",
    "urllib.request",
    "http.client",
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def _http_client_imports() -> list[str]:
    hits: list[str] = []
    for path in sorted((ROOT / "src" / "pagehand").rglob("*.py")):
        for module in _imported_modules(path):
            if module.startswith(_HTTP_CLIENT_PREFIXES):
                hits.append(f"{path.relative_to(ROOT).as_posix()}:{module}")
    return hits


def _socket_imports() -> list[str]:
    hits: list[str] = []
    for path in sorted((ROOT / "src" / "pagehand").rglob("*.py")):
        if any(
            module == "socket" or module.startswith("socket.") for module in _imported_modules(path)
        ):
            hits.append(path.relative_to(ROOT).as_posix())
    return hits


async def test_t896_surface_has_no_replay_raw_scope_or_hidden_http_client(tmp_path: Path) -> None:
    """T-896: exactly the declared actions; replay/raw/scope surfaces do not exist."""
    # Static: the id lists are the one declaration the routes validate against.
    assert _NET_ACTIONS == ["list", "get", "summary", "stats", "clear", "export"]
    assert _ROUTE_ACTIONS == ["add", "list", "remove", "clear"]
    assert _WS_ACTIONS == ["connections", "frames", "send", "close"]
    assert _TRANSPORT_ACTIONS == [
        "status",
        "set_proxy",
        "clear_proxy",
        "set_client_cert",
        "set_basic_auth",
        "clear_basic_auth",
    ]
    registered = set(TOOLS)
    assert not _FORBIDDEN_TOOLS & registered
    for group in TOOL_GROUPS.values():
        assert not _FORBIDDEN_TOOLS & set(group)
    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    assert not _FORBIDDEN_TOOLS & set(contract["tools"])
    assert contract["tools"]["page_net"]["input"]["properties"]["action"]["enum"] == _NET_ACTIONS
    assert (
        contract["tools"]["page_route"]["input"]["properties"]["action"]["enum"] == _ROUTE_ACTIONS
    )
    assert contract["tools"]["page_ws"]["input"]["properties"]["action"]["enum"] == _WS_ACTIONS
    assert (
        contract["tools"]["page_transport"]["input"]["properties"]["action"]["enum"]
        == _TRANSPORT_ACTIONS
    )
    for forbidden in ("replay", "raw"):
        assert forbidden not in _NET_ACTIONS
        assert forbidden not in _ROUTE_ACTIONS
        assert forbidden not in _WS_ACTIONS
        assert forbidden not in _TRANSPORT_ACTIONS

    # A hidden HTTP client or a raw socket outside the DNS port would be an
    # alternate egress path around the Playwright browser.
    assert _http_client_imports() == []
    assert _socket_imports() == ["src/pagehand/adapters/system/dns.py"]

    app = await _app(tmp_path)
    try:
        session = await _session(app)
        for tool, action in (
            ("page_net", "replay"),
            ("page_net", "raw"),
            ("page_net", "send"),
            ("page_route", "raw"),
            ("page_route", "replay"),
            ("page_ws", "replay"),
            ("page_ws", "raw"),
            ("page_transport", "replay"),
            ("page_transport", "raw"),
        ):
            result = await app.tools.dispatch(tool, {"action": action, "session_id": session})
            assert _error(result) == ErrorCode.TOOL_ACTION_INVALID, (tool, action)
        for name in sorted(_FORBIDDEN_TOOLS):
            result = await app.tools.dispatch(name, {"action": "list", "session_id": session})
            assert _error(result) in {
                ErrorCode.TOOL_ACTION_INVALID,
                ErrorCode.TOOL_DISABLED,
            }, name
        stats = await app.tools.dispatch("page_net", {"action": "stats", "session_id": session})
        assert stats.ok is True and stats.data is not None
        assert stats.data["appended"] == 0
    finally:
        await app.close()


async def test_t852_route_has_no_update_action_and_removal_is_terminal(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session = await _session(app)
        update = await app.tools.dispatch("page_route", {"action": "update", "session_id": session})
        assert _error(update) == ErrorCode.TOOL_ACTION_INVALID
        assert update.error is not None
        assert set(update.error["details"]["allowed"]) == {
            "add",
            "list",
            "remove",
            "clear",
        }

        rule = {"id": "r_term", "match": {"url_glob": "*/api/*"}, "mode": "block"}
        added = await app.tools.dispatch(
            "page_route", {"action": "add", "session_id": session, "rule": rule}
        )
        assert added.ok is True
        removed = await app.tools.dispatch(
            "page_route", {"action": "remove", "session_id": session, "rule_id": "r_term"}
        )
        assert removed.ok is True and removed.data is not None
        assert removed.data["removed"] == 1
        readded = await app.tools.dispatch(
            "page_route", {"action": "add", "session_id": session, "rule": rule}
        )
        assert readded.ok is True
        audit = [
            row
            for row in app.audit.tail()
            if row["tool"] == "page_route" and row["scope"] is not None
        ]
        assert [row["action"] for row in audit] == ["add", "remove", "add"]
    finally:
        await app.close()


# ------------------------------------------------- checkers actually cover M4


def test_intent_gate_verifies_the_m4_acceptance_criteria() -> None:
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import prime_check  # noqa: PLC0415 - checker is a script, not a package

    result = prime_check.check_intent()
    assert result.status == "PASS", result.detail
    assert "ARCH-M4 16 ACs" in result.detail


def test_m4_intent_checker_rejects_an_ac_with_no_locked_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import prime_check  # noqa: PLC0415 - checker is a script, not a package

    text = prime_check.ARCH_M4.read_text(encoding="utf-8")
    broken = text.replace("    test: T-898", "    test: T-999")
    path = tmp_path / "ARCH-M4.md"
    path.write_text(broken, encoding="utf-8")
    monkeypatch.setattr(prime_check, "ARCH_M4", path)
    problems = prime_check._m4_intent_problems()  # noqa: SLF001 - gate SSOT
    assert any("T-999" in problem for problem in problems)

"""M3-S3 unit — toolset split, profile tool contract and pagination bounds."""

from __future__ import annotations

import sqlite3
from pathlib import Path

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
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps


def _config(tmp_path: Path, toolset: Toolset) -> Config:
    return Config(
        toolset=toolset,
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        state_bundle_root=tmp_path / "bundles",
        secret_root=tmp_path / "secrets",
        context_mode="ephemeral",
    )


async def _app(tmp_path: Path, toolset: Toolset = Toolset.STATE) -> App:
    clock = FakeClock()
    return await build_app(
        _config(tmp_path, toolset),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )


def _error(result: ToolResult) -> str:
    assert result.ok is False
    error = result.error
    assert error is not None
    return str(error["code"])


def test_toolset_split_counts_and_group_partition() -> None:
    assert len(CORE_TOOLS) == 16
    assert len(tools_for("state")) == 19
    assert tools_for("core") | STATE_TOOLS == tools_for("state")
    covered = [tool for group in TOOL_GROUPS.values() for tool in group]
    assert sorted(covered) == sorted(TOOLS)
    # T-898 (M4) + T-1057 (M5-D4): 23 network owners plus page_capture.
    assert len(TOOLS) == 24
    assert tools_for("network") == CORE_TOOLS | STATE_TOOLS | NETWORK_TOOLS
    assert tools_for("full") == tools_for("capture")


async def test_core_disables_state_tools_with_group_and_hint(tmp_path: Path) -> None:
    app = await _app(tmp_path, Toolset.CORE)
    try:
        result = await app.tools.dispatch("page_profile", {"action": "list"})
        assert _error(result) == ErrorCode.TOOL_DISABLED
        assert result.error is not None
        assert result.error["details"]["group"] == "state"
        assert "PAGEHAND_TOOLSET=state" in result.error["details"]["hint"]
        capabilities = await app.tools.dispatch("page_capabilities", {})
        assert capabilities.data is not None
        assert len(capabilities.data["tools"]) == 16
        assert "page_storage" not in capabilities.data["tools"]
    finally:
        await app.close()


async def test_state_toolset_exposes_exactly_three_extra_tools(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        capabilities = await app.tools.dispatch("page_capabilities", {})
        assert capabilities.data is not None
        assert len(capabilities.data["tools"]) == 19
        assert set(capabilities.data["tools"]) - CORE_TOOLS == STATE_TOOLS
        assert capabilities.data["profiles"]["state"] == 19
    finally:
        await app.close()


async def test_profile_ensure_is_idempotent_and_status_derived(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        first = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "work"})
        second = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "work"})
        assert first.ok is True and second.ok is True
        assert first.data["profile"]["profile_id"] == second.data["profile"]["profile_id"]
        assert first.data["profile"]["status"] == "created"
        profile_id = first.data["profile"]["profile_id"]
        opened = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_id": profile_id}
        )
        assert opened.ok is True, opened.error
        live = await app.tools.dispatch("page_profile", {"action": "get", "profile_id": profile_id})
        assert live.data["profile"]["status"] == "active"
        session_id = opened.data["session"]["session_id"]
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        closed = await app.tools.dispatch(
            "page_profile", {"action": "get", "profile_id": profile_id}
        )
        assert closed.data["profile"]["status"] == "created"
    finally:
        await app.close()


async def test_profile_list_is_bounded_and_paginated(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        for name in ("a", "b", "c"):
            await app.tools.dispatch("page_profile", {"action": "ensure", "name": name})
        page = await app.tools.dispatch("page_profile", {"action": "list", "limit": 2, "offset": 0})
        assert page.ok is True, page.error
        assert len(page.data["profiles"]) == 2
        assert page.data["total"] == 3
        assert page.data["has_more"] is True
        tail = await app.tools.dispatch("page_profile", {"action": "list", "limit": 2, "offset": 2})
        assert len(tail.data["profiles"]) == 1
        assert tail.data["has_more"] is False
        for limit in (0, 201):
            result = await app.tools.dispatch("page_profile", {"action": "list", "limit": limit})
            assert _error(result) == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


async def test_profile_get_unknown_is_named(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        result = await app.tools.dispatch(
            "page_profile", {"action": "get", "profile_id": "missing"}
        )
        assert _error(result) == ErrorCode.PROFILE_NOT_FOUND
    finally:
        await app.close()


async def test_profile_archive_and_live_delete_rules(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        created = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "work"})
        profile_id = created.data["profile"]["profile_id"]
        archived = await app.tools.dispatch(
            "page_profile", {"action": "archive", "profile_id": profile_id}
        )
        assert archived.data["profile"]["status"] == "suspended"
        again = await app.tools.dispatch(
            "page_profile", {"action": "archive", "profile_id": profile_id}
        )
        assert _error(again) == ErrorCode.PROFILE_ARCHIVED

        other = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "live"})
        live_id = other.data["profile"]["profile_id"]
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": live_id})
        assert opened.ok is True
        blocked = await app.tools.dispatch(
            "page_profile", {"action": "delete", "profile_id": live_id}
        )
        assert _error(blocked) == ErrorCode.PROFILE_BUSY
        assert blocked.error["details"]["force_required"] is True
        forced = await app.tools.dispatch(
            "page_profile", {"action": "delete", "profile_id": live_id, "force": True}
        )
        assert forced.ok is True, forced.error
        assert forced.data["lifecycle"] == "deleted"
        assert any(record["action"] == "force_delete" for record in app.audit.tail(20))
    finally:
        await app.close()


async def test_profile_list_hides_deleted_keeps_archived(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        keep = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "arch"})
        gone = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "gone"})
        await app.tools.dispatch(
            "page_profile", {"action": "archive", "profile_id": keep.data["profile"]["profile_id"]}
        )
        await app.tools.dispatch(
            "page_profile", {"action": "delete", "profile_id": gone.data["profile"]["profile_id"]}
        )
        listed = await app.tools.dispatch("page_profile", {"action": "list"})
        names = [item["name"] for item in listed.data["profiles"]]
        assert names == ["arch"]
    finally:
        await app.close()


async def test_profile_rotate_key_rewraps_without_plaintext(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        created = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "keys"})
        profile_id = created.data["profile"]["profile_id"]
        before = app.profiles._store.load_key(profile_id)  # noqa: SLF001 - store owner oracle
        assert before is not None
        rotated = await app.tools.dispatch(
            "page_profile", {"action": "rotate_key", "profile_id": profile_id}
        )
        assert rotated.ok is True, rotated.error
        after = app.profiles._store.load_key(profile_id)  # noqa: SLF001
        assert after is not None
        assert after.key_id != before.key_id
        assert after.wrapped != before.wrapped
        raw = (
            sqlite3.connect(tmp_path / "pagehand.db")
            .execute("SELECT wrapped_dek FROM profile_keys WHERE profile_id=?", (profile_id,))
            .fetchone()
        )
        assert raw is not None
        assert b"key" not in bytes(raw[0]).lower()
        assert app.audit.tail(1)[0]["action"] == "rotate_key"
    finally:
        await app.close()

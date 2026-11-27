"""M5-D5 — download composition, config validation and startup sweep.

Covers the D5 locked facts: the cap matrix fails as ``CONFIG_INVALID``, the jail
root is created before a session, the startup sweep removes orphan staging/`.part`
leaves, the session layout receives the ``profile_key`` partition, the binder
attaches the bridge before the tool is useful, the close hook releases staging,
``WaitService`` delegates ``condition=download`` and a disabled policy reports
``enabled=false`` with no fabricated rows.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from pagehand.adapters.playwright.download_bridge import DownloadBridge
from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset, load_config
from pagehand.domain.download_name import profile_key
from pagehand.domain.download_state import DownloadState
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps

NOW_MS = 10**12


class DownloadPage(FakePage):
    """A fake page with the one capture capability the binder attaches to."""

    def __init__(self, url: str = "https://app.test/") -> None:
        super().__init__(url=url)
        self.bound: list[DownloadBridge] = []

    async def bind_downloads(self, bridge: DownloadBridge) -> None:
        self.bound.append(bridge)


def _config(tmp_path: Path, **overrides: object) -> Config:
    values: dict[str, object] = {
        "toolset": Toolset.CAPTURE,
        "real_io": False,
        "durable_profiles": True,
        "db_path": tmp_path / "pagehand.db",
        "persistent_root": tmp_path / "profiles",
        "state_bundle_root": tmp_path / "bundles",
        "secret_root": tmp_path / "secrets",
        "artifact_root": tmp_path / "artifacts",
        "download_root": tmp_path / "downloads",
    }
    values.update(overrides)
    return Config(**values)  # type: ignore[arg-type]


async def _app(
    tmp_path: Path,
    *,
    page: FakePage | None = None,
    clock: FakeClock | None = None,
    **overrides: object,
) -> App:
    resolved = clock or FakeClock(start_ms=NOW_MS)
    return await build_app(
        _config(tmp_path, **overrides),
        driver=FakeBrowserDriver(page or DownloadPage()),
        extractor=FakeExtractor(),
        clock=resolved,
        sleeper=FakeSleeper(resolved),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )


# ------------------------------------------------------------ config matrix


def test_download_config_defaults_are_the_arch_values() -> None:
    config = load_config({})
    assert config.downloads_enabled is True
    assert str(config.download_root).replace("\\", "/") == "runtime/downloads"
    assert config.download_max_bytes == 1_073_741_824
    assert config.download_max_files == 100
    assert config.download_quota_bytes == 4_294_967_296
    assert config.download_retention_ms == 604_800_000
    assert config.download_staging_ttl_ms == 86_400_000


@pytest.mark.parametrize(
    "env",
    [
        {"PAGEHAND_DOWNLOAD_MAX_BYTES": "0"},
        {"PAGEHAND_DOWNLOAD_MAX_BYTES": str(4 * 1024**3 + 1)},
        {"PAGEHAND_DOWNLOAD_MAX_FILES": "0"},
        {"PAGEHAND_DOWNLOAD_MAX_FILES": "1001"},
        {"PAGEHAND_DOWNLOAD_QUOTA_BYTES": "1024"},
        {"PAGEHAND_DOWNLOAD_QUOTA_BYTES": str(16 * 1024**3 + 1)},
        {"PAGEHAND_DOWNLOAD_RETENTION_MS": "1"},
        {"PAGEHAND_DOWNLOAD_RETENTION_MS": str(30 * 24 * 3_600_000 + 1)},
        {"PAGEHAND_DOWNLOAD_STAGING_TTL_MS": "1"},
        {"PAGEHAND_DOWNLOAD_STAGING_TTL_MS": str(7 * 24 * 3_600_000 + 1)},
        {"PAGEHAND_DOWNLOAD_ROOT": "   "},
        {"PAGEHAND_DOWNLOAD_ROOT": "runtime/../escape"},
        {"PAGEHAND_DOWNLOAD_ROOT": str(Path(Path.cwd().anchor))},
    ],
)
def test_invalid_download_config_fails_closed(env: dict[str, str]) -> None:
    with pytest.raises(PageHandError) as exc:
        load_config(env)
    assert exc.value.code is ErrorCode.CONFIG_INVALID


def test_quota_below_the_per_file_cap_is_refused() -> None:
    with pytest.raises(PageHandError) as exc:
        load_config(
            {
                "PAGEHAND_DOWNLOAD_MAX_BYTES": "2048",
                "PAGEHAND_DOWNLOAD_QUOTA_BYTES": "1024",
            }
        )
    assert exc.value.code is ErrorCode.CONFIG_INVALID


# --------------------------------------------------------- startup policy


async def test_startup_sweep_removes_orphan_part_and_staging(tmp_path: Path) -> None:
    key = profile_key("default")
    profile = tmp_path / "downloads" / key
    part = profile / "s_old" / ".part-d_1"
    part.parent.mkdir(parents=True)
    part.write_bytes(b"orphan")
    staging = profile / ".staging" / "s_old" / "0"
    staging.mkdir(parents=True)
    (staging / "body.bin").write_bytes(b"staged")
    for path in (part, staging / "body.bin", staging):
        os.utime(path, (0, 0))

    app = await _app(tmp_path)
    await app.close()

    assert not part.exists()
    assert not staging.exists()


async def test_disabled_policy_is_honest_and_fabricates_no_row(tmp_path: Path) -> None:
    app = await _app(tmp_path, downloads_enabled=False)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "off"})
        assert opened.ok is True and opened.data is not None
        session = opened.data["session"]["session_id"]
        policy = await app.tools.dispatch(
            "page_capture", {"action": "download_policy", "session_id": session}
        )
        assert policy.ok is True and policy.data is not None
        assert policy.data["enabled"] is False
        assert policy.data["quarantine"] is True and policy.data["auto_open"] is False
        listed = await app.tools.dispatch(
            "page_capture", {"action": "downloads", "session_id": session}
        )
        assert listed.ok is True and listed.data is not None
        assert listed.data["downloads"] == []
        assert listed.data["count"] == 0
        assert listed.data["policy"]["enabled"] is False
    finally:
        await app.close()


# ------------------------------------------------------- layout and binder


async def test_persistent_layout_binds_the_profile_key_and_releases_staging(
    tmp_path: Path,
) -> None:
    page = DownloadPage()
    driver = FakeBrowserDriver(page)
    clock = FakeClock(start_ms=NOW_MS)
    app = await build_app(
        _config(tmp_path, context_mode="persistent"),
        driver=driver,
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )
    try:
        opened = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_id": "layout"}
        )
        assert opened.ok is True and opened.data is not None
        session = opened.data["session"]["session_id"]
        assert driver.last_options is not None
        assert driver.last_options.accept_downloads is True
        staging = Path(driver.last_options.downloads_path)
        assert staging == (
            tmp_path / "downloads" / profile_key("layout") / ".staging" / session / "0"
        )
        assert staging.is_dir()
        assert len(page.bound) == 1
        assert isinstance(page.bound[0], DownloadBridge)
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session})
        assert not staging.exists()
    finally:
        await app.close()


# ---------------------------------------------------------- wait wiring


async def test_wait_download_delegates_and_validates_the_state_enum(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "wait"})
        assert opened.ok is True and opened.data is not None
        session = opened.data["session"]["session_id"]
        timed = await app.tools.dispatch(
            "page_wait_for",
            {"session_id": session, "condition": "download", "timeout_ms": 1},
        )
        assert timed.ok is False and timed.error is not None
        assert timed.error["code"] == ErrorCode.WAIT_TIMEOUT
        assert timed.error["details"]["condition"] == "download"
        invalid = await app.tools.dispatch(
            "page_wait_for",
            {
                "session_id": session,
                "condition": "download",
                "download_state": ["done"],
                "timeout_ms": 10,
            },
        )
        assert invalid.ok is False and invalid.error is not None
        assert invalid.error["code"] == ErrorCode.SCHEMA_INVALID
        assert invalid.error["details"]["param"] == "state"
    finally:
        await app.close()


async def test_accept_downloads_tracks_the_profile_not_only_the_flag(tmp_path: Path) -> None:
    page = DownloadPage()
    driver = FakeBrowserDriver(page)
    clock = FakeClock(start_ms=NOW_MS)
    network = await build_app(
        _config(tmp_path, toolset=Toolset.NETWORK),
        driver=driver,
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )
    try:
        await network.tools.dispatch("page_session", {"action": "open", "profile_id": "net"})
        assert driver.last_options is not None
        assert driver.last_options.accept_downloads is False
        assert page.bound == []
    finally:
        await network.close()


def test_download_state_enum_is_the_documented_one() -> None:
    assert {state.value for state in DownloadState} == {
        "observed",
        "in_progress",
        "completed",
        "blocked",
        "failed",
        "canceled",
        "saving",
        "saved",
        "deleted",
        "expired",
        "discarded",
    }

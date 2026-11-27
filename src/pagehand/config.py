"""Typed configuration — validated once at composition, no env reads elsewhere."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from pagehand.domain.bounds import Bounds
from pagehand.domain.config_guard import assert_safe_env
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Viewport
from pagehand.domain.secret import normalize_origin


class Toolset(StrEnum):
    CORE = "core"
    STATE = "state"
    NETWORK = "network"
    CAPTURE = "capture"
    TRACE = "trace"
    SCENARIO = "scenario"
    FULL = "full"
    CUSTOM = "custom"


class Autonomy(StrEnum):
    FULL = "full"
    ASSISTED = "assisted"
    SUPERVISED = "supervised"


@dataclass(frozen=True, slots=True)
class Config:
    toolset: Toolset = Toolset.CORE
    autonomy: Autonomy = Autonomy.FULL
    real_io: bool = False
    app_env: str = "development"
    durable_profiles: bool = False
    key_backend: str = "none"
    dev_keys: bool = False
    db_path: Path = Path("runtime/pagehand.db")
    key_root: Path = Path("runtime/keys")
    persistent_root: Path = Path("runtime/profiles")
    context_mode: str = "ephemeral"
    state_budget_bytes: int = 5 * 1024 * 1024
    idle_timeout_ms: int = 30 * 60 * 1_000
    sweep_interval_ms: int = 30_000
    max_lifetime_ms: int = 0
    checkpoint_every_actions: int = 10
    checkpoint_every_ms: int = 60_000
    pin_ttl_ms: int = 24 * 60 * 60 * 1_000
    read_lease_ttl_ms: int = 60_000
    write_lease_ttl_ms: int = 30_000
    handoff_timeout_ms: int = 10 * 60 * 1_000
    handoff_max_timeout_ms: int = 30 * 60 * 1_000
    handoff_result_ttl_ms: int = 10 * 60 * 1_000
    handoff_max_result_ttl_ms: int = 30 * 60 * 1_000
    handoff_console_url: str = "http://127.0.0.1:8765/console"
    handoff_allow_remote: bool = False
    handoff_remote_url: str = ""
    handoff_remote_allowlist: tuple[str, ...] = ()
    egress_allow_private: bool = False
    egress_dns_timeout_ms: int = 2_000
    # Absolute cross-origin redirect rules are refused unless the target origin
    # is explicitly allowlisted here (T-895, ADR 0066b).
    route_allowed_origins: tuple[str, ...] = ()
    artifact_root: Path = Path("runtime/artifacts")
    # ADR 0069: durable network recording is opt-in and supervised per disk root.
    network_record_to_disk: bool = False
    network_recovery_scan_max_bytes: int = 1 << 20
    network_interrupted_ids_max: int = 100
    upload_root: Path = Path("runtime/uploads")
    upload_max_bytes: int = 25_000_000
    # ADR 0072 / ARCH-DOWNLOADS §6.1: process-wide download policy. Effective
    # only where `page_capture` is exposed; validated at composition.
    downloads_enabled: bool = True
    download_root: Path = Path("runtime/downloads")
    download_max_bytes: int = 1_073_741_824
    download_max_files: int = 100
    download_quota_bytes: int = 4_294_967_296
    download_retention_ms: int = 604_800_000
    download_staging_ttl_ms: int = 86_400_000
    artifact_retention_ms: int = 7 * 24 * 60 * 60 * 1_000
    state_bundle_root: Path = Path("runtime/state")
    secret_root: Path = Path("runtime/secrets")
    env_namespace_prefix: str = "PAGEHAND_SECRET_"
    profile_list_default: int = 50
    profile_list_max: int = 200
    headless: bool = True
    engine: str = "chromium"
    cdp_fallback: bool = True
    viewport: Viewport = field(default_factory=Viewport)
    locale: str = "en-US"
    timezone: str = "UTC"
    bounds: Bounds = field(default_factory=Bounds)
    master_key_env: str = "PAGEHAND_MASTER_KEY"


def _origins(value: str) -> tuple[str, ...]:
    """Parse a comma-separated origin allowlist and validate each origin."""
    found: list[str] = []
    for item in value.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            origin = normalize_origin(candidate)
        except PageHandError as exc:
            raise ValueError("PAGEHAND_ROUTE_ALLOWED_ORIGINS contains an invalid origin") from exc
        if origin not in found:
            found.append(origin)
    return tuple(found)


def _bool(value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ValueError(value)


HOUR_MS = 3_600_000
DOWNLOAD_MAX_BYTES_CAP = 4 * 1024**3
DOWNLOAD_QUOTA_CAP = 16 * 1024**3
DOWNLOAD_MAX_FILES_CAP = 1_000
DOWNLOAD_RETENTION_MAX_MS = 30 * 24 * HOUR_MS
DOWNLOAD_STAGING_TTL_MAX_MS = 7 * 24 * HOUR_MS


def _download_int(source: Mapping[str, str], key: str, default: int, low: int, high: int) -> int:
    """One bounded integer: out-of-range is a startup failure, never a clamp."""
    value = int(source.get(key, str(default)))
    if value < low or value > high:
        raise ValueError(f"{key} must be within {low}..{high}")
    return value


def _download_root(value: str) -> Path:
    """Non-empty, not a filesystem root and no ``..`` after resolution (A41/A42)."""
    text = value.strip()
    if not text:
        raise ValueError("PAGEHAND_DOWNLOAD_ROOT must not be empty")
    raw = Path(text)
    if ".." in raw.parts:
        raise ValueError("PAGEHAND_DOWNLOAD_ROOT must not contain '..'")
    resolved = raw.expanduser().resolve()
    if resolved == Path(resolved.anchor):
        raise ValueError("PAGEHAND_DOWNLOAD_ROOT must not be a filesystem root")
    return raw


def load_config(env: Mapping[str, str] | None = None) -> Config:
    source = os.environ if env is None else env
    try:
        toolset = Toolset(source.get("PAGEHAND_TOOLSET", Toolset.CORE.value))
        autonomy = Autonomy(source.get("PAGEHAND_AUTONOMY", Autonomy.FULL.value))
        app_env = source.get("PAGEHAND_APP_ENV", "development").strip().lower()
        dev_keys = _bool(source.get("PAGEHAND_DEV_KEYS", "false"))
        assert_safe_env(source)
        context_mode = source.get("PAGEHAND_CONTEXT_MODE", "ephemeral").strip().lower()
        if context_mode not in {"ephemeral", "persistent"}:
            raise ValueError("PAGEHAND_CONTEXT_MODE must be ephemeral|persistent")
        allow_remote = _bool(source.get("PAGEHAND_HANDOFF_ALLOW_REMOTE", "false"))
        remote_url = source.get("PAGEHAND_HANDOFF_REMOTE_URL", "").strip()
        remote_allowlist = tuple(
            item.strip().lower()
            for item in source.get("PAGEHAND_HANDOFF_REMOTE_ALLOWLIST", "").split(",")
            if item.strip()
        )
        route_origins = _origins(source.get("PAGEHAND_ROUTE_ALLOWED_ORIGINS", ""))
        if allow_remote and (not remote_url or not remote_allowlist):
            raise ValueError("PAGEHAND_HANDOFF_ALLOW_REMOTE requires a remote URL and allowlist")
        download_max_bytes = _download_int(
            source,
            "PAGEHAND_DOWNLOAD_MAX_BYTES",
            1_073_741_824,
            1,
            DOWNLOAD_MAX_BYTES_CAP,
        )
        download_quota_bytes = _download_int(
            source,
            "PAGEHAND_DOWNLOAD_QUOTA_BYTES",
            4_294_967_296,
            1,
            DOWNLOAD_QUOTA_CAP,
        )
        if download_quota_bytes < download_max_bytes:
            raise ValueError("PAGEHAND_DOWNLOAD_QUOTA_BYTES must be >= DOWNLOAD_MAX_BYTES")
        download_root = _download_root(source.get("PAGEHAND_DOWNLOAD_ROOT", "runtime/downloads"))
        return Config(
            toolset=toolset,
            autonomy=autonomy,
            real_io=_bool(source.get("PAGEHAND_REAL_IO", "false")),
            app_env=app_env,
            durable_profiles=_bool(source.get("PAGEHAND_DURABLE_PROFILES", "false")),
            key_backend=source.get("PAGEHAND_KEY_BACKEND", "none"),
            dev_keys=dev_keys,
            db_path=Path(source.get("PAGEHAND_DB_PATH", "runtime/pagehand.db")),
            key_root=Path(source.get("PAGEHAND_KEY_ROOT", "runtime/keys")),
            persistent_root=Path(source.get("PAGEHAND_PERSISTENT_ROOT", "runtime/profiles")),
            context_mode=context_mode,
            state_budget_bytes=int(source.get("PAGEHAND_STATE_BUDGET_BYTES", str(5 * 1024 * 1024))),
            idle_timeout_ms=int(source.get("PAGEHAND_IDLE_TIMEOUT_MS", str(30 * 60 * 1_000))),
            sweep_interval_ms=int(source.get("PAGEHAND_SWEEP_INTERVAL_MS", "30000")),
            max_lifetime_ms=int(source.get("PAGEHAND_MAX_LIFETIME_MS", "0")),
            checkpoint_every_actions=int(source.get("PAGEHAND_CHECKPOINT_EVERY_ACTIONS", "10")),
            checkpoint_every_ms=int(source.get("PAGEHAND_CHECKPOINT_EVERY_MS", "60000")),
            pin_ttl_ms=int(source.get("PAGEHAND_PIN_TTL_MS", str(24 * 60 * 60 * 1_000))),
            read_lease_ttl_ms=int(source.get("PAGEHAND_READ_LEASE_TTL_MS", "60000")),
            write_lease_ttl_ms=int(source.get("PAGEHAND_WRITE_LEASE_TTL_MS", "30000")),
            handoff_timeout_ms=int(source.get("PAGEHAND_HANDOFF_TIMEOUT_MS", str(10 * 60 * 1_000))),
            handoff_max_timeout_ms=int(
                source.get("PAGEHAND_HANDOFF_MAX_TIMEOUT_MS", str(30 * 60 * 1_000))
            ),
            handoff_result_ttl_ms=int(
                source.get("PAGEHAND_HANDOFF_RESULT_TTL_MS", str(10 * 60 * 1_000))
            ),
            handoff_max_result_ttl_ms=int(
                source.get("PAGEHAND_HANDOFF_MAX_RESULT_TTL_MS", str(30 * 60 * 1_000))
            ),
            handoff_console_url=source.get(
                "PAGEHAND_HANDOFF_CONSOLE_URL", "http://127.0.0.1:8765/console"
            ),
            handoff_allow_remote=allow_remote,
            handoff_remote_url=remote_url,
            handoff_remote_allowlist=remote_allowlist,
            egress_allow_private=_bool(source.get("PAGEHAND_EGRESS_ALLOW_PRIVATE", "false")),
            egress_dns_timeout_ms=int(source.get("PAGEHAND_EGRESS_DNS_TIMEOUT_MS", "2000")),
            route_allowed_origins=route_origins,
            artifact_root=Path(source.get("PAGEHAND_ARTIFACT_ROOT", "runtime/artifacts")),
            network_record_to_disk=_bool(source.get("PAGEHAND_NETWORK_RECORD_TO_DISK", "false")),
            network_recovery_scan_max_bytes=int(
                source.get("PAGEHAND_NETWORK_RECOVERY_SCAN_MAX_BYTES", str(1 << 20))
            ),
            network_interrupted_ids_max=int(
                source.get("PAGEHAND_NETWORK_INTERRUPTED_IDS_MAX", "100")
            ),
            upload_root=Path(source.get("PAGEHAND_UPLOAD_ROOT", "runtime/uploads")),
            upload_max_bytes=int(source.get("PAGEHAND_UPLOAD_MAX_BYTES", "25000000")),
            downloads_enabled=_bool(source.get("PAGEHAND_DOWNLOADS_ENABLED", "true")),
            download_root=download_root,
            download_max_bytes=download_max_bytes,
            download_max_files=_download_int(
                source, "PAGEHAND_DOWNLOAD_MAX_FILES", 100, 1, DOWNLOAD_MAX_FILES_CAP
            ),
            download_quota_bytes=download_quota_bytes,
            download_retention_ms=_download_int(
                source,
                "PAGEHAND_DOWNLOAD_RETENTION_MS",
                604_800_000,
                HOUR_MS,
                DOWNLOAD_RETENTION_MAX_MS,
            ),
            download_staging_ttl_ms=_download_int(
                source,
                "PAGEHAND_DOWNLOAD_STAGING_TTL_MS",
                86_400_000,
                HOUR_MS,
                DOWNLOAD_STAGING_TTL_MAX_MS,
            ),
            artifact_retention_ms=int(
                source.get("PAGEHAND_ARTIFACT_RETENTION_MS", str(7 * 24 * 60 * 60 * 1_000))
            ),
            state_bundle_root=Path(source.get("PAGEHAND_STATE_BUNDLE_ROOT", "runtime/state")),
            secret_root=Path(source.get("PAGEHAND_SECRET_ROOT", "runtime/secrets")),
            env_namespace_prefix=source.get("PAGEHAND_SECRET_ENV_PREFIX", "PAGEHAND_SECRET_"),
            profile_list_default=int(source.get("PAGEHAND_PROFILE_LIST_DEFAULT", "50")),
            profile_list_max=int(source.get("PAGEHAND_PROFILE_LIST_MAX", "200")),
            headless=_bool(source.get("PAGEHAND_HEADLESS", "true")),
            engine=source.get("PAGEHAND_ENGINE", "chromium"),
            cdp_fallback=_bool(source.get("PAGEHAND_CDP_FALLBACK", "true")),
            locale=source.get("PAGEHAND_LOCALE", "en-US"),
            timezone=source.get("PAGEHAND_TIMEZONE", "UTC"),
        )
    except (ValueError, TypeError) as exc:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            "invalid configuration",
            details={"reason": str(exc)},
        ) from exc

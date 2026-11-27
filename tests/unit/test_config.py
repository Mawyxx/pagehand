"""T-025 config validation and fail-closed defaults."""

from __future__ import annotations

import pytest

from pagehand.config import Autonomy, Toolset, load_config
from pagehand.domain.errors import ErrorCode, PageHandError


def test_defaults_are_core_and_full() -> None:
    config = load_config({})
    assert config.toolset is Toolset.CORE
    assert config.autonomy is Autonomy.FULL
    assert config.real_io is False


def test_invalid_toolset_fails_closed() -> None:
    with pytest.raises(PageHandError) as exc:
        load_config({"PAGEHAND_TOOLSET": "bogus"})
    assert exc.value.code is ErrorCode.CONFIG_INVALID


def test_invalid_bool_fails_closed() -> None:
    with pytest.raises(PageHandError) as exc:
        load_config({"PAGEHAND_REAL_IO": "maybe"})
    assert exc.value.code is ErrorCode.CONFIG_INVALID


def test_dev_keys_are_forbidden_in_production() -> None:
    with pytest.raises(PageHandError) as exc:
        load_config({"PAGEHAND_APP_ENV": "production", "PAGEHAND_DEV_KEYS": "true"})
    assert exc.value.code is ErrorCode.CONFIG_INVALID


def test_m3_defaults_and_system_key_ids() -> None:
    config = load_config({"PAGEHAND_DURABLE_PROFILES": "true", "PAGEHAND_KEY_BACKEND": "auto"})
    assert config.durable_profiles is True
    assert config.key_backend == "auto"
    from pagehand.adapters.system.ids import SystemIdGenerator

    ids = SystemIdGenerator()
    assert ids.profile().startswith("p_")
    assert ids.key().startswith("k_")


def test_route_redirect_origins_are_parsed_and_validated() -> None:
    config = load_config(
        {"PAGEHAND_ROUTE_ALLOWED_ORIGINS": "https://b.test, https://a.test,https://b.test"}
    )
    assert config.route_allowed_origins == ("https://b.test", "https://a.test")
    assert load_config({}).route_allowed_origins == ()


def test_an_invalid_route_redirect_origin_fails_closed() -> None:
    with pytest.raises(PageHandError) as exc:
        load_config({"PAGEHAND_ROUTE_ALLOWED_ORIGINS": "file:///etc/passwd"})
    assert exc.value.code is ErrorCode.CONFIG_INVALID

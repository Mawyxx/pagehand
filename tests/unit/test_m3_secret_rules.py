"""Unit — pure secret rules: TTL, origin normalisation and value bounds."""

from __future__ import annotations

import pytest

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import (
    DEFAULT_SECRET_TTL_MS,
    MAX_SECRET_FIELDS,
    MAX_SECRET_ORIGINS,
    MAX_SECRET_TTL_MS,
    MAX_SECRET_VALUE_BYTES,
    SecretRecord,
    field_allowed,
    normalize_origin,
    origin_allowed,
    origin_of_url,
    secret_ttl,
    validate_fields,
    validate_origins,
    validate_ref,
    validate_value,
    zeroize,
)


def _error(exc: pytest.ExceptionInfo[PageHandError]) -> ErrorCode:
    return exc.value.code


def test_ttl_default_cap_and_invalid() -> None:
    assert secret_ttl(None) == DEFAULT_SECRET_TTL_MS
    assert secret_ttl(1_000) == 1_000
    for bad in (0, -1, MAX_SECRET_TTL_MS + 1, True):
        with pytest.raises(PageHandError) as exc:
            secret_ttl(bad)  # type: ignore[arg-type]
        assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID


def test_origin_normalisation_and_matching() -> None:
    assert normalize_origin("HTTPS://App.Test/") == "https://app.test"
    assert normalize_origin("https://app.test:443") == "https://app.test"
    assert normalize_origin("http://app.test:80") == "http://app.test"
    assert normalize_origin("https://app.test:8443") == "https://app.test:8443"
    for bad in ("", "ftp://app.test", "https://app.test/path", "https://", 5, "not a url"):
        with pytest.raises(PageHandError) as exc:
            normalize_origin(bad)  # type: ignore[arg-type]
        assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    assert origin_of_url("about:blank") == ""
    assert origin_of_url("https://app.test:443/x") == "https://app.test"
    record = SecretRecord(
        handle="h",
        label="",
        origins=("https://app.test",),
        fields=("password",),
        created_ms=0,
        expires_ms=10,
        value=bytearray(b"x"),
    )
    assert origin_allowed(record, "https://app.test") is True
    assert origin_allowed(record, "https://app.test.evil") is False
    assert origin_allowed(record, "") is False
    assert field_allowed(record, "password") is True
    assert field_allowed(record, None) is False
    assert record.expired(10) is True
    assert record.metadata()["single_use"] is True


def test_origins_fields_and_ref_validation() -> None:
    assert validate_origins(["https://b.test", "https://a.test", "https://a.test"]) == (
        "https://b.test",
        "https://a.test",
    )
    for bad in (None, [], ["bad"], ["https://a.test"] * (MAX_SECRET_ORIGINS + 1)):
        with pytest.raises(PageHandError):
            validate_origins(bad)  # type: ignore[arg-type]
    assert validate_fields(None) == ()
    assert validate_fields(["password"]) == ("password",)
    for bad in ("password", ["bad field"], ["x"] * (MAX_SECRET_FIELDS + 1)):
        with pytest.raises(PageHandError):
            validate_fields(bad)  # type: ignore[arg-type]
    assert validate_ref("SITE_PASSWORD") == "SITE_PASSWORD"
    for bad in ("", "../x", "1BAD", 5):
        with pytest.raises(PageHandError):
            validate_ref(bad)  # type: ignore[arg-type]


def test_value_bounds_and_zeroize() -> None:
    assert validate_value(b"ok") == bytearray(b"ok")
    for bad in (b"", b"x" * (MAX_SECRET_VALUE_BYTES + 1)):
        with pytest.raises(PageHandError):
            validate_value(bad)
    buffer = bytearray(b"secret")
    zeroize(buffer)
    assert buffer == bytearray()

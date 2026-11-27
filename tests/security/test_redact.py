"""T-010 / AC-010 — no secret values in outbound sinks."""

from __future__ import annotations

from pagehand.domain.redact import apply, redact_url


def test_nested_secrets_are_masked() -> None:
    payload = {
        "password": "hunter2",
        "headers": {"Authorization": "Bearer abc"},
        "user": {"name": "student", "token": "t0ken"},
    }
    masked = apply(payload)
    assert masked["password"] == "***"
    assert masked["headers"]["Authorization"] == "***"
    assert masked["user"]["token"] == "***"
    assert masked["user"]["name"] == "student"


def test_url_secrets_are_redacted() -> None:
    redacted = redact_url("https://idp.example/cb?code=abc&state=xyz&ok=1")
    assert "code=***" in redacted
    assert "state=***" in redacted
    assert "ok=1" in redacted

"""Envelope sanitation — one application point for every tool payload.

Why: page/act/invoke/nav/read responses all cross the same MCP boundary. Redacting
inside each projector leaves envelopes that forget (or a new envelope) leaking
OAuth tokens through `href`, a form `action`, `navigation.to_url` or
`page_errors[].url`. The router redacts once here, after the application owner has
built the complete payload, and re-syncs the context counters so the reported
size still describes the sanitized body (T-401).
"""

from __future__ import annotations

from pagehand.domain.context_budget import measure
from pagehand.domain.redact import redact_urls

_CONTEXT_KEYS = frozenset({"context_chars", "context_budget"})


def clean_envelope(payload: dict[str, object]) -> dict[str, object]:
    """Redact URL-bearing values and keep `context_chars` truthful."""
    result = dict(redact_urls(payload))
    if _CONTEXT_KEYS.issubset(result):
        body = {key: value for key, value in result.items() if key not in _CONTEXT_KEYS}
        result["context_chars"] = measure(body)
    return result


def clean_error(error: dict[str, object]) -> dict[str, object]:
    """Error context/details are untrusted too; never let a URL token through."""
    return dict(redact_urls(error))


__all__ = ["clean_envelope", "clean_error"]

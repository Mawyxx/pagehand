"""Redaction — the single owner of masking and URL/header sanitization."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# One deny-list for every masking surface (A39). Short/ambiguous words use
# token boundaries so "shipping" or "discard" cannot be mistaken for a secret.
_SENSITIVE_KEY = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|authorization|cookie|session[_-]?id"
    r"|one[-_]?time|otp[-_]?code|otp|cvv|cvc|ssn|social[_-]?security|iban"
    r"|card[-_]?number|credit[-_]?card|cc[-_]?(number|csc|exp)|pin[-_]?code)",
    re.IGNORECASE,
)
_SENSITIVE_TOKEN = re.compile(r"(?:^|[^a-z0-9])(pin|card|cc)(?:$|[^a-z0-9])", re.IGNORECASE)
# `src`, `poster` and `formaction` are URL-bearing DOM attributes. The current
# extractor only emits href/action, so they are defensive entries: a future
# extractor field cannot bypass the one redaction owner.
_URL_FIELDS = frozenset(
    {"url", "from", "to", "from_url", "to_url", "href", "action", "src", "poster", "formaction"}
)
# Explicit OAuth/SAML keys that are not substrings of the mask regex (`code`,
# `state`, assertions). `_query_sensitive` also consults `is_sensitive`, so
# camelCase (`accessToken`) and user-defined token names are masked too.
_SENSITIVE_QUERY = {
    "code",
    "state",
    "access_token",
    "accesstoken",
    "id_token",
    "idtoken",
    "refresh_token",
    "refreshtoken",
    "token",
    "session",
    "client_secret",
    "clientsecret",
    "code_verifier",
    "samlresponse",
    "saml_response",
    "saml_assertion",
    "assertion",
    "ticket",
}
_MASK = "***"


def is_sensitive(key: str) -> bool:
    return bool(_SENSITIVE_KEY.search(key) or _SENSITIVE_TOKEN.search(key))


def mask_value(value: object) -> str:
    return _MASK if value not in (None, "") else ""


def apply(value: Any) -> Any:
    """Why: one redaction path for logs, audit, trace, timeline, metrics and render."""
    if isinstance(value, dict):
        return {
            key: (mask_value(item) if is_sensitive(str(key)) else apply(item))
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return type(value)(apply(item) for item in value)
    return value


def _query_sensitive(key: str) -> bool:
    return key.lower() in _SENSITIVE_QUERY or is_sensitive(key)


def _sanitized_query(raw: str) -> str:
    pairs = [
        (key, _MASK if _query_sensitive(key) else value)
        for key, value in parse_qsl(raw, keep_blank_values=True)
    ]
    return urlencode(pairs, safe="*")


def redact_url(url: str) -> str:
    """Mask OAuth/SAML values in the query **and** in the fragment.

    Implicit-flow tokens arrive in `#access_token=…`, so a fragment that looks
    like a query is sanitized with the same deny list (T-394).
    """
    try:
        parts = urlsplit(url)
        query = _sanitized_query(parts.query)
        fragment = parts.fragment
        if "=" in fragment and not fragment.startswith("!"):
            fragment = _sanitized_query(fragment)
        netloc = parts.netloc
        if parts.username is not None or parts.password is not None:
            # Userinfo can carry credentials; never forward it to a sink.
            host = parts.hostname or ""
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"
            netloc = host if parts.port is None else f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, query, fragment))
    except ValueError:
        return url


def redact_urls(value: Any) -> Any:
    """Redact URL-bearing fields (`url`, `*_url`, `href`, `action`, from/to).

    `href` and `action` carry tokens on links and form submissions just like a
    top-level `url`; one key owner prevents an envelope from leaking through an
    element attribute or a form target (T-401).
    """
    if isinstance(value, dict):
        cleaned: dict[Any, Any] = {}
        for key, item in value.items():
            name = str(key)
            if isinstance(item, str) and (name in _URL_FIELDS or name.endswith("_url")):
                cleaned[key] = redact_url(item)
            else:
                cleaned[key] = redact_urls(item)
        return cleaned
    if isinstance(value, list | tuple):
        return type(value)(redact_urls(item) for item in value)
    return value


__all__ = ["apply", "is_sensitive", "mask_value", "redact_url", "redact_urls"]

"""Transport policy — 429/Retry-After classification, robots and origin labels.

Pure functions only: reads may retry inside one budget, writes never do
(A14/A41); robots is opt-in. Builders live in ``transport_policy``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from urllib.parse import urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.transport_cert import build_client_cert
from pagehand.domain.transport_policy import (  # re-exported public builders
    blocked,
    build_proxy,
    invalid,
)
from pagehand.domain.transport_settings import (
    build_basic_auth,
    build_politeness,
    build_robots_paths,
)
from pagehand.domain.transport_types import (
    BROWSER_CONTEXT_SCOPE,
    BasicAuthConfig,
    CertificateFacts,
    ClientCertConfig,
    PolitenessPolicy,
    ProxyConfig,
    TransportPolicy,
)

RETRYABLE_STATUS = frozenset({429, 503})
# Chromium proxy failures are the only transport errors the guard treats as a
# proxy fact; a generic connection error stays a navigation failure (A44).
PROXY_FAILURE_MARKERS = (
    "err_proxy_connection_failed",
    "err_tunnel_connection_failed",
    "err_proxy_auth_unsupported",
    "err_proxy_auth_requested",
    "err_socks_connection_failed",
    "err_socks_server_connection_failed",
)


@dataclass(frozen=True, slots=True)
class RetryDecision:
    retry: bool
    delay_ms: int
    retry_after_ms: int
    attempts_left: int

    def to_dict(self) -> dict[str, object]:
        return {
            "retry": self.retry,
            "delay_ms": self.delay_ms,
            "retry_after_ms": self.retry_after_ms,
            "attempts_left": self.attempts_left,
        }


def policy_for(
    profile_id: str,
    *,
    proxy: ProxyConfig | None = None,
    client_cert: ClientCertConfig | None = None,
    basic_auth: tuple[BasicAuthConfig, ...] = (),
    politeness: PolitenessPolicy | None = None,
) -> TransportPolicy:
    """Assemble the resolved policy; types are checked by the provider."""
    return TransportPolicy(
        profile_id=profile_id,
        proxy=proxy,
        client_cert=client_cert,
        basic_auth=basic_auth,
        politeness=politeness or PolitenessPolicy(),
    )


def retry_after(value: object) -> int | None:
    """Parse ``Retry-After`` seconds; an invalid header is ignored, not guessed."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        seconds = float(value)
    elif isinstance(value, str):
        try:
            seconds = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if seconds < 0 or seconds > 86_400:
        return None
    return int(seconds * 1_000)


def _jitter(policy: PolitenessPolicy, attempt: int) -> int:
    # Deterministic jitter keeps the policy pure and the tests reproducible.
    if policy.jitter_ms <= 0:
        return 0
    return (attempt * 37) % (policy.jitter_ms + 1)


def pace_delay(policy: PolitenessPolicy, label: str) -> int:
    """Per-origin pacing delay before an automated navigation starts.

    Jitter is derived from the bounded origin label (not from a clock), so the
    policy stays pure and two sessions on the same origin pace the same way.
    """
    if policy.min_delay_ms <= 0:
        return 0
    if policy.jitter_ms <= 0:
        return policy.min_delay_ms
    digest = hashlib.sha256(label.encode()).hexdigest()
    extra = int(digest[:8], 16) % (policy.jitter_ms + 1)
    return policy.min_delay_ms + extra


def proxy_failure_reason(message: str) -> str | None:
    """Map an engine error message to a proxy failure reason, or ``None``.

    Only Chromium's explicit proxy error codes qualify; a DNS or connection
    error is not evidence that the proxy refused the request (A44).
    """
    lowered = message.lower()
    for marker in PROXY_FAILURE_MARKERS:
        if marker in lowered:
            return marker.removeprefix("err_")
    return None


def classify(
    policy: PolitenessPolicy,
    *,
    status: int,
    read: bool,
    attempt: int,
    retry_after_value: object = None,
    elapsed_ms: int,
    dispatched: bool,
) -> RetryDecision:
    """Classify a 429/503; raise ``RATE_LIMITED`` when the budget is exhausted.

    ``attempt`` is the number of retries already performed (0 for the first
    response). A write is never retried, even when the header invites it.
    """
    if status not in RETRYABLE_STATUS:
        return RetryDecision(False, 0, 0, 0)
    header_ms = retry_after(retry_after_value) if policy.respect_retry_after else None
    base = policy.min_delay_ms if header_ms is None else header_ms
    capped = min(base, policy.retry_after_cap_ms)
    delay = min(capped + _jitter(policy, attempt), policy.retry_after_cap_ms)
    if not read:
        raise rate_limited(
            attempt=attempt,
            retry_after_ms=delay,
            dispatched=dispatched,
            safe_to_retry_action=False,
            method_class="write",
        )
    left = max(0, policy.max_retries_429 - attempt)
    if attempt >= policy.max_retries_429 or elapsed_ms + delay > policy.total_deadline_ms:
        raise rate_limited(
            attempt=attempt,
            retry_after_ms=delay,
            dispatched=dispatched,
            safe_to_retry_action=False,
            method_class="read",
        )
    return RetryDecision(True, delay, delay, left)


def rate_limited(
    *,
    attempt: int,
    retry_after_ms: int,
    dispatched: bool,
    safe_to_retry_action: bool,
    method_class: str,
) -> PageHandError:
    return PageHandError(
        ErrorCode.RATE_LIMITED,
        "origin is rate limiting requests",
        retryable=True,
        dispatched=dispatched,
        details={
            "attempts": attempt,
            "retry_after_ms": retry_after_ms,
            "safe_to_retry_action": safe_to_retry_action,
            "method_class": method_class,
        },
    )


def robots_allowed(policy: PolitenessPolicy, url: str) -> bool:
    """Robots is opt-in; when off every path is allowed (no surprise fetch)."""
    if not policy.respect_robots:
        return True
    path = urlsplit(url).path or "/"
    return not any(path.startswith(prefix) for prefix in policy.disallowed_paths)


def robots_error(url: str, disallowed: tuple[str, ...]) -> PageHandError:
    return PageHandError(
        ErrorCode.ROBOTS_DISALLOWED,
        "robots policy disallows this navigation",
        retryable=False,
        dispatched=False,
        details={"origin": origin_label(url), "disallowed": list(disallowed)},
    )


def origin_label(url: str) -> str:
    """Bounded metric label: scheme+host+port hash, never path/query/token."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in {"http", "https"} or not host:
        return ""
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        return ""
    digest = hashlib.sha256(f"{scheme}://{host}:{port}".encode()).hexdigest()
    return f"o_{digest[:16]}"


def proxy_unavailable(reason: str) -> PageHandError:
    return PageHandError(
        ErrorCode.PROXY_UNAVAILABLE,
        "the proxy refused or was unreachable; direct fallback is disabled",
        retryable=False,
        dispatched=False,
        details={"reason": reason, "direct_requests": 0, "fallback_direct": False},
    )


def tls_client_cert_invalid(reason: str, **details: object) -> PageHandError:
    payload: dict[str, object] = {"reason": reason}
    payload.update(details)
    return PageHandError(
        ErrorCode.TLS_CLIENT_CERT_INVALID,
        "the TLS client certificate is invalid or expired",
        retryable=False,
        dispatched=False,
        details=payload,
    )


def validate_cert_facts(
    facts: object,
    *,
    now_ms: int,
) -> None:
    """Fail closed for known-bad facts; unknown key match is verified by the engine."""
    if not isinstance(facts, CertificateFacts):
        raise tls_client_cert_invalid("inspection_failed")
    if facts.parse_error:
        raise tls_client_cert_invalid("parse_failed", error=facts.parse_error[:120])
    if facts.not_after_ms is not None and now_ms >= facts.not_after_ms:
        raise tls_client_cert_invalid("expired", not_after_ms=facts.not_after_ms)
    if facts.not_before_ms is not None and now_ms < facts.not_before_ms:
        raise tls_client_cert_invalid("not_yet_valid", not_before_ms=facts.not_before_ms)
    if facts.key_matches is False:
        raise tls_client_cert_invalid("key_mismatch")


__all__ = [
    "BROWSER_CONTEXT_SCOPE",
    "PROXY_FAILURE_MARKERS",
    "RETRYABLE_STATUS",
    "RetryDecision",
    "blocked",
    "build_basic_auth",
    "build_client_cert",
    "build_politeness",
    "build_proxy",
    "build_robots_paths",
    "classify",
    "invalid",
    "origin_label",
    "pace_delay",
    "policy_for",
    "proxy_failure_reason",
    "proxy_unavailable",
    "rate_limited",
    "retry_after",
    "robots_allowed",
    "robots_error",
    "tls_client_cert_invalid",
    "validate_cert_facts",
]

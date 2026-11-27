"""Transport value objects — proxy, client cert, Basic auth, politeness.

The DTOs are deliberately explicit about what is agent-visible: proxy and Basic
auth values are returned in full by ``status`` (ADR 0060), while the client key
is only ever a ``key_ref``. ``password`` fields are excluded from ``repr`` so a
stray traceback or debug log cannot print them; only ``to_dict`` exposes them.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

BROWSER_CONTEXT_SCOPE = "browser_context"
PROXY_MODES = ("http", "https", "socks5")
AUTH_SCHEMES = ("basic", "ntlm", "negotiate")
TLS_MIN_VERSION = "TLSv1.2"
LOOPBACK_BYPASS = ("127.0.0.1", "localhost", "::1", "[::1]")


@dataclass(frozen=True, slots=True)
class ProxyConfig:
    server: str
    host: str
    port: int
    mode: str
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    password_ref: str | None = None
    bypass: tuple[str, ...] = LOOPBACK_BYPASS
    fallback_direct: bool = False
    pac_url: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "server": self.server,
            "mode": self.mode,
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "password": self.password,
            "password_ref": self.password_ref,
            "bypass": list(self.bypass),
            "loopback_bypass": True,
            "fallback_direct": self.fallback_direct,
            "pac_url": self.pac_url,
        }

    def with_password(self, password: str | None) -> ProxyConfig:
        return replace(self, password=password)


@dataclass(frozen=True, slots=True)
class ClientCertConfig:
    cert: str
    key_ref: str
    ca_bundle: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "client_cert": self.cert,
            "client_key_ref": self.key_ref,
            "ca_bundle": self.ca_bundle,
            "verify": True,
            "min_version": TLS_MIN_VERSION,
        }


@dataclass(frozen=True, slots=True)
class BasicAuthConfig:
    origin: str
    username: str
    scheme: str = "basic"
    password: str | None = field(default=None, repr=False)
    password_ref: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "origin": self.origin,
            "username": self.username,
            "password": self.password,
            "password_ref": self.password_ref,
            "scheme": self.scheme,
        }

    def with_password(self, password: str | None) -> BasicAuthConfig:
        return replace(self, password=password)


@dataclass(frozen=True, slots=True)
class PolitenessPolicy:
    per_origin_concurrency: int = 1
    min_delay_ms: int = 250
    jitter_ms: int = 100
    max_retries_429: int = 3
    respect_retry_after: bool = True
    retry_after_cap_ms: int = 60_000
    total_deadline_ms: int = 30_000
    respect_robots: bool = False
    disallowed_paths: tuple[str, ...] = ()

    def to_dict(self, *, counters: dict[str, int] | None = None) -> dict[str, object]:
        return {
            "per_origin_concurrency": self.per_origin_concurrency,
            "min_delay_ms": self.min_delay_ms,
            "jitter_ms": self.jitter_ms,
            "max_retries_429": self.max_retries_429,
            "respect_retry_after": self.respect_retry_after,
            "retry_after_cap_ms": self.retry_after_cap_ms,
            "total_deadline_ms": self.total_deadline_ms,
            "respect_robots": self.respect_robots,
            "counters": dict(counters or {}),
        }

    def with_robots(self, respect: bool, disallowed: tuple[str, ...]) -> PolitenessPolicy:
        return replace(self, respect_robots=respect, disallowed_paths=disallowed)


@dataclass(frozen=True, slots=True)
class TransportPolicy:
    """The resolved per-profile policy a context/navigation consumes."""

    profile_id: str
    proxy: ProxyConfig | None = None
    client_cert: ClientCertConfig | None = None
    basic_auth: tuple[BasicAuthConfig, ...] = ()
    politeness: PolitenessPolicy = field(default_factory=PolitenessPolicy)

    def auth_for(self, origin: str) -> BasicAuthConfig | None:
        """Exact-origin lookup only; no suffix/hostname matching (A02)."""
        return next((item for item in self.basic_auth if item.origin == origin), None)


@dataclass(frozen=True, slots=True)
class CertificateFacts:
    """What a certificate inspector could prove; ``None`` means unknown."""

    not_before_ms: int | None
    not_after_ms: int | None
    key_matches: bool | None
    parse_error: str | None = None


@dataclass(frozen=True, slots=True)
class ApplyPlan:
    """Honest browser-context projection; never mutates an existing context."""

    scope: str
    context_options: dict[str, object]
    requires_new_context: bool
    unsupported: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "scope": self.scope,
            "context_options": self.context_options,
            "requires_new_context": self.requires_new_context,
            "unsupported": list(self.unsupported),
        }


BROWSER_CONTEXT_OPTION_KEYS = ("proxy", "http_credentials", "client_certificates")


def context_options(plan: ApplyPlan) -> dict[str, object]:
    """The only Playwright context kwargs a transport policy may set.

    ``ignore_https_errors`` is not on this list and cannot be added: TLS
    verification is never disabled (A16/T-882). Unknown keys from a provider are
    dropped instead of being forwarded blindly.
    """
    return {
        key: plan.context_options[key]
        for key in BROWSER_CONTEXT_OPTION_KEYS
        if plan.context_options.get(key) is not None
    }


__all__ = [
    "AUTH_SCHEMES",
    "BROWSER_CONTEXT_OPTION_KEYS",
    "BROWSER_CONTEXT_SCOPE",
    "LOOPBACK_BYPASS",
    "PROXY_MODES",
    "TLS_MIN_VERSION",
    "ApplyPlan",
    "BasicAuthConfig",
    "CertificateFacts",
    "ClientCertConfig",
    "PolitenessPolicy",
    "ProxyConfig",
    "TransportPolicy",
    "context_options",
]

"""Loopback handoff console — one-time URL, token in fragment, no public bind.

Why: M3 ships the blocking protocol before the native console (M7). The
built-in transport still refuses to expose a public listener: `url_fallback`
and every local transport must resolve to loopback, and `remote_display`
requires an explicit TLS base URL inside the operator allowlist (T-318).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.handoff import HandoffSpec, is_loopback_host
from pagehand.ports.handoff import ConsoleOpen

DEFAULT_LOOPBACK_BASE = "http://127.0.0.1:8765/console"


@dataclass(slots=True)
class LoopbackConsole:
    base_url: str = DEFAULT_LOOPBACK_BASE
    remote_base: str | None = None
    allow_remote: bool = False
    allowlist: tuple[str, ...] = ()
    # Console-only credential; never returned to the agent or logged.
    _resume: dict[str, str] = field(default_factory=dict)

    def open(
        self,
        spec: HandoffSpec,
        *,
        handoff_token: str,
        resume_token: str,
    ) -> ConsoleOpen:
        base = self._base_for(spec.transport)
        url = _with_fragment(base, handoff=spec.handoff_id, token=handoff_token)
        self._resume[spec.handoff_id] = resume_token
        return ConsoleOpen(console_url=url, transport=spec.transport)

    def close(self, handoff_id: str) -> None:
        self._resume.pop(handoff_id, None)

    def _base_for(self, transport: str) -> str:
        if transport == "remote_display":
            return self._remote_base()
        if not self._loopback(self.base_url):
            raise PageHandError(
                ErrorCode.HANDOFF_DENIED,
                "url_fallback console must bind loopback, never a public interface",
                details={"reason": "public_bind", "transport": transport},
            )
        return self.base_url

    def _remote_base(self) -> str:
        if not self.allow_remote or self.remote_base is None:
            raise PageHandError(
                ErrorCode.HANDOFF_DENIED,
                "remote display is not enabled for this build",
                details={"reason": "remote_not_allowed"},
            )
        parts = urlsplit(self.remote_base)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https":
            raise PageHandError(
                ErrorCode.HANDOFF_DENIED,
                "remote display requires TLS",
                details={"reason": "tls_required"},
            )
        if not host or host not in self.allowlist:
            raise PageHandError(
                ErrorCode.HANDOFF_DENIED,
                "remote display host is not in the explicit allowlist",
                details={"reason": "host_not_allowlisted"},
            )
        return self.remote_base

    @classmethod
    def _loopback(cls, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme != "http":
            return False
        if parts.username is not None or parts.password is not None:
            return False
        return is_loopback_host(parts.hostname or "")


def _with_fragment(base: str, *, handoff: str, token: str) -> str:
    parts = urlsplit(base)
    fragment = f"handoff={handoff}&token={token}"
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", fragment))


__all__ = ["DEFAULT_LOOPBACK_BASE", "LoopbackConsole"]

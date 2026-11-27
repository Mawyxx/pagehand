"""Transport ports — the per-profile policy owner and the certificate probe.

Declarations only: the protocol is consumed by ``application.transport`` and
implemented by ``adapters.memory.transport`` (policy) and
``adapters.transport.playwright`` (context projection). No MCP surface here.
"""

from __future__ import annotations

from typing import Protocol

from pagehand.domain.transport_types import (
    ApplyPlan,
    BasicAuthConfig,
    CertificateFacts,
    ClientCertConfig,
    PolitenessPolicy,
    ProxyConfig,
    TransportPolicy,
)


class CertificateInspector(Protocol):
    """Prove what can be proven about a cert/key pair without a handshake."""

    def inspect(self, cert_path: str, key_ref: str) -> CertificateFacts: ...


class TransportProvider(Protocol):
    """Per-profile transport policy store; one owner, no global mutation."""

    def status(self, profile_id: str) -> dict[str, object]: ...

    def set_proxy(self, profile_id: str, proxy: ProxyConfig) -> None: ...

    def clear_proxy(self, profile_id: str) -> None: ...

    def set_client_cert(self, profile_id: str, cert: ClientCertConfig) -> None: ...

    def set_basic_auth(self, profile_id: str, auth: BasicAuthConfig) -> None: ...

    def clear_basic_auth(self, profile_id: str, origin: str) -> int: ...

    def set_politeness(self, profile_id: str, policy: PolitenessPolicy) -> None: ...

    def set_robots(
        self, profile_id: str, *, respect: bool, disallowed: tuple[str, ...]
    ) -> PolitenessPolicy: ...

    def policy(self, profile_id: str) -> TransportPolicy: ...

    def apply(self, profile_id: str, *, origin: str | None = None) -> ApplyPlan: ...

    def note_request(self, profile_id: str, url: str) -> str | None: ...

    def counters(self, profile_id: str) -> dict[str, int]: ...


__all__ = ["CertificateInspector", "TransportProvider"]

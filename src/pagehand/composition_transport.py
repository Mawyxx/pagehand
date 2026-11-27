"""Transport composition — proxy/certificate owner for one browser context.

Part of the composition root; split from `composition_network` to keep each wiring
module under the file-size law.
"""

from __future__ import annotations

import os

from pagehand.adapters.memory.transport import InMemoryTransportProvider
from pagehand.adapters.system.secrets import LocalSecretSource
from pagehand.adapters.transport.certs import SslCertificateInspector
from pagehand.application.audit import AuditLog
from pagehand.application.session import SessionRegistry
from pagehand.application.transport import TransportService
from pagehand.config import Config
from pagehand.ports.clock import Clock
from pagehand.ports.secure_file import SecureFile


def _transport_service(
    config: Config,
    sessions: SessionRegistry,
    audit: AuditLog,
    clock: Clock,
    *,
    secure: SecureFile | None = None,
) -> TransportService:
    """Construct the per-profile transport owner (browser context scope only)."""
    source = LocalSecretSource(
        os.environ,
        config.secret_root,
        env_prefix=config.env_namespace_prefix,
        secure=secure,
    )

    def resolve(ref: str) -> str:
        # Transport handles use the jailed secret store; the locked TDD uses
        # hyphens (``proxy-pw``, ``profile-key``), which are file names.
        return source.resolve(source="file", ref=ref).decode("utf-8")

    cert_root = str(config.key_root.parent / "certs")
    provider = InMemoryTransportProvider(secret_resolver=resolve)
    inspector = SslCertificateInspector(cert_root=cert_root)
    return TransportService(provider, sessions, clock, audit=audit, inspector=inspector)


__all__ = ["_transport_service"]

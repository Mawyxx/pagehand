"""Playwright-facing transport applicator — context options, never headers.

Playwright accepts ``proxy``, ``http_credentials`` and ``client_certificates``
only when a context is created. This adapter therefore returns the exact options
for the *next* context and refuses to claim a live context was mutated. It never
injects ``Authorization`` through ``set_extra_http_headers`` (that would leak a
credential cross-origin), never creates a global proxy, and never disables TLS
verification. Engine-side handshake failures remain the engine's to report.
"""

from __future__ import annotations

from typing import Any

from pagehand.domain.transport_types import BROWSER_CONTEXT_SCOPE
from pagehand.ports.transport import TransportProvider


class PlaywrightTransportApplicator:
    def __init__(self, provider: TransportProvider) -> None:
        self._provider = provider

    def context_options(self, profile_id: str, *, origin: str | None = None) -> dict[str, object]:
        """Options for a newly created context; empty when no policy is set."""
        return self._provider.apply(profile_id, origin=origin).context_options

    async def apply(
        self, context: Any, profile_id: str, *, origin: str | None = None
    ) -> dict[str, object]:
        """Report honestly whether a live context can receive the policy.

        A context is immutable for proxy/auth/cert in Playwright, so a policy
        that needs those options is deferred to context recreation. The context
        argument is inspected only to confirm it is usable, not mutated.
        """
        plan = self._provider.apply(profile_id, origin=origin)
        usable = context is not None and not bool(getattr(context, "is_closed", lambda: False)())
        return {
            "scope": BROWSER_CONTEXT_SCOPE,
            "applied": not plan.requires_new_context and usable,
            "requires_new_context": plan.requires_new_context,
            "context_options": plan.context_options,
            "unsupported": list(plan.unsupported),
            "reason": "context_recreation_required" if plan.requires_new_context else "ok",
        }


__all__ = ["PlaywrightTransportApplicator"]

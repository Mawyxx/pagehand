"""Egress guard — resolve every address, then enforce the deny policy (T-393).

Why: scheme checks alone do not stop DNS rebinding or a metadata IP. One guard
is called by page_nav, action navigate, link invoke and extract actions so no
call site can forget the policy (A65). Private opt-in is config-only and
audited; a tool argument can never turn it on.
"""

from __future__ import annotations

import asyncio

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.domain.egress import (
    address_denied,
    blocked,
    deny_literal,
    parse_target,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.net import HostResolver

DEFAULT_DNS_TIMEOUT_MS = 2_000


class EgressGuard:
    def __init__(
        self,
        resolver: HostResolver,
        *,
        audit: AuditLog | None = None,
        allow_private: bool = False,
        dns_timeout_ms: int = DEFAULT_DNS_TIMEOUT_MS,
    ) -> None:
        if dns_timeout_ms < 1:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "egress dns timeout must be positive",
                details={"param": "dns_timeout_ms"},
            )
        self._resolver = resolver
        self._audit = audit
        self._allow_private = allow_private
        self._timeout_ms = dns_timeout_ms

    async def check(self, url: str, *, action: str = "navigation") -> str:
        target = parse_target(url)
        denied = deny_literal(target)
        if denied is not None:
            return self._verdict(target.url, target.host, denied, action, literal=True)
        addresses = await self._resolve(target.host)
        if not addresses:
            raise blocked("dns_unresolved", host=target.host, action=action)
        classes = {address: address_denied(address) for address in addresses}
        denied_classes = sorted({value for value in classes.values() if value is not None})
        if denied_classes:
            return self._verdict(
                target.url,
                target.host,
                ",".join(denied_classes),
                action,
                literal=False,
            )
        return target.url

    def _verdict(self, url: str, host: str, reason: str, action: str, *, literal: bool) -> str:
        if not self._allow_private:
            raise blocked(reason, host=host, action=action, literal=literal)
        self._record(host, reason, action)
        return url

    async def _resolve(self, host: str) -> tuple[str, ...]:
        try:
            return await asyncio.wait_for(
                self._resolver.resolve(host), timeout=self._timeout_ms / 1_000
            )
        except TimeoutError as exc:
            raise blocked("dns_timeout", host=host) from exc

    def _record(self, host: str, reason: str, action: str) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_nav",
                action="egress_allow_private",
                session_id=None,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=f"host:{host}:class:{reason}:action:{action}",
            )
        )


__all__ = ["DEFAULT_DNS_TIMEOUT_MS", "EgressGuard"]

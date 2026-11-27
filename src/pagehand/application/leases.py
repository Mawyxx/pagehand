"""Lease registry — many readers, one writer, TTL + heartbeat + audited force.

Why: two agents clicking one page interleave mutations. A write lease expires so
a crashed owner cannot block forever; an in-flight action or handoff pins it so
`force` cannot steal it mid-flight. Read leases coexist.
"""

from __future__ import annotations

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.lease import (
    MAX_TTL_MS,
    READ_TTL_MS,
    WRITE_TTL_MS,
    Lease,
    LeaseMode,
    lease_ttl,
    require_owner,
)
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator


class LeaseRegistry:
    def __init__(
        self,
        clock: Clock,
        ids: IdGenerator,
        *,
        audit: AuditLog | None = None,
        read_ttl_ms: int = READ_TTL_MS,
        write_ttl_ms: int = WRITE_TTL_MS,
        max_ttl_ms: int = MAX_TTL_MS,
    ) -> None:
        self._clock = clock
        self._ids = ids
        self._audit = audit
        self._read_ttl = read_ttl_ms
        self._write_ttl = write_ttl_ms
        self._max_ttl = max_ttl_ms
        self._reads: dict[str, Lease] = {}
        self._writes: dict[str, Lease] = {}
        self._in_flight: dict[str, int] = {}
        self._pins: dict[str, str] = {}

    def acquire(
        self,
        *,
        session_id: str,
        owner_id: str,
        mode: str = "write",
        ttl_ms: int | None = None,
        now_ms: int | None = None,
        force: bool = False,
    ) -> Lease:
        if not session_id:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "session_id is required for a lease",
                details={"param": "session_id"},
            )
        owner = require_owner(owner_id)
        try:
            requested = LeaseMode(mode)
        except ValueError as exc:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "lease mode must be read or write",
                details={"param": "mode", "allowed": ["read", "write"]},
            ) from exc
        now = self._now(now_ms)
        self._purge(now)
        if requested is LeaseMode.WRITE:
            return self._acquire_write(session_id, owner, ttl_ms, now, force)
        ttl = lease_ttl(ttl_ms, self._read_ttl, max_ms=self._max_ttl)
        lease = self._new(session_id, owner, requested, ttl, now)
        self._reads[lease.lease_id] = lease
        return lease

    def heartbeat(
        self, lease_id: str, *, ttl_ms: int | None = None, now_ms: int | None = None
    ) -> Lease:
        now = self._now(now_ms)
        lease = self._find(lease_id)
        if lease.expired(now):
            self._drop(lease)
            raise self._leased(lease, "lease expired before heartbeat")
        ttl = lease_ttl(ttl_ms, lease.ttl_ms, max_ms=self._max_ttl)
        renewed = lease.renewed(now, ttl)
        self._store(renewed)
        return renewed

    def release(self, lease_id: str) -> Lease:
        lease = self._find(lease_id)
        self._drop(lease)
        return lease

    def begin_action(self, session_id: str, owner_id: str, *, now_ms: int | None = None) -> Lease:
        now = self._now(now_ms)
        lease = self._writes.get(session_id)
        if lease is None or lease.owner_id != owner_id or lease.expired(now):
            raise PageHandError(
                ErrorCode.SESSION_LEASED,
                "an action requires the live write lease",
                details={
                    "session_id": session_id,
                    "owner": "" if lease is None else lease.owner_id,
                    "required_owner": owner_id,
                },
            )
        self._in_flight[session_id] = self._in_flight.get(session_id, 0) + 1
        renewed = lease.renewed(now, lease.ttl_ms)
        self._writes[session_id] = renewed
        return renewed

    def end_action(self, session_id: str, *, now_ms: int | None = None) -> Lease:
        lease = self._writes.get(session_id)
        if lease is None:
            raise PageHandError(
                ErrorCode.SESSION_LEASED,
                "no write lease to release an action against",
                details={"session_id": session_id},
            )
        remaining = self._in_flight.get(session_id, 0) - 1
        if remaining > 0:
            self._in_flight[session_id] = remaining
        else:
            self._in_flight.pop(session_id, None)
        renewed = lease.renewed(self._now(now_ms), lease.ttl_ms)
        self._writes[session_id] = renewed
        return renewed

    def in_flight(self, session_id: str) -> int:
        return self._in_flight.get(session_id, 0)

    def pin_write(self, session_id: str, owner_id: str, *, now_ms: int | None = None) -> Lease:
        """Pin the write lease for a whole handoff: TTL expiry cannot free it."""
        lease = self._writes.get(session_id)
        if lease is None or lease.owner_id != owner_id:
            raise PageHandError(
                ErrorCode.SESSION_LEASED,
                "a handoff pin requires the live write lease",
                details={
                    "session_id": session_id,
                    "owner": "" if lease is None else lease.owner_id,
                    "required_owner": owner_id,
                },
            )
        self._pins[session_id] = owner_id
        renewed = lease.renewed(self._now(now_ms), lease.ttl_ms)
        self._writes[session_id] = renewed
        return renewed

    def unpin_write(self, session_id: str, owner_id: str) -> bool:
        if self._pins.get(session_id) != owner_id:
            return False
        self._pins.pop(session_id, None)
        return True

    def pinned(self, session_id: str) -> bool:
        return session_id in self._pins

    def write_owner(self, session_id: str) -> str | None:
        lease = self._writes.get(session_id)
        return None if lease is None else lease.owner_id

    def view(self, session_id: str) -> list[dict[str, object]]:
        leases = [lease for lease in self._reads.values() if lease.session_id == session_id]
        write = self._writes.get(session_id)
        if write is not None:
            leases.append(write)
        return [lease.payload() for lease in leases]

    def _acquire_write(
        self, session_id: str, owner: str, ttl_ms: int | None, now: int, force: bool
    ) -> Lease:
        existing = self._writes.get(session_id)
        if existing is not None and existing.owner_id == owner:
            ttl = lease_ttl(ttl_ms, existing.ttl_ms, max_ms=self._max_ttl)
            renewed = existing.renewed(now, ttl)
            self._writes[session_id] = renewed
            return renewed
        if existing is not None:
            self._steal(existing, owner, force)
            self._drop(existing)
        ttl = lease_ttl(ttl_ms, self._write_ttl, max_ms=self._max_ttl)
        lease = self._new(session_id, owner, LeaseMode.WRITE, ttl, now)
        self._writes[session_id] = lease
        return lease

    def _steal(self, existing: Lease, owner: str, force: bool) -> None:
        if not force:
            raise self._leased(existing, "session already has a writer")
        if self._in_flight.get(existing.session_id, 0) > 0 or self.pinned(existing.session_id):
            raise PageHandError(
                ErrorCode.SESSION_BUSY,
                "lease is pinned by an in-flight action or handoff",
                details={
                    "session_id": existing.session_id,
                    "owner": existing.owner_id,
                    "in_flight": self._in_flight.get(existing.session_id, 0),
                    "pinned": self.pinned(existing.session_id),
                },
            )
        if self._audit is not None:
            self._audit.record(
                AuditRecord(
                    seq=0,
                    tool="page_session",
                    action="force_lease",
                    session_id=existing.session_id,
                    element_id=None,
                    snapshot_id=None,
                    duration_ms=0,
                    result=f"lease_stolen:{existing.owner_id}->{owner}",
                )
            )

    @staticmethod
    def _leased(lease: Lease, reason: str) -> PageHandError:
        return PageHandError(
            ErrorCode.SESSION_LEASED,
            "session is leased by another owner",
            details={
                "session_id": lease.session_id,
                "owner": lease.owner_id,
                "mode": lease.mode.value,
                "expires_at": lease.expires_ms,
                "reason": reason,
            },
        )

    def _new(self, session_id: str, owner: str, mode: LeaseMode, ttl: int, now: int) -> Lease:
        return Lease(
            lease_id=self._ids.lease(),
            session_id=session_id,
            owner_id=owner,
            mode=mode,
            ttl_ms=ttl,
            expires_ms=now + ttl,
        )

    def _find(self, lease_id: str) -> Lease:
        for lease in (*self._reads.values(), *self._writes.values()):
            if lease.lease_id == lease_id:
                return lease
        raise PageHandError(
            ErrorCode.SESSION_LEASED,
            "lease not found or already released",
            details={"lease_id": lease_id},
        )

    def _store(self, lease: Lease) -> None:
        if lease.mode is LeaseMode.WRITE:
            self._writes[lease.session_id] = lease
        else:
            self._reads[lease.lease_id] = lease

    def _drop(self, lease: Lease) -> None:
        if lease.mode is LeaseMode.WRITE:
            self._writes.pop(lease.session_id, None)
        else:
            self._reads.pop(lease.lease_id, None)

    def _purge(self, now: int) -> None:
        for lease_id, lease in list(self._reads.items()):
            if lease.expired(now):
                self._reads.pop(lease_id, None)
        for session_id, lease in list(self._writes.items()):
            if (
                lease.expired(now)
                and session_id not in self._pins
                and self._in_flight.get(session_id, 0) == 0
            ):
                self._writes.pop(session_id, None)

    def _now(self, now_ms: int | None) -> int:
        return self._clock.now_ms() if now_ms is None else now_ms

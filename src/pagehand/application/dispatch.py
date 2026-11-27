"""Dispatch ledger — claim before side effect, release on every non-dispatch path.

Why: a replay or a crash after claim must not create a second POST. The ledger
stores a stable key, a digest and a status, never the values themselves (T-369,
T-377, T-395, A14/K5). A `DispatchStore` keeps the same truth across a restart;
a released row stays a tombstone so reconcile says `not_applied` (ADR 0041/0050).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from pagehand.application.digest import digest_comparable, digest_payload
from pagehand.domain.dispatch import (
    CLAIMED,
    COMMITTED,
    RELEASED,
    ClaimOutcome,
    DispatchRecord,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.clock import Clock
from pagehand.ports.dispatch import DispatchStore
from pagehand.ports.ids import IdGenerator

PRE_DISPATCH = frozenset(
    {
        ErrorCode.FORM_INVALID,
        ErrorCode.FIELD_UNKNOWN,
        ErrorCode.FIELD_HIDDEN,
        ErrorCode.FORM_NOT_BOUND,
        ErrorCode.ELEMENT_NOT_FOUND,
        ErrorCode.ELEMENT_NOT_ACTIONABLE,
        ErrorCode.ELEMENT_AMBIGUOUS,
        ErrorCode.SNAPSHOT_STALE,
        ErrorCode.REVISION_EXPIRED,
        ErrorCode.TARGET_MISMATCH,
        ErrorCode.FRAME_UNAVAILABLE,
        ErrorCode.TOOL_ACTION_INVALID,
        ErrorCode.POLICY_BLOCKED,
        ErrorCode.LIMIT_EXCEEDED,
        # A challenge detected before the side-effect step means nothing left
        # the process: release, do not record an unknown outcome (ADR 0041).
        ErrorCode.AUTH_REQUIRED,
        # M3 pre-claim/profile/key/state failures. Each can only be raised before
        # the page call that constitutes the side effect.
        ErrorCode.SESSION_PAUSED,
        ErrorCode.SESSION_LEASED,
        ErrorCode.ORIGIN_NOT_ALLOWED,
        ErrorCode.PROFILE_CONFLICT,
        ErrorCode.PROFILE_ARCHIVED,
        ErrorCode.AUTH_STALE,
        ErrorCode.AUTH_CONFLICT,
        ErrorCode.SECRET_ORIGIN_MISMATCH,
        ErrorCode.SECRET_HANDLE_INVALID,
        ErrorCode.STALE_CHECKPOINT,
        ErrorCode.CHECKPOINT_FAILED,
        ErrorCode.STORAGE_TOO_LARGE,
        ErrorCode.STATE_CORRUPT,
        ErrorCode.KEY_BACKEND_UNAVAILABLE,
        ErrorCode.KEY_MISMATCH,
        ErrorCode.KEYRING_UNAVAILABLE,
        ErrorCode.STATE_WRITE_FAILED,
        ErrorCode.STATE_VERSION_UNSUPPORTED,
        ErrorCode.HANDOFF_BUSY,
        ErrorCode.HANDOFF_TIMEOUT,
        ErrorCode.HANDOFF_ABORTED,
        ErrorCode.HANDOFF_CANCELLED,
        ErrorCode.HANDOFF_TOKEN_INVALID,
        ErrorCode.HANDOFF_DENIED,
        ErrorCode.HANDOFF_FAILED,
        ErrorCode.HANDOFF_RESULT_EXPIRED,
        ErrorCode.IDB_EXPORT_UNSUPPORTED,
        ErrorCode.DB_SCHEMA_UNSUPPORTED,
    }
)


@dataclass(frozen=True, slots=True)
class Claim:
    outcome: ClaimOutcome
    record: DispatchRecord


class DispatchLedger:
    def __init__(
        self,
        clock: Clock,
        ids: IdGenerator,
        *,
        ttl_ms: int = 60_000,
        store: DispatchStore | None = None,
        retention_ms: int | None = None,
    ) -> None:
        if ttl_ms < 1:
            raise PageHandError(ErrorCode.CONFIG_INVALID, "dispatch ttl must be positive")
        self._clock = clock
        self._ids = ids
        self._ttl_ms = ttl_ms
        self._retention_ms = retention_ms if retention_ms is not None else ttl_ms * 10
        self._store = store
        self._by_key: dict[str, DispatchRecord] = {}
        self._by_id: dict[str, DispatchRecord] = {}
        self._ephemeral = 0
        if store is not None:
            self._restore(store)

    def _restore(self, store: DispatchStore) -> None:
        for record in store.load_all():
            self._by_id[record.dispatch_id] = record
            if record.state != RELEASED:
                self._by_key[record.key] = record

    def claim(
        self,
        key: str,
        digest: str,
        *,
        session_id: str = "",
        revision_before: str | None = None,
    ) -> Claim:
        if not key or not digest:
            raise PageHandError(ErrorCode.INTERNAL_ERROR, "dispatch key and digest are required")
        self.expire()
        existing = self._by_key.get(key)
        if existing is not None:
            return self._replay(existing, digest)
        now = self._clock.now_ms()
        record = DispatchRecord(
            dispatch_id=self._ids.dispatch(),
            key=key,
            digest=digest,
            session_id=session_id,
            state=CLAIMED,
            outcome=None,
            dispatched=False,
            revision_before=revision_before,
            revision_after=None,
            diff={},
            created_ms=now,
            updated_ms=now,
        )
        try:
            self._save(record)
        except PageHandError as exc:
            if exc.code is not ErrorCode.IDEMPOTENCY_CONFLICT or self._store is None:
                raise
            rival = self._store.load_by_key(key)
            if rival is None:
                raise
            self._by_key[key] = rival
            self._by_id[rival.dispatch_id] = rival
            return self._replay(rival, digest)
        self._by_key[key] = record
        self._by_id[record.dispatch_id] = record
        return Claim(ClaimOutcome.NEW, record)

    @staticmethod
    def _replay(existing: DispatchRecord, digest: str) -> Claim:
        if existing.digest != digest and digest_comparable(existing.digest):
            raise PageHandError(
                ErrorCode.IDEMPOTENCY_CONFLICT,
                "idempotency key was reused with different values",
                details={
                    "key": existing.key,
                    "dispatch_id": existing.dispatch_id,
                    "state": existing.state,
                    "reason": "digest_mismatch",
                },
            )
        if existing.state == COMMITTED:
            return Claim(ClaimOutcome.EXISTING, existing)
        return Claim(ClaimOutcome.IN_FLIGHT, existing)

    def commit(
        self,
        key: str,
        outcome: str,
        *,
        dispatched: bool = True,
        revision_after: str | None = None,
        diff: dict[str, int] | None = None,
    ) -> DispatchRecord:
        record = self._by_key.get(key)
        if record is None:
            raise PageHandError(
                ErrorCode.INTERNAL_ERROR,
                "dispatch commit without a claim",
                details={"key": key},
            )
        if record.state == COMMITTED:
            return record
        updated = replace(
            record,
            state=COMMITTED,
            outcome=outcome,
            dispatched=dispatched,
            revision_after=revision_after,
            diff=dict(diff or {}),
            updated_ms=self._clock.now_ms(),
        )
        self._save(updated)
        self._by_key[key] = updated
        self._by_id[updated.dispatch_id] = updated
        return updated

    def release(self, key: str) -> bool:
        """Free the key; keep a `released` record so reconcile can say not_applied."""
        record = self._by_key.get(key)
        if record is None or record.state == COMMITTED:
            return False
        self._by_key.pop(key, None)
        tombstone = replace(
            record,
            state=RELEASED,
            dispatched=False,
            updated_ms=self._clock.now_ms(),
        )
        self._save(tombstone)
        self._by_id[record.dispatch_id] = tombstone
        return True

    def find_in_flight(self, session_id: str, digest: str) -> DispatchRecord | None:
        """The one-writer guard: an identical batch already holds a claim."""
        for record in self._by_key.values():
            if (
                record.state == CLAIMED
                and record.session_id == session_id
                and record.digest == digest
            ):
                return record
        return None

    def expire(self) -> int:
        """An expired claim stays unknown, so a crash cannot cause a re-dispatch."""
        now = self._clock.now_ms()
        stale = [
            record
            for record in self._by_key.values()
            if record.state == CLAIMED and now - record.created_ms >= self._ttl_ms
        ]
        for record in stale:
            unknown = replace(
                record,
                state=COMMITTED,
                outcome="unknown",
                dispatched=True,
                updated_ms=now,
            )
            self._save(unknown)
            self._by_key[record.key] = unknown
            self._by_id[record.dispatch_id] = unknown
        expired = [
            dispatch_id
            for dispatch_id, record in self._by_id.items()
            if record.state in {RELEASED, COMMITTED}
            and now - record.updated_ms >= self._retention_ms
        ]
        for dispatch_id in expired:
            record = self._by_id[dispatch_id]
            if record.state != RELEASED:
                self._by_key.pop(record.key, None)
            del self._by_id[dispatch_id]
            self._delete(dispatch_id)
        return len(stale)

    def get(self, dispatch_id: str) -> DispatchRecord | None:
        return self._by_id.get(dispatch_id)

    def by_key(self, key: str) -> DispatchRecord | None:
        return self._by_key.get(key)

    def next_key(self, prefix: str) -> str:
        self._ephemeral += 1
        return f"{prefix}:{self._ephemeral}"

    def pending(self) -> int:
        return sum(1 for record in self._by_key.values() if record.state == CLAIMED)

    def _save(self, record: DispatchRecord) -> None:
        if self._store is not None:
            self._store.save(record)

    def _delete(self, dispatch_id: str) -> None:
        if self._store is not None:
            self._store.delete(dispatch_id)


__all__ = [
    "CLAIMED",
    "COMMITTED",
    "Claim",
    "ClaimOutcome",
    "DispatchLedger",
    "DispatchRecord",
    "PRE_DISPATCH",
    "RELEASED",
    "digest_comparable",
    "digest_payload",
]

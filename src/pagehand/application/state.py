"""State service — capture, merge and encrypted checkpoint persistence.

One owner for the live-vs-disk direction: live is authoritative while a session
is open; disk is only read on recover/resume. The vault stores ciphertext; this
service never writes plaintext, and a failed save leaves the previous seq.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from pagehand.application.keys import KeyService
from pagehand.application.session import Session
from pagehand.domain.checkpoint import (
    Checkpoint,
    allocate_seq,
    decode_checkpoint,
    encode_checkpoint,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.keys import state_aad
from pagehand.domain.state import (
    STATE_VERSION,
    StorageState,
    carrier_for_mode,
    merge_state,
)
from pagehand.domain.state_payload import StateBudget, enforce_budget, prune_state
from pagehand.ports.clock import Clock
from pagehand.ports.crypto import Cipher
from pagehand.ports.state import StateCapture, StateRecord, StateVault


@dataclass(frozen=True, slots=True)
class LoadedCheckpoint:
    checkpoint: Checkpoint
    state: StorageState
    stored: StateRecord


class StateService:
    def __init__(
        self,
        capture: StateCapture,
        vault: StateVault,
        cipher: Cipher,
        keys: KeyService,
        clock: Clock,
        *,
        budget: StateBudget | None = None,
        auth_epoch: Callable[[str], int] | None = None,
    ) -> None:
        self._capture = capture
        self._vault = vault
        self._cipher = cipher
        self._keys = keys
        self._clock = clock
        self._budget = budget or StateBudget()
        self._auth_epoch = auth_epoch or (lambda _profile_id: 0)

    async def capture(self, session: Session) -> StorageState:
        carrier = carrier_for_mode(session.context_mode)
        return await self._capture.capture(session.page, carrier=carrier)

    async def restore(
        self, session: Session, state: StorageState, *, navigate: bool = True
    ) -> None:
        await self._capture.restore(session.page, state, navigate=navigate)

    async def checkpoint(
        self,
        session: Session,
        *,
        seq: int,
        at_ms: int,
        last_url: str,
        tabs: tuple[str, ...],
        consistent: bool,
        now_ms: int,
        session_seq: int | None = None,
    ) -> Checkpoint:
        live = await self.capture(session)
        current_epoch = self._auth_epoch(session.profile_id)
        if session.auth_epoch != current_epoch:
            raise PageHandError(
                ErrorCode.AUTH_STALE,
                "session credentials predate a rotation; re-authenticate before checkpoint",
                details={
                    "profile_id": session.profile_id,
                    "session_epoch": session.auth_epoch,
                    "auth_epoch": current_epoch,
                    "reauth_required": True,
                },
            )
        stored = self.load_checkpoint(session.profile_id, now_ms=now_ms)
        # One allocator per profile: a profile-scoped write and a live checkpoint
        # must never reuse or regress the same seq (T-402).
        seq = allocate_seq(
            stored_seq=0 if stored is None else stored.checkpoint.seq,
            session_seq=max(0, (seq - 1) if session_seq is None else session_seq),
        )
        # A pre-rotation blob is quarantined: its credentials must never be
        # re-stamped with the new epoch by an open()+checkpoint (M3-FIX2).
        disk = (
            stored.state
            if stored is not None and stored.checkpoint.auth_epoch == current_epoch
            else StorageState()
        )
        # A profile-scoped write may be newer than the live session (allow_persisted).
        # In that case disk is authoritative for keys the live context never saw, so
        # the next checkpoint must not drop the explicit persisted write (T-402).
        newer_disk = stored is not None and stored.checkpoint.seq > session.checkpoint_seq
        merged = merge_state(
            disk,
            live,
            live_authoritative=session.hydrated and not newer_disk,
        )
        checkpoint = Checkpoint(
            seq=seq,
            at_ms=at_ms,
            last_url=last_url,
            tabs=tabs,
            consistent=consistent,
            auth_epoch=current_epoch,
        )
        return self.persist(session.profile_id, merged, checkpoint, now_ms=now_ms)

    def persist(
        self,
        profile_id: str,
        state: StorageState,
        checkpoint: Checkpoint,
        *,
        now_ms: int,
    ) -> Checkpoint:
        # The writer stamps the profile's current auth epoch: a storage/bundle
        # write after rotate_auth must not look stale on the next recover.
        checkpoint = replace(checkpoint, auth_epoch=self._auth_epoch(profile_id))
        raw = encode_checkpoint(checkpoint, state)
        enforce_budget(state, self._budget, stored_bytes=len(raw))
        aad = state_aad(profile_id)
        nonce, ciphertext = self._cipher.seal(
            self._keys.unwrap_dek(profile_id, now_ms=now_ms), raw, aad=aad
        )
        self._vault.save(
            profile_id=profile_id,
            version=STATE_VERSION,
            nonce=nonce,
            ciphertext=ciphertext,
            aad=aad.decode("utf-8"),
            now_ms=now_ms,
        )
        return replace(checkpoint, bytes=len(raw))

    def load_checkpoint(self, profile_id: str, *, now_ms: int) -> LoadedCheckpoint | None:
        record = self._vault.load(profile_id)
        if record is None:
            return None
        if record.version != STATE_VERSION:
            raise PageHandError(
                ErrorCode.STATE_VERSION_UNSUPPORTED,
                "stored profile state version is not supported",
                details={"version": record.version, "supported": STATE_VERSION},
            )
        aad = state_aad(profile_id)
        if record.aad != aad.decode("utf-8"):
            raise PageHandError(
                ErrorCode.STATE_CORRUPT,
                "stored profile state AAD does not match the profile",
                details={"profile_id": profile_id},
            )
        raw = self._open(profile_id, record, aad=aad, now_ms=now_ms)
        checkpoint, state = decode_checkpoint(raw)
        return LoadedCheckpoint(checkpoint=checkpoint, state=state, stored=record)

    def load_trusted_checkpoint(self, profile_id: str, *, now_ms: int) -> LoadedCheckpoint | None:
        """A blob written before the current auth epoch is quarantined, not merged."""
        loaded = self.load_checkpoint(profile_id, now_ms=now_ms)
        if loaded is None:
            return None
        if loaded.checkpoint.auth_epoch != self._auth_epoch(profile_id):
            return None
        return loaded

    def prune(
        self,
        profile_id: str,
        *,
        origins: set[str] | None = None,
        carriers: set[str] | None = None,
        now_ms: int,
        session_seq: int = 0,
    ) -> Checkpoint:
        loaded = self.load_trusted_checkpoint(profile_id, now_ms=now_ms)
        if loaded is None:
            raw = self.load_checkpoint(profile_id, now_ms=now_ms)
            if raw is not None:
                raise PageHandError(
                    ErrorCode.AUTH_STALE,
                    "profile state predates the current auth rotation; re-authenticate",
                    details={
                        "profile_id": profile_id,
                        "blob_epoch": raw.checkpoint.auth_epoch,
                        "auth_epoch": self._auth_epoch(profile_id),
                        "reauth_required": True,
                    },
                )
            raise PageHandError(
                ErrorCode.CHECKPOINT_FAILED,
                "profile has no checkpoint to prune",
                details={"profile_id": profile_id},
            )
        pruned = prune_state(loaded.state, origins=origins or set(), carriers=carriers or set())
        checkpoint = replace(
            loaded.checkpoint,
            seq=allocate_seq(
                stored_seq=loaded.checkpoint.seq,
                session_seq=session_seq,
            ),
            at_ms=now_ms,
        )
        return self.persist(profile_id, pruned, checkpoint, now_ms=now_ms)

    def delete(self, profile_id: str) -> None:
        self._vault.delete(profile_id)

    def _open(self, profile_id: str, record: StateRecord, *, aad: bytes, now_ms: int) -> bytes:
        key = self._keys.unwrap_dek(profile_id, now_ms=now_ms)
        try:
            return self._cipher.open(key, record.nonce, record.ciphertext, aad=aad)
        except PageHandError as exc:
            if exc.code is ErrorCode.KEY_MISMATCH:
                raise PageHandError(
                    ErrorCode.STATE_CORRUPT,
                    "stored profile state failed authentication",
                    details={"profile_id": profile_id},
                ) from exc
            raise

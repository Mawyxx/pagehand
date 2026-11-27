"""Checkpoint policy, monotonic sequencing and session phase transitions.

Why: autosave must be a pure decision (`should_checkpoint`) applied by an
explicit tick, never a thread or a sleep. A checkpoint `seq` is strictly
monotonic, a failed write keeps `n-1`, and an idle session suspends only after a
successful checkpoint. The phase graph is the single owner of legal session
edges, so transport code cannot assign a state.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import STATE_VERSION, StorageState
from pagehand.domain.state_payload import (
    compress_state,
    decompress_state,
    parse_state_payload,
    state_payload,
)

CHECKPOINT_EVERY_ACTIONS = 10
CHECKPOINT_EVERY_MS = 60_000
IDLE_TIMEOUT_MS = 30 * 60 * 1_000
PIN_TTL_MS = 24 * 60 * 60 * 1_000
MAX_PIN_MS = 7 * 24 * 60 * 60 * 1_000
NO_CHECKPOINT_WARNING = "state may lag by up to one checkpoint interval"


def _invalid(field_name: str, reason: str) -> PageHandError:
    return PageHandError(
        ErrorCode.TOOL_ACTION_INVALID,
        "checkpoint policy value is out of range",
        details={"param": field_name, "reason": reason},
    )


@dataclass(frozen=True, slots=True)
class CheckpointPolicy:
    every_actions: int = CHECKPOINT_EVERY_ACTIONS
    every_ms: int = CHECKPOINT_EVERY_MS
    idle_ms: int = IDLE_TIMEOUT_MS
    max_lifetime_ms: int = 0
    pin_ms: int = PIN_TTL_MS
    max_pin_ms: int = MAX_PIN_MS

    def __post_init__(self) -> None:
        if self.every_actions < 1:
            raise _invalid("checkpoint_every_actions", ">=1")
        if self.every_ms < 1:
            raise _invalid("checkpoint_every_ms", ">=1")
        if self.idle_ms < 0 or self.max_lifetime_ms < 0:
            raise _invalid("idle_ms/max_lifetime_ms", ">=0")
        if self.pin_ms <= 0 or self.pin_ms > self.max_pin_ms:
            raise _invalid("pin_ttl_ms", f"1..{self.max_pin_ms}")
        if self.max_pin_ms > MAX_PIN_MS:
            raise _invalid("max_pin_ms", "<=7d")

    def should_checkpoint(
        self, actions_since: int, elapsed_ms: int, *, forced: bool = False
    ) -> bool:
        if forced:
            return True
        return actions_since >= self.every_actions or elapsed_ms >= self.every_ms


@dataclass(frozen=True, slots=True)
class Checkpoint:
    seq: int
    at_ms: int
    last_url: str = ""
    tabs: tuple[str, ...] = ()
    consistent: bool = True
    version: int = STATE_VERSION
    bytes: int = 0
    auth_epoch: int = 0


def checkpoint_payload(checkpoint: Checkpoint) -> dict[str, object]:
    return {
        "seq": checkpoint.seq,
        "at_ms": checkpoint.at_ms,
        "last_url": checkpoint.last_url,
        "tabs": list(checkpoint.tabs),
        "consistent": checkpoint.consistent,
        "version": checkpoint.version,
        "auth_epoch": checkpoint.auth_epoch,
    }


def encode_checkpoint(checkpoint: Checkpoint, state: StorageState) -> bytes:
    body = state_payload(state)
    body["checkpoint"] = checkpoint_payload(checkpoint)
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return compress_state(raw.encode("utf-8"))


def _malformed(field_name: str) -> PageHandError:
    return PageHandError(
        ErrorCode.STATE_CORRUPT,
        "checkpoint envelope is malformed",
        details={"field": field_name},
    )


def _field_int(raw: Mapping[str, object], name: str) -> int:
    value = raw.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise _malformed(name)
    return value


def _field_str(raw: Mapping[str, object], name: str) -> str:
    value = raw.get(name)
    if not isinstance(value, str):
        raise _malformed(name)
    return value


def _field_bool(raw: Mapping[str, object], name: str) -> bool:
    value = raw.get(name)
    if not isinstance(value, bool):
        raise _malformed(name)
    return value


def _field_list(raw: Mapping[str, object], name: str) -> list[object]:
    value = raw.get(name)
    if not isinstance(value, list):
        raise _malformed(name)
    return value


def decode_checkpoint(blob: bytes) -> tuple[Checkpoint, StorageState]:
    raw = decompress_state(blob)
    try:
        loaded = json.loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise PageHandError(ErrorCode.STATE_CORRUPT, "checkpoint is not JSON") from exc
    if not isinstance(loaded, Mapping):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "checkpoint is not an object")
    envelope = loaded.get("checkpoint")
    if not isinstance(envelope, Mapping):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "checkpoint envelope missing")
    version = _field_int(envelope, "version")
    if version != STATE_VERSION:
        raise PageHandError(
            ErrorCode.STATE_VERSION_UNSUPPORTED,
            "checkpoint state version is not supported",
            details={"version": version, "supported": STATE_VERSION},
        )
    tabs_raw = _field_list(envelope, "tabs")
    auth_epoch = envelope.get("auth_epoch", 0)
    if isinstance(auth_epoch, bool) or not isinstance(auth_epoch, int) or auth_epoch < 0:
        raise _malformed("auth_epoch")
    checkpoint = Checkpoint(
        seq=_field_int(envelope, "seq"),
        at_ms=_field_int(envelope, "at_ms"),
        last_url=_field_str(envelope, "last_url"),
        tabs=tuple(str(item) for item in tabs_raw),
        consistent=_field_bool(envelope, "consistent"),
        version=version,
        bytes=len(blob),
        auth_epoch=auth_epoch,
    )
    state = parse_state_payload(
        {key: value for key, value in loaded.items() if key != "checkpoint"}
    )
    return checkpoint, state


def next_seq(last_seq: int) -> int:
    return last_seq + 1


def allocate_seq(*, stored_seq: int, session_seq: int) -> int:
    """One profile-wide allocator: a profile write cannot regress a live seq."""
    return max(stored_seq, session_seq) + 1


def accept_checkpoint(seq: int, last_seq: int) -> int:
    """Apply only if `seq > last`; a stale checkpoint is a named refusal (T-303)."""
    if seq <= last_seq:
        raise PageHandError(
            ErrorCode.STALE_CHECKPOINT,
            "checkpoint is stale and cannot be applied",
            details={"seq": seq, "last_seq": last_seq},
        )
    return seq


def idle_due(last_seen_ms: int, now_ms: int, idle_ms: int, *, pinned_until_ms: int = 0) -> bool:
    if idle_ms <= 0:
        return False
    if pinned_until_ms > now_ms:
        return False
    return now_ms - last_seen_ms >= idle_ms


def lifetime_due(created_ms: int, now_ms: int, max_lifetime_ms: int) -> bool:
    if max_lifetime_ms <= 0:
        return False
    return now_ms - created_ms >= max_lifetime_ms


def pin_deadline(now_ms: int, ttl_ms: int, *, max_ms: int = MAX_PIN_MS) -> int:
    if ttl_ms <= 0 or ttl_ms > max_ms:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "pin ttl is out of range",
            details={"param": "ttl_ms", "min": 1, "max": max_ms},
        )
    return now_ms + ttl_ms


class SessionPhase(StrEnum):
    ACTIVE = "active"
    IDLE = "idle"
    SUSPENDED = "suspended"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"
    EXPIRED = "expired"
    CLOSED = "closed"


class SessionEvent(StrEnum):
    TOUCH = "touch"
    SUSPEND = "suspend"
    RESUME = "resume"
    PAUSE = "pause"
    UNPAUSE = "unpause"
    INTERRUPT = "interrupt"
    EXPIRE = "expire"
    CLOSE = "close"


_TRANSITIONS: dict[SessionPhase, dict[SessionEvent, SessionPhase]] = {
    SessionPhase.ACTIVE: {
        SessionEvent.TOUCH: SessionPhase.ACTIVE,
        SessionEvent.SUSPEND: SessionPhase.SUSPENDED,
        SessionEvent.PAUSE: SessionPhase.PAUSED,
        SessionEvent.INTERRUPT: SessionPhase.INTERRUPTED,
        SessionEvent.EXPIRE: SessionPhase.EXPIRED,
        SessionEvent.CLOSE: SessionPhase.CLOSED,
    },
    SessionPhase.IDLE: {
        SessionEvent.TOUCH: SessionPhase.ACTIVE,
        SessionEvent.SUSPEND: SessionPhase.SUSPENDED,
        SessionEvent.PAUSE: SessionPhase.PAUSED,
        SessionEvent.EXPIRE: SessionPhase.EXPIRED,
        SessionEvent.CLOSE: SessionPhase.CLOSED,
    },
    SessionPhase.SUSPENDED: {
        SessionEvent.RESUME: SessionPhase.ACTIVE,
        SessionEvent.TOUCH: SessionPhase.ACTIVE,
        SessionEvent.EXPIRE: SessionPhase.EXPIRED,
        SessionEvent.CLOSE: SessionPhase.CLOSED,
    },
    SessionPhase.PAUSED: {
        SessionEvent.UNPAUSE: SessionPhase.ACTIVE,
        SessionEvent.RESUME: SessionPhase.ACTIVE,
        SessionEvent.CLOSE: SessionPhase.CLOSED,
    },
    SessionPhase.INTERRUPTED: {
        SessionEvent.RESUME: SessionPhase.ACTIVE,
        SessionEvent.CLOSE: SessionPhase.CLOSED,
        SessionEvent.EXPIRE: SessionPhase.EXPIRED,
    },
    SessionPhase.EXPIRED: {
        SessionEvent.RESUME: SessionPhase.ACTIVE,
        SessionEvent.CLOSE: SessionPhase.CLOSED,
    },
    SessionPhase.CLOSED: {},
}


def advance(phase: SessionPhase, event: SessionEvent) -> SessionPhase:
    target = _TRANSITIONS.get(phase, {}).get(event)
    if target is None:
        raise PageHandError(
            ErrorCode.SESSION_BUSY,
            "session lifecycle does not allow this transition",
            details={"phase": phase.value, "event": event.value},
        )
    return target


def terminal(phase: SessionPhase) -> bool:
    return phase is SessionPhase.CLOSED

"""Handoff FSM and policy — one owner for pause/resume legality and token shape.

Why: the blocked request must resolve exactly once at a terminal state, and a
page must never be able to forge that state. The FSM, the allowlists and the
fragment-token rule are pure domain facts; the coordinator only applies them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import parse_qsl, urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError

REASONS = frozenset(
    {
        "auth",
        "captcha",
        "mfa",
        "oauth_consent",
        "reauth",
        "payment",
        "legal",
        "manual",
        "other",
        "login",
    }
)
TRANSPORTS = frozenset(
    {
        "local_headed",
        "local_attach",
        "remote_display",
        "url_fallback",
        "native_overlay",
    }
)
REMOTE_TRANSPORTS = frozenset({"remote_display"})


class HandoffState(StrEnum):
    WAITING_HUMAN = "waiting_human"
    DETACHED = "detached"
    COMPLETED = "completed"
    TIMEOUT = "timeout"
    ABORTED = "aborted"
    CANCELLED = "cancelled"
    FAILED = "failed"


TERMINAL_STATES = frozenset(
    {
        HandoffState.COMPLETED,
        HandoffState.TIMEOUT,
        HandoffState.ABORTED,
        HandoffState.CANCELLED,
        HandoffState.FAILED,
    }
)
ACTIVE_STATES = frozenset({HandoffState.WAITING_HUMAN, HandoffState.DETACHED})
_TERMINAL_ERROR = {
    HandoffState.TIMEOUT: ErrorCode.HANDOFF_TIMEOUT,
    HandoffState.ABORTED: ErrorCode.HANDOFF_ABORTED,
    HandoffState.CANCELLED: ErrorCode.HANDOFF_CANCELLED,
    HandoffState.FAILED: ErrorCode.HANDOFF_FAILED,
}

DEFAULT_TIMEOUT_MS = 10 * 60 * 1_000
MAX_TIMEOUT_MS = 30 * 60 * 1_000
DEFAULT_RESULT_TTL_MS = 10 * 60 * 1_000
MAX_RESULT_TTL_MS = 30 * 60 * 1_000
MAX_INSTRUCTIONS = 2_000
MAX_CHECKLIST_ITEMS = 20
MAX_CHECKLIST_ITEM = 200


def terminal(state: HandoffState) -> bool:
    return state in TERMINAL_STATES


def active(state: HandoffState) -> bool:
    return state in ACTIVE_STATES


def terminal_error(state: HandoffState) -> ErrorCode | None:
    return _TERMINAL_ERROR.get(state)


def _invalid(param: str, reason: str, **extra: object) -> PageHandError:
    details: dict[str, object] = {"param": param, "reason": reason}
    details.update(extra)
    return PageHandError(
        ErrorCode.TOOL_ACTION_INVALID,
        "handoff parameter is invalid",
        details=details,
    )


@dataclass(frozen=True, slots=True)
class HandoffPolicy:
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    max_timeout_ms: int = MAX_TIMEOUT_MS
    result_ttl_ms: int = DEFAULT_RESULT_TTL_MS
    max_result_ttl_ms: int = MAX_RESULT_TTL_MS
    max_instructions: int = MAX_INSTRUCTIONS

    def __post_init__(self) -> None:
        if not 1 <= self.timeout_ms <= self.max_timeout_ms:
            raise _invalid("timeout_ms", "out_of_range", max=self.max_timeout_ms)
        if not 1 <= self.result_ttl_ms <= self.max_result_ttl_ms:
            raise _invalid("result_ttl_ms", "out_of_range", max=self.max_result_ttl_ms)

    def timeout(self, value: int | None) -> int:
        return self._bounded("timeout_ms", value, self.timeout_ms, self.max_timeout_ms)

    def result_ttl(self, value: int | None) -> int:
        return self._bounded("result_ttl_ms", value, self.result_ttl_ms, self.max_result_ttl_ms)

    @staticmethod
    def _bounded(param: str, value: int | None, default: int, maximum: int) -> int:
        if value is None:
            return default
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
            raise _invalid(param, "out_of_range", min=1, max=maximum)
        return value

    def reason(self, value: str | None) -> str:
        chosen = "manual" if value is None else value
        if chosen == "login":
            return "auth"
        if chosen not in REASONS:
            raise _invalid("reason", "not_allowed", allowed=sorted(REASONS))
        return chosen

    def transport(self, value: str | None, *, allow_remote: bool) -> str:
        chosen = "url_fallback" if value is None else value
        if chosen not in TRANSPORTS:
            raise _invalid("transport", "not_allowed", allowed=sorted(TRANSPORTS))
        if chosen in REMOTE_TRANSPORTS and not allow_remote:
            raise PageHandError(
                ErrorCode.HANDOFF_DENIED,
                "remote handoff requires explicit transport policy, TLS and an allowlist",
                details={"transport": chosen, "reason": "remote_not_allowed"},
            )
        return chosen

    def instructions(self, value: str | None) -> str:
        if value is None:
            return ""
        if not isinstance(value, str) or len(value) > self.max_instructions:
            raise _invalid("instructions", "too_long", max=self.max_instructions)
        return value

    def checklist(self, value: object) -> tuple[str, ...]:
        if value is None:
            return ()
        if not isinstance(value, list | tuple) or len(value) > MAX_CHECKLIST_ITEMS:
            raise _invalid("checklist", "invalid", max=MAX_CHECKLIST_ITEMS)
        items: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item or len(item) > MAX_CHECKLIST_ITEM:
                raise _invalid("checklist", "invalid_item", max=MAX_CHECKLIST_ITEM)
            items.append(item)
        return tuple(items)


@dataclass(frozen=True, slots=True)
class HandoffSpec:
    handoff_id: str
    session_id: str
    tab_id: str
    reason: str
    transport: str
    instructions: str
    checklist: tuple[str, ...]
    timeout_ms: int
    result_ttl_ms: int
    created_ms: int
    expires_ms: int


def is_loopback_host(host: str) -> bool:
    lowered = host.strip("[]").lower().rstrip(".")
    if lowered in {"localhost", "127.0.0.1", "::1"}:
        return True
    return lowered.startswith("127.")


def fragment_token(url: str) -> str:
    """Return the token carried by `#…`, never by the query string (T-317)."""
    parts = urlsplit(url)
    for key, value in parse_qsl(parts.fragment, keep_blank_values=True):
        if key == "token":
            return value
    return ""


def token_is_fragment_only(url: str, token: str) -> bool:
    parts = urlsplit(url)
    if any(key == "token" for key, _ in parse_qsl(parts.query, keep_blank_values=True)):
        return False
    return token == fragment_token(url) and bool(token)


def error_for(state: HandoffState) -> PageHandError | None:
    code = terminal_error(state)
    if code is None:
        return None
    return PageHandError(code, "handoff reached a non-completed terminal state")


__all__ = [
    "ACTIVE_STATES",
    "DEFAULT_RESULT_TTL_MS",
    "DEFAULT_TIMEOUT_MS",
    "HandoffPolicy",
    "HandoffSpec",
    "HandoffState",
    "REASONS",
    "REMOTE_TRANSPORTS",
    "TERMINAL_STATES",
    "TRANSPORTS",
    "active",
    "error_for",
    "fragment_token",
    "is_loopback_host",
    "terminal",
    "terminal_error",
    "token_is_fragment_only",
]

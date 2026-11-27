"""Transmitter registry — one outbound socket edge per live session (ADR 0067).

The registry is an id-only association: it maps ``session_id`` to the session's
``StreamTransmitter`` (the Playwright route bridge in production) and stores no
frame, no payload and no second buffer. It is bound when the session page is
ready (``SessionRegistry.open``/``resume`` → network binder) and released by the
session close hook, so a closed session can never reach a socket.

``require`` is the fail-closed lookup ``StreamService`` calls: without a bound
transmitter — or when the bound one has no routed handle — the answer is
``NETWORK_TRANSMIT_UNAVAILABLE``, never a local-only frame (A10/A22).
"""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.streams import (
    TRANSPORT_OBSERVE,
    TRANSPORT_ROUTE,
    CloseResult,
    StreamTransmitter,
    TransmitResult,
)

_UNAVAILABLE_CAPABILITIES: dict[str, object] = {
    "transport": TRANSPORT_OBSERVE,
    "can_send": False,
    "can_close": False,
}


class TransmitterRegistry:
    """Session-partitioned transmitter table; no policy, no frame storage."""

    def __init__(self) -> None:
        self._by_session: dict[str, StreamTransmitter] = {}

    def bind(self, session_id: str, transmitter: StreamTransmitter) -> None:
        """Attach the session's outbound edge; a re-bind replaces the old handle."""
        self._by_session[str(session_id)] = transmitter

    def release(self, session_id: str) -> None:
        """Session-close hook: the session id can no longer reach a socket."""
        self._by_session.pop(str(session_id), None)

    def lookup(self, session_id: str) -> StreamTransmitter | None:
        return self._by_session.get(str(session_id))

    def require(self, session_id: str) -> StreamTransmitter:
        """The fail-closed resolve used before any wire attempt (A10)."""
        transmitter = self.lookup(session_id)
        if transmitter is None:
            raise PageHandError(
                ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE,
                "no outbound WebSocket owner is bound to this session",
                details={"session_id": str(session_id), "reason": "no_transmitter"},
                retryable=False,
            )
        return transmitter

    def capabilities(self, session_id: str) -> dict[str, object]:
        """Describe the bound engine surface; an absent owner says so honestly."""
        transmitter = self.lookup(session_id)
        if transmitter is None:
            return dict(_UNAVAILABLE_CAPABILITIES)
        return transmitter.capabilities()


async def transmit_frame(
    transmitter: StreamTransmitter,
    session_id: str,
    connection_id: str,
    payload: bytes,
    opcode: str,
) -> TransmitResult:
    """The one application call site into the outbound port (K3/A39).

    The application records the frame only after this returns, so an accepted
    agent frame is stored once and a rejected one is stored never (ADR 0067).
    """
    return await transmitter.transmit(session_id, connection_id, payload, opcode)


def refused_transmit_error(
    sent: TransmitResult,
    session_id: str,
    connection_id: str,
) -> PageHandError:
    """The one mapping from ``accepted=False`` to a named failure (A10/K3).

    An adapter may report the refusal instead of raising, so the application maps
    it here **before** any store mutation: a routed edge that refused means the
    socket is gone (``NETWORK_STREAM_CLOSED``), an observing edge has no writable
    socket at all (``NETWORK_TRANSMIT_UNAVAILABLE``). Either way no frame and no
    audit row is written (ADR 0067).
    """
    if sent.transport == TRANSPORT_ROUTE:
        return PageHandError(
            ErrorCode.NETWORK_STREAM_CLOSED,
            "socket refused the frame; nothing was recorded",
            details={"connection_id": connection_id, "cause": "transmit_refused"},
            retryable=False,
        )
    return PageHandError(
        ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE,
        "no routed socket accepted the frame; nothing was recorded",
        details={
            "session_id": session_id,
            "connection_id": connection_id,
            "transport": sent.transport,
            "cause": "transmit_refused",
        },
        retryable=False,
    )


async def close_socket(
    transmitter: StreamTransmitter,
    session_id: str,
    connection_id: str,
    code: int | None,
    reason: str | None,
) -> CloseResult:
    """The one application call site for the outbound close (K3/A39)."""
    return await transmitter.close(session_id, connection_id, code, reason)


__all__ = ["TransmitterRegistry", "close_socket", "refused_transmit_error", "transmit_frame"]

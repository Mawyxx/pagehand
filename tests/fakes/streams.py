"""Stream transmitter double — a deterministic outbound edge for the port.

Implements ``ports.streams.StreamTransmitter`` without a browser: it records the
frames and closes the service asked it to issue and can be told to refuse
(``accepted=False``), to report a closed wire, or to fail with a named error.
Used by the stream-service and MCP contract tests; the real route edge is proven
by ``tests/unit/test_m4_ws_transmit.py`` and the browser smoke test.
"""

from __future__ import annotations

from pagehand.ports.streams import (
    TRANSPORT_OBSERVE,
    TRANSPORT_ROUTE,
    CloseResult,
    TransmitResult,
)


class FakeTransmitter:
    def __init__(
        self,
        *,
        transport: str = TRANSPORT_ROUTE,
        wire_closed: bool = False,
        close_raises: bool = False,
        accept: bool = True,
    ) -> None:
        self.transport = transport
        self.wire_closed = wire_closed
        self.close_raises = close_raises
        # A reporting adapter: ``accept=False`` returns ``accepted=False``
        # instead of raising, so the application must map the refusal itself.
        self.accept = accept
        self.frames: list[tuple[str, str, bytes, str]] = []
        self.closes: list[tuple[str, str, int | None, str | None]] = []
        self.attempts = 0
        self.failures = 0

    async def transmit(
        self,
        session_id: str,
        connection_id: str,
        payload: bytes,
        opcode: str,
    ) -> TransmitResult:
        self.attempts += 1
        if not self.accept:
            return TransmitResult(
                accepted=False,
                transport=self.transport,
                bytes=len(payload),
                opcode=opcode,
            )
        self.frames.append((session_id, connection_id, payload, opcode))
        return TransmitResult(
            accepted=True,
            transport=self.transport,
            bytes=len(payload),
            opcode=opcode,
        )

    async def close(
        self,
        session_id: str,
        connection_id: str,
        code: int | None,
        reason: str | None,
    ) -> CloseResult:
        self.closes.append((session_id, connection_id, code, reason))
        if self.close_raises:
            self.failures += 1
            return CloseResult(
                accepted=False, transport=self.transport, code=code, reason=reason or ""
            )
        return CloseResult(
            accepted=not self.wire_closed,
            transport=self.transport,
            code=code,
            reason=reason or "",
            wire_closed=self.wire_closed,
        )

    def capabilities(self) -> dict[str, object]:
        return {
            "transport": self.transport,
            "can_send": True,
            "can_close": True,
        }


def observe_transmitter() -> FakeTransmitter:
    """An observe-only double: bound, but with no routed socket."""
    return FakeTransmitter(transport=TRANSPORT_OBSERVE, wire_closed=True)


__all__ = ["FakeTransmitter", "observe_transmitter"]

"""WS record/ring link — T-866's one-fact association, no payload buffer.

A Playwright handshake may be reported as ``http(s)`` while the page
``websocket`` event carries ``ws(s)``; the link owner normalizes the URL, pairs
the handshake record id with the connection id, and publishes the ring's stored
frame count on the record. It stores ids only and never a frame byte.
"""

from __future__ import annotations

from dataclasses import replace

from pagehand.application.session import SessionRegistry
from pagehand.domain.network import websocket_key
from pagehand.ports.network import NetworkRecorder
from pagehand.ports.streams import StreamStore

# Bounded pending queue per URL: link metadata, never a second network buffer.
_PENDING = 256


class StreamLink:
    def __init__(
        self,
        streams: StreamStore,
        recorder: NetworkRecorder,
        sessions: SessionRegistry,
    ) -> None:
        self._streams = streams
        self._recorder = recorder
        self._sessions = sessions
        self._requests: dict[str, dict[str, list[str]]] = {}
        self._connections: dict[str, dict[str, list[str]]] = {}
        self._links: dict[str, dict[str, str]] = {}

    def remember_request(self, session_id: str, url: str, request_id: str) -> None:
        key = websocket_key(url)
        self._append(self._requests, session_id, key, request_id)
        self._pair(session_id, key)

    def remember_connection(self, session_id: str, connection_id: str, kind: str, url: str) -> None:
        if kind != "ws":
            return
        key = websocket_key(url)
        self._append(self._connections, session_id, key, connection_id)
        self._pair(session_id, key)

    def sync(self, session_id: str, connection_id: str) -> None:
        request_id = self._links.get(session_id, {}).get(connection_id)
        if request_id is None:
            return
        connection = self._streams.lookup(session_id, connection_id)
        if connection is None:
            return
        live = self._sessions.get(session_id)
        record = self._recorder.get(session_id, request_id, network_seq=live.network_seq).record
        if record is None or record.frames == connection.stored_frames:
            return
        self._recorder.record(
            session_id,
            replace(record, frames=connection.stored_frames),
            seq=record.seq,
        )

    def release(self, session_id: str) -> None:
        self._requests.pop(session_id, None)
        self._connections.pop(session_id, None)
        self._links.pop(session_id, None)

    # -- internals ---------------------------------------------------------

    def _append(
        self,
        store: dict[str, dict[str, list[str]]],
        session_id: str,
        key: str,
        value: str,
    ) -> None:
        pending = store.setdefault(session_id, {}).setdefault(key, [])
        pending.append(value)
        del pending[:-_PENDING]

    def _pair(self, session_id: str, key: str) -> None:
        requests = self._requests.get(session_id, {}).get(key, [])
        connections = self._connections.get(session_id, {}).get(key, [])
        while requests and connections:
            request_id = requests.pop(0)
            connection_id = connections.pop(0)
            self._links.setdefault(session_id, {})[connection_id] = request_id
            self.sync(session_id, connection_id)


__all__ = ["StreamLink"]

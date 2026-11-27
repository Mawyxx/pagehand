"""Stdlib WebSocket fixture — a real server for the M4 transmit smoke test.

No third-party dependency: the HTTP server upgrades one connection by hand
(RFC 6455 handshake, masked client frames, unmasked server frames) and records
every frame plus every close it observes. The page half is served as HTML that
opens the socket, so the assertion is about the wire, not about our adapter.
"""

from __future__ import annotations

import base64
import hashlib
import struct
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_PAGE = """<!doctype html><meta charset="utf-8"><title>ws</title>
<script>
  window.__frames = [];
  window.__ws = new WebSocket("ws://{host}:{port}/ws");
  window.__ws.onmessage = (event) => window.__frames.push(event.data);
</script>
"""


def _accept(key: str) -> str:
    digest = hashlib.sha1((key + _GUID).encode("ascii")).digest()  # noqa: S324 - RFC 6455
    return base64.b64encode(digest).decode("ascii")


def _read_exact(stream: Any, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise ConnectionError("socket closed mid-frame")
        data += chunk
    return data


def _read_frame(stream: Any) -> tuple[int, bytes]:
    first, second = _read_exact(stream, 2)
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    if length == 126:
        length = struct.unpack("!H", _read_exact(stream, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _read_exact(stream, 8))[0]
    mask = _read_exact(stream, 4) if masked else b""
    payload = _read_exact(stream, length) if length else b""
    if masked:
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return opcode, payload


def _write_frame(stream: Any, opcode: int, payload: bytes) -> None:
    header = bytes([0x80 | opcode])
    size = len(payload)
    if size < 126:
        header += bytes([size])
    elif size < 65_536:
        header += bytes([126]) + struct.pack("!H", size)
    else:
        header += bytes([127]) + struct.pack("!Q", size)
    stream.write(header + payload)
    stream.flush()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        return

    def do_GET(self) -> None:  # noqa: N802 - stdlib hook
        server: WsFixtureServer = self.server.fixture  # type: ignore[attr-defined]
        if self.path == "/ws":
            self._upgrade(server)
            return
        body = _PAGE.format(host=server.host, port=server.port).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _upgrade(self, server: WsFixtureServer) -> None:
        key = self.headers.get("Sec-WebSocket-Key", "")
        self.send_response(HTTPStatus.SWITCHING_PROTOCOLS)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", _accept(key))
        self.end_headers()
        server.connected.set()
        self.connection.settimeout(15.0)
        try:
            _write_frame(self.wfile, 0x1, b"server-hi")
            while True:
                opcode, payload = _read_frame(self.rfile)
                if opcode == 0x8:
                    code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else None
                    reason = payload[2:].decode("utf-8", "replace")
                    server.closes.append((code, reason))
                    _write_frame(self.wfile, 0x8, payload[:2])
                    break
                server.frames.append(payload)
        except (OSError, ConnectionError, TimeoutError):
            pass
        finally:
            self.close_connection = True


class WsFixtureServer:
    """A one-route WebSocket server: page HTML plus the recorded wire facts."""

    def __init__(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.fixture = self  # type: ignore[attr-defined]
        self.host = str(self.httpd.server_address[0])
        self.port = int(self.httpd.server_address[1])
        self.frames: list[bytes] = []
        self.closes: list[tuple[int | None, str]] = []
        self.connected = threading.Event()
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def __enter__(self) -> WsFixtureServer:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=5)


__all__ = ["WsFixtureServer"]

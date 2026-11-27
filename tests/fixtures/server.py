"""Local deterministic fixture server for stability and optional browser tests."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

STATIC = """
<!doctype html><html><head><title>Static</title></head><body>
<h1>Static page</h1><p>Hello fixture</p><button id="go">Go</button>
<a href="/final" data-testid="next">Next</a></body></html>
"""

SLOW = """
<!doctype html><html><head><title>Slow</title></head><body>
<h1>Slow page</h1><div id="late"></div>
<script>setTimeout(() => { document.getElementById('late').innerHTML = '<p>Late content</p>'; }, 150);</script>
</body></html>
"""

FINAL = "<!doctype html><html><head><title>Final</title></head><body><h1>Final</h1></body></html>"
EMPTY = "<!doctype html><html><head><title>Empty</title></head><body></body></html>"
DOWNLOAD_PAGE = """
<!doctype html><html><head><title>Download</title></head><body>
<h1>Download</h1><a id="dl" href="/download">Download</a></body></html>
"""
# Deterministic attachment body for the optional real-browser capture smoke.
DOWNLOAD_BODY = b"pagehand-download-smoke\n" * 64
SPA = """
<!doctype html><html><head><title>SPA</title></head><body>
<h1>SPA</h1><a href="/spa/next" id="next">Next</a>
<script>document.getElementById('next').addEventListener('click', e => { e.preventDefault();
  history.pushState({}, '', '/spa/next'); document.querySelector('h1').textContent = 'SPA next'; });</script>
</body></html>
"""
AJAX = """
<!doctype html><html><head><title>AJAX</title></head><body>
<h1>AJAX</h1><div id="data">loading</div>
<script>fetch('/api/data').then(r => r.json()).then(d => { document.getElementById('data').textContent = d.value; });</script>
</body></html>
"""
CONSOLE = """
<!doctype html><html><head><title>Console</title></head><body><h1>Console</h1>
<script>console.warn('fixture warning'); console.error('fixture error');</script></body></html>
"""
FRAMES = """
<!doctype html><html><head><title>Frames</title></head><body>
<h1>Frames</h1><div id="host"></div>
<iframe id="child" src="__CHILD__" title="child"></iframe>
<script>
  const openRoot = document.getElementById('host').attachShadow({mode: 'open'});
  openRoot.innerHTML = '<button id="shadow-btn">Shadow</button>';
  const closedHost = document.createElement('div');
  closedHost.id = 'closed-host';
  document.body.appendChild(closedHost);
  const closedRoot = closedHost.attachShadow({mode: 'closed'});
  closedRoot.innerHTML = '<button id="closed-btn">Closed</button>';
  closedRoot.querySelector('#closed-btn').addEventListener('click', () => {
    document.title = 'closed-clicked';
  });
</script>
</body></html>
"""
FRAME_CHILD = """
<!doctype html><html><head><title>Child</title></head><body>
<h1>Child frame</h1><button id="child-btn">Child</button></body></html>
"""

# A real EventSource consumer: the browser itself opens the stream, so the CDP
# producer sees genuine ``eventSourceMessageReceived`` callbacks (ADR 0068).
SSE_PAGE = """
<!doctype html><html><head><title>SSE</title></head><body>
<h1>SSE</h1><div id="last">none</div>
<script>
  window.__sse = [];
  const source = new EventSource('/events');
  source.onmessage = (event) => {
    window.__sse.push({event: 'message', id: event.lastEventId, data: event.data});
    document.getElementById('last').textContent = event.lastEventId;
  };
  source.addEventListener('update', (event) => {
    window.__sse.push({event: 'update', id: event.lastEventId, data: event.data});
  });
  source.addEventListener('done', (event) => {
    window.__sse.push({event: 'done', id: event.lastEventId, data: event.data});
  });
</script>
</body></html>
"""

SSE_EVENTS = (
    ("1", "update", '{"n":1}'),
    ("2", None, "line1\nline2"),
    ("3", "done", "Привет 🌍"),
)


class _Handler(BaseHTTPRequestHandler):
    # ``text/event-stream`` must flush per event. HTTP/1.0 (the default here)
    # closes the connection when the handler returns, which ends the stream
    # without a Content-Length or chunk framing (ADR 0068 fixture).
    sse_opened = 0

    def log_message(self, fmt: str, *args: object) -> None:
        return

    def _send(self, body: str, status: int = 200, content_type: str = "text/html") -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _sse(self) -> None:
        """One finite event stream; a reconnect gets 204 so the test is stable."""
        type(self).sse_opened += 1
        if type(self).sse_opened > 1:
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(b"retry: 60000\n\n")
        self.wfile.flush()
        # No handshake pause: the first event races the record offer on purpose
        # (F-002) and the CDP producer replays it on link. The tail is paced so
        # the *last* event does not race the socket close: the renderer
        # dispatches a buffered event asynchronously, after the network stack
        # may already report EOF. That is fixture timing, not capture logic.
        last = len(SSE_EVENTS) - 1
        for index, (event_id, name, data) in enumerate(SSE_EVENTS):
            lines = [f"id: {event_id}"]
            if name is not None:
                lines.insert(0, f"event: {name}")
            lines.extend(f"data: {line}" for line in data.split("\n"))
            chunk = ("\n".join(lines) + "\n\n").encode("utf-8")
            self.wfile.write(chunk)
            self.wfile.flush()
            time.sleep(0.25 if index == last else 0.05)
        self.close_connection = True

    def _child_src(self) -> str:
        query = parse_qs(urlparse(self.path).query)
        return query.get("child", ["/frame-child"])[0]

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/static":
            self._send(STATIC)
        elif path == "/events":
            self._sse()
        elif path == "/events-page":
            self._send(SSE_PAGE)
        elif path == "/slow":
            self._send(SLOW)
        elif path == "/redirect":
            self.send_response(303)
            self.send_header("Location", "/final")
            self.end_headers()
        elif path == "/final":
            self._send(FINAL)
        elif path == "/empty":
            self._send(EMPTY)
        elif path == "/download-page":
            self._send(DOWNLOAD_PAGE)
        elif path == "/download":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="report.zip"')
            self.send_header("Content-Length", str(len(DOWNLOAD_BODY)))
            self.end_headers()
            self.wfile.write(DOWNLOAD_BODY)
        elif path == "/spa":
            self._send(SPA)
        elif path == "/spa/next":
            self._send(SPA.replace("SPA", "SPA next"))
        elif path == "/ajax":
            self._send(AJAX)
        elif path == "/api/data":
            self._send(json.dumps({"value": "loaded"}), content_type="application/json")
        elif path == "/console":
            self._send(CONSOLE)
        elif path == "/frames":
            self._send(FRAMES.replace("__CHILD__", self._child_src()))
        elif path == "/frame-child":
            self._send(FRAME_CHILD)
        elif path == "/null-body":
            self.send_response(204)
            self.end_headers()
        else:
            self._send(FINAL, status=404)


class FixtureServer:
    def __init__(self) -> None:
        _Handler.sse_opened = 0
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address
        return f"http://{host}:{port}"

    def start(self) -> FixtureServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)

    def __enter__(self) -> FixtureServer:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

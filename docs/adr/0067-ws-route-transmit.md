# ADR 0067 — Real `page_ws` transmit and socket close through Playwright WebSocket routing

**Status:** accepted. Supersedes ADR 0063 (deferral). `page_ws(action=send)` forwards the
frame to the real server and reports `transmitted=true`; `page_ws(action=close)` closes the
routed socket and reports `socket_closed=true` only when the engine accepted the close.

## CONTEXT

ADR 0063 deferred real transmit/close because Playwright 1.61's `WebSocket` object only
exposed `framesent`/`framereceived` listeners. That premise is now false for the version in
`requirements-check.txt` (playwright 1.61.0): the async API exposes
`BrowserContext.route_web_socket(url, handler)` / `Page.route_web_socket`, and the handler's
`WebSocketRoute` provides:

- `connect_to_server()` → the server-side handle (`WebSocketRoute`);
- `WebSocketRoute.send(message)` → to the page when called on the page-side route, to the
  server when called on the handle returned by `connect_to_server()`;
- `WebSocketRoute.on_message(handler)` → messages sent by that side (installing it disables
  Playwright's automatic forwarding, so the bridge must forward itself);
- `WebSocketRoute.close(code, reason)` (async on the page side, sync on the server side).

Verified by reading the installed package (`playwright/_impl/_network.py`,
`playwright/async_api/_generated.py`) and by a real run: a routed socket forwards exact
bytes and closes on request (`tests/integration/test_m4_ws_transmit.py`).

The same source also showed a defect that shapes this ADR: `WebSocketRoute._channel_close_page`
and `_channel_close_server` index `event["code"]` unconditionally once an `on_close` handler is
registered. An abrupt/page-initiated close sends an event without `code`, so Playwright raises
`KeyError('code')` inside its own listener and the next `BrowserContext.close()` fails. A
probe reproduces it with only one side registered, so `on_close` cannot be used at all in
1.61.

## OPTIONS

1. **Keep ADR 0063 local-only writes.** Rejected: the capability now exists, and the
   `delivery="local_only"` result keeps telling an agent that a frame may not have reached the
   server when it could.
2. **Send/close through `Runtime.evaluate` on `window.WebSocket`.** Rejected: it executes page
   JavaScript (outside this slice's trust boundary), cannot address an existing socket
   reliably, and would need a second transport owner beside the adapter bridge.
3. **Route the socket and register `on_close` for wire-close detection.** Rejected: it breaks
   session teardown in Playwright 1.61 (`KeyError('code')` in Playwright's own listener, then
   `BrowserContext.close()` fails). No public API removes a handler, and mutating private
   `_impl_obj` fields is out of bounds.
4. **Route the socket, one producer per direction, no `on_close` (chosen).** The route handler
   connects to the server, forwards page→server and server→page before recording each frame,
   and exposes `transmit`/`close` on the server handle. A wire close is discovered by the next
   refused write, which tombstones the connection once and raises `NETWORK_STREAM_CLOSED`.

## CHOICE

- `ports/streams.py` gains `StreamTransmitter` (`transmit` → `TransmitResult`, `close` →
  `CloseResult`, `capabilities()`), the outbound edge of the stream slice (A35).
- `application/stream_transmit.py::TransmitterRegistry` maps `session_id` → transmitter,
  bound by the network binder at session open/resume and released by the session close hook.
  It stores ids only (no frame, no buffer).
- `adapters/playwright/socket_bridge.py::RouteWebSocketBridge` installs
  `context.route_web_socket("**/*", handler)` from the (now async) network bridge `attach`.
  `socket_sink.py` owns the ordinal connection id + drop accounting; `socket_wire.py` owns
  `transmit`/`close` over the resolved handles.
- Directions: page→server (`route.on_message` → `server.send` → record `sent`), server→page
  (`server.on_message` → `route.send` → record `received`). `transmit` sends on
  `server.send` and records nothing; `StreamService` appends the one frame + one metadata-only
  audit row afterwards, so a forwarded agent frame is never stored twice.
- `close` issues `server.close(code, reason)` then the page-side close, and only then the
  store transition. `socket_closed=true` only when the engine accepted the close; a wire that
  is already gone still tombstones once with `delivery="socket_already_closed"`.
- New error `NETWORK_TRANSMIT_UNAVAILABLE` (no routed handle, or an observe-only engine);
  `NETWORK_STREAM_CLOSED` carries `details.cause` (`wire_closed` / `send_refused`).
- The engine fallback stays honest: without `route_web_socket` the bridge only observes the
  page `websocket` event, `capabilities()` reports `transport="observe", can_send=false`, and
  writes fail closed instead of writing a local-only frame.

## REASON

The only truthful way to report `transmitted`/`socket_closed` is to have a real wire attempt
behind them. Routing gives one owner for both directions, keeps the one `StreamStore` (no
second buffer), and lets the application keep the audit and frame order under its write lock.
Refusing with a named error when no routed handle exists is strictly better than a local
write that an agent could misread as delivery (A10/A22/A27).

## TRADE-OFF

- A page- or server-initiated close is **not** pushed into the store: the store learns about
  it on the next write (refused send → tombstone `wire_closed`) or at session close. The
  read model may therefore show a connection as open until then. This is the cost of not
  using `on_close`; it is visible in `page_ws(frames)` rather than hidden.
- `close` reports `socket_closed=true` when the engine accepted the close command; a server
  that ignores `closeServer` is not observable through the API.
- `connect_to_server()` starts the connection, so messages that arrive between the connect and
  the handler subscription are forwarded by Playwright's default path but not recorded. The
  window is one handler turn.
- `route_web_socket` applies to the whole context and cannot be uninstalled individually
  (no `unroute_web_socket`); after teardown the handler closes arriving sockets and counts
  them instead of writing.
- Text frames must be UTF-8 (the engine sends a `str`); a non-UTF-8 base64 payload with
  `opcode="text"` is refused at the boundary with `SCHEMA_INVALID`.
- `_wire_routes` (HTTP interception) and this route are independent; both are installed on
  the same context by different owners.

## REVISIT-IF

- Playwright fixes the `on_close` `KeyError` (or adds `unroute_web_socket` / a socket state
  probe): register `on_close`, tombstone on the callback, and drop the lazy detection.
- Playwright exposes a per-socket send/close without routing: replace `socket_wire` with that
  primitive and keep the port/registry/service unchanged.
- A second engine adapter is added: it implements `StreamTransmitter` and the registry needs
  no change.

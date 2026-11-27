# ADR 0063 — Defer real `page_ws` WebSocket transmit/socket-close to M5

**Status:** **superseded by ADR 0067** (`docs/adr/0067-ws-route-transmit.md`), which
implements real transmit and socket close through Playwright 1.61 WebSocket routing.
The local-only contract below describes the M4 state before 0067 and is kept as the
decision record; `delivery="local_only"` is no longer produced.

## CONTEXT
Before this ADR the `send` result claimed `sent:true` and `close` claimed the stream was
closed, while neither touched the browser's WebSocket: `StreamService` only appends to the
one `StreamStore` and closes the local tombstone. The agent could read that as wire
delivery, which is false. Playwright's `WebSocket` object exposes `on("framesent")` and
`on("framereceived")` listeners but no `send`, `close`, or socket handle. The CDP `Network`
domain emits `webSocketFrameSent`/`webSocketFrameReceived`/`webSocketClosed` events and
offers no method to send or close a frame either. Reaching a live socket through
`Runtime.evaluate` would execute page JavaScript, which the M4 route/stream surface
explicitly forbids and which cannot see sockets created in another world.

## OPTIONS
1. **Keep `sent:true` and a closed claim.** Rejected: the value has no production
   producer; it is exactly the fake-green claim A22/A27 forbid, and it misleads an agent
   analysing whether a payload reached the server.
2. **Send through `Runtime.evaluate` on `window.WebSocket`.** Rejected: it executes page
   script (outside this slice's trust boundary), cannot reliably address an existing
   socket, and would need a second transport owner beside the adapter bridge.
3. **Add a CDP/Playwright transmit adapter now.** Rejected for M4: the engine exposes no
   such primitive, so the "adapter" would be an in-process test hook, not a real producer.
   It would also widen the blast radius into transport and session ownership.
4. **Return honest local-write flags and defer real transmit/close (chosen).** `send`
   returns `recorded:true`, `transmitted:false`, `socket_closed:false`,
   `delivery:"local_only"`; `close` returns the same delivery flags. The stored frame is
   still useful for audit, ordering, payload analysis and tests.

## CHOICE
- `StreamService.send` stores exactly one `direction="sent"` frame (with payload) and one
  metadata-only audit row; the result never claims transmission.
- `StreamService.close` closes the store tombstone (later sends are
  `NETWORK_STREAM_CLOSED`) and reports `socket_closed:false`.
- The local frame count is republished to the linked `NetworkRecord.frames`, so
  `page_net(kind=ws)` and `page_ws(frames)` still agree (T-866).
- API-M4, NETWORK §4, TOOLSETS, the `page_ws` result schema and the T-859/T-862 lock notes
  describe the local-only contract.
- M5 must add a real transmit/close owner with its own ADR, or a capability that honestly
  returns `BROWSER_DEGRADED`; the local-only flags stay until that owner exists.

## REASON
An audit record of what the agent attempted is valuable even when the wire path does not
exist. Labelling it `local_only` keeps the record useful without turning it into a claim
about the server. The alternative — a `sent` boolean with no transport behind it — makes
every downstream analysis ("did the token leak?") wrong.

## TRADE-OFF
- Between M4 and M5 the agent cannot use `page_ws(send)` to drive the application; it can
  still inspect received frames and the locally recorded attempt.
- The result carries three extra fields and every consumer must read `delivery` instead of
  assuming delivery.
- T-859/T-862 stay green for one-write/one-audit and terminal close, but their "sent"
  wording is narrowed to "locally recorded".

## REVISIT-IF
- A supported Playwright/CDP WebSocket send/close primitive becomes available; implement
  it in a dedicated adapter, flip `transmitted`/`socket_closed`, and supersede this ADR.
- M5 slips past its sunset; re-open this ADR with a new date and the remaining risk rather
  than silently extending the deferral.

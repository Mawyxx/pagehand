# ADR 0064 — Defer the CDP SSE producer (`eventSourceMessageReceived`) to M5

**Status:** **superseded by ADR 0068** (`docs/adr/0068-sse-cdp-producer.md`), which
implements the CDP producer, the URL+mime 1:1 join and the `promote_capture` transition.
The deferral below is kept as the decision record; `capture_reason="no_event_source_producer"`
is now only produced when the engine has no CDP surface at all. Sunset: closed by 0068.

## CONTEXT
`design/TDD-LOCK-M4.md` T-857 wants an SSE message readable through `page_ws(frames)`
while `page_ws(send)` is rejected, and T-867 wants honest unavailability when the engine
cannot produce events. M4 had no SSE connection path at all: an SSE response lived only as
a `page_net` record, so `page_ws(connections, kind=sse)` was always empty and the
"readable" half of T-857 had no producer. Playwright has no `EventSource.message` event.
The CDP `Network.eventSourceMessageReceived` event is the only real source, and it needs a
CDP session with `Network.enable`, an `eventSourceMessageReceived` listener, a mapping
from the CDP `requestId` to the journal record, and SSE field parsing (`event`, `id`,
`data`, `retry`).

## OPTIONS
1. **Fabricate an event on the SSE response callback.** Rejected: a response callback has
   no message payload, so any event would be invented (violates A10 and the T-867 oracle).
2. **Return an empty list with no connection.** Rejected: it hides an observed SSE
   response and cannot say why nothing is readable; T-857's "send is rejected" half needs
   a real connection to target.
3. **Implement the full CDP producer now.** Rejected for M4: it requires a new CDP
   enable/lifecycle owner, request-id correlation and SSE parsing in the Playwright
   adapter, i.e. capture behaviour that belongs to the M5 capture slice. Shipping it as a
   test hook would be a fake producer.
4. **Register an honest unavailable connection and defer the producer (chosen).** The
   response observer opens a `kind="sse"` connection with a stable reason; `frames`
   returns `events:[]` plus the same `capture`/`capture_reason`; `send` is
   `TOOL_ACTION_INVALID`.

## CHOICE
- `NetworkIngest.response_received` registers the SSE connection when the stored
  `mime_type` (parameters stripped, case-insensitive) is `text/event-stream`; a duplicate
  response is idempotent.
- The connection id is the request id, so the `page_net` record and `page_ws` connection
  refer to one observed fact; no payload is copied.
- `capture` is `unavailable` and `capture_reason` is `no_event_source_producer`; the one
  frame store is reused (no second SSE buffer).
- The locked T-857 test keeps its ID but is renamed to
  `test_t857_sse_response_registers_a_read_only_unavailable_connection`; the old
  readable-event oracle is preserved as
  `test_sse_event_rows_expose_event_id_and_complete_data_when_available` against the one
  store. This rename is the explicit ADR required by the frozen-lock rule.
- M5 must add the CDP producer and flip `capture` to `available` only when a real event
  was observed; this ADR is superseded then.

## REASON
Honest unavailability is more useful than a silent empty list: the agent learns that the
SSE response exists and why its messages are not readable. Registering the connection also
keeps the read-only contract testable today and pins the exact shape M5 will fill.

## TRADE-OFF
- Between M4 and M5 the agent can see that SSE exists but cannot read event data; it must
  fall back to the response body/headers.
- The connection carries a permanent `capture_reason` until M5 replaces the producer.
- T-857's readable-event assertion is deferred, so the lock carries a visible residual
  rather than a fabricated event.

## REVISIT-IF
- M5 implements `Network.eventSourceMessageReceived`; parse `data`/`event`/`id`, map the
  request id, flip `capture="available"`, and remove the deferred marker from T-857.
- The engine starts emitting SSE messages through a supported Playwright event; wire that
  producer instead and cite it here.
- M5 slips past its sunset; re-open this ADR with a new date and the remaining capture gap.

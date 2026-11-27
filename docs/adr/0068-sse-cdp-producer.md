# ADR 0068 — Real SSE capture through the CDP `Network.eventSourceMessageReceived` producer

**Status:** accepted. **Supersedes ADR 0064** (deferral to M5). A `text/event-stream`
response is now read through the CDP producer: the connection promotes to
`capture="available"` only after a verified 1:1 URL+mime link, and every other state is
`capture="unavailable"` with a named reason. No event is ever fabricated.

## CONTEXT

ADR 0064 registered an SSE response as a read-only connection with
`capture_reason="no_event_source_producer"` because Playwright exposes no `EventSource`
message event. The readable half of locked T-857 (exact `event`/`id`/`data`) therefore had
no producer, and `page_ws(frames)` could only say "observed but not capturable".

Chromium does expose the fact over CDP: `Network.eventSourceMessageReceived` carries
`requestId`, `timestamp`, `eventName`, `eventId` and `data`, and `Network.responseReceived`
carries the SSE `url`/`mimeType` of that same `requestId`. The remaining problem is
identity: CDP's `requestId` is the browser's own id, not PageHand's `request_id`, so the
two observers (the network recorder and CDP) must be joined on the URL. Two consequences
shape this decision:

- a live event stream has **no bounded body** — Playwright's `response.body()` resolves only
  when the stream ends, so registering the connection after body capture would land after
  every CDP event. The response must be registered from its headers instead;
- the join can see either side first, can see duplicate callbacks, and can see two
  connections to the same URL (a reconnect). Guessing would attach one connection's events
  to another, which is worse than saying "unavailable".

## OPTIONS

1. **Keep ADR 0064 and leave SSE unreadable.** Rejected: the capability now exists and the
   whole point of the network toolset is that the agent can read what the page received.
2. **Buffer the SSE body and parse `data:`/`event:` lines.** Rejected: a live stream never
   completes, so the buffer is unbounded (A42/A56), and a parsed body is a second event
   model beside the event index. It also misses events the page received before the body
   read starts.
3. **Correlate by CDP `requestId` alone.** Rejected: the recorder's `request_id` is
   PageHand's id (`req_…`), not CDP's; using CDP's id as the connection id would break the
   one-record/one-connection fact the agent already reads.
4. **Join on exact URL + SSE mime, 1:1, arrival-fenced and bounded, and promote only on a
   verified link (chosen).** The adapter owns one CDP session per page target,
   `Network.enable`, five listeners (four network events + the session `close`) and a
   correlation table; the application owns one `promote_capture` transition on the existing
   `StreamStore`; the frames go through the same `stream_frame` call as ws.

## CHOICE

- `adapters/playwright/cdp_events.py::CdpNetworkSource` creates one CDP session per page
  target, sends `Network.enable`, listens to `Network.responseReceived`,
  `Network.eventSourceMessageReceived`, `Network.loadingFinished`,
  `Network.loadingFailed` **and the session's own `close` event**, and detaches/removes
  listeners on teardown. It produces plain values, no frames; a refused session or
  `Network.enable` reports `on_producer_failure` with the engine text and the sink names
  `cdp_unavailable`; the engine's `close` reaches the sink as `on_detached()` (F-003).
- `adapters/playwright/sse_offers.py` + `sse_join.py` + `sse_correlator.py` are the bounded
  1:1 join. Exact URL equality with the fragment dropped, `text/event-stream` on both
  sides, at most 64 offers per side, a 10 s TTL relative to the newest observation, a
  2 s observation window with 250 ms of clock-normalization tolerance (F-004), duplicate
  offers counted by request id instead of re-queued (F-005), ambiguity
  (`correlation_ambiguous`) instead of a guess, and `no_event_observed` for a record that
  never found a CDP offer. A CDP offer that never found a record is **counted** as `missing`
  and not named: there is no connection to name (F-008). Messages are routed only by their
  CDP `requestId` to their one link; dedupe is per link and only for an id-bearing event, so
  a reconnect's redelivered ids are stored on the new stream while an id-less heartbeat is a
  new event (F-013).
- `adapters/playwright/sse_capture.py::SseCaptureBridge` is the adapter edge: it offers the
  recorder's response at response-header time, builds one `IngestFrame` per callback
  (`sse_frames.py`; `wire="sse"`, `direction="received"`, `opcode="text"`,
  `event=eventName or "message"`, `event_id=eventId`, `payload=data.encode("utf-8")`,
  `uid=f"sse:{request_id}:{n}"`, `at_ms` normalized once onto the session clock) and owns
  the close causes: `loadingFinished → stream_end`, `loadingFailed → network_error`,
  CDP `close`/detach → `capture_detached`, page/session close → the existing
  `session_close`. An event that arrives before the link is held in a bounded
  per-candidate buffer and replayed in arrival order (F-002).
- `StreamStore.promote_capture(session_id, connection_id, capture, reason)` and
  `NetworkIngestPort.stream_capture(session, connection_id, capture, reason)` are additive:
  only an SSE connection is promotable, a closed connection is terminal, `available` drops
  the reason, `unavailable` requires one, and a repeated call is a no-op. No second store
  and no second frame buffer exists.
- Per-kind payload cap: an SSE event is accepted up to **512 KiB** (`frame_payload_cap`,
  not the 64 KiB ws frame limit). A larger event is dropped **once** as an id-bearing
  metadata row (`payload=None`, `payload_cap_exceeded=true`, `capped++`); no truncation is
  invented.
- `frames` now exposes `uid`, `wire`, `payload_cap_exceeded` and `has_more`;
  `total_frames` is `sent + received` (an SSE event is a received frame **and** an event
  index entry, so adding both double-counted it).

## REASON

A verified link is the only evidence that a CDP message belongs to a connection the agent
can address, and it is checkable in both directions (URL+mime, arrival order, bounded
queues). Promotion on evidence keeps the honest half of ADR 0064 intact: a stream that
cannot be linked still says why, and the agent can fall back to the response headers
instead of reading invented events. Reusing `StreamStore`/`StreamFrame` with a `wire`
discriminator keeps one frame owner and one read model (A39).

## TRADE-OFF

- Correlation is by URL, so two **simultaneous** SSE connections to the same URL make the
  join ambiguous; the connection stays `unavailable` (`correlation_ambiguous`) rather than
  borrowing another connection's events. Sequential reconnects are 1:1 by arrival order.
- **Arrival fence (F-004).** A pending record is eligible only inside its 2 s observation
  window; a later CDP offer that falls outside it is not linked (the record becomes
  `no_event_observed`, the offer waits for its own record) and a newer record for the same
  URL supersedes an older expired one. The 250 ms skew tolerance exists because the two
  observers read different clocks (wall clock vs CDP `MonotonicTime` normalized once at the
  first SSE callback); without it a legitimate pair that differs by a few ms could be
  rejected. The cost is that a record offered >2 s before its CDP response is refused as
  stale — deliberate: it is far more likely to be a previous connection.
- **Early events (F-002).** An event that arrives before the link waits in a 64-event
  per-candidate buffer (64 ids) and is replayed in arrival order; a full buffer drops the
  oldest event with `early_dropped++`. The cost is bounded latency-free memory and a
  possible `unknown`→`early`→`duplicate` sequence on replay, which the per-link dedupe
  resolves. Nothing is stored before a verified link.
- An event callback that arrives after `loadingFinished` closed the stream is counted
  (`late`) and not stored. CDP usually orders `loadingFinished` last, but a server that
  closes in the same tick as its final event can race the renderer's dispatch; the fixture
  therefore paces its stream tail instead of closing immediately, and the counted `late` is
  the honest outcome when the race is lost (no fabricated reopen).
- The SSE response body is not captured (`unavailable_reason="streaming"`) because a live
  stream has no bounded body; event data is read through `page_ws(frames)`.
- A producer failure or a detach demotes a previously promoted connection to `unavailable`;
  frames already captured stay readable (the store never hides them), but new events are
  lost until a new connection is observed.
- The CDP session is Chromium-only. Firefox/WebKit keep the honest
  `no_event_source_producer` reason.

## REVISIT-IF

- Playwright exposes a first-class `EventSource` message event: drop the CDP session and
  keep `SseCorrelator`/`SseCaptureBridge` unchanged.
- CDP starts reporting a stable PageHand-side request id (or Playwright exposes the CDP
  `requestId` on `Response`): replace the URL join with an id join and delete the ambiguity
  branch.
- A future engine supports SSE over HTTP/2 multiplexing with concurrent same-URL streams:
  re-open this ADR with a per-connection discriminator before claiming `available`.
- The 10 s TTL or 64-offer bound proves wrong under real long-poll usage: tune the two
  constants here, never silently widen them.

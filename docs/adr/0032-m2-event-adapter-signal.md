# ADR 0032 — M2 events omit request/response until the adapter exposes a signal

**Status:** M2 record. M4 (ADR 0059) installs the Playwright request/response signal and
shares one recorder with `page_net`, so this gap closes without a contract change.

## CONTEXT

`EVENTS.md` §5 and `T-204` expect `navigation`, `console` and `request` events. The S2 ring,
push/pull agreement and coalescing are implementable today, but the browser port exposes no
network event stream: `PageHandle` has no request/response callback or record source, and the
Playwright adapter installs no request listener. A `request` event synthesized from a model
diff would be fiction: it could not carry a request id, status or resource type, and it would
drift from the actual network truth.

## OPTIONS

1. **Emit a placeholder `request` event per read.** Rejected: it lies about a network fact,
   breaks the "event = observed truth" contract (K6), and cannot be correlated with responses.
2. **Add a network port + Playwright listener in S2.** Rejected: it is an S3/S4 network-control
   feature (`page_network`), grows the blast radius beyond S2, and the task forbids new tools.
3. **Omit `request`/`response`, report the component as unavailable, keep the ring honest
   (chosen).** The event contract keeps the kinds; `components` states the exact reason.

## CHOICE

- `EventKind` keeps `request` and `response` as first-class contract kinds.
- `EventService.components()` returns
  `unavailable: browser adapter exposes no network event signal` for both.
- `page_read(mode=events)` returns `components` with every component's availability.
- `T-204` is satisfied for navigation/console/page_error/action; its `request` clause is
  replaced by an explicit unavailability assertion in `tests/unit/test_m2_events.py`.

## REASON

An honest gap is recoverable: a caller sees which component is unavailable and uses the page
model until the adapter grows a signal. A fabricated event is not recoverable — it silently
poisons revision, delta and task logic downstream (AX6/K6).

## TRADE-OFF

- Clients cannot subscribe to request/response in M2; they must use `page_read(mode=snapshot)`
  and navigation/console metadata.
- Adding the signal later is additive: the ring, sequence, push/pull and coalescing already
  support these kinds, so no contract change is required.

## REVISIT-IF

- The Playwright adapter installs `page.on("request"/"response")` and exposes it on
  `PageHandle` (then record the real events, keep metadata-only payloads, and restore the
  original `T-204` request assertion).
- A network-control feature (M4) needs the same signal for `page_network`; the event ring and
  the record source must share one owner to avoid a second buffer.

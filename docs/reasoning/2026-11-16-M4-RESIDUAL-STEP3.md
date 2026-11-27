# 2026-11-16 · M4-RESIDUAL-STEP3 — SSE attribution, early events and the detach signal

## CONTEXT

Guardian Step 3/4 review of M4-RESIDUAL-STEP3 (real SSE capture through CDP,
ADR 0068) returned three P1 attribution findings against the adapter edge:

- **F-002** — `Network.eventSourceMessageReceived` can arrive before the
  record↔CDP link exists (the recorder offers its response only after
  `await ordered_headers(...)`). The event was routed by CDP `requestId`, found
  no link, was counted as `unknown`, and the stream later promoted to
  `available` with events missing. The loopback fixture hid this with a 0.3 s
  handshake pause before its first event.
- **F-003** — the only detach path was our own `detach()`. If Chromium closes
  the `CDPSession` (tab crash, target detach), the listeners are gone but the
  bridge keeps `capture="available"`/open and the last events are silently lost.
- **F-004** — the join matched by URL only. A record offer that never linked
  (a previous connection whose CDP response was missed) could be promoted by a
  later connection's CDP offer and show that connection's events.
- **F-005** — a repeated `Network.responseReceived` for one `requestId` pushed
  a second candidate; two candidates for one URL then read as ambiguity.

P2 items: the `record_missing` claim (a reason that could never be attached to
a connection), the openapi `page_net(stats)` gap, the critical-scope gap for
the SSE files, the missing bounds tests, and the Step 4 gate/evidence gaps.

## INTENT

Make the join attribute events to the connection that actually produced them:
no event lost before the link, no stale record inheriting a newer connection's
events, no engine-side close left invisible, and every bound/eviction visible
instead of silent. Keep the honest half of ADR 0068: when attribution is not
proven, `capture="unavailable"` with a reason — never a guessed event.

## RULE

- A24 TDD-LOCK: each behaviour gets a locked test that fails for the right
  reason; T-975…T-980 were added to `design/TDD-LOCK-M4.md` section I.
- A34 Intent lock: the oracle is an observable fact (exact frame payload/uid/id,
  capture state + reason, counters) asserted in the test body.
- A10/A39: one owner per policy — the offer queues own arrival fences and early
  buffers; the correlator owns links/messages; the bridge owns the store edge.
- A42: every queue/buffer/ring has a maximum and an explicit counter.
- §4.3 Bug→Gate: the websocket-lifecycle gate now requires the close listener,
  the observation window, the early replay and the duplicate counting, plus the
  new oracle names.

## WHY

The rules exist because a capture path that silently drops or misattributes
evidence is worse than an honest "unavailable": the agent would read another
connection's bytes as this connection's. The window fence and the duplicate
count are what make a URL-based join defensible in the presence of reconnects;
the early buffer is what makes "register at header time" (which cannot be
synchronous with Playwright's async response callback) safe.

## FIT

- The join is still URL-based because Playwright exposes neither the CDP
  `requestId` on `Response` nor an `EventSource` message event (ADR 0068
  REVISIT-IF). The fence therefore has to be temporal, not id-based.
- The two observers read different clocks: the recorder uses the session wall
  clock, CDP uses `MonotonicTime` normalized once at the first SSE callback.
  The 250 ms skew tolerance is required by that FIT; a strict `start <= at`
  rejected legitimate pairs by 3–5 ms in the real smoke (measured).
- A bounded early buffer is justified because the gap is one Playwright header
  read, not an unbounded stream: 64 events / 64 ids is far above the observed
  race and is counted when exceeded.
- F-008 was resolved by removing the claim, not by adding a producer-stats
  surface: a CDP offer with no record has no connection id, so any per-
  connection "record_missing" reason would be fabricated. The counter is
  internal and named in the docs.

## ALT

1. **Make the SSE record offer synchronous at the page response edge** (the
   other option the finding allowed): register the connection before awaiting
   headers so the link exists earlier. Rejected as the primary fix because
   `ordered_headers` is an await inside a Playwright callback and the recorder
   must not invent a record before it has the response fact; it also does not
   cover the reverse order (CDP message before `responseReceived`). The bounded
   buffer covers both orders with one mechanism.
2. **Close the CDP session's link on a grace timer after `loadingFinished`**
   so a final event that races the socket close still lands. Rejected: it
   changes a locked close semantic (T-954 counts a post-`loadingFinished` event
   as `late`), needs a clock in the bridge, and the race is a fixture artefact
   (the renderer dispatches asynchronously) — the fixture now paces its tail
   instead, and the loss stays counted rather than hidden.
3. **Drop the URL join and key by CDP `requestId` only**: would require the
   recorder to know CDP's id, which Playwright does not expose; using it as the
   connection id would also break the `req_*` identity the agent reads.
4. **Expose producer counters on `page_ws`** (F-008 option A): rejected for
   this pass because it needs a second per-session registry and a new openapi
   result surface; the claim was removed and the counters documented as
   internal instead. Revisit if an agent needs loss visibility.

## CHOICE

- `sse_offers.py` owns the values, bounds (`MAX_PENDING=64`, `LINK_TTL_MS=10 s`,
  `RECORD_WINDOW_MS=2 s`, `OBSERVE_SKEW_MS=250`, `EARLY_MAX=64`,
  `MAX_DEDUPE=256`, `MAX_CLOSED=256`) and `in_window`.
- `sse_join.py::SseOfferQueue` owns the two pending queues, duplicate-offer
  counting, the supersede rule, the window drop and the bounded early buffer
  (per id and by id count), with counters for every drop.
- `sse_correlator.py::SseCorrelator` owns links, message routing, per-link
  dedupe only when `eventId` exists, the closed-id ring and `note_missing()`.
- `sse_capture.py` replays buffered events on link in arrival order, exposes
  `on_detached()` for the engine's `CDPSession.close`, and keeps the one store
  edge; `sse_frames.py` builds the frame (kept under the 300-line gate).
- `cdp_events.py` registers a fifth listener, `EVENT_CLOSE = "close"`, and
  forwards it as `sink.on_detached()` without a second `session.detach()`.
- The fixture keeps no handshake pause (F-002 proof) and paces only its stream
  tail so the *last* event does not race the socket close.

## VERIFY

- `tests/unit/test_m4_sse_cdp.py` — `test_early_event_before_the_record_offer_is_replayed_in_order`
  (F-002), `test_event_that_races_the_cdp_offer_is_replayed_on_link` (F-002
  reverse order), `test_cdp_session_close_event_marks_capture_detached` (F-003),
  `test_stale_pending_record_never_links_a_later_connection` (F-004),
  `test_duplicate_pre_link_response_offer_is_counted_once` (F-005).
- `tests/unit/test_m4_sse_join.py` — the 64/65 queue caps, 256/257 digest and
  closed-id rings, the 64-event early buffer, supersede/stale windows and the
  id-less-repeat rule (F-011, F-013).
- `tests/integration/test_m4_sse_capture.py` with `PAGEHAND_BROWSER_SMOKE=1`
  (1/1, repeated 15× while the handshake pause was removed) — real Chromium
  EventSource → exact id/event/data in `page_ws(frames)`, `stream_end`.
- Gates: `python -m scripts.prime_check --only websocket-lifecycle-gate`,
  `--only coverage-critical-100` (SSE files are now in `critical_scope`),
  `--only spec-parity-gate` (page_net stats + page_ws description),
  `--only evidence-block`; full `python -m scripts.prime_check --strict`.

"""Bounded join invariants — the fences, the caps and the early replay (ADR 0068).

These tests drive ``SseCorrelator``/``SseOfferQueue`` directly: the production
edge (``SseCaptureBridge`` → ``StreamStore``) is proven in ``test_m4_sse_cdp.py``,
the wire in ``tests/integration/test_m4_sse_capture.py``. Each assertion is an
observable fact about the join: a counted duplicate, a capped queue whose overflow
is visible, an evicted digest, a replay that preserves arrival order, a stale
record that cannot inherit a later connection's events (F-002…F-005, F-011, F-013).
"""

from __future__ import annotations

from pagehand.adapters.playwright.sse_correlator import SseCorrelator
from pagehand.adapters.playwright.sse_offers import (
    AMBIGUOUS,
    DUPLICATE,
    EARLY,
    IGNORED,
    LINKED,
    MAX_CLOSED,
    MAX_DEDUPE,
    MAX_PENDING,
    PENDING,
    STORED,
    UNKNOWN,
    CdpOffer,
    RecordOffer,
)

URL = "https://app.test/events"
SSE = "text/event-stream"


def _correlator() -> SseCorrelator:
    return SseCorrelator()


def _pair(correlator: SseCorrelator, cdp_id: str = "100", record_id: str = "req_1") -> None:
    assert correlator.offer_response(CdpOffer(cdp_id, URL, SSE, 1_000)).status == PENDING
    assert correlator.offer_record(RecordOffer(record_id, URL, SSE, 1_000)).status == LINKED


# --------------------------------------------------------------------------- F-005
def test_repeated_candidate_offer_counts_one_duplicate_and_keeps_one_offer() -> None:
    correlator = _correlator()
    assert correlator.offer_response(CdpOffer("100", URL, SSE, 1_000)).status == PENDING
    again = correlator.offer_response(CdpOffer("100", URL, SSE, 1_001))

    assert again.status == IGNORED
    stats = correlator.stats()
    assert stats["pending_candidates"] == 1
    assert stats["duplicates"] == 1
    assert stats["ambiguous"] == 0
    # the single surviving offer still links exactly once
    assert correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_002)).status == LINKED
    assert correlator.stats()["links"] == 1


def test_repeated_record_offer_counts_one_duplicate_and_keeps_one_offer() -> None:
    correlator = _correlator()
    assert correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000)).status == PENDING
    assert correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_001)).status == IGNORED

    assert correlator.stats()["pending_records"] == 1
    assert correlator.stats()["duplicates"] == 1


def test_repeated_offer_for_a_linked_response_is_a_counted_duplicate() -> None:
    correlator = _correlator()
    _pair(correlator)
    assert correlator.offer_response(CdpOffer("100", URL, SSE, 1_100)).status == IGNORED
    assert correlator.stats()["duplicates"] == 1
    assert correlator.stats()["links"] == 1


# --------------------------------------------------------------------------- F-004
def test_newer_record_supersedes_an_expired_pending_record() -> None:
    correlator = _correlator()
    assert correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000)).status == PENDING

    outcome = correlator.offer_record(RecordOffer("req_2", URL, SSE, 4_000))

    assert outcome.status == PENDING
    assert outcome.stale == ("req_1",)  # the newer connection supersedes it
    assert correlator.stats()["superseded"] == 1
    assert correlator.pending_records() == ("req_2",)

    linked = correlator.offer_response(CdpOffer("200", URL, SSE, 4_000))
    assert linked.status == LINKED and linked.records == ("req_2",)


def test_candidate_outside_the_record_window_is_dropped_as_stale() -> None:
    correlator = _correlator()
    assert correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000)).status == PENDING

    outcome = correlator.offer_response(CdpOffer("200", URL, SSE, 3_500))

    assert outcome.status == PENDING
    assert outcome.stale == ("req_1",)  # 2.5 s later: a different connection
    assert outcome.records == ()
    assert correlator.pending_records() == ()
    assert correlator.stats()["stale"] == 1  # the record is named, the offer is not


def test_record_outside_the_candidate_window_is_not_linked() -> None:
    correlator = _correlator()
    assert correlator.offer_response(CdpOffer("100", URL, SSE, 1_000)).status == PENDING

    outcome = correlator.offer_record(RecordOffer("req_1", URL, SSE, 3_500))

    assert outcome.status == PENDING and outcome.records == ("req_1",)
    assert outcome.stale == ()  # a dropped CDP offer names no connection
    assert correlator.stats()["stale"] == 1
    assert correlator.stats()["links"] == 0


# --------------------------------------------------------------------------- F-002
def test_early_events_replay_in_arrival_order_on_link() -> None:
    correlator = _correlator()
    assert correlator.offer_response(CdpOffer("100", URL, SSE, 1_000)).status == PENDING

    assert correlator.message("100", "update", "1", "first", at_ms=1_010).status == EARLY
    assert correlator.message("100", None, None, "second", at_ms=1_020).status == EARLY
    assert correlator.stats()["early"] == 2
    assert correlator.stats()["unknown"] == 0

    outcome = correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_030))

    assert outcome.status == LINKED
    assert [(event.event_name, event.event_id, event.data) for event in outcome.replay] == [
        ("update", "1", "first"),
        (None, None, "second"),
    ]
    # the link exists, so a replayed event is stored in order with its ordinal
    assert correlator.message("100", "update", "1", "first", at_ms=1_010).index == 1
    assert correlator.message("100", None, None, "second", at_ms=1_020).index == 2


def test_early_buffer_is_bounded_and_the_drop_is_counted() -> None:
    correlator = _correlator()
    assert correlator.offer_response(CdpOffer("100", URL, SSE, 1_000)).status == PENDING
    for index in range(65):
        assert correlator.message("100", None, None, f"m{index}", at_ms=1_000).status == EARLY

    outcome = correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000))

    assert len(outcome.replay) == 64  # the oldest event is the one dropped
    assert outcome.replay[0].data == "m1"
    assert outcome.replay[-1].data == "m64"
    assert correlator.stats()["early_dropped"] == 1


def test_early_buffer_is_dropped_when_its_candidate_disappears() -> None:
    correlator = _correlator()
    assert correlator.offer_response(CdpOffer("100", URL, SSE, 1_000)).status == PENDING
    correlator.message("100", None, None, "m0", at_ms=1_000)

    assert correlator.take_candidate("100") is not None

    assert correlator.stats()["early_dropped"] == 1
    assert correlator.stats()["pending_candidates"] == 0


# --------------------------------------------------------------------------- F-011
def test_candidate_queue_holds_64_and_the_65th_overflow_is_counted() -> None:
    correlator = _correlator()
    for index in range(MAX_PENDING):
        url = f"{URL}/{index}"
        assert correlator.offer_response(CdpOffer(f"c{index}", url, SSE, 1_000)).status == PENDING
    assert correlator.stats()["pending_candidates"] == MAX_PENDING
    assert correlator.stats()["overflow"] == 0

    overflowed = correlator.offer_response(CdpOffer("c64", f"{URL}/64", SSE, 1_000))

    assert overflowed.status == PENDING
    assert correlator.stats()["pending_candidates"] == MAX_PENDING
    assert correlator.stats()["overflow"] == 1


def test_record_queue_holds_64_and_the_65th_overflow_is_counted() -> None:
    correlator = _correlator()
    for index in range(MAX_PENDING):
        url = f"{URL}/{index}"
        assert correlator.offer_record(RecordOffer(f"r{index}", url, SSE, 1_000)).status == PENDING
    assert correlator.stats()["pending_records"] == MAX_PENDING

    correlator.offer_record(RecordOffer("r64", f"{URL}/64", SSE, 1_000))

    assert correlator.stats()["pending_records"] == MAX_PENDING
    assert correlator.stats()["overflow"] == 1


def test_digest_ring_holds_256_and_a_257th_evicts_the_oldest_id() -> None:
    correlator = _correlator()
    _pair(correlator)
    for index in range(MAX_DEDUPE + 1):
        assert correlator.message("100", "m", f"e{index}", "same").status == STORED

    # e0 fell out of the ring, so its redelivery is no longer recognised
    assert correlator.message("100", "m", "e0", "same").status == STORED
    assert correlator.message("100", "m", f"e{MAX_DEDUPE}", "same").status == DUPLICATE
    assert correlator.stats()["duplicates"] == 1  # only the in-ring id was a duplicate


def test_closed_id_ring_holds_256_and_a_257th_is_unknown_not_late() -> None:
    correlator = _correlator()
    for index in range(MAX_CLOSED + 1):
        cdp_id = f"c{index}"
        _pair(correlator, cdp_id=cdp_id, record_id=f"r{index}")
        assert correlator.close_link(cdp_id) is not None

    assert correlator.message("c0", None, None, "x").status == UNKNOWN
    assert correlator.stats()["unknown"] == 1
    assert correlator.message(f"c{MAX_CLOSED}", None, None, "x").status == UNKNOWN
    assert correlator.stats()["late"] == 1


# --------------------------------------------------------------------------- F-013
def test_idless_repeat_is_a_new_event_and_id_bearing_repeat_is_a_duplicate() -> None:
    correlator = _correlator()
    _pair(correlator)

    assert correlator.message("100", None, None, "ping").status == STORED
    assert correlator.message("100", None, None, "ping").status == STORED  # heartbeat
    assert correlator.message("100", "m", "7", "value").status == STORED
    assert correlator.message("100", "m", "7", "value").status == DUPLICATE

    link = correlator.link("100")
    assert link is not None and link.frames == 3 and link.last_event_id == "7"
    assert correlator.stats()["duplicates"] == 1


# --------------------------------------------------------------------------- ambiguity
def test_two_live_records_for_one_candidate_are_ambiguous_not_guessed() -> None:
    correlator = _correlator()
    correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000))
    correlator.offer_record(RecordOffer("req_2", URL, SSE, 1_000))

    outcome = correlator.offer_response(CdpOffer("100", URL, SSE, 1_000))

    assert outcome.status == AMBIGUOUS
    assert outcome.records == ("req_1", "req_2")
    assert correlator.stats()["ambiguous"] == 1
    assert correlator.stats()["links"] == 0


def test_two_live_candidates_for_one_record_are_ambiguous_and_both_dropped() -> None:
    correlator = _correlator()
    correlator.offer_response(CdpOffer("100", URL, SSE, 1_000))
    correlator.offer_response(CdpOffer("200", URL, SSE, 1_000))

    outcome = correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000))

    assert outcome.status == AMBIGUOUS and outcome.records == ("req_1",)
    assert correlator.stats()["ambiguous"] == 1
    assert correlator.stats()["pending_candidates"] == 0
    assert correlator.stats()["links"] == 0


def test_non_sse_offers_are_ignored_on_both_sides() -> None:
    correlator = _correlator()
    assert correlator.offer_record(RecordOffer("req_1", URL, "text/html", 1_000)).status == IGNORED
    assert (
        correlator.offer_response(CdpOffer("100", URL, "application/json", 1_000)).status == IGNORED
    )
    assert correlator.pending_records() == ()
    assert correlator.stats()["pending_candidates"] == 0


def test_expire_names_the_record_and_counts_the_orphan_candidate() -> None:
    correlator = _correlator()
    correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000))
    correlator.offer_response(CdpOffer("100", "https://app.test/other", SSE, 1_000))

    expired = correlator.expire(1_000 + 10_001)

    assert [record.request_id for record in expired] == ["req_1"]
    assert correlator.stats()["missing"] == 1
    assert correlator.stats()["records_expired"] == 1


def test_reset_drops_pending_offers_and_buffered_events() -> None:
    correlator = _correlator()
    correlator.offer_response(CdpOffer("100", URL, SSE, 1_000))
    correlator.offer_record(RecordOffer("req_1", "https://app.test/other", SSE, 1_000))
    correlator.message("100", None, None, "m0", at_ms=1_000)

    correlator.reset()

    assert correlator.pending_records() == ()
    assert correlator.stats()["pending_candidates"] == 0
    assert correlator.stats()["early_dropped"] == 1
    assert correlator.stats()["links"] == 0


# --------------------------------------------------- pre-link race and evictions
def test_an_event_that_races_the_cdp_offer_is_buffered_until_the_link() -> None:
    correlator = _correlator()
    assert correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000)).status == PENDING

    assert correlator.message("100", "m", "1", "first", at_ms=1_010).status == EARLY

    outcome = correlator.offer_response(CdpOffer("100", URL, SSE, 1_020))
    assert outcome.status == LINKED
    assert [(event.event_name, event.event_id, event.data) for event in outcome.replay] == [
        ("m", "1", "first")
    ]
    assert correlator.message("100", "m", "1", "first", at_ms=1_010).index == 1


def test_an_event_with_no_pending_side_is_unknown_not_buffered() -> None:
    correlator = _correlator()
    assert correlator.message("999", None, None, "ghost").status == UNKNOWN
    assert correlator.stats()["unknown"] == 1
    assert correlator.stats()["early"] == 0


def test_take_candidate_of_a_non_offer_is_none() -> None:
    correlator = _correlator()
    assert correlator.take_candidate("nope") is None
    correlator.offer_response(CdpOffer("100", f"{URL}/a", SSE, 1_000))
    correlator.offer_response(CdpOffer("200", f"{URL}/b", SSE, 1_000))
    assert correlator.take_candidate("200") is not None
    assert correlator.stats()["pending_candidates"] == 1


def test_the_early_buffer_is_bounded_by_the_candidate_slots() -> None:
    correlator = _correlator()
    correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000))
    for index in range(65):
        assert correlator.message(f"c{index}", None, None, "m", at_ms=1_000).status == EARLY

    assert correlator.stats()["early"] == 65
    assert correlator.stats()["early_dropped"] == 1  # the oldest id is dropped


def test_expire_drops_an_early_buffer_without_a_candidate() -> None:
    correlator = _correlator()
    correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_000))
    correlator.message("cX", None, None, "m", at_ms=1_000)

    expired = correlator.expire(1_000 + 10_001)

    assert [record.request_id for record in expired] == ["req_1"]
    assert correlator.stats()["early_dropped"] == 1


def test_a_duplicate_early_event_replays_once() -> None:
    correlator = _correlator()
    correlator.offer_response(CdpOffer("100", URL, SSE, 1_000))
    correlator.message("100", "m", "1", "same", at_ms=1_010)
    correlator.message("100", "m", "1", "same", at_ms=1_011)

    outcome = correlator.offer_record(RecordOffer("req_1", URL, SSE, 1_020))

    assert len(outcome.replay) == 2  # both callbacks are replayed...
    assert correlator.message("100", "m", "1", "same", at_ms=1_010).status == STORED
    assert correlator.message("100", "m", "1", "same", at_ms=1_011).status == DUPLICATE
    assert correlator.stats()["duplicates"] == 1  # ...and dedupe stores one

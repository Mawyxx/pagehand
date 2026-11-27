# 2026-11-16 · M4-RESIDUAL-STEP3 — adversarial review (SSE attribution)

Scope: the Guardian Step 3/4 P1 fixes on ADR 0068 (F-002…F-005) plus the P2
join/spec/gate items. Writer ≠ reviewer: this file is the Verifier's adversarial
pass over the diff, not a summary of intent.

q1_input_1000x: test_the_early_buffer_is_bounded_by_the_candidate_slots (65 ids ⇒ 64 slots + early_dropped), test_candidate_queue_holds_64_and_the_65th_overflow_is_counted, test_record_queue_holds_64_and_the_65th_overflow_is_counted
q2_double_call: test_duplicate_pre_link_response_offer_is_counted_once, test_repeated_record_offer_counts_one_duplicate_and_keeps_one_offer, test_a_second_close_is_already_closed_and_writes_no_second_audit_row
q3_parallel: test_early_event_before_the_record_offer_is_replayed_in_order (the two observers race in both orders), test_event_that_races_the_cdp_offer_is_replayed_on_link
q4_dep_down: test_cdp_session_close_event_marks_capture_detached, test_a_session_whose_detach_raises_is_counted, test_stale_pending_record_never_links_a_later_connection
q5_empty_data: test_t956_empty_sse_stream_is_available_and_reports_no_events, test_an_event_with_no_pending_side_is_unknown_not_buffered, test_an_engine_without_cdp_keeps_the_honest_reason
q6_hostile_user: test_unknown_request_id_messages_are_counted_and_store_nothing (no cross-connection inheritance), test_two_live_records_for_one_candidate_are_ambiguous_not_guessed, websocket-lifecycle-gate
q7_prod: coverage-critical-100 (the SSE files are now in critical_scope at 100% line+branch), spec-parity-gate (page_net stats + page_ws reasons), evidence-block
q8_wrong: docs/reasoning/2026-11-16-M4-RESIDUAL-STEP3.md §VERIFY (the 3–5 ms clock skew that the first window rejected is the counter-example the tests now pin) + test_candidate_outside_the_record_window_is_dropped_as_stale

## Findings this pass raised (all fixed in the same change set)

1. **The window fence first rejected a legitimate real pair.** The first real
   smoke run after removing the fixture pause linked nothing: the CDP offer's
   `at_ms` was 3–5 ms *ahead* of the recorder's because the two observers read
   different clocks. Fixed with `OBSERVE_SKEW_MS=250` and locked by
   the reverse-order replay coverage in
   `test_event_that_races_the_cdp_offer_is_replayed_on_link` plus the real
   smoke (15 repeats).
2. **The first early-buffer design only covered the CDP-first order.** The real
   browser proves messages also arrive while only the *record* exists; the
   buffer is now reachable from both orders (`can_buffer`), and both orders have
   a locked test.
3. **The last event can race the socket close.** `event: done` immediately
   followed by EOF lost the final CDP callback in ~40% of runs without a
   fixture tail pace. This is a browser dispatch artefact, not capture logic;
   T-954's locked `late` policy is kept and the fixture paces only its tail.
4. **`record_missing` was a lie in the docs.** Removed (constant, ADR, docs,
   gate) and replaced by the internal `missing` counter, because no connection
   exists to carry that reason.

## Not claimed

- The join is still URL-based; two *simultaneous* same-URL connections remain
  `correlation_ambiguous` (no id join exists in Playwright 1.61).
- Producer counters are internal; F-008's "expose on page_ws" option was not
  taken (see the Step 3 reasoning ALT 4).
- Firefox/WebKit keep `no_event_source_producer`; CDP is Chromium-only.

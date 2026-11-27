# Adversarial review — 2026-11-11 · M4 network toolset split

q1_input_1000x: `test_toolset_filter_is_closed_and_hinted` + `param-bounds-gate` (the split
adds no implemented input surface; every new list is bounded — records 2000/10000, frames
1000/5000, rules 100/500, page size 100/1000).
q2_double_call: `test_t369_replay_returns_stored_status_without_second_post` +
`idempotency-matrix-gate` (`page_net` is read-only; only `page_ws(action=send)` is a write and
it is explicit and audited, so a retried read cannot duplicate a frame).
q3_parallel: `test_t508_concurrent_resume_has_one_writer` + `concurrency-gate` (one writer per
rule set and per connection; route and stream state are not shared mutable lists).
q4_dep_down: `test_toolset_filter_is_closed_and_hinted` + `dep-isolation-gate` (this change
edits docs and ADR only; it adds no package, import or runtime dependency).
q5_empty_data: `test_t509_empty_item_set_completes` + `pagination-gate` (an empty journal or
an empty stream returns an empty bounded list with `network_seq`, not an error or a fake row).
q6_hostile_user: `test_nested_secrets_are_masked` + `path-escape-gate` (HAR/NDJSON redact auth
and cookie values, exports stay in the artifact jail with `0600`, and `page_transport(status)`
never returns a secret).
q7_prod: `prod-guard-gate` + `ssrf-gate` GREEN (private/loopback/metadata stays denied without
the explicit test flag; route rules cannot widen egress and cannot execute JS or shell).
q8_wrong: `decision-log-gate` GREEN + ADR 0059; the four owners, count 30 and the retired
`page_network` mapping are reversible by a later ADR, and no M4 code is claimed.

## Three prompts

**Security — how to use this against the owner?** The split increases the number of places
that can see network metadata. Mitigation: every owner reads one bounded recorder, bodies and
frame payloads are opt-in, exports are redacted and `0600`, and transport secrets are
references only. The review checks that `page_route` cannot inject auth cross-origin and that
`page_ws` cannot replay HTTP credentials.

**Reliability — how can it fall?** Four tools could drift from one recorder, or the count
could drift between `TOOLSETS.md`, the roadmap, ADR 0059 and the TDD-LOCK oracle. Mitigation:
one recorder owner, one count table, ADR 0059 as the decision record, and
`test_toolset_filter_is_closed_and_hinted` plus `spec-parity-gate` as the deterministic
checks. The M4 code is not claimed as shipped.

**Maintenance — what breaks in six months?** A reader may still find `page_network` in
historical ADRs, reasoning and reviews, or call the retired name. Mitigation: ADR 0012/0026/
0032 carry explicit supersession notes, `TOOLSETS.md` §1.1 documents the action-based
mapping and its one-release window, and the active docs use only the four owners.

## Attestation note (V7.0 §3.1)

This file is an attestation: PRESENT + spot-check, not a deterministic PASS. The gate result
is the separate `prime_check` exit code.

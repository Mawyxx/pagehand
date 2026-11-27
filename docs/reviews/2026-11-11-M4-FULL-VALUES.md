# Adversarial review — 2026-11-11 · M4 agent-visible network values

q1_input_1000x: `test_toolset_filter_is_closed_and_hinted` + `param-bounds-gate` (bodies and
frame payloads are paged by `body_limit`/`body_offset` and `payload_limit`/
`next_payload_offset`; a 1000× body cannot be returned unbounded).
q2_double_call: `test_t369_replay_returns_stored_status_without_second_post` +
`idempotency-matrix-gate` (`page_net` is read-only; a repeated read cannot send the request
again, and `page_ws(action=send)` remains an explicit audited write).
q3_parallel: `test_t508_concurrent_resume_has_one_writer` + `concurrency-gate` (one recorder,
one stream owner; concurrent reads see the same sequence, not two buffers).
q4_dep_down: `test_toolset_filter_is_closed_and_hinted` + `dep-isolation-gate` (no new
dependency; the change is presentation and docs, the recorder stays behind its port).
q5_empty_data: `test_t509_empty_item_set_completes` + `pagination-gate` (an empty journal,
empty body or empty frame set returns an empty bounded result, never a fake `***`).
q6_hostile_user: `test_t132_secret_fill_never_reaches_audit_trace_or_disk` +
`path-escape-gate` (complete values are visible only in the tool result; logs/audit/trace/
evidence stay clean, exports stay jailed and `0600`).
q7_prod: `prod-guard-gate` + `ssrf-gate` GREEN (dangerous flags stay centralized; route rules
cannot widen egress; HAR/NDJSON never upload).
q8_wrong: `decision-log-gate` GREEN + ADR 0060; the full-visibility choice is reversible by a
per-session `redact_network=true` policy under a later ADR, and no M4 code is claimed.

## Three prompts

**Security — how to use this against the owner?** The tool result now carries live session
cookies and bearer tokens. A malicious page that convinces the agent to echo them into a
report or a commit would leak the session. Mitigation: only explicit `page_net`/`page_ws`/
`page_transport` results are complete; logs/audit/trace/evidence are value-free; exports are
local `0600` with retention; the agent must not paste values into evidence or chat.

**Reliability — how can it fall?** A body or frame larger than the page limit could be
mistaken for complete data. Mitigation: every truncation is explicit (`truncated`,
`next_body_offset`, `next_payload_offset`, `dropped`), and the tests assert the continuation
rather than a silent cut. A HAR export larger than `max_bytes` reports `truncated` and keeps
`since_seq` so the agent can export the rest.

**Maintenance — what breaks in six months?** A future contributor may "helpfully" reintroduce
masking or add `include_secrets` default-off, recreating the blind spot. Mitigation: ADR 0060
records the decision and the deviation, `NETWORK.md` §8 states the boundary, T-116/T-225/
T-226/T-334 assert complete values, and T-061/T-393/T-394 keep the operator artifacts clean.

## Attestation note (V7.0 §3.1)

This file is an attestation: PRESENT + spot-check, not a deterministic PASS. The gate result
is the separate `prime_check` exit code.

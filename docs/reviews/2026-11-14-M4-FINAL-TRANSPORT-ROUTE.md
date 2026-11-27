# Adversarial review — 2026-11-14 · M4-FINAL-TRANSPORT-ROUTE

q1_input_1000x: `test_redirect_hostname_resolving_to_metadata_is_blocked_at_add` and
`test_read_429_retry_delay_is_capped_by_the_policy` + `param-bounds-gate` (the new guard adds no
unbounded input; the origin map is capped by `counters_cap`, the regex is bounded at 512 and the
retry delay is capped at 300 s).
q2_double_call: `test_write_429_is_reported_and_never_redispatched` and
`test_act_click_429_is_reported_without_a_second_click` + `idempotency-matrix-gate` (a write
429 is reported after one dispatch; the guard never re-sends it).
q3_parallel: `test_per_origin_concurrency_is_one_by_default` + `concurrency-gate` (one in-flight
navigation per origin; parallel calls peak at one; origins do not share a slot).
q4_dep_down: `test_proxy_failure_fails_closed_without_a_direct_fallback` and
`test_a_proxy_failure_is_only_a_proxy_fact_for_proxy_error_codes` + `dep-isolation-gate`
(a proxy failure is a named `PROXY_UNAVAILABLE`, only proxy error codes qualify, and no direct
request happens unless `fallback_direct` was explicit).
q5_empty_data: `test_second_response_wait_does_not_replay_the_first_answer` +
`pagination-gate` (an empty journal returns `WAIT_TIMEOUT`, never an old response or a fake
record; a missing/unknown status is not a match).
q6_hostile_user: `test_apply_time_dns_change_aborts_before_the_location_header` and
`test_apply_time_cross_origin_redirect_without_allowlist_aborts` + `ssrf-gate`
(a forged cross-origin redirect aborts before `fulfill`; a DNS rebinding after add is blocked at
apply time; the audit stores a bounded origin and a code, not the URL).
q7_prod: `prod-guard-gate` and `rate-limit-gate` GREEN (no dangerous flag was added; private
egress still requires the test-only config; a proxy failure never falls back silently).
q8_wrong: `test_route_regex_is_compiled_once_per_rule` and
`test_release_drops_session_rules_and_preserves_profile_rules` + `behavior-ssot-gate`
(the compile-once claim is asserted with a counter; release is idempotent and audited once).

## Three prompts

**Security — how to use this against the owner?** Register a redirect to `http://evil.test/`
whose DNS answers `169.254.169.254`, then navigate to it. `RouteTargetGuard` resolves every
address at add time and again in the interception callback, and an absolute target must be in
the operator allowlist, so the rule is refused before a `Location` header exists. A forged
selector that bypasses the store is still aborted at apply time; the audit row names the origin
label and `POLICY_BLOCKED`, never the metadata URL. The transport guard adds no new secret
surface: the `Retry-After` value is a transport observation and never enters audit.

**Reliability — how can it fall?** A permanent 429 now consumes up to the read budget and the
deadline; the dispatch count is bounded and the error carries `retry_after_ms`, so a caller can
back off. A proxy failure is fail-closed: the agent gets `PROXY_UNAVAILABLE` instead of a silent
direct request. A DNS outage during redirect validation fails closed (`dns_unresolved`), which
can block a previously valid cross-origin rule — the trade-off is explicit in ADR 0066b and the
operator can remove the rule. The wait cursor makes the second wait a timeout instead of a
stale success; callers reading history must pass `since_seq`.

**Maintenance — what breaks in six months?** A reader may assume `page_transport` settings are
passive. The docs now state the runtime table in `TRANSPORT.md` §4 and the egress rules in
`NETWORK.md` §3. The `TransportGuard` depends on `TransportService.policy_for`; if a second
policy source appears it must be plugged into that one method, not read directly by navigation.
The origin map is in-process; a future multi-process limiter must be a new owner (ADR 0066b
REVISIT-IF), not a second map next to this one.

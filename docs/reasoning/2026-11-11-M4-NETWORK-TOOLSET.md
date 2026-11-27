# REASONING — 2026-11-11 · M4 network toolset split

## CONTEXT
M4 was documented as one `page_network` group tool, with `page_read(mode="network")` proposed
as an alternative and later rejected in discussion. The project is a browser for an agent,
not a pentest platform. The M4 scope is records, filters, bodies-by-flag, HAR/NDJSON,
block/fulfill/redirect, WebSocket/SSE, proxy/mTLS/Basic auth, 429/robots, SSO allowlist and
redaction. Replay, raw HTTP, scope guard, identity matrix, findings and fuzz stay out; the
agent's terminal is the arbitrary HTTP client.

## INTENT
Give the network its own native `page_*` toolset without growing `core`, without making
`page_read` own a non-page resource, and without leaving `page_network` references that
contradict the implementation plan. Keep the documentation consistent with Mawyxx Prime V7.0
and with the already implemented M0–M3 surface (core 16, state 19).

## RULE
A01/§0.0 precedence; A22 deterministic gates (no attestation-as-gate); A26 evidence honesty;
A50 bounded surface; B09 ADR for a non-trivial decision; §3.1 standards mapping. Docs are the
SSOT until the M4 code lands; nothing is claimed as implemented.

## WHY
A record journal, a rule set, a stream and transport configuration have different
lifecycles and failure modes. One action union makes every schema larger, weakens error
precision and hides where permissions and limits belong. A separate toolset also keeps the
network out of every turn unless a run enables it, which is the same reason `state` is a
separate profile.

## FIT
The design cards define `ports/network.py` and the recorder/transport owners; implementation
must create them. The artifact jail, redaction owner, egress guard and transport policy
already exist as reusable building blocks. M4 adds four thin application owners and four MCP
route modules on top, not a second recorder. `page_wait_for` and the event ring read the same
recorder, closing ADR 0032's missing `request`/`response` signal without a second buffer.

## ALT
1. `page_read(mode="network")` — rejected: mixes DOM reads with the journal, grows the most
   used read tool, and gives network no separate permissions or tests.
2. Keep one `page_network` mega-tool — rejected: rules outlive a call, streams need cursors
   and drop accounting, and transport holds secret references; one union is too broad.
3. Four owners in a `network` profile — chosen: records, rules, streams and transport get
   precise schemas, limits and tests while keeping native `page_*` naming.
4. Separate proxy app or raw HTTP client — rejected: leaves the browser context, duplicates
   the agent's terminal and changes the product.

## CHOICE
`page_net` (list/get/summary/stats/clear/export), `page_route` (add/list/remove/clear),
`page_ws` (connections/frames/send/close) and `page_transport`
(status/set_proxy/clear_proxy/set_client_cert/set_basic_auth/clear_basic_auth). Counts become
core 16, state 19, network 23, capture 26, trace 27, scenario 29, full 30. `page_act` and
`page_invoke` return only `network_seq`. `page_network` is retired and mapped by action for
one compatibility window. ADR 0059 records the decision; `NETWORK.md`, `TRANSPORT.md`,
`TOOLSETS.md`, the roadmap and the architecture cards are updated together.

## VERIFY
`prime_check --only decision-log-gate` (ADR 0059 has six fields and four disposed options),
`--only reasoning-gate`, `--only adversarial-gate`, `--only standards-map-gate` and
`--only evidence-block`; then FULL `prime_check` and `--strict`. Existing oracles:
`test_toolset_filter_is_closed_and_hinted` for profile/count closure, `ssrf-gate` for egress,
`spec-parity-gate` for the implemented 19 tools, `websocket-lifecycle-gate` for stream bounds,
and `test_nested_secrets_are_masked` for redaction. Documentation-only change: no production
code is claimed.

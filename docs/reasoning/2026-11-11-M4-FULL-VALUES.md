# REASONING — 2026-11-11 · M4 agent-visible network values

## CONTEXT
The M4 network design returned `***` in place of `Authorization`, `Cookie`, OAuth/SAML
parameters, form passwords and token values, and excluded bodies/frame payloads by default.
The owner requires the agent to see the full HTTP request and response: headers, cookies,
tokens, bodies and WebSocket/SSE payloads, with no masking. The project is PRIME+, and
A16/A19/A40/SEC-001 forbid secret values in logs, audit, SQLite, evidence and operator chat.

## INTENT
Make the agent-visible network view truthful and complete without turning the durable
operator audit trail into a secret store. The agent must be able to answer "what cookie was
sent?", "which token leaked?", "what exactly did the server return?" from the tool result.

## RULE
A16 secure by design, A19 secrets, A40 secure continuum, SEC-001 no secret in logs/audit/
SQLite/evidence; §4.17 decision vs action (security trade-offs are decisions); B09 ADR for a
non-trivial trade-off; A42 bounds on bodies/payloads; A26 evidence honesty.

## WHY
A masked request cannot prove which credential went where. The project already returns cookie
values from `page_storage` in an explicit tool result, so masking only network records would
be inconsistent. Logs and evidence are a different artifact: they are durable, shared and
never the agent's request view, so they must stay value-free.

## FIT
The network recorder already holds the complete request/response; masking was a presentation
choice, not a storage limitation. Artifacts already have `0600` and retention. The event ring
stays metadata-only because `page_net` is the full-data surface; that is separation of
surfaces, not redaction. The extraction/form-field masking policy is unrelated and stays.

## ALT
1. Keep masking everywhere — rejected: the agent cannot inspect the real request; the network
   toolset loses its purpose.
2. Remove masking from logs/audit/evidence too — rejected: violates A16/A19/A40/SEC-001 and
   leaks secrets into durable operator artifacts.
3. Complete agent view, value-free logs/audit/evidence, `0600` local exports — chosen.
4. `include_secrets=true` default off — rejected: preserves the blind spot by default.

## CHOICE
ADR 0060: `page_net` returns complete headers and paged bodies; `page_ws` returns payloads by
default; HAR/NDJSON are complete, local-only and `0600`; `page_transport(status)` resolves
proxy/Basic-auth values but not private key material; logs/audit/trace/evidence stay
value-free. TDD-LOCK T-116/T-225/T-226/T-334 assert the complete view; T-061/T-393/T-394
still assert no value reaches logs/audit/DB/evidence.

## VERIFY
`prime_check --only decision-log-gate` (ADR 0060: six fields, four disposed options),
`--only reasoning-gate`, `--only adversarial-gate`, `--only tdd-lock-gate`,
`--only spec-parity-gate`; then FULL and `--strict`. Oracles:
`test_t132_secret_fill_never_reaches_audit_trace_or_disk` (logs stay clean),
`test_t394_trace_and_navigation_payload_are_clean` (operator artifacts stay clean),
`test_toolset_filter_is_closed_and_hinted` (surface counts), `path-escape-gate` (artifact jail),
`ssrf-gate` (egress). Design-only change: M4 tools are not claimed as implemented.

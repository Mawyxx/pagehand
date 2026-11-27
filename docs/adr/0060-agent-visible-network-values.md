# ADR 0060 — Agent-visible network data is complete; only logs stay value-free

## CONTEXT
The agent must inspect exactly what the browser sent and received: `Authorization`, `Cookie`,
OAuth/SAML parameters, form passwords, tokens, request/response bodies and WebSocket/SSE
payloads. The M4 draft masked those values in `page_net`, `page_ws` and HAR/NDJSON. That hides
the facts the agent is supposed to analyze and contradicts the project's existing contract:
`page_storage` already returns cookie values in an explicit tool result. At the same time
A16/A19/A40/SEC-001 forbid secret values in logs, audit, SQLite, evidence and operator chat
artifacts.

## OPTIONS
1. **Keep masking in all network output.** Rejected: the agent cannot verify which cookie was
   sent, which token leaked, or what the server returned; the request view is not truthful.
2. **Remove masking everywhere, including logs/audit/evidence.** Rejected: violates
   A16/A19/A40/SEC-001 and leaks secrets into durable operator artifacts.
3. **Agent-visible network data is complete; logs/audit/trace/evidence remain value-free;
   exports are local `0600` with retention (chosen).** The agent sees the real request; the
   operator audit trail never stores the values.
4. **Add `include_secrets=true`, default off.** Rejected: it preserves the same blind spot by
   default and forces a second call for every request the agent inspects.

## CHOICE
- `page_net(list|get)` returns complete headers. `get` returns the body by default, paged with
  `body_limit`/`body_offset` and honest `truncated`/`next_body_offset`; nothing is replaced
  with `***`.
- `page_net(export)` HAR/NDJSON includes complete headers and bodies by default, uses a
  dedicated writer that bypasses the extraction redactor, writes through the artifact path
  jail with `0600`, is bounded by `max_bytes`/`since_seq`, and never uploads.
- `page_ws(frames)` returns frame/SSE payloads by default, paged with
  `payload_limit`/`next_payload_offset`, and reports `dropped`/`truncated`.
- `page_transport(status)` returns resolved proxy and Basic-auth values; private key material
  stays a jailed file/`key_ref`, because it is configuration, not captured traffic.
- Logs, audit, trace and evidence remain value-free: ids, status, sizes and redacted URLs only.
- `page_extract`/form-field masking is a separate policy and is not changed by this ADR.

## REASON
The agent is the principal operating the browser. A masked request cannot answer "what cookie
was sent?" or "did the token leak into the URL?", which are the reasons the network toolset
exists. The project already exposes cookie values through `page_storage`; network records must
match that contract. Keeping logs/audit/evidence value-free preserves SEC-001 and prevents
durable leakage while giving the agent full visibility in the explicit tool result.

## TRADE-OFF
- Tool results now contain live secrets and enter the agent transcript. The agent must not
  copy them into reports, evidence or chat summaries.
- HAR/NDJSON files are sensitive; `0600`, local-only, retention and explicit delete are
  mandatory. A leaked export is a real incident.
- The audit trail cannot reconstruct secret values; incident response must use the tool
  result or a fresh capture.
- `body_limit`/`payload_limit` and `max_bytes` still bound large data. Truncation is explicit
  and paged, not masking.
- This is a deliberate deviation from a strict reading of A19 for agent-visible tool output.
  §4.17 makes security trade-offs a decision; the owner chose full visibility.

## REVISIT-IF
- The deployment becomes multi-tenant or the transcript is shared with untrusted parties;
  reintroduce a per-session `redact_network=true` policy under a new ADR.
- A regulator or customer requires masked exports by default; add a profile policy, never a
  hidden default.
- A tool result is persisted as evidence; redaction must return for that path while the live
  view stays complete.
- Private key material must be inspectable; split that into a separate, explicit
  `page_transport(action=export_key)` decision with its own controls.

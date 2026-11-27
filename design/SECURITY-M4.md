# SECURITY — M4 (network toolset)

**Tier:** PRIME+ · **Status:** IMPLEMENTED / verified 2026-11-26 · **Owner:** Builder +
Guardian of the M4 change set; final Verifier sign-off in `reports/m4.md`.
**Scope:** `page_net`, `page_route`, `page_ws`, `page_transport` and the one recorder they
share with events/waits/exports.
**Accepted security decisions:** ADR 0059 (four tools), ADR 0060 (agent-visible values
complete; logs/audit/trace/evidence value-free), ADR 0012 (rules bounded/audited, no JS/shell),
ADR 0021 (per-profile transport, read-only 429, robots opt-in), ADR 0032 (one recorder).
`SEC-001` is the standing value-free sink invariant; `SEC-038` in
`docs/THREAT-MODEL.md` is the agent-visible network value invariant. This file starts new ids
after `SEC-038` and cites the earlier ones by text.

---

## S00 — Axioms applied

| Axiom | M4 application |
|---|---|
| assume breach | page traffic, headers, bodies and frame payloads are attacker-controlled until shaped; a route regex is untrusted input |
| deny by default | no rule = `allow` (browser semantics) but the **tool** denies unknown actions/args; egress denies private/metadata; TLS verification is on; proxy failure is closed |
| least privilege | session partition, per-profile transport, per-scope rules, bounded tool surface (23 network tools, no HTTP client) |
| complete mediation | every call: toolset gate → schema → session/tab → bounds → resource id → command → sink |
| defense in depth | egress guard **and** browser policy; header denylist **and** origin scope; path jail **and** verified private protection (POSIX `0600` / Windows protected DACL); retention **and** explicit delete |
| fail closed | proxy down → `PROXY_UNAVAILABLE`; cert invalid → `TLS_CLIENT_CERT_INVALID`; unsupported auth → `HTTP_AUTH_UNSUPPORTED`; unknown ids → named errors |
| secure defaults | capture bounded, no upload, robots `false`, fallback_direct `false`, no masking of the agent view but value-free sinks |
| minimize surface/data | ring caps, body caps, frame caps, HAR caps, retention days; no replay/raw HTTP |
| separation of duties | recorder assigns ids; export writes files; transport holds config; no single owner both captures and redacts |
| verifiable security | each security AC maps to a test id with an observable oracle |
| privacy by design | network inventory + retention + delete for captured PII/secrets |

---

## S01 — Assets, data classes, trust boundaries

### Assets and classes

| Asset | Class | Where | Protection |
|---|---|---|---|
| request/response headers (Authorization, Cookie, Set-Cookie) | **secret** | recorder ring; tool result; HAR/NDJSON | complete to the agent (ADR 0060); verified private files (POSIX `0600` / Windows protected DACL); value-free sinks |
| request/response bodies (form passwords, tokens, PII) | **secret/PII** | ring; `body_ref` artifacts; exports | bounded capture; jailed artifact; verified private file (POSIX `0600` / Windows protected DACL); retention |
| WS/SSE frame payloads | **secret** | frame ring; `page_ws` result | bounded, paged, verified private file only if exported |
| proxy password / Basic password | **secret** | SecretStore / applied context; `status` | full in `status`; never in logs/audit/trace/evidence |
| client private key | **secret** | jailed file / `key_ref` | **never dereferenced** by `status` or any result |
| client cert / CA bundle | confidential | jailed `runtime/certs` | POSIX `0600` / Windows protected DACL, path jail |
| route rules (match, headers, body, redirect) | internal/confidential | per-scope rule set; audit metadata | bounded, audited, no JS/shell, no auth headers |
| network records metadata (ids, status, sizes, timing) | internal | ring; event ring; audit | value-free; redacted URLs in sinks |
| HAR/NDJSON exports | **secret (aggregate)** | `runtime/network/export`, `runtime/network/<session>` | POSIX `0600` / Windows protected DACL, jail, retention, local-only |
| runtime NDJSON | **secret (aggregate)** | `runtime/network/<session>/<tab>.ndjson` | POSIX `0600` / Windows protected DACL, line-atomic, retention |
| audit/log/trace/evidence | internal | process/DB/files | ids/status/sizes/redacted URL only; **no values** |
| politeness counters / metrics | internal | process | origin hash only; no URL/path/query |

### Trust boundaries

1. **MCP stdio client → tool router.** The local client is trusted to *call*, untrusted for
   *values*. Schema, allowlist, bounds and toolset gating run before any use case.
2. **Application → ports.** `NetworkRecorder`, `NetworkSink`, `TransportProvider`,
   `ArtifactStore`, `SecretStore` are contracts; adapters translate failures into named
   `PageHandError`, never decide `retryable`.
3. **Browser context → network.** The browser sends/consumes real credentials. Route rules
   can alter traffic, so they are an explicit, audited, bounded control plane.
4. **Recorder → sinks.** The result path is complete; the sink path is value-free. This is a
   one-way boundary, not a filter that can be toggled per call.
5. **Filesystem.** Export/body/NDJSON files are the highest-value artifacts on disk; the path
   jail and verified private protection (POSIX `0600` / Windows protected DACL) are mandatory, and retention is enforced.

---

## S02 — Default-secure 5Q and Threat Model 10Q

### 5Q (§0.5)

1. **Untrusted input?** YES — URLs, methods, headers, bodies, frames, route globs/regex,
   redirect targets, proxy/cert/auth fields.
2. **Principal / session / token?** YES — `session_id`/`tab_id`, cookies, Authorization,
   proxy and Basic credentials, client key refs.
3. **Resource id / multi-user / tenant?** `N/A(no multi-tenant)`. Resource ids
   (`request_id`, `connection_id`, `rule_id`) are resolved only inside `session_id`; a
   foreign/unknown id is a named not-found error, never a cross-session read.
4. **Client body / PATCH / privileged fields?** YES — route `mode/status/headers/body/to`,
   transport `server/username/password/bypass/cert/key_ref`, `page_ws(send)` payload.
5. **Secret / cookie / CI / HTML / path/upload?** YES — cookies, proxy/Basic secrets, client
   key, export/cert paths, HAR contents. No CI or served HTML in M4; export is a local file,
   not an upload.

Any YES → `trust_pipeline_map` + `secure_continuum_map` in this PR + G-auth/G-sec
(`ARCH-M4.md` §14/§15).

### 10Q (§4.1)

| # | Question | Answer / control | Test |
|---|---|---|---|
| 1 | What data is accepted? | filters, ids, rule objects, transport config, frame payloads — all schema+bounds checked | T-899, T-808, T-844, T-879 |
| 2 | Who can call? | the local MCP client (single principal); the toolset profile gates exposure; `network` profile = 23 tools | T-898 |
| 3 | Foreign ids? (IDOR) | `request_id`/`connection_id`/`rule_id` are session-scoped; unknown → not-found; no cross-session access | T-814, T-861, T-845 |
| 4 | Privileged fields? (mass-assign) | recorder owns `seq/request_id/frame_uid/intercepted/rule_id`; clients cannot set them; route headers denylist | T-833, T-838 |
| 5 | File paths? | export filename, body artifact, cert path, disk root — jail + resolve + verified private protection | T-828, T-873 |
| 6 | External URL? (SSRF) | navigation + redirect targeted by `EgressGuard` (resolve-then-check); redirect allowlist; no proxy PAC by default | T-848, T-895, T-881 |
| 7 | What if DB/Redis down? | no DB/Redis in M4; sink/disk failure is a named error and never a silent success; recorder degradation is reported | T-903, T-820 |
| 8 | What if 1 GB input / 0 bytes? | capture cap + artifact cap + honest `body_truncated`; empty journal is a valid empty answer | T-906, T-830 |
| 9 | Parallel call? | one session seq; one writer per scope/connection; snapshot reads; clear/list race is consistent | T-850, T-865, T-901, T-909 |
| 10 | Repeated call? | reads idempotent; clear idempotent; export never overwrites; send is one explicit frame per call | T-807, T-822, T-831, T-859 |

**STRIDE per trust boundary (compact):** Spoofing — exact-origin Basic auth, no profile
reuse (T-874); Tampering — rule/transport writes audited, TLS on (T-849, T-882);
Repudiation — every mutation has an audit row with `target_id` (T-824/T-849/T-864);
Information disclosure — full-value boundary + verified private files + retention (T-891…T-893); Denial of
service — caps/backpressure/drop accounting (T-858, T-904…T-906); Elevation — header denylist,
no JS/shell, egress guard (T-838, T-846, T-848, T-895).

---

## S03 — Identity and access

- **Single local principal.** There is no user/tenant claim in M4. `session_id` is the
  authorization partition: a resource id from another session is not found.
- **Toolset authorization.** `contract.TOOLSET_TOOLS` is the closed mapping; a network tool
  under `core`/`state` returns `TOOL_DISABLED{group:"network",hint}` before any use case
  (T-898). A retired `page_network` call is normalized by action for one compatibility
  window and is never registered as a tool (ADR 0059).
- **Transport authority.** `set_proxy`/`set_client_cert`/`set_basic_auth` mutate the browser
  context for the profile. They are the agent's explicit delegation, not an escalation:
  values are visible in `status` by ADR 0060, and every write is audited.
- **No global mutation.** No process-wide proxy/auth/cert setter exists; profile B cannot see
  profile A's credential (T-870, T-874).
- **Break-glass:** `egress_allow_private=true` is config-only (never a tool argument),
  audited, and for test/local; `proxy.fallback_direct=true` is explicit, warned and audited
  (T-872). Neither is a silent default.

---

## S04 — Secure code and invariants

Security invariants that must be true in code and in tests:

1. The agent-visible result path never calls `domain.redact.apply`.
2. Every sink path calls `redact.apply`; `SECRET*` values never appear in audit/log/trace/
   evidence (T-892).
3. No route rule can set `authorization`, `cookie` or `proxy-authorization`; redirect targets
   are `http|https` only and pass the egress/allowlist checks (T-838, T-846…T-848).
4. Basic auth is bound to `scheme://host[:port]`; no wildcard and no cross-origin send
   (T-874).
5. TLS verification is always on; there is no config or argument that disables it; client
   certs are jailed and invalid material fails closed (T-873, T-882).
6. Export/body/NDJSON writes resolve under the configured root, use verified private protection (POSIX `0600` / Windows protected DACL), never overwrite,
   and are line-atomic (T-825…T-828, T-903).
7. A proxy failure never becomes a direct request unless the explicit fallback is on
   (T-872).
8. Writes (act/invoke/ws send) are never auto-retried after dispatch; 429 retries reads only
   (T-876, T-877).
9. The recorder assigns ids; clients cannot inject `seq`/`request_id`/`intercepted`
   (T-833, T-899).
10. Bounds are applied at the boundary by the single owner (`domain.bounds`), not deep in
    logic (T-808, T-844, T-879).

**No shell, no eval, no page JS from rules.** `fulfill` bodies are bytes; globs/regex are
compiled by the bounded pattern owner; `redirect` is a URL, not a template. T-846 proves no
subprocess/eval and literal serving.

---

## S05 — Data, crypto, privacy, retention

- **TLS:** verification always on, TLS ≥ 1.2 (T-882); no `--ignore-certificate-errors`, no
  `curl -k`; standard library/engine only.
- **At rest:** exports and NDJSON are plaintext by design (the agent needs complete values);
  the control is verified private protection + path jail + retention + explicit delete, not encryption. This is a
  deliberate, documented residual risk (R6/R12 in `THREAT-MODEL.md`); the filesystem owner can
  read them.
- **PII inventory (network):** URLs/query strings, cookies, Authorization, form bodies,
  headers with emails/names, WS/SSE payloads. Each lives only in (a) the in-memory ring,
  (b) `body_ref`/export/NDJSON files, and (c) nowhere else. The audit/log/trace/evidence
  inventory contains ids/status/sizes/redacted URLs only.
- **Retention:** `network_retention_days` default 7, cap 30; applies to exports, `body_ref`
  artifacts and disk NDJSON; purge runs on session start and `stats`; a purge is audited
  (count/bytes, no values). `page_net(clear, disk=true)` deletes the segment; an export file is
  deleted by the artifact retention/delete path. There is no auto-upload and no remote copy.
- **Export portability:** local HAR/NDJSON is the export mechanism; none of it leaves the
  machine through PageHand.
- **Right to deletion:** the agent can clear records, delete export files via the artifact
  owner, and rely on retention. Deleting a profile does not resurrect network files (they are
  runtime files, not profile state); the runbook documents the directory.

---

## S06 — Supply chain and infrastructure

- No new runtime dependency is required for M4: HAR 1.2 and NDJSON are written with the
  standard library `json`; hashing uses `hashlib`.
- If a dependency is added, it is pinned in `pyproject.toml` + `requirements-check.txt` and
  passes `dependency-audit` / `pip-audit --no-deps`.
- No new network listener; M4 stays stdio MCP + local files. No Docker/IaC change.
- CI: no new secret; actions stay pinned by SHA (`ci-harden-gate`).

---

## S07 — Detection and response

- Audit rows for every mutating network action: `tool`, `action`, `session_id`,
  `target_id` (rule/connection/export), `count`, `bytes`, `result`, `duration_ms` — never a
  value or full URL.
- `page_net(stats)` exposes `recording="on|degraded|interrupted"`, `evicted`, `dropped`,
  `disk_bytes`, so a silent stall becomes visible (T-903).
- Egress decisions (`egress_allow`/`egress_block`) are audited at navigation and redirect.
- Incident path: a leaked export is a real incident (ADR 0060 trade-off). Response: delete
  the file, rotate the affected credential through the existing M3 secret owner, use the tool
  result/fresh capture for forensics (the audit trail intentionally cannot reconstruct
  values).
- A security regression adds a gate in the same PR (Bug→Gate, A22).

---

## S08 — Security testing and evidence

| Security AC | Statement | Oracle | Test |
|---|---|---|---|
| SEC-038 | Agent-visible network values are complete; no `***` substitution | exact secret appears in the result; `***` count 0 | T-891 |
| SEC-039 | Logs/audit/trace/evidence contain no captured value | 0 occurrences of the secret in every sink; result has it | T-892 |
| SEC-040 | Every export/body/NDJSON file is protected and verified (POSIX `0600`, Windows protected DACL), jailed, never overwritten | read-back facts (`FileSecurity.verified`) + resolved path + distinct paths | T-825, T-826, T-831 |
| SEC-041 | Export is local-only; zero outbound sockets | socket spy count 0 | T-894 |
| SEC-042 | A route rule cannot set auth/cookie headers | `ROUTE_HEADER_FORBIDDEN`; other-origin unchanged | T-838 |
| SEC-043 | A route rule cannot execute JS/shell | no process/eval; `javascript:`/`file:` → `POLICY_BLOCKED`; payload literal | T-846 |
| SEC-044 | A redirect cannot widen egress or escape the SSO allowlist | `POLICY_BLOCKED` / `ORIGIN_NOT_ALLOWED` before dispatch | T-847, T-848, T-895 |
| SEC-045 | Basic auth is exact-origin and per-profile | header absent on other origins; no cross-profile reuse | T-874 |
| SEC-046 | Client key material is never returned or logged | `key_ref` only; no key bytes in result/sinks | T-869, T-873 |
| SEC-047 | TLS verification cannot be disabled; TLS ≥ 1.2 | no bypass path; weak endpoint rejected | T-882 |
| SEC-048 | Proxy failure is fail-closed | `PROXY_UNAVAILABLE`, 0 direct requests unless explicit fallback | T-872 |
| SEC-049 | 429 retries reads only; a write is dispatched once | attempt count and POST count | T-876, T-877 |
| SEC-050 | Unknown/foreign network ids never leak another session | named not-found for each id type | T-814, T-861, T-845 |
| SEC-051 | The recorder owns ids; clients cannot forge seq/request_id/intercepted | injected fields rejected; record shape stays recorder-owned | T-833, T-899 |
| SEC-052 | A 1 GB body cannot exhaust memory or produce a false "complete" | capture cap + `body_truncated` + RSS ceiling | T-906 |
| SEC-053 | Frame overflow is explicit, never silent | `dropped` equals the discarded count | T-858, T-905 |
| SEC-054 | Prompt injection in a record/frame is inert | no tool call, no transport change | T-897 |
| SEC-055 | Network retention and deletion actually remove data | files gone; stats 0 bytes; audit metadata only | T-893 |
| SEC-056 | Politeness counters use bounded labels (no URL/token) | one label per origin hash in `status` | T-883 |
| SEC-057 | Network tools are gated by the toolset profile and counted honestly | `TOOL_DISABLED`, network=23, no false full=30 | T-898 |
| SEC-058 | No replay / raw HTTP / scope-guard surface exists | action/tool surface scan | T-896 |
| SEC-059 | SSE unavailability is reported, never fabricated | `capture="unavailable"`, no invented frames | T-867 |
| SEC-060 | Route/transport bounds are enforced before use | over-cap → `LIMIT_EXCEEDED`; no partial write | T-844, T-879 |

**Evidence fields:** `security_manifest`, `threat_model` (this file), `authz_matrix`
(session partition + toolset), `security_ac` (SEC-038…SEC-060), `secure_continuum`,
`trust_pipeline`, `standards` (OWASP A01/A02/A03/A09/A10, CWE 22/200/79/89/918/311/319/522,
ASVS V1/V2/V4/V5/V7/V8/V12, ISO 25010 Security/Reliability).

**Fuzz/DAST:** no new untrusted parser in M4, so no fuzz claim; filters reuse the M2 bounded
glob/regex owner, and HAR/NDJSON are typed-DTO serializers proved by round-trip.

---

## S09 — Governance and compliance

- **Owner:** Builder implements; Guardian runs PHASE 4.5 audit + adversarial §4.10; Verifier
  runs Two-Agent + FULL. Writer ≠ Verifier.
- **Risk register (M4):**
  - R5-1 transcript contains live secrets (accepted by ADR 0060; agent must not copy into
    reports/evidence);
  - R5-2 export files are plaintext (accepted; verified private protection / jail / retention);
  - R5-3 a route rule can change app behavior (explicit, audited, default allow);
  - R5-4 DNS rebinding residual (documented in `NETWORK.md` §10; no pinning claim);
  - R5-5 SSE capture depends on CDP (reported unavailable, never fabricated);
  - R5-6 proxy fallback and `egress_allow_private` are dangerous switches (config-only,
    audited).
- **Waivers:** none in M4. Any future waiver needs `{reason, owner, sunset}`; M4 has no
  `skipped_steps` for security gates.
- **Compliance mapping:** GDPR/CCPA relevance is local-only processing with explicit
  retention/deletion and no upload; PCI is `N/A(no card data surface)` — network capture may
  *observe* a PAN in traffic, but PageHand does not store or process payments; that residual
  is covered by the export/sink controls and the agent-policy warning in ADR 0060.
- **No new gate bloat:** reuse G-auth/G-sec/G-web/G-plat + A16/A19/A18/A41/A42/A61/A63.

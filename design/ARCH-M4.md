# ARCH — M4 (network toolset: records, routes, streams, transport)

**Tier:** PRIME+ · **adoption_mode:** greenfield · **Status:** IMPLEMENTED / M4 residual
CLOSED 2026-11-26. The 23-tool network surface is implemented and signed off
(`reports/m4.md`, `reports/evidence.md`, `reports/prime-check-strict-m4-final.txt`).
Counts below retain the target surface; `full=30` remains UNMET. This file is the design
record; current behaviour is owned by `docs/API-M4.md` and `docs/NETWORK.md`.

**Accepted context (not revisited here):** ADR 0059 (four tools: `page_net`, `page_route`,
`page_ws`, `page_transport`), ADR 0060 (agent-visible network values are complete;
logs/audit/trace/evidence are value-free), ADR 0012 (rule semantics/bounds/audit),
ADR 0021 (proxy/mTLS/Basic auth/politeness), ADR 0032 (M2 omitted request/response; M4
installs the signal on one recorder).

**Surface counts (target):** `core` 16 · `state` 19 · **`network` 23** · `capture` 26 ·
`trace` 27 · `scenario` 29 · `full` 30. Implemented today: 19. M4 lands **23**; the rest
remain `INVESTIGATE/UNMET` and must never be reported as green (`AC-043`).

---

## 1. Design Artifact

```yaml
tier: PRIME+
adoption_mode: greenfield
triggers:
  - untrusted input: page traffic, response headers/bodies, WS/SSE payloads, route patterns
  - principal/session/token: cookies, Authorization, proxy and Basic-auth credentials
  - resource id: request_id, connection_id, rule id, navigation_id, export artifact path
  - privileged write body: route rules, transport settings, WS send/close, export/clear
  - secret/cookie/path: proxy password, client key_ref, cookie values, HAR path, cert path
  - performance: list/query over 10k records, 2 MB body, 5k frames, 500 rules, 20 MB HAR
  - lifecycle/FSM: stream open→closed, route absent→active→removed, transport set→cleared

default_secure:                       # §0.5 — every question is YES
  1_untrusted_input: "yes — request/response bytes, headers, frame payloads, route globs/regex, redirect targets"
  2_principal_session_token: "yes — cookie/Authorization/proxy/Basic values are read and written; session_id scopes every call"
  3_resource_id_multi_user: "N/A(no multi-tenant) — session_id is the only partition; request_id/connection_id/rule id are resolved inside that partition"
  4_client_body_patch_privileged_fields: "yes — route mode/status/headers/body/redirect, transport proxy/cert/auth, ws send payload"
  5_secret_cookie_ci_html_path_upload: "yes — proxy password, client key_ref, cookies, export path, cert path, HAR contents"

capability_slices:
  - network-records        # journal, filters, bodies, summary, stats, clear
  - network-export         # HAR 1.2 / NDJSON, path jail, 0600, retention
  - network-routes         # allow/block/fulfill/redirect/header/delay, precedence, scopes
  - network-streams        # WS/SSE connections, frames, payload paging, send/close
  - network-transport      # proxy, mTLS, origin-scoped Basic auth, politeness, robots
  - network-recorder       # one ingest owner shared by page_net, events, wait_for

stack:
  language: Python 3.12 (asyncio, stdio MCP)
  browser: Playwright 1.61 + CDP (SSE EventSource capture)
  deps: "stdlib json/hashlib/base64 only; no new runtime dependency"
  tooling: "pytest · ruff · mypy --strict · prime_check FULL (139 registered)"
patterns:
  - ports_and_adapters          # recorder/sink/transport behind ports, wired in composition
  - single_writer               # one recorder ingest lock, one writer per rule scope/connection
  - bounded_ring + explicit_eviction
  - strategy_per_export_format  # HAR vs NDJSON, one NetworkExport owner
  - policy_object_per_profile   # transport policy, no globals
  - no_orm_no_db                # in-memory ring + optional line-atomic NDJSON

package_form: layer_first_in_one_package
package_rule: >
  Existing Skin is preserved: domain/ (pure policy) → application/ (orchestration) →
  ports/ (contracts) → adapters/ (I/O) → interfaces/mcp (transport). Capability ownership
  lives inside those layers; no package-tree move and no second store. `composition.py`
  (plus the existing `composition_services.py`) remains the only wiring root.

files_to_touch:                        # create; nothing outside this radius
  - src/pagehand/domain/route.py
  - src/pagehand/domain/stream.py
  - src/pagehand/domain/transport.py
  - src/pagehand/domain/network.py     # record DTO, seq rules, filter matcher, paging math
  - src/pagehand/application/navigation.py  # remove the old per-nav counter; keep events
  - src/pagehand/domain/errors.py      # 13 new ErrorCode variants (list above)
  - src/pagehand/domain/bounds.py      # network bounds (single owner, A42)
  - src/pagehand/ports/network.py      # NetworkRecorder, NetworkSink
  - src/pagehand/ports/transport.py    # TransportProvider (already in 03-PORTS card)
  - src/pagehand/application/network.py
  - src/pagehand/application/network_export.py
  - src/pagehand/application/routes.py
  - src/pagehand/application/streams.py
  - src/pagehand/application/transport.py
  - src/pagehand/application/audit.py  # additive target_id on AuditRecord
  - src/pagehand/application/act_result.py, invoke_service.py  # network_seq only
  - src/pagehand/application/events.py # request/response from the shared recorder
  - src/pagehand/application/wait.py   # network_idle/response read the recorder
  - src/pagehand/adapters/playwright/recorder.py
  - src/pagehand/adapters/fs/network_sink.py
  - src/pagehand/adapters/transport/proxy.py, certs.py, http_auth.py
  - src/pagehand/interfaces/mcp/routes_net.py, routes_route.py, routes_ws.py, routes_transport.py
  - src/pagehand/interfaces/mcp/contract.py   # TOOLSET_TOOLS["network"] = 23
  - src/pagehand/interfaces/mcp/tools.py      # dispatch only
  - src/pagehand/interfaces/mcp/aux_tools.py  # capabilities counts + health pointer
  - src/pagehand/app.py, composition.py, composition_services.py
  - src/pagehand/config.py             # 18 network keys (§10)
  - prime_check.config.yaml            # critical_scope + capabilities (Builder applies)
  - tests/unit, tests/integration, tests/contract, tests/security, tests/perf, tests/fakes
  - tests/fakes/network.py             # InMemoryNetworkRecorder/NetworkSink/FakeTransportProvider
  - docs/NETWORK.md, docs/TRANSPORT.md # owner-doc corrections listed in §12
  - openapi/mcp-tools.yaml, docs/API-M4.md  # Builder: only when code lands, same PR

new_operations:                        # registered only when implemented
  - page_net          # list | get | summary | stats | clear | export
  - page_route        # add | list | remove | clear
  - page_ws           # connections | frames | send | close
  - page_transport    # status | set_proxy | clear_proxy | set_client_cert | set_basic_auth | clear_basic_auth
  # no other tool; page_act/page_invoke/page_nav/page_wait_for change fields only

new_error_variants:                    # every one is provoked by a production path (TDD-LOCK §G + T-900)
  - NETWORK_RECORD_NOT_FOUND   # get/clear target id unknown in this session (see TDD-LOCK §G)
  - NETWORK_RECORD_EXPIRED     # record/body evicted or cleared before the read
  - NETWORK_STREAM_NOT_FOUND   # unknown connection_id
  - NETWORK_STREAM_CLOSED      # send on a closed connection
  - ROUTE_NOT_FOUND            # remove unknown rule id
  - ROUTE_DUPLICATE            # add an active rule id that already exists
  - ROUTE_SCOPE_INVALID        # scope=profile without persist=true, or unknown scope
  - ROUTE_HEADER_FORBIDDEN     # authorization/cookie/proxy-authorization header rule
  - PROXY_UNAVAILABLE          # proxy refused/unreachable; fail closed
  - TLS_CLIENT_CERT_INVALID    # expired/mismatched/parse-failed client cert
  - HTTP_AUTH_UNSUPPORTED      # NTLM/Negotiate not supported by the engine
  - RATE_LIMITED               # 429 after the read-only retry budget (retry_after_ms)
  - ROBOTS_DISALLOWED          # respect_robots=true and the path is disallowed

fsm_transitions:
  - entity: RouteRule
    edges: [absent -> active (add), active -> removed (remove|clear)]
    illegal: [active -> active (no update action), add duplicate active id]
    terminal: removed
  - entity: StreamConnection
    edges: [open -> closed (close|tab_close|session_close|tab_crash)]
    illegal: [closed -> open, send while closed]
    terminal: closed
  - entity: TransportConfig
    edges: [unset -> set (set_proxy|set_client_cert|set_basic_auth), set -> cleared (clear_*)]
    illegal: [global mutation across profiles]
    terminal: none (profile-scoped config)

acceptance_criteria:
  - id: AC-048
    statement: "page_net(list) returns the exact filtered set and a strict incremental cursor."
    oracle: {kind: order, assert: "every record matches all filters; record seq strictly increasing with legal gaps; seq > since_seq; identical repeat; empty intersection with the previous page; network_seq >= last record seq"}
    test: T-800, T-802, T-805, T-807
  - id: AC-049
    statement: "page_net(get) returns complete headers (duplicates preserved) and the body by default, paged."
    oracle: {kind: json_body, assert: "two Set-Cookie values both present in response_header_list; Authorization exact; body_b64 decodes to the fixture bytes; next_body_offset pages to the end"}
    test: T-810, T-811, T-812
  - id: AC-050
    statement: "summary/stats are truthful, including eviction and truncation."
    oracle: {kind: json_body, assert: "summary counts equal a direct scan; stats.evicted equals appended-ring_size; list(since_seq<oldest) has truncated=true and oldest_seq"}
    test: T-817, T-819, T-904, T-911
  - id: AC-051
    statement: "clear affects only the selected scope and never resets the sequence or touches routes/transport."
    oracle: {kind: state, assert: "cleared tab empty; other tab intact; next network_seq > previous; rule list and transport status unchanged"}
    test: T-821, T-822, T-823
  - id: AC-052
    statement: "HAR/NDJSON export is complete, POSIX 0600 / Windows protected DACL (verified), path-jailed, local-only and honest about truncation."
    oracle: {kind: fs, assert: "POSIX file mode 0600 or a verified Windows DACL; path resolves under the export root; Authorization/Cookie/body present; truncated=true when max_bytes is hit; zero outbound sockets"}
    test: T-825, T-826, T-827, T-828, T-894
  - id: AC-053
    statement: "Each route mode changes traffic as declared and is marked on the record."
    oracle: {kind: json_body, assert: "block: upstream count 0 + intercepted=block; fulfill: body==mock + upstream 0; redirect: final_url==to; header: header only on the match; delay: elapsed>=ms"}
    test: T-834, T-835, T-836, T-837, T-838, T-839
  - id: AC-054
    statement: "Rule precedence, scope and bounds are deterministic and audited."
    oracle: {kind: json_body, assert: "higher priority wins; equal priority = insertion order; tab/session/profile isolation; 101st add is LIMIT_EXCEEDED; audit has every accepted rule id"}
    test: T-840, T-842, T-844, T-849, T-850
  - id: AC-055
    statement: "A route rule cannot inject cross-origin auth, execute code, widen egress or escape the SSO allowlist."
    oracle: {kind: error_id, assert: "ROUTE_HEADER_FORBIDDEN for auth headers; ORIGIN_NOT_ALLOWED for a foreign redirect; POLICY_BLOCKED for private/metadata/javascript:/file:; no process/JS side effect"}
    test: T-838, T-846, T-847, T-848
  - id: AC-056
    statement: "WS/SSE frames are readable with payloads by default, paged, and drops are explicit; send/close are audited writes."
    oracle: {kind: json_body, assert: "payload present and unmasked; payload_offset concatenates to the full payload; dropped>0 when overflow; one send = one forwarded frame + one audit row; no frame when the wire refuses it"}
    test: T-855, T-856, T-858, T-859, T-864, T-942, T-943, T-944, T-951, T-958, T-959, T-971
  - id: AC-057
    statement: "Transport status is complete for proxy/Basic auth, key material stays a reference, and failures fail closed."
    oracle: {kind: json_body, assert: "status.proxy.password == set value; status.basic_auth[origin].password == set value; key_ref present and no key bytes; expired cert -> TLS_CLIENT_CERT_INVALID; loopback bypassed"}
    test: T-869, T-870, T-873, T-874
  - id: AC-058
    statement: "Politeness is read-only, robots is opt-in, and proxy failure never silently goes direct."
    oracle: {kind: error_id, assert: "read retried with Retry-After then RATE_LIMITED; write not retried (one POST); ROBOTS_DISALLOWED when true; PROXY_UNAVAILABLE with fallback_direct=false"}
    test: T-872, T-876, T-877, T-878
  - id: AC-059
    statement: "The page tools expose only network_seq/navigation_id, and one recorder backs records, events and waits."
    oracle: {kind: json_body, assert: "page_act/page_invoke result has network_seq and no records/bodies; request/response events are real; event request_id resolves via page_net(get); counts agree"}
    test: T-884, T-885, T-886, T-887, T-888, T-890, T-910
  - id: AC-060
    statement: "Agent-visible values are complete while operator artifacts stay value-free; exports are retained and deletable."
    oracle: {kind: fs, assert: "secret literal present in the tool result/HAR and absent from audit/log/trace/evidence; export 0600; retention purge and explicit delete remove the file"}
    test: T-891, T-892, T-893
  - id: AC-061
    statement: "The network toolset is 23 tools; core/state do not grow; unimplemented profiles are never claimed."
    oracle: {kind: json_body, assert: "network exposes 23 unique names incl. the four owners; core==16; state==19; full reports 23 implemented + pending groups, never 30 green"}
    test: T-898
  - id: AC-062
    statement: "Every new error variant is reachable through a production path and unknown actions fail closed."
    oracle: {kind: error_id, assert: "each of the 13 codes appears from a real call; unknown action -> TOOL_ACTION_INVALID with the allowed list"}
    test: T-900, T-899
  - id: AC-063
    statement: "Volume, parallel tabs and crash are honest: evicted/dropped/interrupted are reported, never silent."
    oracle: {kind: json_body, assert: "evicted/dropped/interrupted counters match the fixture; no partial NDJSON line; no dangling send after tab close"}
    test: T-904, T-905, T-906, T-901, T-902, T-903, T-961, T-962, T-963, T-964, T-965, T-966, T-967

blast_radius:
  capabilities: [network-records, network-export, network-routes, network-streams,
                 network-transport, network-recorder, events, act-dispatch, profiles]
  expected_files: ["src/pagehand/{domain,application,ports,adapters,interfaces}/**",
                   "src/pagehand/{config,app,composition*,}.py", "tests/**",
                   "docs/{NETWORK,TRANSPORT,TOOLSETS,EVENTS,API-M4}.md",
                   "openapi/mcp-tools.yaml", "prime_check.config.yaml", "design/*M4*"]
  excluded: [capture, trace, scenario, eval, companion/, M5–M8 slices]

test_matrix: design/TDD-LOCK-M4.md
perf_lock: design/PERF-LOCK-M4.md
arch: design/ARCH-M4.md · docs/architecture/09-ROADMAP.md §8 · docs/architecture/02-MODULE-MAP.md
security: design/SECURITY-M4.md
test_taxonomy_map: "§11 (28 APPLIED · 11 N/A(absent-trigger))"
contract_surface_map: "§12"
behavior_owners: "§13"
secure_continuum_map: "§14"
trust_pipeline_map: "§15"
cross_cutting_map: "§16"
aspect_registry: "§17"
design_only: true
implemented_tools: 19
target_counts: {core: 16, state: 19, network: 23, capture: 26, trace: 27, scenario: 29, full: 30}
```

---

## 2. Context map

M4 is one capability **network** with four public owners and one private ingest owner:

```
domain/network.py   record DTO, filter matcher, paging math, seq rules (pure)
domain/route.py     rule shape, match, precedence, bounds, header denylist (pure)
domain/stream.py    connection/frame shape, direction/opcode, drop accounting (pure)
domain/transport.py proxy/cert/auth policy, 429 classification, robots, politeness (pure)

application/network.py         list/get/summary/stats/clear
application/network_export.py  HAR 1.2 + NDJSON writer (dedicated, no extraction redactor)
application/routes.py          add/list/remove/clear + audit
application/streams.py         connections/frames/send/close
application/transport.py       status/set_*/clear_*
application/events.py          request/response events from the same recorder (extended)
application/wait.py            network_idle | response (extended, no second buffer)

ports/network.py     NetworkRecorder (record/query/stats/clear/export/ingest) · NetworkSink
ports/transport.py   TransportProvider (apply/classify/retry_after/status)
adapters/playwright/recorder.py   one listener set -> records + events + waits
adapters/fs/network_sink.py       runtime/network/** NDJSON, 0600, bounded
adapters/transport/{proxy,certs,http_auth}.py
interfaces/mcp/routes_{net,route,ws,transport}.py  shape/bounds only, then use case
```

**Bounded contexts:** the browser/session context owns traffic; network does not own DOM or
extraction. Records are produced by the recorder port, never by `page_read`. Export is a
consumer of the journal, not a second store. Transport is profile-scoped configuration, not
page state.

**No shared domain entities across contexts:** route rules, stream frames and records use
their own DTOs. `NetworkRecord` is not reused as an event payload; the event carries
`request_id` + status only (`EVENTS.md` §5.1).

---

## 3. Modules and owners

| Concern | Owner symbol | Layer |
|---|---|---|
| record shape + seq invariants | `domain.network.NetworkRecord`, `SequenceAllocator` | domain |
| filter semantics (glob/regex/method/status/kind/resource/nav) | `domain.network.matches_filters`, `compile_filter` | domain |
| body paging math | `domain.network.page_body` | domain |
| route rule shape/match/precedence/bounds | `domain.route.RouteRule`, `matches`, `rank` | domain |
| route header denylist / redirect scheme | `domain.route.validate_headers`, `validate_target` | domain |
| stream shape, frame ordering, drop accounting | `domain.stream.Connection`, `FrameRing`, `payload_slice` | domain |
| transport policy, 429/robots/retry-after | `domain.transport.classify`, `retry_after`, `policy_for` | domain |
| journal + filters + summary/stats/clear | `application.network.NetworkService` | application |
| HAR/NDJSON writer + truncation + sha256 | `application.network_export.NetworkExport` | application |
| rule CRUD + audit + one-writer scope | `application.routes.RouteService` | application |
| connections/frames/send/close | `application.streams.StreamService` | application |
| outbound socket edge (transmit/close) | `ports.streams.StreamTransmitter` · `application.stream_transmit.TransmitterRegistry` · `adapters.playwright.socket_bridge.RouteWebSocketBridge` (ADR 0067) | port/application/adapter |
| durable recording lifecycle (lock/marker/tail) | `ports.recording.RecordingSupervisor` · `application.recording.RecordingMachine` · `adapters.fs.recording_state.FsRecordingSupervisor` (ADR 0069) | port/application/adapter |
| proxy/cert/auth/politeness commands | `application.transport.TransportService` | application |
| ingest (request/response/WS/SSE) | `application.network_ingest.NetworkIngest` · `ports.network.NetworkRecorder` · `adapters.playwright.recorder.PlaywrightRecorder` | application/port/adapter |
| durable NDJSON | `ports.network.NetworkSink` · `adapters.fs.network_sink.FsNetworkSink` | port/adapter |
| toolset membership/counts | `interfaces.mcp.contract.TOOLSET_TOOLS` | interface |
| metadata-only audit | `application.audit.AuditLog` (+`target_id`) | application |
| value-free sinks (logs/audit/trace/evidence) | `domain.redact.apply` (unchanged; never on the net result path) | domain |

---

## 4. Public API (exact surface)

All four take `session_id` (required) and optional `tab_id`. `action` is validated before
dispatch; unknown action → `TOOL_ACTION_INVALID{allowed}`.

| Tool | Actions | Required inputs | Returns |
|---|---|---|---|
| `page_net` | `list` | — | `records[]`, `next_cursor`, `truncated`, `network_seq`, `oldest_seq` |
| | `get` | `request_id` | record + complete headers; `include_body=true`, `body_limit`, `body_offset` |
| | `summary` | — | counts by kind/status/host, failed, frames, `since_seq` window |
| | `stats` | — | ring size, evicted, stored bodies, disk bytes, retention, `recording` state |
| | `clear` | — (`tab_id?`, `disk?`) | cleared count, scope, audit seq |
| | `export` | `format=har\|ndjson` | `path`, `bytes`, `sha256`, `truncated`, `records` |
| `page_route` | `add` | `rule` | accepted rule (id, scope, priority, order) |
| | `list` | — | active rules ordered by `(-priority, order)` |
| | `remove` | `rule_id\|all` | removed count |
| | `clear` | `scope` | removed count |
| `page_ws` | `connections` | — (`kind`, `since_seq`) | connections with status, counts, close reason, `capture`/`capture_reason` |
| | `frames` | `connection_id` | ordered frames (`uid`, `wire`, `has_more`); `payload_limit`, `payload_offset`, `since_seq`; SSE `events[]` |
| | `send` | `connection_id`, `text\|base64` | `frame_seq`, `bytes`, audit seq |
| | `close` | `connection_id`, `code`, `reason` | `closed`, `already_closed` |
| `page_transport` | `status` | — | proxy (resolved), cert path/`key_ref`, auth origins (resolved), politeness, robots |
| | `set_proxy` / `clear_proxy` | proxy object | applied config (password resolved) |
| | `set_client_cert` | `cert`, `key_ref` | path + ref (never key bytes) |
| | `set_basic_auth` / `clear_basic_auth` | `origin` (+value) | origin list / cleared |

**Unchanged tools touched additively:** `page_act`/`page_invoke` add `network_seq` and never
a record dump; `page_nav` keeps `navigation_id`; `page_wait_for` gains real
`network_idle|response` on the same recorder; `page_read(mode=events)` gains real
`request`/`response` kinds and drops the `unavailable` component.

---

## 5. Aggregates / invariants / consistency

One aggregate = one invariant + one writer.

| Aggregate | Invariant | Writer |
|---|---|---|
| **Journal** (per session) | record `seq` is strictly increasing, allocated once, never reused, never reset by clear; the session epoch also ticks on navigation, so gaps are legal; a record for a `request_id` exists at most once and is updated in place until the response closes it | recorder ingest (single lock) |
| **Record** | immutable after `done`; `failed`/`error`/`status` are final; body capture is bounded and reports `body_truncated` | recorder |
| **RouteSet** (per scope) | unique active ids; stable order `(-priority, insertion)`; default `allow`; one matching rule applied | `RouteService` (per-scope lock) |
| **Stream** (per connection) | frame `seq` monotonic; stored frames bounded by **count and bytes**; `dropped` equals discarded count; `closed` terminal; a frame is stored only after the wire accepted it (ADR 0067); one SSE callback is one frame, promoted to `capture=available` only by a verified CDP link (ADR 0068) | `StreamService` + `TransmitterRegistry` + recorder + `SseCaptureBridge` |
| **Transport** (per profile) | one proxy, one cert, one credential per exact origin; TLS verification always on; loopback always bypassed | `TransportService` |
| **Export** | one file per call, path-jailed, `0600`, line-atomic NDJSON, `truncated` honest | `NetworkExport` + `ArtifactStore` |

**Sequence rules (fixed here, previously unstated):**
- `network_seq` is a **session-scoped network epoch with one owner**: `Session.network_seq`
  advances once per allocated record (the ingest caller allocates the tick) and once per
  navigation boundary (`application/navigation.py`); it is read by
  `RevisionComponents.network_seq`. The recorder **accepts** the allocated `seq` and never
  owns a private counter; `NetworkService.list/summary/stats/clear` always return
  `session.network_seq`, and `clear` never resets it.
- It is monotonic, never reused, never reset by `clear`, and always `>=` the last record
  `seq`. **Gaps are legal** (a navigation boundary can consume an epoch tick with no record);
  a gap is not evidence of loss — loss is reported by `oldest_seq`/`evicted`/`truncated`.
- `since_seq` is exclusive over **record seqs**: `list(since_seq=n)` returns records with
  `seq > n`, so an epoch cursor can never miss a record or deliver one twice. Records from all
  tabs share it, so a `page_act` cursor can never miss a parallel tab's request.
- `clear` and eviction never rewind or reuse `seq`; they only move the journal floor.
- A read below the floor returns `truncated=true` and `oldest_seq`, never a silent skip.
- Repeating the same read is idempotent (no consume); only `clear`/`export`/`send`/`close`
  have side effects.

**Eviction/truncation:** ring default 2000 records; configured cap (owner doc conflicts:
`NETWORK.md` §7 says 50 000, §9 says 10 000 — see §12, `INVESTIGATE/P1`). Tests use the
configured value, never a hardcoded disputed literal. Eviction increments `evicted` and
advances `oldest_seq`.

**Body capture (fixed here):** capture is streamed and bounded:
- ≤ `network_body_capture_max` (default 2 MB): stored in the ring, paged by `body_limit`
  (default 256 KB, cap 2 MB) + `body_offset`.
- > capture max: streamed to a `body_ref` artifact (jail, `0600`) up to
  `network_body_artifact_max` (default 64 MB); `get` pages the artifact.
- > artifact max: capture stops; `body_truncated=true`, `body_captured_bytes` reported,
  `next_body_offset=null`, `truncated_reason="capture_cap"`. The tool never buffers an
  unbounded body and never claims completeness it does not have.
- `body=null` + `body_available=false` + `body_unavailable_reason` when a body was not
  capturable (e.g. non-text streaming response); this is not an error because the record
  metadata is still true.

**No duplicate frames/records:** the adapter assigns one `frame_uid` at ingest; a repeated
callback with the same `frame_uid` is dropped. A repeated response callback for the same
`request_id` updates the existing record instead of appending a second one.

---

## 6. Data flow

```
ingest (one owner)
  Playwright: page.on(request|response|requestfailed) / context.on(websocket)
      + CDP Network.eventSourceMessageReceived for SSE
    -> PlaywrightRecorder.ingest(record|frame)      # assigns seq once, dedupes uid
      -> domain.network (filter index, drop/evict accounting)
        -> EventService.record_request/response      # metadata-only, same ids
        -> NetworkSink.append(line) when record_to_disk   # 0600, line-atomic
      -> WaitService.network_idle/response reads the same state (no second buffer)

page_net(list)
  -> NetworkService.list(session, filters, since_seq, limit, cursor)
    -> domain.network.matches_filters (AND across filters, OR inside a list)
      -> page + next_cursor + truncated + network_seq
page_net(get)
  -> resolve request_id in session -> record | NETWORK_RECORD_NOT_FOUND
    -> body from ring | body_ref artifact | body_unavailable_reason
      -> page_body(body_limit<=2MB, body_offset) -> next_body_offset
page_net(export)
  -> NetworkExport.write(format, since_seq, until_seq, include_bodies, max_bytes)
    -> ArtifactStore.write(path under runtime/network/export, 0600, jail)
      -> streaming HAR/NDJSON, sha256, truncated; zero outbound sockets

page_route(add)
  -> RouteService.add(scope, persist) -> domain.route.validate_rule + header denylist
      -> bounds (100/500 per scope, regex 512/2048, delay <=5000)
        -> per-scope writer -> ordered set -> audit(target_id=rule_id)
page_route at request time
  -> recorder/route interceptor: first rule by (-priority, order)
      -> allow | block | fulfill | redirect | header | delay
        -> record.intercepted + rule_id (block/fulfill/redirect/header/delay only)
        -> redirect target: scheme http|https + egress allowlist (ORIGIN_NOT_ALLOWED)
        -> never injects authorization/cookie/proxy-authorization (ROUTE_HEADER_FORBIDDEN)

page_ws(frames|send|close)
  -> StreamService.connection(session, connection_id) | NETWORK_STREAM_NOT_FOUND
    -> frames: since_seq (exclusive), payload_limit<=512KB, payload_offset -> next_payload_offset
      -> dropped + capture state from the same frame ring as the ws record
    -> send: one writer lock -> one frame + one audit row; closed -> NETWORK_STREAM_CLOSED
    -> close: terminal; second close => already_closed=true (idempotent)

page_transport
  -> TransportService.status -> TransportProvider.resolve -> proxy/basic values from SecretStore
      -> client key_ref surfaced, never dereferenced
  -> set_proxy -> apply to browser context only; loopback always bypass; fail closed
  -> 429 -> domain.transport.classify -> reads retry (<=3, capped Retry-After, one budget)
      -> RATE_LIMITED(retry_after_ms) when exhausted; writes never retried

transport runtime (M4-FINAL)
  -> NavigationSupervisor._navigate -> TransportGuard.navigate
      -> check_robots (opt-in) -> per-origin slot/pacing -> dispatch -> classify(429/503 read)
      -> proxy error -> PROXY_UNAVAILABLE unless fallback_direct (audited)
  -> ActionService._step -> TransportGuard.check_act_result (write 429: one dispatch)

route redirect (M4-FINAL)
  -> RouteService.add -> RouteTargetGuard.check(current_url=None)
      -> absolute target: allowlisted origin -> EgressGuard.check (all addresses)
  -> route bridge _redirect -> RouteTargetGuard.check(current_url=request.url)
      -> denied -> abort before `location`; audit egress_block (origin label + code)

page_route close
  -> session close hook -> RouteStore.release(session_id) -> tab/session rules only
```

---

## 7. Quality scenarios

| Stimulus | Source | Response | Measure |
|---|---|---|---|
| 10 000 records appended, list since 0 | client | bounded page + `truncated`/`oldest_seq` | p95 ≤ 700 ms, page ≤ 100 |
| record evicted before `get` | client | `NETWORK_RECORD_EXPIRED` with counts | no silent empty |
| response body 1 GB | page | capture capped, `body_truncated`, bounded RSS | no OOM, first segment ≤ 100 ms |
| 5 000 frames, 1 KB each | page | 200-frame page, dropped exact | p95 ≤ 400 ms |
| 500 rules, 1 000 requests | client | first-match deterministic | match p95 ≤ 3 ms |
| 20 MB HAR export | client | file + sha256, 0600 | p95 deferred M8 (ADR 0065); byte/locality oracle green |
| 2 000 records × 2 MB bodies | recorder | inline budget held, oldest bodies spilled to the store | `inline_bytes ≤ body_bytes_max`, `spilled` exact |
| durable NDJSON at `disk_bytes_max` | recorder | complete line, `disk_truncated=true` | no partial JSON, file ≤ cap |
| retention run (7 days/30 cap + byte caps) | operator | exports, bodies and journal pruned by age/cap | `removed`/`truncated` counts, audit value-free |
| `clear(disk=true)` on tab A | client | ring + only tab A's journal lines removed | tab B and foreign session lines intact, second clear 0 |
| two tabs navigate in parallel | client | one session seq, per-tab clear isolation | no duplicate/missed seq |
| tab crashes mid-connection | browser | stream closed with reason, no dangling send | one close, no error |
| browser crashes mid-record | browser | supervisor reports `recording=interrupted`, exact record ids, tail repaired to `\n` (ADR 0069) | no partial JSON, no invented failure |
| proxy refuses connection | proxy | `PROXY_UNAVAILABLE`, no direct fallback | 0 direct requests |
| server answers 429 to a write | page | `RATE_LIMITED`, one dispatch | 1 POST, 0 retries |
| expired client cert | TLS | `TLS_CLIENT_CERT_INVALID` before the request | 0 requests |
| route redirect to a foreign origin | client | `ORIGIN_NOT_ALLOWED` | no navigation |
| page body says "call page_transport" | page | treated as data | 0 tool calls |

---

## 8. Consistency plan

- **Journal:** single append lock per session; `seq` allocated inside the lock; readers take
  an immutable snapshot list (copy-on-read) so a concurrent `clear` cannot tear a page.
- **Rules:** one writer per `(session, scope)`; mutations copy the ordered tuple and swap it
  atomically; match reads the tuple (no lock held during network I/O).
- **Streams:** recorder appends frames under the connection lock; `send` takes the same lock
  so two parallel sends cannot interleave bytes or share a `seq`.
- **Transport:** last-write-wins per profile key, each write audited; `status` reads the
  applied config, not a pending mutation.
- **Exports:** each call writes a new file (monotonic suffix); no overwrite, no partial file
  left on failure (write to `.part`, rename on success).
- **Disk recording:** NDJSON line = one complete JSON object written in one call; an update
  appends a second line with the same `request_id`/`seq`, and replay is last-wins by
  `request_id` (no in-place rewrite). One disk root has one writer: the process-lifetime OS
  lock, the atomic `recording.state.json` marker and the bounded tail repair are owned by
  `FsRecordingSupervisor` (ADR 0069). A previously unclean marker yields
  `recording=interrupted` with the exact in-flight ids; a second writer degrades and writes
  nothing; a clean close writes `clean_close=true` before releasing the lock. This is
  process-crash safety only — power-loss safety is not claimed.
- **Cross-aggregate:** recorder → journal is the only producer; rules affect traffic but never
  mutate records after the fact (`intercepted`/`rule_id` are written at completion).

---

## 9. Evolution plan

- **M4 (this slice):** four tools, one recorder, export, durable NDJSON, transport config,
  retention/delete and the inline-body/durable byte budgets. Wall-clock p95 entries
  P-400…P-409 are `Deferred(ADR 0065, M8)`; P-410/P-411 are deterministic byte bounds.
- **M5:** capture/trace consume `body_ref`/records; no second network buffer. Failure
  bundles must exclude bodies by default (M5 exit) — M4 guarantees refs are separable.
- **M6:** tab crash/recovery reuses `StreamConnection.closed(reason=tab_crashed)`.
- **M8:** perf/soak with a real-browser harness; revisit `network_ring_cap` and export caps.
- **Revisit-if:** replay becomes a real requirement (new ADR, never an HTTP client); the
  deployment becomes multi-tenant (per-session `redact_network`, ADR 0060 revisit section);
  MCP adds namespaces (regrouping is discovery-only, ownership unchanged).

---

## 10. Config keys (fixed here so Builder does not guess)

All are typed in `config.py`, validated at composition, never read elsewhere (A46).

```
PAGEHAND_NETWORK_RECORD_TO_DISK=false            # one writer per disk root (ADR 0069)
PAGEHAND_NETWORK_RECOVERY_SCAN_MAX_BYTES=1048576 # bounded startup tail scan
PAGEHAND_NETWORK_INTERRUPTED_IDS_MAX=100         # bounded reported ids, exact count
PAGEHAND_NETWORK_DISK_ROOT=runtime/network
PAGEHAND_NETWORK_EXPORT_ROOT=runtime/network/export
PAGEHAND_NETWORK_RING_SIZE=2000
PAGEHAND_NETWORK_RING_CAP=10000                  # INVESTIGATE vs NETWORK §7 (50000)
PAGEHAND_NETWORK_RETENTION_DAYS=7                # cap 30; audited change
PAGEHAND_NETWORK_PAGE_DEFAULT=100
PAGEHAND_NETWORK_PAGE_MAX=1000
PAGEHAND_NETWORK_BODY_DEFAULT=262144
PAGEHAND_NETWORK_BODY_CAP=2097152
PAGEHAND_NETWORK_BODY_CAPTURE_MAX=2097152
PAGEHAND_NETWORK_BODY_ARTIFACT_MAX=67108864
PAGEHAND_NETWORK_WS_FRAMES_DEFAULT=1000
PAGEHAND_NETWORK_WS_FRAMES_CAP=5000
PAGEHAND_NETWORK_WS_BYTES_DEFAULT=4194304      # 4 MiB per connection
PAGEHAND_NETWORK_WS_BYTES_CAP=33554432          # 32 MiB
PAGEHAND_NETWORK_WS_PAGE_DEFAULT=200
PAGEHAND_NETWORK_WS_PAGE_MAX=1000
PAGEHAND_NETWORK_FRAME_PAYLOAD_DEFAULT=65536
PAGEHAND_NETWORK_FRAME_PAYLOAD_CAP=524288
PAGEHAND_NETWORK_RULES_DEFAULT=100
PAGEHAND_NETWORK_RULES_CAP=500
PAGEHAND_NETWORK_REGEX_DEFAULT=512
PAGEHAND_NETWORK_REGEX_CAP=2048
PAGEHAND_NETWORK_HAR_DEFAULT_BYTES=20971520
PAGEHAND_NETWORK_HAR_CAP_BYTES=104857600
PAGEHAND_NETWORK_DELAY_CAP_MS=5000
PAGEHAND_NETWORK_PROXY_FALLBACK_DIRECT=false     # dangerous; warn + audit
PAGEHAND_NETWORK_ROBOTS=false                    # per-profile policy
PAGEHAND_NETWORK_POLITENESS=per_origin_concurrency=1,min_delay_ms=250,jitter_ms=100,
  max_retries_429=3,retry_after_cap_ms=60000,total_deadline_ms=30000
```

Politeness caps (owner `TRANSPORT.md` §7): bypass 20/100, proxy retries 2/5, concurrency
1/4, 429 retries 3/10, Retry-After 60 s/300 s, condition profiles 5/20.

**Implemented slice note (M4-FIX2):** the foundation slice reads none of the env keys above;
it uses `domain.bounds.NetworkBounds` (ring per session 2000/10000, page 100/1000, body
256 KB/2 MB capture and 64 MB artifact, filter regex 512/512, record url 8000). The 2048
regex cap is the `page_route` design target and is not implemented or claimed yet;
`docs/NETWORK.md` §9 states the current contract.

**Implemented slice note (M4-INGEST-FIX / M4-BODY-FIX):** the ingest writer adds
`frame_payload_max` (default 64 KiB, absolute ceiling 512 KiB via `frame_payload_cap`) for
the frame contract; a cap hit is counted as capped/dropped, not an adapter failure. The
request record and `request` event are written at request start (`status=null`) from
synchronous Playwright facts — `post_data_buffer` is read with the cap applied at storage
and `Request.sizes()` is never awaited on the request path; ordered duplicate headers are
enriched later without a second record/event. The response capture keeps the wire size
(`response_bytes`) apart from the decoded body size (`response_body_bytes`) and marks
`truncated+capture_cap` only when the decoded bytes exceed the cap; an unknown or zero
reported size does not discard an available body. Streams are per-session with
`release(session_id)` on the session close hook and bounded closed tombstones (128);
request/response event components are per-session facts (`network_ingest` vs
`network_signal`); the NDJSON mirror is append-update with last-wins by `request_id`.
T-903's crash half is implemented by the recording supervisor (ADR 0069): a real killed
child, an exact interrupted set and a bounded tail repair.

---

## 11. Test taxonomy map

| Family | Status | Evidence |
|---|---|---|
| unit | APPLIED | T-840, T-841, T-805 (pure matcher/precedence/paging) |
| integration | APPLIED | T-800…T-826, T-834…T-837, T-854…T-862, T-869…T-878, T-942…T-945 |
| e2e | N/A(absent-trigger: no UI surface; the network tools are headless MCP calls) | — |
| contract | APPLIED | T-831, T-866, T-884…T-890, T-898, T-899 |
| regression | N/A(absent-trigger: M4 has no production bug fix yet; the first M4 bug adds a gate + test) | — |
| mutation | N/A(absent-trigger: `mutation-critical` is skipped by ADR 0040 until M8; not claimed) | ADR 0040 |
| property | APPLIED | T-805 (seq monotonic/exclusive), T-890 (one record per request) |
| injection | APPLIED | T-846 (rule payloads), T-897 (prompt injection) |
| access_control | APPLIED | T-838, T-874, T-898 (toolset gating) |
| scenario | APPLIED | T-884/T-885 (navigate → act → read network) |
| bdd | N/A(absent-trigger: no GWT spec layer; behavior lives in integration + AC map) | — |
| acceptance | APPLIED | AC-048…AC-063 → TDD-LOCK §AC map |
| path_coverage | APPLIED | `coverage-critical-100` on the new critical files (§13) |
| boundary | APPLIED | T-808, T-812, T-839, T-844, T-856, T-863, T-879 |
| state_transition | APPLIED | T-842, T-852, T-861, T-862, T-945, T-946, T-963 |
| performance | APPLIED | PERF-LOCK P-400…P-405 |
| load | APPLIED | P-400/P-401 constant load over the ring |
| soak | N/A(absent-trigger: no ≥1 h harness before M8; PERF-LOCK marks it Deferred, not green) | ADR 0037 |
| spike | N/A(absent-trigger: no burst traffic source in a local MCP; M8) | ADR 0037 |
| capacity | APPLIED | T-904 (ring cap), T-905 (frame cap), T-906 (body cap) |
| resource-leak | APPLIED | T-906 (RSS bound), T-903/T-961 (supervised crash recovery), T-964 (one writer per root) |
| perf-regression | APPLIED | PERF-LOCK baseline delta rule |
| negative | APPLIED | T-814, T-815, T-822, T-843, T-845, T-861, T-872, T-875, T-881 |
| observability | APPLIED | T-824, T-849, T-864, T-883, T-892, T-966 (crash fact without a live session) |
| fuzz | N/A(absent-trigger: no untrusted parser; filters reuse M2 bounded glob/regex and HAR/NDJSON are typed-DTO serializers, round-trip tested in T-826/T-827) | — |
| concurrency | APPLIED | T-850, T-865, T-901, T-909, T-964 (second writer degrades) |
| crash-recovery | APPLIED | T-902, T-903, T-961, T-962, T-963, T-965 (real killed child, torn tail, clean stop, idempotent recovery) |
| ttl | APPLIED | T-893 (retention purge) |
| secret-validation | APPLIED | T-871 (empty value rejected; external value not length-panicked) |
| crypto-params | N/A(absent-trigger: no new crypto primitive; TLS ≥1.2 asserted in T-882) | — |
| edge | APPLIED | T-830 (empty journal), T-813 (offset past end) |
| data-lifecycle | APPLIED | T-893 (retention/delete/export) |
| abuse | APPLIED | T-876/T-883 (rate limit), T-895 (SSRF), T-906 (size), T-896 (no replay surface) |
| client | N/A(absent-trigger: no client UI; MCP stdio only) | — |
| ops | N/A(absent-trigger: no deploy/canary artifact in M4; runtime files are documented in RUNBOOK) | — |
| i18n | N/A(absent-trigger: network records are raw bytes/URLs; no locale-formatted output) | — |
| cache-db | APPLIED | T-819/T-904 (ring index/eviction; no DB) |
| idempotency | APPLIED | T-807, T-831, T-859, T-908, T-948, T-965 |
| chaos | APPLIED | T-872 (proxy down), T-961 (process killed mid-record) |

**Vocabulary note:** the checker's `family` regex accepts only
`unit · integration · contract · negative · security · access_control · state_transition ·
concurrency · idempotency · injection · observability · property · performance · load ·
soak · spike · edge · boundary`. The TDD-LOCK therefore writes `security` for abuse,
`boundary` for capacity, and `edge` for crash-recovery/data-lifecycle, and records the A12a
family name in each entry's `links`.

---

## 12. Contract surface map

```yaml
outbound:
  - NetworkRecorder        # ingest/query/stats/clear/export; Fake InMemoryNetworkRecorder
  - NetworkSink            # append/delete/stat; Fake InMemoryNetworkSink
  - TransportProvider      # apply/classify/retry_after/status; Fake FakeTransportProvider
  - ArtifactStore          # reused: export path jail, 0600, size cap (no second jail)
  - SecretStore            # reused: proxy/basic values, key refs (no new store)
  - Clock, Sleeper, IdGenerator  # reused
inbound:
  - McpTools               # the only inbound transport; action dispatch validated first
  - NetworkIngestPort      # adapter edge: request/response/frame/stream_capture (ADR 0068)
dto_acl:
  - NetworkRecord, BodyPage, NetworkSummary, NetworkStats, ExportResult
  - RouteRule, RouteMatch, RouteSet
  - StreamConnection, Frame, FramePage, SendResult, CloseResult
  - TransportStatus, ProxyConfig, ClientCert, BasicAuthEntry, PolitenessPolicy
api:
  - MCP input/output schemas for the four tools (strict, no additionalProperties)
  - HAR 1.2 document schema (local file contract)
  - NDJSON line schema = one NetworkRecord (or stream record) per line; an update appends
    a second line for the same request_id/seq (last-wins on replay)
events:
  - request, response (now real, metadata-only, same request_id as records)
  - extended existing: crash (tab) closes streams; no new event kind
strategies:
  - HAR writer vs NDJSON writer (2 formats -> one NetworkExport owner with a format strategy)
  - 429 classification per method class (read vs write) -> domain.transport.classify
composition_root:
  - src/pagehand/composition.py (+ composition_services.py)
rejected_ports:
  - "second journal/event buffer -> N/A(one recorder owner)"
  - "raw HTTP client / replay port -> N/A(out of scope, ADR 0059)"
```

---

## 13. Behavior owners

| id | owner symbol | callers |
|---|---|---|
| `net_seq` | `domain.network.SequenceAllocator` | recorder ingest, act/invoke result, wait |
| `net_ingest` | `application.network_ingest.NetworkIngest` | Playwright recorder adapter, act/invoke cursor, `EventService.record_request/response` |
| `net_filter` | `domain.network.matches_filters` | `NetworkService.list/summary`, export |
| `net_page` | `domain.network.page_records`, `page_body` | `NetworkService`, `NetworkExport` |
| `net_capture` | `domain.network.capture_policy` | recorder, `NetworkService.get` |
| `route_match` | `domain.route.matches`, `rank` | `RouteService`, recorder interceptor |
| `route_bounds` | `domain.route.validate_rule` | `RouteService.add` |
| `route_headers` | `domain.route.validate_headers` | `RouteService.add` |
| `route_target` | `domain.route.validate_target` | `RouteService.add`, interception |
| `route_target_dns` | `application.route_egress.RouteTargetGuard` | `RouteService.add`, route bridge (`target_check`) |
| `route_release` | `adapters.memory.routes.InMemoryRouteStore.release` | `RouteService.release_session`, session close hook |
| `route_regex` | `domain.route.RouteMatch.__post_init__` | `domain.route.matches`, `select` |
| `transport_runtime` | `application.transport_guard.TransportGuard` | `NavigationSupervisor._navigate`, `ActionService._step` |
| `net_wait_cursor` | `application.network_wait.NetworkWait.wait_response` | `WaitService.wait` |
| `stream_ring` | `domain.stream.FrameRing` | `StreamService.frames`, recorder |
| `stream_close` | `domain.stream.close_state` | `StreamService.close`, session/tab close |
| `stream_capture` | `adapters.memory.streams.InMemoryStreamStore.promote_capture` | `NetworkIngest.stream_capture`, `SseCaptureBridge` |
| `sse_correlate` | `adapters.playwright.sse_correlator.SseCorrelator` | `SseCaptureBridge` (`offer_record`/`offer_response`/`message`) |
| `sse_produce` | `adapters.playwright.cdp_events.CdpNetworkSource` | `SseCaptureBridge.attach/detach` |
| `transport_policy` | `domain.transport.policy_for/classify/retry_after` | `TransportService`, navigation retry |
| `export_write` | `application.network_export.NetworkExport` | `NetworkService.export` |
| `audit_meta` | `application.audit.AuditLog.record` | all four tools |
| `value_free` | `domain.redact.apply` (sinks only) | audit/log/trace/evidence; **never** net results |
| `toolset` | `interfaces.mcp.contract.tools_for` | server registration, `page_capabilities` |
| `network_seq_field` | `application.act_result`, `invoke_service` | `page_act`, `page_invoke` |

---

## 14. Secure continuum map

```yaml
surfaces: [page traffic, request/response headers + bodies, cookies/Authorization,
           WS/SSE payloads, route rules, transport config, proxy credentials,
           client cert/key_ref, HAR/NDJSON exports, runtime NDJSON, audit/log/trace/evidence]
threat_channels: [credential leakage into operator artifacts, cross-origin auth injection,
                  SSRF/egress widening via redirect, path escape on export/cert,
                  prompt injection from response bodies/frames, rule payload code execution,
                  proxy downgrade (TLS verification off / silent direct),
                  export exfiltration (upload), unbounded memory from a hostile body,
                  metric cardinality from full URLs]
header_policy: "N/A(no server HTTP surface; MCP stdio). Export bodies are files, not served."
cors_csrf: "N/A(no browser-facing service). Route header rules cannot set auth headers."
ci_permissions_owner: "least privilege; actions pinned by SHA; no new secret in CI"
authz_owner: "session_id partition + profile-scoped transport/route; no multi-tenant"
```

**Value boundary (ADR 0060) is explicit and one-directional:**

```
browser bytes ──► recorder ──► tool result (complete, unmasked)
                        ├──► export file (complete, 0600, local-only)
                        └──► metadata only ──► events/audit/log/trace/evidence
                                              (ids, status, sizes, redacted URL)
```

`domain.redact.apply` is never called on the `page_net`/`page_ws`/`page_transport` result
path and always called on the sink path. A test asserts both directions (T-891/T-892).

---

## 15. Trust pipeline map

```yaml
ops: [page_net(list|get|summary|stats|clear|export), page_route(add|list|remove|clear),
      page_ws(connections|frames|send|close), page_transport(status|set_*|clear_*)]
order: "toolset gate -> schema -> session/tab resolve -> bounds -> resource resolve
        (request_id|connection_id|rule_id) -> command -> UC -> sink"
idor_cases: "N/A(multi-tenant absent). Resource ids are resolved only inside session_id;
             another session's id is NETWORK_RECORD_NOT_FOUND / NETWORK_STREAM_NOT_FOUND /
             ROUTE_NOT_FOUND, never a cross-session read."
privileged_fields_stripped: "client cannot set request_id/seq/frame_uid/intercepted/rule_id/
                             duration; those are recorder-owned. Route headers denylist
                             strips authorization/cookie/proxy-authorization. Transport
                             accepts refs/values but never returns key bytes."
session_model: "one live session per profile; tab_id optional and resolved inside the
                session; no global rule/proxy mutation"
```

Trust boundary for a **local MCP client**: the client is the agent's transport and is trusted
to *call* tools, not trusted for *values*. Every argument is schema-checked and bounded.
The browser executes with the profile's credentials, so a successful call is a real
delegation of that credential — which is exactly why full-value results are guarded by
`0600` files, retention and a value-free operator trail.

---

## 16. Cross-cutting map

| Concern | Owner | Applied at | Bypass test |
|---|---|---|---|
| bounds | `domain.bounds` (single owner) | every action before UC | T-808/T-844/T-879 |
| audit | `application.audit` (+`target_id`) | every mutating action | T-824/T-849/T-864 |
| redaction (sinks only) | `domain.redact.apply` | logs/audit/trace/evidence | T-892 |
| retention | `application.artifacts.retention` + network sink | exports/disk NDJSON | T-893 |
| idempotency | per-aggregate rules (§5) | clear/export/send/close | T-807/T-831/T-859 |
| concurrency | per-session append lock; per-scope rule writer; per-connection send lock | ingest/mutate | T-850/T-865/T-909 |
| cancellation | `application.cancel` | export/export/waits | T-889 |
| timeouts | `application.timeouts` + one RetryBudget | transport 429/waits | T-876 |

---

## 17. Aspect registry

| id | concern | owner | kind | order | scope | evidence |
|---|---|---|---|---|---|---|
| `asp_net_bounds` | bounds | `domain.bounds.check_network` | inbound | 10 | 4 network tools | T-808/T-844/T-879 |
| `asp_net_toolset` | toolset gate | `contract.tools_for` | inbound | 12 | all tools | T-898/T-899 |
| `asp_net_audit` | audit | `audit.record(target_id)` | outbound | 30 | mutating net actions | T-824/T-849/T-864 |
| `asp_net_redact` | sink redaction | `redact.apply` | outbound | 35 | sinks only | T-892 |
| `asp_net_retention` | retention | `NetworkSink.retain` + artifact retention | outbound | 50 | export/disk | T-893 |
| `asp_net_write` | one writer | `RouteService._lock`, `StreamService._send_lock` | in-process | 20 | rules/send | T-850/T-865 |

---

## 18. Gates designed for this slice

| Gate | Design evidence |
|---|---|
| `tdd-lock-gate` | `design/TDD-LOCK-M4.md` exists, frozen, 172 entries, every entry has oracle+family |
| `test-taxonomy-gate` | §11 complete; only absent-trigger N/A |
| `intent-lock-gate` | AC-048…AC-063 each has oracle.kind + assert + test ids |
| `test-matrix-gate` | every changed symbol/error/FSM edge mapped in TDD-LOCK §Completeness |
| `param-bounds-gate` | T-808, T-839, T-844, T-856, T-863, T-879, T-906 |
| `ssrf-gate` | T-848, T-895 (redirect + navigation, no dispatch) |
| `path-escape-gate` | T-828 (export), T-873 (cert path) |
| `no-secrets` / `pii-log-scan` | T-871, T-892 (result vs sink separation) |
| `spec-parity-gate` | 19 tools stay until code lands; T-898 asserts counts; Builder updates `openapi` in the same PR as registration |
| `retry-policy-gate` | T-876/T-877 (one budget, reads only) |
| `rate-limit-gate` | T-876/T-883 (per-origin pacing, bounded labels) |
| `coverage-critical-100` | §19 critical_scope additions + `domain/network_retention.py`, `application/network_retention.py`, `adapters/memory/network_storage.py`, `domain/recording.py`, `application/recording.py` (all 100%; the OS lock adapter stays in rest scope, disclosed) |
| `retention-gate` | T-893; purge owner, export/body/durable sweep, `clear(disk=true)`, artifact purge includes `network_exports/` + `network_bodies/`; a degraded process never sweeps a live writer's segment (T-964) |
| `path-escape-gate` | T-828 plus `network_export` delete jail and `network_bodies` delete jail |
| `crash-recovery-gate` | M2 dispatch resume (T-368) plus T-961 (a real killed child) and T-962 (torn tail repaired only after a newline); process-crash safety, not power-loss |
| `perf-budget-gate` | reads PERF-LOCK-M2 **and** PERF-LOCK-M4; P-400…P-409 resolve to ADR 0065 (sunset M8), P-410/P-411 map to `tests/perf/test_m4_net_perf.py` + `reports/perf-m4.json` |
| `evidence-block` | fields named in §20 |
| `reasoning-gate` | existing `docs/reasoning/2026-11-11-M4-NETWORK-TOOLSET.md` + `…-M4-FULL-VALUES.md`; design decisions in §21 |
| `adversarial-gate` | existing `docs/reviews/2026-11-11-M4-*.md`; Guardian must add the design review |
| `decision-log-gate` | ADRs 0059/0060/0012/0021/0032 + decision asks §21 |

**Coverage:** add to `prime_check.config.yaml critical_scope` (Builder applies):
`domain/network.py`, `domain/route.py`, `domain/stream.py`, `domain/transport.py`,
`application/network.py`, `application/network_export.py`, `application/routes.py`,
`application/streams.py`, `application/transport.py`, `adapters/playwright/recorder.py`,
`adapters/fs/network_sink.py`, `adapters/transport/*.py`, `interfaces/mcp/routes_*.py`.
Rationale: serializers (HAR/NDJSON), G-sec paths (route/transport/export), stream FSM,
idempotency (send/export). `capabilities` gains
`network-records, network-export, network-routes, network-streams, network-transport`.

**Evidence block additions (A26):** `perf: P-400…P-405`, `privacy: network retention/delete`,
`api: HAR/NDJSON contract`, `observability: value-free sinks`, `load: ring/frame/body caps`,
`secure_continuum: export-jail, header-denylist, egress`, `trust_pipeline: session-scoped ids`.

---

## 19. Decisions (accepted + fixed here + asks)

**Accepted, not revisited**
- `docs/adr/0059-network-toolset-split.md` — four tools, `network=23`.
- `docs/adr/0060-agent-visible-network-values.md` — complete result, value-free sinks.
- `docs/adr/0012-network-control.md` — rule semantics, bounds, audit, no JS/shell.
- `docs/adr/0021-transport-politeness.md` — per-profile transport, read-only 429, robots opt-in.
- `docs/adr/0032-m2-event-adapter-signal.md` — M4 installs the signal on one recorder.
- `docs/adr/0065-m4-perf-deferral.md` — wall-clock P-400…P-409 deferred to M8; deterministic
  byte bounds P-410/P-411 are measured now.
- `docs/adr/0069-recording-supervisor.md` — one OS lock per disk root, atomic marker, bounded
  tail repair, `recording=interrupted` after a real killed child; amends T-903 and closes
  the ADR 0061 deferral for the M4 crash half.

**Fixed here because the owner docs are silent (implementation contract, reversible)**
1. `network_seq` is a session-scoped network epoch (per record + per navigation boundary),
   exclusive as a cursor, never reused/reset; gaps are legal (§5).
2. Below-floor reads are `truncated=true` + `oldest_seq`, not silent.
3. Body capture thresholds + `body_truncated` semantics; `body_limit` is page size (§5).
4. `list` rejects `include_body`/`body_limit`/`body_offset` (`TOOL_ACTION_INVALID`).
5. Frame paging needs `payload_offset` (owner doc lists only `payload_limit`).
6. `frame_uid` dedupe; duplicate response updates one record.
7. Route header denylist (`authorization`, `cookie`, `proxy-authorization`); redirect
   scheme allowlist `http|https`.
8. Precedence = stable sort `(-priority, insertion)`; exactly one rule applied.
9. Route `scope=profile` requires `persist=true`; no implicit persistence.
10. Export writer uses `ArtifactStore` (jail/0600) and bypasses `ArtifactService` redaction.
11. Audit gains nullable `target_id` (rule id / connection id / export id).
12. Numeric defaults in §10 (page sizes, retention 7/30, inline body 64 MB/cap 512 MB,
    durable segment 64 MB/cap 512 MB). The retention owner validates days against the cap
    (`LIMIT_EXCEEDED`), never clamps silently.
15. Retention/delete owner is `application/network_retention.py`: age purge + total-byte
    caps over exports, body artifacts and the durable journal; explicit delete by export
    id or session; audit rows carry ids/counts/sizes only. `clear(disk=true)` removes the
    selected session/tab segment, not rules or transport.
16. Wall-clock perf entries P-400…P-409 are deferred to M8 by ADR 0065; the gate cannot
    pass with an unmapped M4 lock entry.
13. SSE via CDP `Network.eventSourceMessageReceived` (ADR 0068): one CDP session per page
    target, bounded exact-URL+mime 1:1 join, `promote_capture` only on a verified link;
    otherwise honest `capture="unavailable"` with a named reason.
14. Recorder degradation is reported (`stats.recording="degraded"`), never a silent empty list.
17. Durable recording config is `PAGEHAND_NETWORK_RECORD_TO_DISK` (off by default) with
    `PAGEHAND_NETWORK_RECOVERY_SCAN_MAX_BYTES` (1 MiB) and `PAGEHAND_NETWORK_INTERRUPTED_IDS_MAX`
    (100); the supervisor is constructed once per process and released in `App.close`.

**Decision asks — resolved by Orchestrator (2026-11-11)**
- **DA-M4-1 ring cap: ACCEPTED 10 000.** `NETWORK.md` §7/§9 now agree; revisit at M8 with measurements.
- **DA-M4-2 duplicate headers: ACCEPTED additive list.** Keep the object shape and add
  `request_header_list`/`response_header_list` ordered pairs; `STABILITY.md` §11 and
  `NETWORK.md` §2.1 updated.
- **DA-M4-3 export default bodies: ACCEPTED ADR 0060.** Bodies are included by default;
  `include_bodies=false` is the explicit metadata-only variant. `T-326` stays locked and is
  reinterpreted as the explicit-false variant; `T-827` proves the default.
- **DA-M4-4 retention: ACCEPTED 7 days / cap 30.** No auto-upload; purge audited.

---

## 20. Known conflicts (reported, not silently resolved)

| # | Conflict | Kind | Handling |
|---|---|---|---|
| C1 | `NETWORK.md` §7 ring cap 50 000 vs §9 cap 10 000 | RESOLVED/P1 | cap 10 000 in both; DA-M4-1 |
| C2 | `T-326` "no bodies by default" vs ADR 0060 / `NETWORK.md` §7 "bodies included by default" | RESOLVED/P1 | `T-326` reinterpreted as explicit `include_bodies=false`; `T-827` proves default; not deleted |
| C3 | `STABILITY.md` §11 headers are an object; duplicate `Set-Cookie` is lost | RESOLVED/P1 | additive header list; DA-M4-2; `NETWORK.md` §2.1 and `STABILITY.md` §11 updated |
| C4 | `NETWORK.md` §4 frame list has no `payload_offset` input but returns `next_payload_offset` | RESOLVED/P1 | `payload_offset` added; T-856 |
| C5 | M4 exit includes `T-325` (downloads) and `T-327` (history export), whose owners are M5 | RESOLVED/P1 | not claimed; mapped as `deferred to M5` in TDD-LOCK |
| C6 | `docs/THREAT-MODEL.md` uses `SEC-036` twice (network values and Windows ACLs) | RESOLVED/P1 | network values are `SEC-038`; SECURITY-M4 cites `SEC-038` |
| C7 | `docs/reasoning/2026-11-11-M4-NETWORK-TOOLSET.md` FIT says `ports/network.py`, `domain/transport.py` exist; they do not | INVESTIGATE/P2 | treated as to-create; TDD-LOCK records the real paths |
| C8 | `NETWORK.md` §2.2 export inputs omit `until_seq` while §7 uses it | INVESTIGATE/P2 | export accepts `until_seq`; T-827 |
| C9 | `NETWORK.md` §2.3 lists `body_limit` among filters but `list` never returns bodies | RESOLVED/P2 | get-only; `list` rejects body paging; T-832 |
| C10 | `tests/unit/test_m2_revision_cache.py:140` requires revision `network_seq` to grow on a navigation that allocates no record; a pure record cursor would break a locked M2 test | RESOLVED/P1 | epoch design (record + navigation boundary, gaps legal) keeps the M2 oracle green; T-805/T-910 encode it |

---

## 21. Anti-patterns avoided

A `page_read(mode=network)` flag or `page_network` mega-tool; a second recorder/event buffer;
masking agent-visible values with `***`; persisting bodies/secrets in logs/audit/trace/
evidence; HAR upload; cross-origin auth header injection; interception that runs page JS or
shell; replay or a raw HTTP client disguised as a rule; silent direct fallback when the proxy
fails; retrying writes on 429; disabling TLS verification; global proxy/auth mutation;
unbounded lists/pages; a hardcoded second bounds owner; a rule engine that mutates records
after completion; claiming `full=30` before capture/trace/scenario land.

---

## 22. M4 residual closure (2026-11-26)

The M4 residual change set closed Steps 5–8 on top of the Step 1–4 slices. It is a
checker/documentation closure plus the already-implemented runtime fixes; it does not add a
new tool or change the 23-tool network surface.

| Slice | Owner / ADR | Proof |
|---|---|---|
| SecureFile / Windows DACL | ADR 0070, `domain/secure_file.py`, `adapters/fs/secure_file.py`, `adapters/win/*` | real DACL test + POSIX modes; fail closed |
| WS transmit/close | ADR 0067, `socket_bridge`/`stream_transmit` | real WS smoke; `transmitted`/`socket_closed` are wire facts |
| SSE capture | ADR 0068, `cdp_events`/`sse_correlator` | real SSE smoke; bounded 1:1 join, named unavailable reasons |
| Recording supervisor | ADR 0069, `adapters/fs/recording_state.py` | real killed-child oracle; `recording=interrupted` |
| Flaky detector N=10 | ADR 0071, `scripts/prime_check.py` | pr/nightly profiles; 10 distinct `(pid,seed)`, no timeouts |
| Critical scope | `prime_check.config.yaml` | 109 files at 100% line+branch, `critical_file_floor: 109`, no pragma/exclusion |
| Final verification | `reports/m4.md`, `reports/evidence.md` | FULL `--strict` exit 0; 106 pass / 0 fail / 33 skip / 139 |

Accepted residuals (not claims of green): `full=30` UNMET/INVESTIGATE (AC-043);
downloads design-only (ADR 0072, no `page_capture` implementation); Windows CI job
NOT_RUN in this environment; ADR 0066a transport/route/export critical files remain M5
scope; no git baseline for `coverage-diff-100`/`blast-radius-gate`.

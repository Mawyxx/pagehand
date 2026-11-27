# NETWORK — records, routes, streams, transport

**Status:** design (M4 implemented 2026-11-26; see `API-M4.md`) · **Tier:** PRIME+ · **SSOT for:** the network toolset, filtering/control,
HAR/NDJSON export, WebSocket/SSE capture and the agent-facing transport surface. The
per-request record schema is owned by `STABILITY.md` §11 and is not redefined here;
proxy/TLS/auth/politeness policy is owned by `TRANSPORT.md`.

Network is **not** a mode of `page_read` and not one mega-tool. It is a separate toolset of
four owners so records, rules, streams and transport can evolve and be tested independently
(ADR 0059). The agent still sees ordinary `page_*` tools with `action` and filters.

The agent must be able to answer: "did the AJAX call succeed?", "which request failed?",
"what did the API return?", "block this analytics host", "mock this endpoint", "what did the
WebSocket send?", without leaving the browser context.

---

## 1. Toolset

| Tool | Actions | Owns |
|---|---|---|
| `page_net` | `list`, `get`, `summary`, `stats`, `clear`, `export` | the bounded record journal, filters, bodies, HAR/NDJSON |
| `page_route` | `add`, `list`, `remove`, `clear` | block/fulfill/redirect/header/delay rules |
| `page_ws` | `connections`, `frames`, `send`, `close` | WebSocket connections and SSE message streams |
| `page_transport` | `status`, `set_proxy`, `clear_proxy`, `set_client_cert`, `set_basic_auth`, `clear_basic_auth` | proxy, mTLS, origin-scoped Basic auth |

All four take `session_id` and optional `tab_id`. `page` scope means the live browser
session; `profile` scope exists only for route rules and transport settings that are
explicitly persisted.

**What M4 does not add:** replay, a raw HTTP client, scope guard, identity matrix, findings,
fuzz or an intercept console. The agent's own terminal remains the way to issue arbitrary
HTTP requests. Network control stays inside the browser context so cookies, CORS, CSRF and
origin policy behave as the page expects.

---

## 2. Records — `page_net`

### 2.1 Record shape

`page_net(action=list|get)` returns records shaped by `STABILITY.md` §11:

`request_id`, `seq`, `kind`, `navigation_id`, `method`, `url`, `final_url`, `status`,
`resource_type`, `mime_type`, request/response headers (complete), ordered
`request_header_list`/`response_header_list` pairs (duplicate `Set-Cookie` preserved), sizes,
timing, initiator, redirects, `from_navigation`, `failed`, `error`.

`kind` is `http`, `ws` or `sse`. Stream records carry references, not payloads:

```json
{"request_id":"ws_3","seq":402,"kind":"ws","url":"wss://…","status":101,
 "frames":18,"frame_bytes":934,"closed":false}
{"request_id":"sse_4","seq":403,"kind":"sse","url":"https://…/events",
 "events":12,"last_event_id":"42","reconnects":1}
```

Frame payloads are **not** part of a `page_net` record. They are read through `page_ws` and
are returned unmasked by default (segmented when long).

### 2.2 Actions

| Action | Input | Returns |
|---|---|---|
| `list` | `filters`, `since_seq`, `limit`, `cursor` | `records`, `next_cursor`, `truncated`, `network_seq` |
| `get` | `request_id`, `include_body=true`, `body_limit`, `body_offset` | complete headers; body with `next_body_offset` when longer |
| `summary` | `since_seq`, `filters` | counts by kind/status/host, failed count, stream frames |
| `stats` | — | ring size, evicted count, stored bodies, disk bytes, retention |
| `clear` | `tab_id?` | clears only the selected scope; audit records the clear |
| `export` | `format=har|ndjson`, `since_seq`, `until_seq`, `include_bodies=true` | artifact path, bytes, sha256, `truncated` |

`page_net(action=list)` is read-only and auto-retryable. `clear` and `export` are explicit;
`clear` never touches routes or transport.

### 2.3 Filters

| Filter | Meaning |
|---|---|
| `url_glob` | bounded glob over the full URL |
| `url_regex` | server-side regex, bounded length |
| `method[]` | GET, POST, … |
| `status[]` | exact codes or ranges `4xx` |
| `kind` | `http`, `ws`, `sse` |
| `resource_type[]` | document, xhr, fetch, script, stylesheet, image, font, media, websocket, other |
| `navigation_id` | only records of one navigation (`since_navigation_id` is accepted as a legacy synonym) |
| `since_seq` / `until_seq` | cursor window; `since_seq` is exclusive |
| `failed_only` | additive to the status window (T-803): admits a failed record whose `status` is absent, or whose status matches the window; a failed 500 never satisfies `status=["4xx"]` |
| `include_body` | return the body on `get` (default true); `list` rejects body paging |
| `body_limit` | per-body bytes on `get` (default 256 KB, cap 2 MB); `list` rejects it |
| `body_offset` | start offset for a large body on `get`; `next_body_offset` continues it |
| `limit` / `cursor` | bounded page |

Filters combine with AND; list values within one filter combine with OR. `seq` is strictly
increasing; a navigation boundary may advance `network_seq` without allocating a record, so
legal gaps are allowed. `since_seq` is exclusive: `page_act`/`page_invoke` return the sequence
at response time, and the next `page_net(action=list, since_seq=<value>)` returns exactly what
happened after it, in order, without duplicates. `network_seq` is the cursor, not a dense
record count.

Bodies are base64, bounded and **not masked**. A body longer than `body_limit` is returned
in segments: the response carries `truncated=true` and `next_body_offset`; the agent
continues with the next offset. Nothing is replaced with `***`. When a body is stored as an
artifact, the record carries `body_ref` and the artifact is local, POSIX `0600` / Windows protected DACL, and readable by
the agent. Bodies never appear in logs, audit, trace or evidence.

Wire size and decoded size are separate facts. `response_bytes` is the transfer size the
browser reported (`sizes().responseBodySize`, falling back to `Content-Length`) and is not
the payload length; `response_body_bytes` on the record (and `body_bytes` on `get`) is the
decoded payload length. A gzip/brotli/chunked response whose encoded size is smaller than
its decoded body is a normal capture: the body is truncated only when the **decoded** bytes
exceed the artifact cap. An unknown or reported-zero transfer size does not imply an empty
body; the body is still read and stored when it is available.

### 2.4 Recording state

Recording is on for a live session by default, into a bounded in-memory ring (one ring per
session, not per tab). Headers and request/response bodies are captured as they are; when a
body exceeds the inline capture cap it is streamed to a jailed artifact, and above the
artifact cap it is marked truncated. `page_net(action=get)` returns captured bodies complete
(in segments when long). `page_net(action=stats)` is the truth source for ring occupancy,
eviction, remembered ids (`known`), and disk usage; closing the session releases all journal
state. `page_meta(mode=health)` repeats the same counters with a pointer to `page_net`.

A request record and its `request` event are written when the browser announces the
request (`status=null`), not when it completes. An in-flight or long-poll request is
therefore visible immediately, a failed POST keeps the body captured at start, and the
start `tab_id`/`navigation_id` is preserved even if a navigation happens while the request
is still open.

---

## 3. Rules — `page_route`

```json
{"action":"add","session_id":"s_7","scope":"tab",
 "rule":{"id":"r2","priority":10,
         "match":{"url_glob":"/api/experiments","method":["GET"]},
         "mode":"fulfill","status":200,
         "headers":{"content-type":"application/json"},
         "body":"{\"variant\":\"A\"}"}}
```

- Modes: `allow`, `block`, `fulfill`, `redirect`, `header`, `delay`.
- `match` supports `url_glob`, `url_regex`, `method[]`, `resource_type[]` and `frame_id`.
- Precedence: higher `priority` first, then insertion order; the implicit default is `allow`.
- `scope`: `tab` (default), `session`, or `profile`. A profile rule persists only with
  `persist=true` and is audited; it is never created implicitly.
- `fulfill` returns the declared status/headers/body without upstream traffic. `redirect`
  rewrites to `to`. `header` sets/removes headers for matching requests only. `delay` waits
  `ms` before continuing.
- Rules are bounded (100 per scope, cap 500), regex length is bounded, `delay` is capped.
- Every add/remove/clear writes an audit record with the rule id; a rule cannot execute JS
  or shell.
- `url_regex` is compiled once per rule and reused for every match (no per-request compile).
- A `redirect` target is checked in two steps: the domain policy rejects schemes, userinfo and
  literal private/metadata addresses; then `RouteTargetGuard` resolves every address through
  the one egress owner. A cross-origin absolute target must be in
  `PAGEHAND_ROUTE_ALLOWED_ORIGINS`; a hostname resolving to `169.254.169.254`/private is
  `POLICY_BLOCKED` at add and again at apply time (rebinding). A relative target (`/path`) is
  same-origin and needs no DNS proof.
- Session/tab rules are dropped when the session closes; a persisted profile rule survives
  (`RouteStore.release`).
- Blocked/fulfilled requests still appear in `page_net` with
  `intercepted:"block|fulfill|redirect|header|delay"`.
- Interception never injects auth headers across origins (`A02`).

`list` returns active rules with scope and priority; `remove` takes `rule_id|all`; `clear`
empties one scope. Route state is separate from records, so clearing the journal does not
disable a rule.

---

## 4. Streams — `page_ws`

| Action | Input | Returns |
|---|---|---|
| `connections` | `kind=ws|sse`, `since_seq` | connection list with status, capture/capture_reason, frame/event/capped counts, close reason |
| `frames` | `connection_id`, `since_seq`, `limit`, `include_payload=true`, `payload_limit`, `payload_offset` | ordered frames/events with payload, `uid`/`wire`, `has_more`; `events[]` index for SSE and the honest `capture` state |
| `send` | `connection_id`, `text` or `base64`, `opcode` | transmitted frame (`frame_seq`, `opcode`, `bytes`, `transmitted=true`, `delivery="transmitted"`, `transport="browser_route"`); audited write |
| `close` | `connection_id`, `code`, `reason` | socket close (`socket_closed=true` when the engine accepted it, `delivery="socket_closed"`; `delivery="socket_already_closed"` when the wire was already gone); audited write |

- A frame has `seq`, `uid`, `wire` (`ws|sse`), `direction` (`sent|received`), `opcode`,
  `bytes`, `at_ms`. The payload is returned by default, **unmasked**, up to
  `payload_limit` (default 64 KB, cap 512 KB); a longer payload is returned in segments
  with `next_payload_offset` and `truncated=true`. `has_more` says another page exists and
  `next_since_seq` continues it.
- `send` forwards the frame through the routed socket **first** (`server.send`) and only
  then stores exactly one `sent` frame and one metadata-only audit row, so the record and
  the wire agree (ADR 0067). `transmitted=true` means the engine accepted the send, not
  that the server application acknowledged it. A refused send raises `NETWORK_STREAM_CLOSED`
  (`details.cause="send_refused"`), stores no frame and tombstones the connection once with
  `reason="wire_closed"`. Without a routed handle (an engine without
  `route_web_socket`, or an id the route never produced) the write fails closed with
  `NETWORK_TRANSMIT_UNAVAILABLE`; no local-only frame is ever invented.
- Direction producers: page→server frames arrive on `WebSocketRoute.on_message`, are
  forwarded to the server, then recorded as `sent`; server→page frames arrive on the
  server-side handle, are forwarded to the page, then recorded as `received`. Agent frames
  are sent by `transmit` and recorded by `StreamService`, never twice.
- `close` issues the server-side close and then the page-side close before the store
  transition. `socket_closed=true` means the engine accepted the close command. Playwright
  1.61 cannot report a peer close without breaking `BrowserContext.close()` (its own
  `on_close` listener raises `KeyError('code')`), so a wire close that happens on its own is
  detected by the next write or by session close, not pushed into the read model.
- **SSE capture (ADR 0068).** A response carrying `Content-Type: text/event-stream` is
  registered from its headers (a live stream body is never buffered,
  `unavailable_reason="streaming"`). The one producer is CDP
  `Network.eventSourceMessageReceived` on a per-page CDP session with `Network.enable`.
  The recorder's response (`request_id`, `final_url`, mime, `at_ms`) and the CDP response
  (`requestId`, url, mime, `at_ms`) are joined **1:1** on exact URL equality (fragment
  dropped) + `text/event-stream`, bounded to 64 pending offers per side with a 10 s TTL.
  The first verified link promotes `capture="available"`; an ambiguous join
  (`correlation_ambiguous`), a record that never finds a CDP response
  (`no_event_observed`), a refused CDP session (`cdp_unavailable`), a detach
  (`capture_detached`) or an engine without CDP (`no_event_source_producer`) keeps
  `capture="unavailable"` with that reason. A CDP response that never finds a record has no
  connection to name: it is counted as `missing` in the producer's internal counters, never
  reported as a reason. An offer outside the other side's observation window (2 s, with
  250 ms of clock-normalization tolerance) is dropped as stale, and a newer record for the
  same URL supersedes an older pending one, so a stale record cannot inherit a later
  connection's events. An event that arrives before the link is held in a bounded
  per-candidate buffer (64 events / 64 candidate slots) and replayed in arrival order on
  link; a repeated `responseReceived` for one CDP `requestId` is counted (`duplicates`) and
  never becomes a second candidate. `frames` returns `event`, `id`, `data_bytes` and the
  complete `data` as UTF-8 bytes; one callback is one frame, in callback order, and an
  id-bearing duplicate callback is stored once (an id-less repeat is a new event). A
  reconnect with `Last-Event-ID` is a new connection: redelivered ids are stored on the new
  stream only (no cross-stream dedupe).
- SSE close causes: `loadingFinished → stream_end`, `loadingFailed → network_error`, the
  CDPSession `close` event (tab crash/target detach) or an explicit detach →
  `capture_detached`, page/session close → `session_close`. A link
  timeout never closes the connection; it reports `capture="unavailable"` with
  `no_event_observed`. SSE has no `send` (`TOOL_ACTION_INVALID`).
- The per-kind payload cap is 512 KB for one SSE event: a larger event is dropped **once**
  as an id-bearing metadata row (`payload_cap_exceeded=true`, `capped++`), never sliced.
- Per-connection frame storage is bounded by count and bytes. Overflow drops the oldest
  frames with an explicit `dropped` count, never silently. `total_frames` counts each
  callback once (an SSE event is both a received frame and an event-index entry).
- `send` is opt-in, audited and a write action. It cannot replay HTTP auth or reuse another
  connection's credentials; once the connection is closed a later send is
  `NETWORK_STREAM_CLOSED`.
- Closing a connection is explicit; session close closes all connections without error.

---

## 5. Transport — `page_transport`

Policy details live in `TRANSPORT.md`; this section owns only the tool mapping.

| Action | Effect |
|---|---|
| `status` | full proxy/auth view (resolved proxy and Basic-auth passwords), cert path and `key_ref`, politeness and robots policy |
| `set_proxy` | per-profile proxy: `server`, `username`, `password_ref` or value, `bypass`, `mode` |
| `clear_proxy` | removes the proxy; loopback bypass is always on |
| `set_client_cert` | jailed `cert` path plus `key_ref`; verified and fail-closed |
| `set_basic_auth` | exact `origin` plus `username` and `password_ref` or value |
| `clear_basic_auth` | `origin` or `all` |

- Secrets arrive as references (`password_ref`, `key_ref`) or values at set time and are
  returned in full by `status` for proxy and Basic auth. Private key material is not
  dereferenced by `status`; it remains a jailed file/`key_ref`, because it is configuration,
  not captured request traffic.
- Basic auth is scoped to one exact origin and is never sent cross-origin.
- TLS verification is always on; TLS ≥ 1.2. An expired or mismatched client certificate is
  `TLS_CLIENT_CERT_INVALID`.
- Proxy and transport settings apply to the browser context, not to the MCP transport.
- Politeness, `Retry-After` and robots are per-profile policy. `429` retries apply to
  idempotent reads/navigations only; a write is never auto-retried. `robots` is opt-in and a
  disallowed navigation returns `ROBOTS_DISALLOWED`.

---

## 6. Relation to actions, navigation and events

`page_act` and `page_invoke` return **only** a cursor, not a network dump:

```json
{"results":[…],"page":{…},"network_seq":128}
```

The agent decides whether the network matters. If it does:

```json
{"tool":"page_net","action":"list","session_id":"s_7","since_seq":128}
```

This keeps the DOM response small and avoids a second full read when the agent only needs
the page. `page_nav` embeds `navigation_id`; records for that navigation are read with
`page_net(filters={"navigation_id":…})`.

`page_read(mode=events)` and `page_net` read the **same** recorder. M4 installs the browser
request/response signal, so the event ring's `request` and `response` kinds become real
instead of `unavailable`; ADR 0032 is closed by the same owner (one buffer, two views).
`components.network_ingest`/`components.network_signal` report that wiring per session; a
direct `EventService` with no session keeps the honest `unavailable` value.

**Waits slice — landed.** `page_wait_for(condition=network_idle)` reads the recorder's
in-flight/quiet data instead of Playwright's `networkidle` load state, and
`page_wait_for(condition=response)` polls the same journal with the standard filter
vocabulary (`method`, `url` glob, `url_regex`, `status`, `kind`, `resource_type`,
`since_seq`, `quiet_ms`). The default `since_seq` is the session `network_seq` at call entry,
so a wait observes the **next** matching response and a second wait never replays the first
answer; pass `since_seq` explicitly to inspect history. A timeout returns `WAIT_TIMEOUT` with
the last `network_seq`; waiting never appends a record and never opens a second buffer.

**Transport slice — landed.** Every navigation is dispatched through
`TransportGuard`: robots preflight (opt-in), per-origin pacing/concurrency, `429`/`503` read
retry inside one budget (a write is never retried) and a fail-closed proxy error
(`PROXY_UNAVAILABLE`, no direct fallback unless explicit). See `TRANSPORT.md` §4.

---

## 7. Durable recording and export

For multi-hour sessions the in-memory ring is not enough:

- `record_to_disk=true` (`PAGEHAND_NETWORK_RECORD_TO_DISK`, off by default) streams complete
  records to `<disk_root>/network.ndjson`; headers and bodies are stored as captured, and the
  file is POSIX `0600` / Windows protected DACL. Each line also carries `session_id` (not part of the agent-visible record) so the
  retention owner can remove exactly one session/tab segment.
- **One writer per disk root (ADR 0069).** The recording supervisor takes an exclusive OS
  lock at `<disk_root>/recording.lock` (`flock(LOCK_EX|LOCK_NB)` on POSIX,
  `msvcrt.locking(LK_NBLCK)` on Windows) and holds it for the process lifetime; the kernel
  releases it when the process dies. A second process that cannot take the lock reports
  `recording="degraded"`, writes no marker and no segment bytes, and never sweeps or clears
  that segment.
- The supervisor writes `<disk_root>/recording.state.json`
  (`owner_id · pid · started_ms · heartbeat_ms · clean_close · interrupted_at_ms ·
  interrupted_records · interrupted_count · tail_repaired · scan_truncated · phase`) with
  temp+`fsync`+`replace`. A clean shutdown writes `clean_close=true` from the one close hook
  (`App.close`); every other exit leaves the marker unclean.
- **Startup recovery.** Lock acquired + marker `clean_close != true` (or an unreadable
  marker) means the previous owner died: the next start reports
  `recording="interrupted"` with `interrupted_at_ms` (the dead owner's last heartbeat), scans
  at most `PAGEHAND_NETWORK_RECOVERY_SCAN_MAX_BYTES` (1 MiB) of the segment tail, and
  truncates it back to the last `\n` through temp+`replace` (`recovery.tail_repaired`). A tail
  larger than the window is reported (`recovery.scan_truncated=true`) rather than guessed.
  In-flight records (last line per `request_id` with `status=null` and `failed=false`) are
  named in `interrupted_records` (bounded by `PAGEHAND_NETWORK_INTERRUPTED_IDS_MAX`, default
  100) with the exact `interrupted_count`. An incomplete line stays **absent**; it is never
  rewritten as `failed=true`. This is process-crash safety, **not** power-loss safety.
- The durable mirror is an **append-only journal**: a request start writes one line, and a
  later response/failure for the same `request_id` writes a second line with the **same
  `request_id` and `seq`**. Replay is **last-wins by `request_id`** (the highest line for an
  id is the current record), so no in-place rewrite and no half line can lose an update.
  Startup repair is the only truncation, and it happens only after the last complete line.
- Ring size is configurable: default 2000, cap 10000; `since_seq` and `navigation_id` work
  across memory and disk.
- `page_net(action=export, format="ndjson|har")` writes a bounded artifact through the
  dedicated network export writer (`application/network_export.py`), not through
  `ArtifactService.write`; it uses the artifact path jail and POSIX `0600` / Windows protected DACL, and it is **not**
  passed through the extraction redactor. This is how the agent gets complete values while
  extraction artifacts keep their own sensitive-field policy. Exports are local-only and
  are counted by the retention owner (`application/network_retention.py`).
- HAR is HAR 1.2, local-only. Bodies and auth/cookie values are included by default; the
  file is POSIX `0600` / Windows protected DACL and marked sensitive. `max_bytes`/`until_seq` bound a large export, and a
  truncated export says `truncated=true` rather than silently dropping records.
- There is no masking pass in M4. The agent sees exactly what the browser sent and received;
  logs, audit, trace and evidence remain value-free (`ADR 0060`).
- Disk recording is bounded by `disk_bytes_max` (64 MB default, 512 MB cap) and
  `retention_days` (7 default, 30 cap). Overflow stops writing at a complete line and
  `page_net(action=stats).disk_truncated` becomes `true`; there is no half line and no
  silent drop.
- The inline body budget is `body_bytes_max` (64 MB default, 512 MB cap) per session. When
  the ring's inline bodies exceed it, the recorder spills the oldest bodies to the body
  artifact store and reports `stats.spilled`; without a body store it marks them
  `truncated=true` with `unavailable_reason="budget_evicted"` and reports
  `stats.body_truncated`. `stats.inline_bytes` never exceeds the budget.
- Retention (`application/network_retention.py`) applies one policy to exported HAR/NDJSON,
  spilled body artifacts and the durable journal: age purge plus a total-bytes cap, with
  honest `removed`/`truncated` counts. Explicit deletion removes one export id or one
  session (exports, body refs, journal segment and ring). Audit rows carry ids, counts and
  sizes only — never a header, URL or body value.
- `page_net(action=clear, disk=true)` clears the in-memory ring for the selected tab **and**
  removes only that session/tab segment from the durable NDJSON, then recounts the
  interrupted set for that session. Rules and transport configuration are untouched. A
  second clear is idempotent (`cleared=0`, `disk_removed=0`).
- `page_net(action=stats)` reports the supervisor's facts beside the journal counters:
  `recording` (`on|degraded|interrupted`), `recording_owner`, `interrupted_records`,
  `interrupted_at_ms` and `recovery{tail_repaired,scan_truncated}`.
  `page_meta(mode=health).network` carries the same global recording fact even when no
  session is live, because the previous process's crash outlives its sessions (ADR 0069).

---

## 8. Security

- Agent-visible records, bodies, frame payloads, HAR and NDJSON contain the **complete**
  values: `Authorization`, `Cookie`, OAuth/SAML parameters, form passwords and tokens are
  not masked (`ADR 0060`).
- Logs, audit, trace and evidence are a separate operator artifact: they never contain
  values, only ids, status, sizes and redacted URLs. They are not the agent's request view.
- HAR/NDJSON export is local-only; no upload. Files are POSIX `0600` / Windows protected DACL, sensitive and subject to
  retention/delete.
- `fulfill`/`redirect`/`header` can alter app behavior; they are explicit, audited and off by
  default (default `allow`).
- Route rules and `page_ws(action=send)` cannot execute JS or shell.
- Egress policy still applies to every navigation; route rules cannot widen it.
- The M3 SSO/origin allowlist still applies to redirects and popups; a `page_route`
  redirect outside allowed origins is `ORIGIN_NOT_ALLOWED`, not a bypass.

---

## 9. Limits

| Item | Default | Cap |
|---|---|---|
| records per session | 2000 | 10000 |
| body per response or request | 256 KB | 2 MB |
| WS frames stored per connection | 1000 | 5000 |
| frame payload (ws) | 64 KB | 512 KB |
| SSE event payload | 512 KB | 512 KB |
| SSE correlation pending offers | 64 per side | 64 per side |
| SSE link TTL | 10 s | 10 s |
| route rules per scope | 100 | 500 |
| regex length | 512 | 512 |
| record url | 8000 chars | 8000 chars |
| HAR size | 20 MB | 100 MB |
| delay per rule | 0 ms | 5000 ms |
| `page_net` page size | 100 | 1000 |
| inline body bytes per session | 64 MB | 512 MB |
| durable NDJSON bytes per session | 64 MB | 512 MB |
| network retention | 7 days | 30 days |
| export directory total | 256 MB | — |
| body artifact total | 512 MB | — |

`page_ws` and `page_net` are separate consumers of one bounded store, not two independent
copies. Eviction is counted and reported by `page_net(action=stats)`; the ring is per
session, and closing the session releases it. In the current ingest slice the configured
`frame_payload_max` (default 64 KiB) is enforced at the ingest edge and can never exceed the
absolute 512 KiB ceiling; a frame above the limit is counted as capped/dropped, not as an
adapter failure. The stream slice will add the 1000/5000 frame ring.

---

## 10. DNS rebinding (residual risk + control)

`EgressGuard` resolves the target host once at navigation time and rejects
private/loopback/link-local/metadata answers unless `egress_allow_private=true`
(audited, test/local only). That closes the "public name -> private address" case for the
resolved hop.

Residual risk: a hostile resolver can answer public for the guard probe and private for the
browser's own resolution (rebinding). Current mitigation:

- the guard resolves and classifies every navigation and records `egress_allow`/`egress_block`
  in the audit log;
- private answers require the explicit test-only flag, so a rebound target that resolves
  private after the probe is still blocked by the browser's own network policy when
  `egress_allow_private=false`;
- host allowlists are exact, not suffix-based, so a rebinding subdomain is not implicitly
  trusted.

Not implemented (documented, not claimed): DNS pinning to the resolved address and
per-request connection pinning. Revisit when a real remote-navigation path ships.

---

## 11. Tests

- `page_net(action=list)` filters return exact sets; `since_seq` does not duplicate;
- `page_net(action=get)` returns complete headers and the body by default, and pages a long
  body with `next_body_offset`;
- no `Authorization`, `Cookie`, OAuth/SAML, password or token value is replaced with `***`;
- `page_net(action=summary|stats)` counts match the journal and report eviction honestly;
- `block` prevents the request and records `intercepted=block`;
- `fulfill` returns the mock body without upstream traffic;
- `redirect` changes the final URL; `header` applies only to the matching origin;
- route rules are bounded and audited; `remove`/`clear` do not touch records;
- HAR/NDJSON contains complete records and bodies, is POSIX `0600` / Windows protected DACL, and no upload occurs;
- durable NDJSON keeps `since_seq` across the ring boundary and stores complete values;
- `page_ws(action=frames)` returns payloads by default, truncates at the cap with
  `next_payload_offset`, reports `dropped`/`capped`/`has_more`, and `send`/`close` forward to
  the routed socket before they record anything: one frame plus one metadata-only audit row
  per accepted write, a refused transmit is `NETWORK_STREAM_CLOSED` (`details.cause`) or,
  without a routed handle, `NETWORK_TRANSMIT_UNAVAILABLE`, and a failed write leaves no
  frame and no audit row (ADR 0067);
- an SSE response is read through the CDP producer (ADR 0068): a verified URL+mime link
  promotes `capture="available"` and the exact event `id`/`event`/`data` are returned in
  callback order; an unverified, ambiguous, expired, detached or refused producer keeps
  `capture="unavailable"` with the named reason and no event is fabricated; the stream
  closes with `stream_end`/`network_error`/`capture_detached`, an event above 512 KB is one
  counted id-bearing row, and `frames` never double-counts a callback in `total_frames`;
- `page_net(action=clear)` empties only the selected scope;
- `page_act`/`page_invoke` return `network_seq` only, and the referenced range is complete;
- `page_transport(action=status)` returns proxy/Basic-auth values and never a private key;
- 429 retries reads only; a write is not retried;
- logs/audit/trace/evidence still contain no secret value even though the tool result does.

---

## 12. Anti-patterns

- A `page_read(mode=network)` flag or one `page_network` mega-tool.
- Returning the whole network journal in `page_act`/`page_invoke`.
- Replacing agent-visible values with `***`; the agent must see the real request.
- Persisting request bodies or secrets in logs, audit, trace or evidence.
- HAR upload.
- Cross-origin auth header injection.
- Interception that runs page JS or shell.
- Replay or a raw HTTP client disguised as a route rule.
- A second buffer for events, waits and records.

---

*End of NETWORK.*

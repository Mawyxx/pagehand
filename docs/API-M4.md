# API / MCP — M4 network toolset (`page_net`, `page_route`, `page_ws`, `page_transport`)

**Status:** M4 implementation contract · **Tier:** PRIME+ · **Adoption:** greenfield
**Machine-readable twin:** [`../openapi/mcp-tools.yaml`](../openapi/mcp-tools.yaml).
**Exposure:** `PAGEHAND_TOOLSET=network` (23 tools = core 16 + state 3 + these 4).
Under `core`/`state` each name is `TOOL_DISABLED{group,hint}` and never executes.

The core surface remains 16 tools (`docs/API-M2.md`) and the state surface adds exactly
three (`docs/API-M3.md`). This slice adds four owners, decided by ADR 0059.

**Implemented vs target:** `core` 16 · `state` 19 · **`network` 23 implemented** ·
`capture` 26 · `trace` 27 · `scenario` 29 · `full` 30 targets. `full` is **UNMET /
INVESTIGATE** (AC-043): capture/trace/scenario/eval are not registered. `page_capabilities`
reports `core:16`, `state:19`, `network:23`, `full:30`, `network_status:"IMPLEMENTED"`,
`full_status:"INVESTIGATE"` and never claims 30 green.

**Value boundary (ADR 0060):** these four tools return the complete agent-visible values —
headers, bodies, frame payloads, resolved proxy/Basic-auth values. They are not passed
through URL-query masking. Logs, audit, trace and evidence stay value-free (ids, status,
sizes, redacted URLs only). HAR/NDJSON exports are local-only, POSIX `0600` / Windows
protected DACL (verified), path-jailed and never uploaded.

Every action has its own strict argument set: a parameter that belongs to another action,
or any unknown field, is `TOOL_ACTION_INVALID` with the allowed values before a dispatch
claim. No tool accepts `additionalProperties`.

---

## 1. `page_net`

| Action | Arguments | Result |
|---|---|---|
| `list` | `filters?`, `since_seq?`, `until_seq?`, `limit?` (1–1000), `cursor?` | `records[]`, `next_cursor`, `truncated`, `oldest_seq`, `network_seq` |
| `get` | `request_id`, `include_body?` (default true), `body_limit?`, `body_offset?` | the record, `body_b64`/`request_body_b64`, `next_body_offset`, `truncated` |
| `summary` | `filters?`, `since_seq?`, `until_seq?` | `total`, `by_kind`, `by_status`, `by_host`, `failed`, `frames` |
| `stats` | — | `ring_size`, `capacity`, `appended`, `evicted`, `known`, `stored_bodies`, `recording` (`on\|degraded\|interrupted`), `recording_owner`, `interrupted_records`, `interrupted_at_ms`, `recovery` (`tail_repaired`, `scan_truncated`), `spilled`, `body_truncated`, `inline_bytes`, `body_bytes_max`, `disk_bytes`, `disk_path`, `disk_truncated`, `retention_days` |
| `clear` | `tab_id?` (defaults to the session tab), `disk?` (default false) | `cleared`, `disk`, `disk_removed`, `disk_bytes`, `network_seq` (never resets the sequence) |
| `export` | `format?` (`har`\|`ndjson`), `include_bodies?`, `since_seq?`, `until_seq?`, `max_bytes?`, `path?` | `path`, `format`, `bytes`, `sha256`, `records`, `truncated`, `security` (`mechanism`, `verified`, `mode` on POSIX \| `aces` on Windows), `local_only:true` |

`clear(disk=true)` removes the selected session/tab segment from the durable NDJSON as well
as the in-memory ring; it never touches route rules or transport configuration, and a second
call reports `cleared=0`/`disk_removed=0`. `stats.spilled` counts records whose inline body
was moved to the body store; `stats.body_truncated` counts bodies evicted without a store;
`stats.disk_truncated` means the durable segment reached its byte cap at a complete line.
`stats.recording` is the recording supervisor's fact (ADR 0069): `on` for this process,
`degraded` when another live process owns the disk root (no marker/segment writes, no
sweep), `interrupted` when the previous owner died mid-run. In the interrupted case
`stats.interrupted_records` names the in-flight `request_id`s (`status=null`, `failed=false`,
last line wins, bounded), `stats.interrupted_at_ms` is the dead owner's last heartbeat and
`stats.recovery` says whether startup repaired a torn last line (`tail_repaired`) or could
only scan a bounded window (`scan_truncated`). `page_meta(mode=health).network` repeats the
same recording fact with no live session.
Retention (age 7 days/cap 30, plus byte caps) is applied by
`application/network_retention.py`; audit rows carry ids/counts only.

Filters (allowlist): `url_glob`, `url_regex`, `method`, `status`, `kind`, `resource_type`,
`navigation_id`, `since_navigation_id`, `since_seq`, `until_seq`, `failed_only`. Body
paging is `get`-only: `include_body`/`body_limit`/`body_offset` inside `filters` is
`TOOL_ACTION_INVALID`. Records are never embedded in `page_act`/`page_invoke`; those return
`network_seq` only, and `list(since_seq=network_seq)` is the exact follow-up.

Example:

```json
{"name":"page_net","arguments":{"action":"list","session_id":"s_1",
 "filters":{"status":["4xx"],"kind":"http"},"since_seq":128}}
```

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `SESSION_NOT_FOUND`, `SCHEMA_INVALID`,
`LIMIT_EXCEEDED`, `NETWORK_RECORD_NOT_FOUND`, `NETWORK_RECORD_EXPIRED`, `POLICY_BLOCKED`,
`ARTIFACT_WRITE_FAILED`, `ARTIFACT_PERMISSION_UNVERIFIED`. `disk` must be a boolean
(`SCHEMA_INVALID` otherwise) and is only accepted by `clear`. `export` fails closed with
`ARTIFACT_PERMISSION_UNVERIFIED` when the published leaf's mode/DACL cannot be verified.

---

## 2. `page_route`

| Action | Arguments | Result |
|---|---|---|
| `add` | `rule` (`id`, `match`, `mode`, `priority?`, `scope?`, `persist?`, `status?`, `headers?`, `body?`, `to?`, `delay_ms?`), `scope?`, `persist?`, `tab_id?` | the accepted rule + `accepted:true` |
| `list` | `scope?`, `tab_id?` | ranked `rules[]` (priority, then insertion order) |
| `remove` | `rule_id` (or `all` + `scope`), `scope?`, `tab_id?` | `removed` |
| `clear` | `scope` (`tab`\|`session`\|`profile`), `tab_id?` | `cleared` |

`match`: `url_glob`, `url_regex`, `method`, `resource_type`, `frame_id`. `mode`: `allow`,
`block`, `fulfill`, `redirect`, `header`, `delay`. Scope isolation is enforced per
session/tab/profile; a `profile` rule requires `persist:true`. Credential headers
(`authorization`, `cookie`, `proxy-authorization`, …) are `ROUTE_HEADER_FORBIDDEN`; a
private/metadata redirect target is `POLICY_BLOCKED`; a foreign origin is
`ORIGIN_NOT_ALLOWED`. Every accepted/removed rule id is audited (metadata only). No
`replay`/`raw` action exists.

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `SESSION_NOT_FOUND`, `SCHEMA_INVALID`,
`ROUTE_NOT_FOUND`, `ROUTE_DUPLICATE`, `ROUTE_SCOPE_INVALID`, `ROUTE_HEADER_FORBIDDEN`,
`ORIGIN_NOT_ALLOWED`, `POLICY_BLOCKED`, `LIMIT_EXCEEDED`.

Example:

```json
{"name":"page_route","arguments":{"action":"add","session_id":"s_1",
 "rule":{"id":"r_1","match":{"url_glob":"*/analytics*"},"mode":"block"}}}
```

---

## 3. `page_ws`

| Action | Arguments | Result |
|---|---|---|
| `connections` | `kind?` (`ws`\|`sse`), `since_seq?` | `count`, `connections[]` (status, capture, capture_reason, dropped, capped, frame/event counts) |
| `frames` | `connection_id`, `since_seq?`, `limit?`, `include_payload?` (default true), `payload_limit?`, `payload_offset?` | `frames[]` with `uid`/`wire`/`payload`/`payload_encoding`/`payload_cap_exceeded`, `next_payload_offset`, `dropped`, `truncated`, `has_more`, `next_since_seq`; `events[]` index for SSE, `capture`, `capture_reason` |
| `send` | `connection_id`, exactly one of `text`\|`base64`, `opcode?` | `frame_seq`, `opcode`, `bytes`, `recorded:true`, `transmitted:true`, `socket_closed:false`, `delivery:"transmitted"`, `transport:"browser_route"` |
| `close` | `connection_id`, `code?` (default 1000), `reason?` | `closed`, `already_closed`, `code`, `reason`, `recorded:true`, `socket_closed`, `delivery` (`socket_closed`\|`socket_already_closed`), `transport` |

`send` forwards the frame through the routed WebSocket and records it only after the wire
accepted it, so one frame and one audit row exist per accepted call and none per refused
one (ADR 0067). A refused frame is `NETWORK_STREAM_CLOSED` with `details.cause`; a channel
without a routed handle (engine without `route_web_socket`, or an unknown connection id) is
`NETWORK_TRANSMIT_UNAVAILABLE` — never a local-only frame. `close` forwards the close to the
server and then closes the page side; `socket_closed=true` only when the engine accepted it,
and an already-gone wire still closes the tombstone once (`delivery="socket_already_closed"`).
A peer that closes the socket on its own is detected by the next write or at session close,
because Playwright 1.61's `on_close` cannot be used (see ADR 0067 TRADE-OFF).

An SSE response (`Content-Type: text/event-stream`) is registered from its headers (the live
body is never buffered) and captured through the CDP producer
`Network.eventSourceMessageReceived` (ADR 0068). The recorder's response and the CDP
response are joined 1:1 on exact URL equality (fragment dropped) + `text/event-stream`,
bounded to 64 pending offers per side with a 10 s TTL and a 2 s observation window
(250 ms skew tolerance). The first verified link promotes `capture:"available"`; otherwise
the connection stays `capture:"unavailable"` with a named `capture_reason`:
`awaiting_correlation` (producer attached, no link yet), `correlation_ambiguous`,
`no_event_observed` (link timeout or a stale offer; the connection stays open),
`cdp_unavailable` (refused CDP session), `capture_detached` (CDPSession `close` or an
explicit detach), or `no_event_source_producer` (engine without CDP). A CDP response that
never finds a record is counted internally as `missing`, not surfaced as a reason (no
connection exists to name). An event that races the link is replayed in arrival order (a
bounded 64-event per-candidate buffer); a repeated `responseReceived` for one `requestId`
is counted as a duplicate, never a second candidate. Frames carry `wire:"sse"`,
`direction:"received"`, `opcode:"text"`, `event` (`eventName` or `"message"`), `id`
(`eventId`), the complete UTF-8 `data` payload, one stable `uid` (`sse:<request_id>:<n>`)
and appear in callback order. An id-bearing duplicate callback is stored once (an id-less
repeat is a new event); a reconnect with `Last-Event-ID` is a new connection and
redelivered ids are stored on the new stream only.
Close causes: `stream_end` (`loadingFinished`), `network_error` (`loadingFailed`),
`capture_detached` (an unexpected CDP detach) and `session_close` (page/session close). One
event above the 512 KB per-kind cap becomes one id-bearing metadata row
(`payload_cap_exceeded:true`, `capped` +1) instead of an invented truncation. SSE shares the
read surface but has no `send` (`TOOL_ACTION_INVALID`); a send on a closed connection is
`NETWORK_STREAM_CLOSED`; an id outside the session is `NETWORK_STREAM_NOT_FOUND`.
`total_frames` counts each callback once (an SSE event is both a received frame and an
`events[]` entry). Payloads are complete and paged losslessly (a split multi-byte character
falls back to base64 rather than inventing replacements). `send`/`close` audit ids, sizes
and codes only.

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `SESSION_NOT_FOUND`, `SCHEMA_INVALID`,
`LIMIT_EXCEEDED`, `NETWORK_STREAM_NOT_FOUND`, `NETWORK_STREAM_CLOSED`,
`NETWORK_TRANSMIT_UNAVAILABLE`.

Example:

```json
{"name":"page_ws","arguments":{"action":"frames","session_id":"s_1",
 "connection_id":"c_1","payload_limit":4096}}
```

```json
{"name":"page_ws","arguments":{"action":"send","session_id":"s_1",
 "connection_id":"c_1","text":"ping"}}
→ {"frame_seq":7,"opcode":"text","bytes":4,"recorded":true,
   "transmitted":true,"socket_closed":false,"delivery":"transmitted",
   "transport":"browser_route"}
```

---

## 4. `page_transport`

| Action | Arguments | Result |
|---|---|---|
| `status` | — | `proxy`, `tls`, `basic_auth`, `politeness`, `robots`, `apply{scope,requires_new_context,unsupported}` |
| `set_proxy` | `proxy{server, username?, password?, password_ref?, bypass?, fallback_direct?, pac_url?, mode?}` | updated status |
| `clear_proxy` | — | updated status |
| `set_client_cert` | `cert{cert, key_ref, ca_bundle?}` | updated status |
| `set_basic_auth` | `auth{origin, username, password?\|password_ref?, scheme?}` | updated status |
| `clear_basic_auth` | `origin` (exact origin or `all`) | updated status + `cleared` |

Transport is profile-scoped browser-context configuration, never the MCP stdio transport.
`status` returns resolved proxy and Basic-auth values (ADR 0060); private key material stays
a `key_ref` and no key bytes are returned. `file://`/userinfo proxy URLs are
`TOOL_ACTION_INVALID`; a remote PAC needs the operator allowlist (`POLICY_BLOCKED`
otherwise); TLS verification cannot be disabled and the minimum version is TLS 1.2; an
expired/parse-failed client certificate is `TLS_CLIENT_CERT_INVALID`; NTLM/Negotiate is
`HTTP_AUTH_UNSUPPORTED`; a proxy failure fails closed unless `fallback_direct` was explicit.

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `SESSION_NOT_FOUND`, `SCHEMA_INVALID`,
`LIMIT_EXCEEDED`, `POLICY_BLOCKED`, `PROXY_UNAVAILABLE`, `TLS_CLIENT_CERT_INVALID`,
`HTTP_AUTH_UNSUPPORTED`, `RATE_LIMITED`, `ROBOTS_DISALLOWED`,
`ARTIFACT_PERMISSION_UNVERIFIED`. The last one is the fail-closed read gate for
`set_client_cert`/`set_basic_auth` `*_ref` files: a certificate/key/password file whose
mode or DACL cannot be verified is refused before any byte is read.

Example:

```json
{"name":"page_transport","arguments":{"action":"status","session_id":"s_1"}}
```

---

## 5. What this slice does not do

- Route enforcement is live: each context installs one `**/*` handler; modes map to
  `continue`/`abort`/`fulfill`/`redirect`/`header`/`delay` and every non-allow record names
  `intercepted` + `rule_id`. A context is still required for proxy/auth/cert.
- No proxy context recreation and no request replay: `set_proxy` records the profile
  policy and reports `apply.requires_new_context`; the next context creation receives the
  plan. There is no raw HTTP client and no `page_http`/`page_scope`/`page_replay` tool.
- `page_ws(send/close)` reaches the routed browser socket and reports the wire outcome
  (`transmitted`/`socket_closed`/`delivery`/`transport`, ADR 0067). SSE events are captured
  through the CDP producer with a bounded 1:1 URL+mime join (ADR 0068) and a stream that
  cannot be linked says why instead of inventing events; M4 does not add an SSE `send`.
- `page_wait_for(condition=response)` and `network_idle` read the one recorder (no second
  buffer); a response wait defaults to the current `network_seq` and a timeout returns
  `WAIT_TIMEOUT` with the last `network_seq`.
- Route enforcement is live and redirects are DNS-checked: an absolute target must be in
  `PAGEHAND_ROUTE_ALLOWED_ORIGINS`, and every resolved address is checked at add and apply
  time (`POLICY_BLOCKED` for private/metadata). Session/tab rules are released on close;
  profile rules persist.
- Navigation and act traffic obey the profile transport policy (`429` reads only, opt-in
  robots, fail-closed proxy, per-origin pacing). See `TRANSPORT.md` §4.
- Exports carry live values by ADR 0060. Treat them as sensitive; they are POSIX `0600` /
  Windows protected DACL (verified), local-only and never uploaded.

## 6. Errors added by this surface

`NETWORK_RECORD_NOT_FOUND`, `NETWORK_RECORD_EXPIRED`, `NETWORK_STREAM_NOT_FOUND`,
`NETWORK_STREAM_CLOSED`, `ROUTE_NOT_FOUND`, `ROUTE_DUPLICATE`, `ROUTE_SCOPE_INVALID`,
`ROUTE_HEADER_FORBIDDEN`, `PROXY_UNAVAILABLE`, `TLS_CLIENT_CERT_INVALID`,
`HTTP_AUTH_UNSUPPORTED`, `RATE_LIMITED`, `ROBOTS_DISALLOWED`,
`ARTIFACT_PERMISSION_UNVERIFIED` (an export leaf or a `*_ref` credential file whose
mode/DACL cannot be verified). Every one is produced by a production path exercised in the
service or contract tests, including the export fail-closed branch (an injected unverified
sink publishes no leaf and returns `ARTIFACT_PERMISSION_UNVERIFIED`); hints name the owning
tool. Durable recording adds `RECORDING_STATE_INVALID`: the supervisor/machine refused an
illegal lifecycle transition or recovery facts attached to a non-recovered run (raised at
composition/recovery, never by a tool argument; ADR 0069).

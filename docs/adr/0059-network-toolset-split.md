# ADR 0059 — Split the network group into four tools

**Status:** accepted. Agent-visible values within the four tools are owned by ADR 0060
(complete by default; only logs/audit/evidence stay value-free).

## CONTEXT
M4 must give the agent HTTP/WS/SSE records, route rules, stream control and transport
settings. The earlier plan used one `page_network` group tool and floated a
`page_read(mode=network)` variant. Those designs mix four lifecycles (journal, rules,
streams, transport) into one schema, make `page_read` own a non-page resource, and force a
single count (27) that hides where the network surface actually grows.

## OPTIONS
1. **Add `page_read(mode="network")`.** Rejected: it mixes DOM reads with the network
   journal, grows the most-used read tool, and makes it impossible to give network its own
   permissions, limits and tests.
2. **Keep one `page_network` mega-tool.** Rejected: route rules outlive a call, streams have
   cursors and payload limits, transport holds secret references, and records are a bounded
   journal; one action union makes every schema larger and every error less precise.
3. **Split into `page_net`, `page_route`, `page_ws`, `page_transport` inside a `network`
   toolset (chosen).** Records, rules, streams and transport get separate owners, separate
   limits and separate tests, while keeping the native `page_*` naming and `action` style.
4. **Ship a separate proxy application or a raw HTTP client.** Rejected: it leaves the
   browser context, duplicates the agent's terminal, and turns the project into a network
   client rather than a browser harness.

## CHOICE
- `page_net`: `list`, `get`, `summary`, `stats`, `clear`, `export`; filters over URL, method,
  status, kind, resource type, navigation and `since_seq`; bodies on by default and paged;
  complete HAR/NDJSON (ADR 0060).
- `page_route`: `add`, `list`, `remove`, `clear`; `allow`, `block`, `fulfill`, `redirect`,
  `header`, `delay`; match by URL, method, resource type and frame; audited and bounded.
- `page_ws`: `connections`, `frames`, `send`, `close`; WebSocket and SSE; frames bounded,
  payloads on by default and paged (ADR 0060).
- `page_transport`: `status`, `set_proxy`, `clear_proxy`, `set_client_cert`,
  `set_basic_auth`, `clear_basic_auth`; proxy/Basic-auth values are visible in `status`,
  private key material stays a reference (ADR 0060).
- `page_act`/`page_invoke` return only `network_seq`; the agent reads the range with
  `page_net(action=list, since_seq=…)` if it cares.
- Counts: core 16, state 19, network 23, capture 26, trace 27, scenario 29, full 30.
- `page_network` is retired; a compatibility mapping routes its legacy actions to the new
  owners by action name, but it is not registered as a tool.
- M4 adds no replay, raw HTTP client, scope guard, identity matrix, findings or fuzz.

## REASON
The four surfaces have different invariants. A record is immutable once bounded; a rule is
long-lived, ordered and audited; a stream has backpressure and drop accounting; transport is
secret-backed configuration with agent-visible resolved values (ADR 0060). Splitting lets each
one fail closed on its own terms and gives the tests a precise owner. It also keeps `core` at
16 and lets an operator enable the network toolset only when a run needs it, instead of
taxing every turn.

## TRADE-OFF
- The canonical count rises from 27 to 30 and the limits table cap stays at 32; the extra
  three descriptions are paid only in profiles that enable network.
- Four tools mean four schemas to maintain and a compatibility shim for `page_network`.
- `page_act`/`page_invoke` no longer carry a network summary, so an agent that wants network
  detail makes a second call. The cursor makes that call cheap and exact; returning a dump
  would violate the context budget.
- Stream payloads are separate from records, so an agent must know to call `page_ws` after
  seeing a `ws` record. The record carries frame counts to make that discoverable.
- HAR/NDJSON now contain live values (ADR 0060); `0600`, local-only, retention and explicit
  delete are mandatory.

## REVISIT-IF
- MCP gains native namespaces or lazy tool schemas; then the four tools may be grouped for
  discovery without changing ownership.
- Replay becomes a real requirement; add it as an explicit `page_route`/`page_act` action
  under a new ADR, never as an unrestricted HTTP client.
- Transport grows beyond proxy, client cert and origin-scoped Basic auth; split it again
  rather than widening the action union.
- The compatibility mapping for `page_network` outlives one release; remove it and return
  `TOOL_DISABLED` with a migration hint.

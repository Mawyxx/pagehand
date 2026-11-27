# TOOLSETS — consolidated MCP surface (30 tools)

**Status:** design (30 target; 24 implemented 2026-11-26) · **Tier:** PRIME+ · **SSOT for:** the MCP tool surface, action/mode
parameters, toolset profiles, aliases, discovery, context budget for tool descriptions.

**Rule:** capability is not the same as tool count. PageHand exposes **30 canonical
tools**, each with `action`/`mode` and rich parameters. A 100-tool surface is rejected:
it costs context and degrades tool choice. Network is four tools, not one: records,
route rules, streams and transport have separate lifecycles and owners (`NETWORK.md`,
ADR 0059).

---

## 1. Canonical surface (30)

| # | Tool | `action` / `mode` | Purpose |
|---|---|---|---|
| 1 | `page_session` | open/close/list/checkpoint/recover/resume/touch/pin/pause/reload_state | session lifecycle, auth state |
| 2 | `page_nav` | goto/back/forward/reload | navigation; embeds the post-nav page |
| 3 | `page_read` | observe/snapshot/text/outline/ax/find/form/catalog/diff/watch/events/unwatch | all page reads and event streams |
| 4 | `page_act` | `actions[]` batch | low-level typed actions |
| 5 | `page_invoke` | — | semantic form/link invoke |
| 6 | `page_wait_for` | selector/text/url/network_idle/response/mutation/ready/ms (+ response filters: method/url/url_regex/status/kind/resource_type/since_seq, quiet_ms) | server-side wait |
| 7 | `page_extract` | schema/schema_name | typed table/list/grid/form/page extraction |
| 8 | `page_task` | start/status/note/resume/finish/list/cancel | long-task manifest/ledger |
| 9 | `page_foreach` | — | server-side loop over items |
| 10 | `page_collect` | — | paginated collection + dedupe |
| 11 | `page_job` | start/status/result/cancel/list | async long work |
| 12 | `page_reconcile` | — | outcome after `ACTION_OUTCOME_UNKNOWN` |
| 13 | `page_tabs` | list/open/switch/close/recover | tabs/popups |
| 14 | `page_handoff` | request/attach/status/cancel/events | blocking human handoff (M3: loopback `url_fallback`) |
| 15 | `page_dialog` | accept/dismiss | queued dialogs |
| 16 | `page_source` | — | HTML/JS/CSS dump + manifest |
| 17 | `page_net` | list/get/summary/stats/clear/export (`clear` takes `disk?`) | HTTP/WS/SSE records, filters, HAR/NDJSON |
| 18 | `page_route` | add/list/remove/clear | block/fulfill/redirect/header/delay rules |
| 19 | `page_ws` | connections/frames/send/close | WebSocket/SSE streams (send/close through the routed socket, ADR 0067; SSE capture through CDP, ADR 0068) |
| 20 | `page_transport` | status/set_proxy/clear_proxy/set_client_cert/set_basic_auth/clear_basic_auth | proxy, mTLS, origin-scoped HTTP auth |
| 21 | `page_capture` | downloads/download_save/download_delete/download_policy (screenshot/pdf/permissions pending) | download quarantine/jail; contract → `API-DOWNLOADS.md` |
| 22 | `page_profile` | ensure/get/list/clone/archive/delete/export/import/rotate_key | profiles/state |
| 23 | `page_storage` | cookie_* / storage_* / idb_* / cache_* / state_export / state_import / state_prune | cookies/web storage/IDB/caches |
| 24 | `page_secret` | add/fill/status/revoke | ephemeral secret handles |
| 25 | `page_meta` | console/errors/history/timeline/metrics/health | diagnostics |
| 26 | `page_trace` | trace_start/trace_stop/video_start/video_stop/artifacts/clear/retention | trace/video/artifacts |
| 27 | `page_scenario` | record/stop/save/run/list/delete | optional record/replay |
| 28 | `page_schema` | save/get/list/delete | extraction schema registry |
| 29 | `page_eval` | — | optional JS eval, off by default |
| 30 | `page_capabilities` | — | enabled/disabled groups + help pointers |

**Surface status (2026-11-26):** implemented today = **24** (`core` 16, `state` 19,
`network` 23, `capture` 24 of 26 target). `M5-DOWNLOADS` adds `page_capture`
(downloads only), so `capture` is **24 of 26 target** and `full` is **24 of 30, still
UNMET/INVESTIGATE**. Screenshot/PDF/permissions under `capture` and dialog/source stay
pending (`capture_status:"PARTIAL"`); the 30-row table stays the design target (AC-043).
The downloads contract is `API-DOWNLOADS.md`; behaviour is `CAPTURE.md` §3; ADR 0072.

Aliases (`browser_*`) are optional compatibility names mapping to the same owner; they are
not additional tools (`aliases=true|false`).

Network tools (`page_net`, `page_route`, `page_ws`, `page_transport`) return the complete
agent-visible values: headers, bodies, frame payloads and HAR/NDJSON are not masked
(ADR 0060). Logs, audit, trace and evidence remain value-free and are not a second view of
the request. `page_ws(send/close)` transmits through the routed browser socket and closes it, reporting
`transmitted`/`socket_closed`/`delivery`/`transport` from the wire (ADR 0067); an `sse`
connection reports `capture="available"` only after a verified CDP URL+mime link and
otherwise `capture="unavailable"` with a named reason (`awaiting_correlation`,
`no_event_observed`, `correlation_ambiguous`, `cdp_unavailable`, `capture_detached`,
`no_event_source_producer`) instead of fabricated events (ADR 0068). `page_net(action=clear, disk=true)` also removes the selected session/tab
durable segment; retention (7 days/30 cap plus byte caps) is applied by
`application/network_retention.py`.

### 1.1 Canonical names and legacy aliases

Every SSOT document uses the canonical group-tool form. Legacy per-verb names from
pre-consolidation drafts are accepted at the MCP boundary as **aliases** and are normalized
to the same owner; they are not additional tools. ADR-0001…0025 are historical records and
may still mention legacy names; ADR-0026 is the canonical decision.

| Legacy alias | Canonical call |
|---|---|
| `page_session(action=open|close|list|checkpoint|recover|resume|touch|pin|pause|reload_state)` | `page_session(action=…)` |
| `page_navigate` · `page_goto` · `page_back` · `page_forward` · `page_reload` | `page_nav(action=goto/back/forward/reload)` |
| `page_observe` · `page_snapshot` · `page_text` · `page_find` · `page_form` · `page_catalog` · `page_outline` · `page_ax` · `page_diff` · `page_watch` · `page_events` · `page_unwatch` | `page_read(mode=…)` |
| `page_task_start` · `page_task_status` · `page_task_note` · `page_task_resume` · `page_task_finish` · `page_task_cancel` | `page_task(action=…)` |
| `page_job_start` · `page_job_status` · `page_job_result` · `page_job_cancel` · `page_job_list` | `page_job(action=…)` |
| `page_tab_open` · `page_tab_switch` · `page_tab_close` · `page_tab_recover` · `page_tabs_list` | `page_tabs(action=…)` |
| `page_handoff_request` · `page_handoff_attach` · `page_handoff_status` · `page_handoff_cancel` · `page_handoff_events` | `page_handoff(action=…)` |
| `page_route` · `page_routes` · `page_unroute` | `page_route(action=add/list/remove)`; the legacy add-only verb is `add` |
| `page_network` · `page_records` · `page_network_clear` · `page_network_export` | `page_net(action=list/clear/export)` |
| `page_har_export` | `page_net(action=export, format=har)` |
| `page_har_start` · `page_har_stop` | recording is always on; these return `page_net(action=stats)`; use `export` for a file |
| `page_ws_send` | `page_ws(action=send)` |
| `page_proxy` · `page_transport_status` | `page_transport(action=status/set_proxy/clear_proxy/…)` |
| `page_screenshot` · `page_pdf` · `page_download_list` · `page_download_save` · `page_download_policy` · `page_permissions` | `page_capture(action=…)` |
| `profile_ensure` · `profile_get` · `profile_list` · `profile_clone` · `profile_reset` · `profile_delete` · `profile_export` · `profile_import` · `profile_archive` · `profile_rotate_key` · `profile_create` | `page_profile(action=…)` (`profile_create` → `ensure`) |
| `cookie_*` · `storage_*` · `idb_*` · `cache_*` · `state_export` · `state_import` · `state_prune` | `page_storage(action=…)` |
| `secret_create` · `secret_list` · `secret_delete` | `page_secret(action=…)` |
| `page_console` · `page_errors` · `page_history` · `page_timeline` · `page_metrics` · `page_health` | `page_meta(mode=…)` |
| `page_history_export` · `page_timeline_export` | `page_meta(mode=history/timeline, export=true)` |
| `page_trace_start` · `page_trace_stop` · `page_video_start` · `page_video_stop` · `page_artifacts_list` · `page_artifacts_clear` · `page_artifacts_retention` | `page_trace(action=…)` |
| `page_scenario_record` · `page_scenario_save` · `page_scenario_run` · `page_scenario_list` · `page_scenario_delete` | `page_scenario(action=…)` |
| `extract_schema_save` · `extract_schema_get` · `extract_schema_list` · `extract_schema_delete` | `page_schema(action=…)` |

Not tools: `page_revision` is a response field/cache key; the name `page_errors` is also a
response field and event kind (only the legacy tool maps to `page_meta(mode=errors)`);
`page_help` is the `pagehand://help/{tool}/{action}` resource; `page_batch` does not exist
(`page_act` is the batch primitive); `page_handoff_resume` is the console-only return
protocol (`handoff_resume`), never exposed to the agent.

`page_network` is retired in M4 and split across `page_net` (records/clear/export/HAR),
`page_route` (rules) and `page_ws` (send). It is not registered. A client that calls it is
normalized by its `action` during the compatibility window; new code uses the four owners.

`page_read(mode=unwatch)` only removes a server-side watch registration; it does not
mutate the page or remote state, so `page_read` stays `readOnlyHint=true`.

---

## 2. Toolset profiles

`PAGEHAND_TOOLSET=core|state|network|capture|trace|scenario|full|custom` (env/config).

| Profile | Tools | Count |
|---|---|---|
| `core` (default) | session, nav, read, act, invoke, wait, extract, task, foreach, collect, job, reconcile, tabs, handoff, meta, capabilities | 16 |
| `state` | + profile, storage, secret | 19 |
| `network` | + net, route, ws, transport | 23 |
| `capture` | + capture (dialog/source pending) | 24 |
| `trace` | + trace | 27 |
| `scenario` | + scenario, schema | 29 |
| `full` | all incl. eval | 30 |
| `custom` | explicit list | config |

**Implemented today:** `core` 16, `state` 19, `network` 23 and `capture` 24 of the 26
target (downloads only). `full` exposes the same 24 and its 30 design target stays
**UNMET/INVESTIGATE**; `trace` 27 and `scenario` 29 are target surfaces, not claims.
`page_capabilities` reports `core:16`, `state:19`, `network:23`, `capture:24`,
`capture_target:26`, `full:30`, `full_implemented:24`, `state_status:"IMPLEMENTED"`,
`network_status:"IMPLEMENTED"`, `capture_status:"PARTIAL"` and `full_status:"INVESTIGATE"`
— it must never report 30 implemented. `docs/API-M4.md` owns the four network tools
(`page_net`, `page_route`, `page_ws`, `page_transport`); `docs/API-DOWNLOADS.md` owns
`page_capture` downloads.

- `core` is usable for login, observe, act, extract, tables, 50-item tasks, auth handoff.
- `page_handoff` is present in core but **disabled in `autonomy=full`**; it becomes
  callable in `assisted`/`supervised` (`AUTONOMY.md`). Autonomous agents never block on it.
  A call in `autonomy=full` returns `HANDOFF_DISABLED` (policy), not `TOOL_DISABLED`
  (toolset exposure). In M3 the implemented transport is loopback `url_fallback`; native
  console pixels are M7. `request` blocks and returns only a terminal state; `attach`
  replays the stored result within `result_ttl`; `status`/`cancel` work while paused.
- `page_capabilities` returns enabled/disabled tools, groups and `help://` pointers.
- A tool hidden by the toolset profile → `TOOL_DISABLED` with `{group, hint}`; never
  silently execute. Under `core`, `page_profile`/`page_storage`/`page_secret` are disabled.
- `tools/list` reflects the configured profile at startup; the MCP server registers only the
  enabled names.

---

## 3. Action/mode dispatch

Each group tool uses a discriminated union:

```json
{"name":"page_session","arguments":{"action":"checkpoint","session_id":"s_7","include":["storage","idb"]}}
{"name":"page_read","arguments":{"mode":"find","session_id":"s_7","query":{"role":"button","name_contains":"Sign in"}}}
{"name":"page_net","arguments":{"action":"list","session_id":"s_7","filters":{"status":["4xx"],"kind":"http"},"since_seq":128}}
{"name":"page_route","arguments":{"action":"add","session_id":"s_7","rule":{"match":{"url_glob":"/analytics*"},"mode":"block"}}}
```

- `action`/`mode` is required and validated before dispatch.
- Unknown action/mode → `TOOL_ACTION_INVALID` with allowed values.
- Tool descriptions stay short (≤1 KB); full examples live in
  `pagehand://help/{tool}/{action}` resource.
- Per-action schemas are strict; no `additionalProperties`.

---

## 4. Context budget

- Every read/action response carries `context_chars` and `context_budget`.
- Defaults: `page_read(mode=observe)` 4k chars/50 elements; `page_read(mode=snapshot)`
  16k/300; `page_extract` 100 rows; `page_foreach` summary only; `full` is an explicit
  escape hatch.
- Large collections go to `artifact` (NDJSON/JSON) with summary inline.
- Tool descriptions + schemas are part of the budget: 30 tools × short descriptions, not
  100 × 4 KB.
- `detail=minimal|normal|full` on reads/actions; `max_chars`/`max_elements`/`max_rows`.
- `context_chars` is honest and measured; truncation cursor is included.

---

## 5. Why this shape

- One tool per capability group keeps names discoverable and schemas coherent.
- `action`/`mode` parameters preserve all capability without 100 top-level tools.
- Core covers ~90% of agent work, including auth and long tasks.
- Diagnostics/network/trace/scenario are opt-in; they do not tax every turn.
- Aliases are compatibility only; no duplicate semantics.

---

## 6. Limits

| Item | Default | Cap |
|---|---|---|
| canonical tools | 30 | 32 |
| core tools | 16 | 20 |
| description length | 1 KB | 2 KB |
| help resource | on demand | 64 KB |
| toolset groups | 6 | 10 |
| dynamic refresh | off | on |

---

## 7. Tests

- `core` exposes ≤20 tools incl. handoff/task/extract; `full` exposes all 30.
- `network` exposes 23 (core + state + net/route/ws/transport), no duplicate names.
- Disabled tool → `TOOL_DISABLED` with group/hint.
- Unknown `action`/`mode` → `TOOL_ACTION_INVALID` with allowed values.
- `page_capabilities` lists groups and help.
- Alias maps to canonical owner, no duplicate; legacy per-verb names normalize to the
  same call (e.g. `page_snapshot` → `page_read(mode=snapshot)`).
- Description length ≤1 KB; examples available via help resource.
- `context_chars` within budget; large result goes to artifact.
- No tool belongs to two groups; no duplicate names.

---

## 8. Anti-patterns

- Registering 100 tools “because capability”.
- 4 KB descriptions on every turn.
- Mega-tool with no action validation.
- Hiding diagnostics in core or forcing network/trace on every agent.
- Alias with different semantics.
- Inline 1000-row results.

---

*End of TOOLSETS.*

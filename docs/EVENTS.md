# EVENTS — revisions, watch, diff, subscriptions

**Status:** design · **Tier:** PRIME+ · **SSOT for:** page revisions, incremental reads,
`page_read(mode=watch)`, MCP subscriptions, snapshot cache and delta delivery.

`STABILITY.md` owns navigation/readiness and the `NavigationEpoch`. This file owns how
changes are represented, observed and delivered without re-sending a full page.

---

## 1. Why revisions

A full `PageModel` on every step is expensive for large pages and wastes context. The agent
needs a cheap answer to "what changed?" and a way to wait for change without sleeping.

---

## 2. Revision model

Per tab:

```json
{
  "tab_id": "t_1",
  "navigation_id": "nav_12",
  "dom_revision": 44,
  "network_seq": 118,
  "console_seq": 9,
  "trace_seq": 57,
  "page_revision": "nav_12:44:118:9:57"
}
```

- `navigation_id` — document/history navigation (`STABILITY.md` §2.1).
- `dom_revision` — throttled MutationObserver counter.
- `network_seq` / `console_seq` — record ordinals.
- `trace_seq` — action journal ordinal.
- `page_revision` is the composite key; any component change makes it new.
- Revisions are monotonic per tab and never reused.
- M2: the DOM component is the adapter-owned full-page `page_signature()` (url, ready state,
  element/text counts, console/page-error counters, navigation epoch, cheap content digest),
  not the truncated read model. Changing `max_elements`/`max_chars` does not move the revision.

---

## 3. Snapshot cache

Cache key:

```
(tab_id, navigation_id, dom_revision, viewport, scroll_x, scroll_y,
 text_policy_hash, element_policy_hash)
```

- Same key → `cached=true`, no re-extraction.
- `dom_revision` changed → re-extract; if extraction races the DOM, retry once
  (`stable=false` if it still changes).
- Cache is bounded (per session and bytes); eviction is explicit in `page_meta(mode=health)`.

---

## 4. Delta read

`page_read(mode=snapshot, delta=true, since_revision="nav_12:44:…")` returns only changes:

```json
{
  "page_revision": "nav_12:45:118:9:57",
  "base_revision": "nav_12:44:118:9:57",
  "navigation_changed": false,
  "elements": {"added": [], "removed": [], "changed": [{"id":"el_…","fields":["value"]}]},
  "text": {"added": [], "removed": [], "changed": [{"id":"tx_…"}]},
  "counts": {"elements": 42, "forms": 1},
  "stable": true
}
```

- If `since_revision` is older than the retained window → `REVISION_EXPIRED`, caller takes
  a full snapshot.
- Delta never replaces a full model for the first read.

---

## 5. Watch

`page_read(mode=watch, session_id, tab_id?, events[], duration_ms?, cursor?)`:

```json
{
  "session_id": "s_7", "tab_id": "t_1",
  "events": ["navigation", "dom_mutation", "console", "page_error",
             "request", "response", "dialog", "download", "crash"],
  "filters": {"url_regex": "/api/", "resource_type": ["xhr", "fetch"]},
  "duration_ms": 60000,
  "cursor": null
}
```

Returns:

```json
{"watch_id":"w_3","cursor":"…","page_revision":"nav_12:44:…","delivery":"mcp_notifications"}
```

- Events are buffered in a bounded ring per tab (default 2000).
- Delivery:
  - MCP `notifications/resources/updated` on `pagehand://sessions/{id}/events` when the
    client subscribes;
  - pull via `page_read(mode=events, watch_id, cursor, limit)` if notifications are unavailable.
- Coalesce `dom_mutation` events: at most one per `settle_ms` window, carrying the latest
  revision.
- `page_read(mode=unwatch, watch_id)` stops buffering for that watch (global ring remains bounded).
- Watch never injects instructions; page text is data.

### 5.1 Event shapes

```json
{"seq":118,"tab_id":"t_1","kind":"navigation","navigation_id":"nav_12",
 "from":"…","to":"…","status":200,"at_ms":…}
{"seq":119,"kind":"dom_mutation","dom_revision":44,"count":3}
{"seq":120,"kind":"console","level":"error","text":"…","url":"…","line":12}
{"seq":121,"kind":"page_error","message":"…","stack":"…"}
{"seq":122,"kind":"request","request_id":"req_9","method":"GET","url":"…","resource_type":"xhr"}
{"seq":123,"kind":"response","request_id":"req_9","status":200,"mime_type":"application/json"}
{"seq":124,"kind":"dialog","dialog_type":"confirm","message":"…"}
{"seq":125,"kind":"download","download_id":"d_1a2b3c4d","state":"completed","bytes":4096,"suggested_filename":"report.zip"}
{"seq":126,"kind":"crash","scope":"tab"}
```

`download` is the kind added by M5-DOWNLOADS (`EventKind.DOWNLOAD`; implemented
2026-11-26, ADR 0072): one event per terminal transition
(`completed|blocked|failed|canceled|saved|deleted|expired|discarded`), carrying
`download_id`, `state`, `bytes` and the `suggested_filename` as data. The event
never carries the URL or content; both live in the `page_capture` result.
`dialog` and `crash` remain declared kinds outside this slice.

No values, cookies, tokens or body content in events; bodies and records are read via
`page_net` (`NETWORK.md`), never duplicated into the event ring.

**M2 status:** the ring, push/pull agreement and coalescing are implemented. `request` and
`response` were declared kinds but the browser adapter exposed no network signal, so
`page_read(mode=events)` reported those two components as `unavailable` instead of inventing
them (`docs/adr/0032-m2-event-adapter-signal.md`).

**M4 status:** `page_net` and the event ring share one recorder. When M4 lands, `request`
and `response` become real, metadata-only events and ADR 0032 is closed; there is no second
buffer. A durable recording crash is **not** an event: the `crash` kind is a tab-scope
browser event, while "the previous process died mid-record" is a fact about the disk root
and is reported by `page_meta(mode=health).network.recording` / `page_net(action=stats)`
(ADR 0069).

---

## 6. One-call observation

`page_read(mode=observe, session_id, tab_id?, scope="main", include_hidden=false)` is the ergonomic
default for the `observe → act → observe` loop:

```json
{
  "page_revision": "nav_12:44:118:9:57",
  "url": "…", "final_url": "…", "title": "…", "status": 200,
  "ready_state": "complete", "navigation": {"navigation_id":"nav_12"},
  "counts": {"elements": 42, "forms": 1, "text_blocks": 31},
  "forms": [{"id":"f_1","action":"/register","method":"POST","fields":5,"submit":"el_…"}],
  "key_elements": [{"id":"el_…","kind":"submit","name":"Create account","stability":"high"}],
  "text_summary": "…",                 # bounded, boilerplate-reduced outline
  "text_cursor": null,
  "console": {"errors":0,"warnings":1},
  "page_errors": [],
  "suggested_actions": [               # computed from the model, never from page text
    {"id":"el_…","op":"invoke","label":"Create account","risk":"medium"}
  ]
}
```

- `text_summary` is an outline (headings/landmarks/forms) plus a bounded text slice; full
  text via `page_read(mode=text)`.
- `suggested_actions` are derived deterministically from roles/forms/links; they are hints,
  not instructions. Page text cannot add a suggested action.
- `page_read(mode=observe)` is read-only and uses the cache.

---

## 7. Pagination and revisions

- `page_read(mode=text, cursor, max_chars)` and `page_read(mode=snapshot, cursor, max_elements)` are
  revision-scoped: a cursor from an older `page_revision` → `CURSOR_INVALID`.
- Cursors are opaque: `{tab_id, page_revision, block_index, char_offset, hash}`.
- `next_cursor=null` means complete; `truncated=false` only then.

---

## 8. Limits

| Item | Default | Cap |
|---|---|---|
| event ring per tab | 2000 | 10000 |
| watch duration | 60 s | 30 min |
| delta window | last 20 revisions | config |
| cache per session | 50 MB | 200 MB |
| events per pull | 200 | 1000 |
| `text_summary` | 4000 chars | 12000 |

---

## 9. Tests

- `page_revision` changes on navigation/mutation/network/console;
- unchanged page returns `cached=true`;
- delta contains exactly the changed ids;
- old `since_revision` → `REVISION_EXPIRED`;
- watch delivers navigation/console/request events, coalesces mutations;
- MCP notification and pull delivery agree;
- cursor from older revision → `CURSOR_INVALID`;
- `page_read(mode=observe)` suggests only model-derived actions;
- watch overhead stays within perf budget.

---

## 10. Anti-patterns

- Re-sending the full model when only one field changed.
- Silent cache reuse across navigations.
- Watch that streams page text as instructions.
- Cursor that survives a revision change.
- `suggested_actions` influenced by page text.

---

*End of EVENTS.*

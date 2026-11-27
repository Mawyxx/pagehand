# OBSERVABILITY — trace, video, timeline, failure artifacts, metrics

**Status:** design · **Tier:** PRIME+ · **SSOT for:** Playwright trace, video, timeline,
failure artifacts, runtime metrics, retention.

`STABILITY.md` §9 owns the always-on action journal and `page_meta(mode=history)`; this file owns the
heavier debugging artifacts and the timeline that merges them.

---

## 1. Always-on vs opt-in

| Artifact | Default | Cost |
|---|---|---|
| action journal (`page_meta(mode=history)`) | always on | tiny, bounded ring |
| console/pageerror ring | always on | small, bounded |
| network ring | always on | bounded; complete values in the agent view, logs value-free |
| navigation timeline | always on | small |
| Playwright trace | opt-in (`page_trace(action=trace_start)`) | medium/large |
| video | opt-in (`page_trace(action=video_start)`) | large |
| failure artifacts | opt-in config | medium |
| metrics snapshot | on request | tiny |

---

## 2. Trace

`page_trace(action=trace_start, session_id, tab_id?, screenshots=true, snapshots=true, sources=false)`
→ `trace_id`.
`page_trace(action=trace_stop, session_id)` → `{path, bytes, duration_ms, truncated}`.

- Uses Playwright tracing; path `runtime/trace/<session_id>/<trace_id>.zip`.
- Size cap 100 MB; on overflow stop with `truncated=true`.
- Contains page snapshots, network, console, sources optionally; may include secrets in
  requests/DOM. Marked sensitive; POSIX `0600` / Windows protected DACL (verified); never uploaded.
- Trace never replaces the action journal; it is a debugging artifact.

---

## 3. Video

`page_trace(action=video_start, session_id, tab_id?, size="1280x720")`.
`page_trace(action=video_stop, session_id)` → path + bytes.

- WebM per tab; path `runtime/video/<session_id>/<tab_id>.webm`.
- Size cap 200 MB; `truncated` and auto-stop.
- Deleted on session close unless `keep_video=true`.
- Sensitive: may show secrets/PII; POSIX `0600` / Windows protected DACL (verified); no upload.

---

## 4. Timeline

`page_meta(mode=timeline, session_id, tab_id?, since_seq?, limit=200)` merges:

```json
[
 {"seq":40,"kind":"navigation","navigation_id":"nav_7","url":"…","status":200,"at_ms":0},
 {"seq":41,"kind":"action","tool":"page_invoke","element_id":"el_…","result":"ok","duration_ms":740},
 {"seq":42,"kind":"request","request_id":"req_9","method":"POST","url":"…","status":303,"at_ms":"/>
 {"seq":43,"kind":"console","level":"error","text":"…","at_ms":…},
 {"seq":44,"kind":"page_error","message":"…","at_ms":…}
]
```

- Cursor by `seq`; bounded ring (default 5000, cap 20000).
- No values/secrets; URLs sanitized of credentials.
- `page_meta(mode=history)` is the action-only view; `page_meta(mode=timeline)` is the merged view.

---

## 5. Failure artifacts

Config `observability.on_failure = off|screenshot|bundle` (default `screenshot` for
PRIME+):

- `screenshot` — viewport PNG at failure.
- `bundle` — screenshot + sanitized DOM source + console/pageerrors + network metadata +
  current `PageModel` summary, under `runtime/failure/<session_id>/<seq>/`.
- Bundle is POSIX `0600` / Windows protected DACL (verified), size-capped (20 MB), and linked from the error as `artifacts[]`.
- Never include request bodies or storage values by default.

---

## 6. Metrics

`page_meta(mode=metrics, session_id?)`:

```json
{
 "snapshot": {"count":120,"p50_ms":180,"p95_ms":420,"p99_ms":900,"max_bytes":820000},
 "actions": {"count":40,"errors":2,"p95_ms":300},
 "network": {"requests":800,"failed":3,"bytes":1200000},
 "console": {"errors":2,"warnings":5,"page_errors":1},
 "cache": {"hits":30,"misses":90},
 "sessions": 2, "memory_mb": 480
}
```

- Metrics are in-memory per process; reset on restart.
- No labels with URLs/user ids (cardinality); only counters/histograms with bounded labels.
- `page_meta(mode=health)` (RUNTIME.md) is the process view; `page_meta(mode=metrics)` is the workload view.

---

## 7. Retention

- Trace/video/failure bundles: default 24 h, max 7 days; size cap per session 1 GB.
- Action journal: 5000 entries per session (cap 50000); optional durable NDJSON
  `page_meta(mode=history, export=true, session_id, path?)` with POSIX `0600` / Windows protected DACL (verified) and redaction.
- Timeline: 5000 entries (cap 50000); `page_meta(mode=timeline, export=true)` for long audits.
- Network bodies: not retained by default; durable network recording is `NETWORK.md` §2.1.
- `page_trace(action=artifacts, session_id)` / `page_trace(action=clear, session_id)`.
- Deleting a profile deletes its trace/video/state unless `keep_artifacts=true`.
- Retention is configurable per artifact class; `page_trace(action=retention)` shows policy.

---

## 8. Security

- Traces/videos/screenshots are sensitive; POSIX `0600` / Windows protected DACL (verified); no upload.
- Redact `Authorization`, cookies, tokens from timeline/errors; never from trace/video
  content (document that they are sensitive by design).
- `redact_url` denylist (`code`, `state`, `SAMLResponse`, `access_token`, `id_token`,
  session ids) applies to errors, history, timeline, metrics labels, HAR, NDJSON and
  support bundles; headers use a denylist (`authorization`, `cookie`, `set-cookie`).
- Failure bundles omit bodies/storage by default.
- Metrics never use unbounded labels.

---

## 9. Tests

- trace start/stop produces zip; size cap; path POSIX `0600` / Windows protected DACL (verified);
- video start/stop; auto-stop; delete on close;
- timeline merges navigation/action/network/console in order; cursor works;
- failure screenshot/bundle on error; no bodies by default;
- metrics counts/percentiles; no URL labels;
- retention deletes old artifacts;
- no secret in timeline/logs.

---

## 10. Anti-patterns

- Trace/video always on for every session.
- Uploading trace/video.
- Timeline containing request bodies or cookies.
- Metrics labeled by user id/URL.
- Failure bundle including all storage.

---

*End of OBSERVABILITY.*

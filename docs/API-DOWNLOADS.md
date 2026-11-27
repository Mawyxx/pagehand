# API — downloads (`page_capture` download actions + `page_wait_for`)

**Status:** implemented (M5-DOWNLOADS, 2026-11-26) · **Tier:** PRIME+
**Machine-readable twin:** `openapi/mcp-tools.yaml` (the `page_capture` entry is
generated from the same contract and cross-checked by `spec-parity-gate`).
**SSOT:** behaviour/policy → `docs/CAPTURE.md` §3; structure/maps →
`design/ARCH-DOWNLOADS.md`; security → `design/SECURITY-DOWNLOADS.md`; locked
tests → `design/TDD-LOCK-DOWNLOADS.md`.
**Decision:** ADR 0072 (browser-initiated download + quarantine jail; no raw HTTP
client, no separate tool).

**Implemented surface:** `core` 16 · `state` 19 · `network` 23 · **`capture` 24 of 26
target** (`page_capture` is one tool; screenshot/PDF/permissions remain pending) · `full`
30 target, **UNMET/INVESTIGATE**. Under `core`/`state`/`network`, `page_capture` is
`TOOL_DISABLED{group:"capture"}` and never executes.

**Value boundary (ADR 0060):** the tool returns complete agent-visible values —
the suggested filename, the URL, the local path, bytes and sha256. Audit, trace
and evidence carry ids/states/sizes/reason classes only; no filename, URL or
content. Downloaded bytes are untrusted data; the tool never opens, executes,
scans or uploads them.

Every action has its own strict argument set. A field that belongs to another
action, or any unknown field, is `TOOL_ACTION_INVALID` before a dispatch claim.
No action accepts `additionalProperties`, a URL to fetch, a filesystem path, an
owner, a mode or an ACL.

---

## 1. `page_capture`

| Action | Arguments | Result |
|---|---|---|
| `downloads` | `state?` (list), `since_seq?`, `limit?` (1–200, default 50), `cursor?` | `downloads[]`, `count`, `next_cursor`, `has_more`, `policy` (short) |
| `download_save` | `download_id`, `name?` (≤180), `overwrite?` (default false) | `download_id`, `state`, `filename`, `path`, `bytes`, `sha256`, `mime`, `already_saved`, `security` |
| `download_delete` | exactly one of `download_id` / `all=true` | `deleted`, `files_deleted`, `bytes_freed`, `truncated`, `remaining`, `already_deleted?` |
| `download_policy` | — | effective policy, usage, quarantine flags, diagnostics |

`session_id` is required for every action. There is no `tab_id` in v1: the
session owns one live page, and a popup download is attributed to the opener
session. Multi-tab is M6.

### 1.1 `downloads`

Lists this session's download records, newest first.

```json
{"name":"page_capture","arguments":{
  "action":"downloads","session_id":"s_1",
  "state":["completed"],"since_seq":7,"limit":20
}}
```

Result (one record):

```json
{
  "download_id": "d_1a2b3c4d",
  "seq": 8,
  "state": "completed",
  "suggested_filename": "report.zip",
  "suggested_truncated": false,
  "filename": null,
  "url": "https://example.test/files/report.zip?token=…",
  "url_kind": "https",
  "url_truncated": false,
  "page_url": "https://example.test/files",
  "at_ms": 1730000000000,
  "completed_ms": 1730000001200,
  "bytes": 4096,
  "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "mime": "application/zip",
  "mime_source": "network_record",
  "path": null,
  "reason": null
}
```

- `state` enum: `observed`, `in_progress`, `completed`, `blocked`, `failed`,
  `canceled`, `saving`, `saved`, `deleted`, `expired`, `discarded`.
- `seq` is the per-session download sequence (1..N), independent of
  `network_seq`. `since_seq` means `seq > since_seq`.
- `filename`/`path` are `null` until `download_save` publishes the file.
- `suggested_filename` is the browser-provided value, returned as data (the path
  never uses it unsanitized) and capped at 1024 chars
  (`suggested_truncated=true` beyond). `filename` is the sanitized published name.
- `url`/`page_url` are complete in the tool result (ADR 0060) up to 4096 chars
  (`url_truncated=true` beyond) and are redacted in sinks. A `data:` URL is
  stored as `data:[omitted]` (`url_kind="data"`) because its bytes are the file;
  a `blob:` URL keeps its origin/uuid form. `url_kind` is
  `http|https|blob|data|other`.
- `mime` is `null` unless a unique network response record supplies it;
  `mime_source` is `network_record` or `unknown`. MIME never gates a save.
- `reason` is a bounded class: `size_limit`, `file_limit`, `quota_limit`,
  `engine_error`, `no_path`, `network_error`, `bridge_error`, `save_error`,
  `session_close`, `retention`.
- `policy` in the list result is the short form: `enabled`, `max_bytes`,
  `max_files`, `quota_bytes`, `retention_ms`, `used_files`, `used_bytes`.
- The record set is bounded: at most `max_files` records that own bytes plus 64
  fileless terminal records (`blocked`/`failed`/`canceled`/`discarded`). Older
  fileless rows are evicted and counted as `diagnostics.records_evicted`; a
  `saved` row is never evicted.

Errors: `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, `SESSION_NOT_FOUND`,
`SESSION_EXPIRED`, `SCHEMA_INVALID`, `LIMIT_EXCEEDED`.

### 1.2 `download_save`

Publishes a `completed` record into the session jail. This is the only action
that writes a durable file and the only action that can produce a `path`.

```json
{"name":"page_capture","arguments":{
  "action":"download_save","session_id":"s_1","download_id":"d_1a2b3c4d",
  "name":"q4-report.zip","overwrite":false
}}
```

Result:

```json
{
  "download_id": "d_1a2b3c4d",
  "state": "saved",
  "filename": "q4-report.zip",
  "path": "<absolute>/runtime/downloads/a1b2c3d4e5f6a7b8/s_1/q4-report.zip",
  "bytes": 4096,
  "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "mime": "application/zip",
  "already_saved": false,
  "quarantine": true,
  "auto_open": false,
  "upload": false,
  "security": {"mechanism": "posix_mode|windows_dacl", "verified": true,
                "mode": 384, "aces": []}
}
```

Rules:

- `name` is optional; the sanitized `suggested_filename` is the fallback. A
  caller-supplied `name` is **strict**: it must be a safe leaf (no `..`,
  separator, absolute path, NUL/control, Windows-invalid char or reserved
  device); otherwise `DOWNLOAD_PATH_INVALID`, never a silent rewrite. The
  browser `suggested_filename` goes through the total sanitizer (truncated, never
  an error). The path is always
  `<download_root>/<profile_key>/<session_id>/<sanitized>`; `<profile_key>` is
  `sha256(profile_id)[:32]` (128-bit). `path` is returned absolute (the resolved jail
  leaf).
- `overwrite=false` never truncates an existing file; a collision gets
  `stem (1).ext` … up to 100 attempts, then `stem-<download_id>.ext`.
  `overwrite=true` replaces only a regular file inside the jail and is audited.
  It is refused if the target is another live `saved` record's `path`; delete
  that record first.
- `already_saved=true` returns the same `path`/`bytes`/`sha256` and writes no
  second file/audit row. If the file disappeared out-of-band, the record becomes
  `expired` and the call returns `DOWNLOAD_NOT_FOUND`; a stale path is never
  returned.
- The publish order is temp → harden → sha256 → replace → independent verify.
  A failure leaves the record `completed` and returns a named error; no partial
  or unverified path is ever returned.
- `bytes`/`sha256` describe the exact published file. Zero bytes is valid.

Errors: `DOWNLOAD_NOT_FOUND` (unknown or other-session id),
`DOWNLOAD_NOT_READY` (`observed`/`in_progress`/`saving`/`failed`/`canceled`),
`DOWNLOAD_TOO_LARGE` (`blocked(size_limit)`), `DOWNLOAD_LIMIT`
(`blocked(file_limit|quota_limit)` or quota on save), `DOWNLOAD_PATH_INVALID`
(traversal/absolute/reserved-stem repair failed/symlink/non-regular target),
`DOWNLOAD_SAVE_FAILED` (I/O after a valid target),
`ARTIFACT_PERMISSION_UNVERIFIED` (mode/DACL read-back failed; target removed),
`DOWNLOAD_BLOCKED` (policy disabled), `SCHEMA_INVALID`, `LIMIT_EXCEEDED`.

### 1.3 `download_delete`

Deletes published bytes now.

```json
{"name":"page_capture","arguments":{
  "action":"download_delete","session_id":"s_1","download_id":"d_1a2b3c4d"
}}
```

Result: `{"download_id":"d_1a2b3c4d","deleted":true,"files_deleted":1,
"bytes_freed":4096,"truncated":false,"remaining":null}`. A second call:
`{"deleted":false,"already_deleted":true,"files_deleted":0,"bytes_freed":0,
"truncated":false,"remaining":null}`. A published file
that disappeared out-of-band is treated as already deleted (state `deleted`, no
error); the tool never claims to have freed bytes it did not free.

`all=true` deletes every published file under **this profile's** root
(`<download_root>/<profile_key>/`, including earlier sessions of the same
profile), bounded by `max_files`, and is audited once. When the bound stops the
pass the result carries `truncated=true` and `remaining` = the exact count of
published leaves left, so a second `all=true` call finishes the job; a
non-truncated call returns `truncated=false`/`remaining=null`. It never touches
another profile or the staging directory. Exactly one of `download_id` /
`all=true` is required. Delete works even when `downloads_enabled=false`
(cleanup is always allowed). Deleting a fileless terminal record
(`blocked`/`failed`/`canceled`) is a no-op success (`deleted=false`,
`already_deleted=true`).

After the store pass, a **current-session** `saved` record is marked `deleted`
only when its published path is actually gone (out-of-band removal, or removed by
this pass). A live file left behind by a truncated pass stays `saved` with its
path intact — no delete is fabricated and no stale saved path survives. A sibling
live session of the same profile is impossible (`PROFILE_BUSY`), so this session's
ledger is the only one that can name a saved path under the profile key; a
`delete(all=true)` therefore cannot strand a live sibling record.

Errors: `DOWNLOAD_NOT_FOUND` (unknown id), `TOOL_ACTION_INVALID` (both/neither),
`SCHEMA_INVALID`.

### 1.4 `download_policy`

Read-only. Reports the effective process policy and the disk truth.

```json
{"name":"page_capture","arguments":{"action":"download_policy","session_id":"s_1"}}
```

Result:

```json
{
  "enabled": true,
  "root": "runtime/downloads",
  "max_bytes": 1073741824,
  "max_files": 100,
  "quota_bytes": 4294967296,
  "retention_ms": 604800000,
  "staging_ttl_ms": 86400000,
  "staging_mode": "persistent",
  "engine_temp_outside_jail": false,
  "extensions": "any",
  "quarantine": true,
  "auto_open": false,
  "upload": false,
  "execute": false,
  "used_files": 2,
  "used_bytes": 3145728,
  "staging_bytes": 1048576,
  "diagnostics": {
    "early_dropped": 0,
    "popup_rejected": 0,
    "late_callbacks": 0,
    "records_evicted": 0,
    "sweep_truncated": false,
    "last_sweep_ms": 1730000000000
  }
}
```

`used_*`/`staging_bytes` are recounted from disk (the disk is the SSOT), not from
a counter. `used_bytes` is **published** bytes; `staging_bytes` is the persistent
staging (or the byte-owning unsaved records in ephemeral mode); `used_files` is
published files + byte-owning records. Completion admission counts
`used_bytes + staging_bytes + bytes`; save admission counts `used_bytes + bytes`
(the staging copy is about to be removed). The action accepts no setter:
caps/retention/root are operator config. Files published by an earlier session
of the same profile count in `used_*` but have no record in `downloads`;
`download_delete(all=true)` clears them.
A disabled policy reports `enabled=false` and an empty `downloads` list; it does
not fabricate `blocked` rows, because `accept_downloads=false` denies before a
`Download` object exists.

Errors: `TOOL_ACTION_INVALID`, `SESSION_NOT_FOUND`, `CONFIG_INVALID` (only if the
effective config is invalid at composition; the tool does not mutate it).

`staging_mode` names where the engine writes the body before `download_save`:

| Value | Meaning | Jail/quota claim |
|---|---|---|
| `persistent` | the engine writes `<download_root>/<profile_key>/.staging/<session>/<epoch>/` | inside the jail, counted in `staging_bytes`; `engine_temp_outside_jail=false` |
| `engine_temp` | an ephemeral context has no `downloads_path`; Playwright owns the temp | the pre-save body is **outside** the jail and quota; `engine_temp_outside_jail=true`. Only the `download_save` `.part` leaf is jailed |

No jail is claimed for the ephemeral engine temp. A hard kill can leave an OS-temp
orphan outside the jail; that residual is stated in `docs/CAPTURE.md` §3.1.

### 1.5 Suspend / resume

`suspend` (and an idle suspend) finalizes this session's **unsaved** records —
`completed` → `discarded`, `observed`/`in_progress` → `canceled` — drops the old
persistent staging epoch and closes pending waits. `saved` records and their
`download_id`/`path`/`sha256` are **kept**: `resume` does not clear the ledger, so
`downloads` still lists the saved id and `download_save` on it returns
`already_saved=true` (no second file, no second audit row). `close` is different:
it runs the full release, which finalizes unfinished records and drops the
session's ledger. Use `suspend`/`resume` for a checkpointed pause; use `close` only
when the session is finished.

---

## 2. `page_wait_for(condition="download")`

Additive condition. It resolves on the first **terminal** record, without sleep.

```json
{"name":"page_wait_for","arguments":{
  "session_id":"s_1","condition":"download","timeout_ms":10000,
  "download_state":["completed"],"since_seq":7
}}
```

| Filter | Type | Meaning |
|---|---|---|
| `download_id` | string | wait for this exact record |
| `download_state` | list | terminal states to accept; default `completed,saved,failed,blocked,canceled` |
| `since_seq` | integer | only records with `seq > since_seq` |

Result:

```json
{"condition":"download","matched":true,"download_id":"d_1a2b3c4d",
 "state":"completed","bytes":4096,"suggested_filename":"report.zip",
 "elapsed_ms":812}
```

- `matched=true` requires a real terminal record; a timeout is
  `WAIT_TIMEOUT{condition:"download",timeout_ms,seen}` and never a fake match.
- A `failed`/`blocked` record is a valid match: the caller decides from `state`
  and `reason`.
- `download` joins `selector=`, `text=`, `url=`, `network_idle`, `response`,
  `mutation`, `ready=`, `ms=`; it is rejected with `TOOL_ACTION_INVALID` when
  the downloads service is not composed.

---

## 3. State machine

```
observed → in_progress → completed → saving → saved → deleted | expired
   │            │            │
   │            ├→ failed    ├→ discarded (close/TTL)
   │            └→ blocked   └→ completed (save error)
   └→ canceled (close before body)
```

- `blocked` reasons: `size_limit`, `file_limit`, `quota_limit`.
- A blocked/oversized staging copy is deleted; no final file exists.
- `saved` is the only state with a durable `path`.
- Terminal re-entry: `download_save` on `saved` is idempotent; delete on
  `deleted` is idempotent; no transition creates a second side effect.

---

## 4. Error catalogue (download-specific)

| Code | Class | Retryable | Notes |
|---|---|---|---|
| `DOWNLOAD_BLOCKED` | policy | no | `enabled=false`; engine deny, no file |
| `DOWNLOAD_NOT_FOUND` | lookup | no | unknown id **or another session's id** |
| `DOWNLOAD_NOT_READY` | state | no | save from a non-completed state; details.state |
| `DOWNLOAD_TOO_LARGE` | bound | no | `bytes > max_bytes`; staging deleted |
| `DOWNLOAD_LIMIT` | bound | no | `max_files` / quota |
| `DOWNLOAD_FAILED` | engine | no | download body failed; no path |
| `DOWNLOAD_SAVE_FAILED` | I/O | no | publish failed after a valid target; record stays completed |
| `DOWNLOAD_PATH_INVALID` | security | no | traversal/absolute/symlink/non-regular/overwrite refusal |
| `ARTIFACT_PERMISSION_UNVERIFIED` | security | no | reused secure-file owner; target deleted |

`DOWNLOAD_NOT_FOUND` is deliberate for a foreign id: no existence oracle across
sessions. `details` never contains a resolved path outside the jail.

---

## 5. Toolset and counts

| Profile | Tools | Note |
|---|---|---|
| `core` | 16 | no capture |
| `state` | 19 | core + profile/storage/secret |
| `network` | 23 | state + net/route/ws/transport |
| `capture` | **24 of 26 target** | network + `page_capture` (downloads only); screenshot/PDF/permissions pending |
| `full` | 30 target | **UNMET/INVESTIGATE** — 24 after this slice |

`page_capabilities` must report `capture:24`, `capture_target:26`,
`capture_status:"PARTIAL"`, `full:30`, `full_status:"INVESTIGATE"` once the
slice lands. It must not claim 26 or 30 green. `page_capture` under a
non-capture profile is `TOOL_DISABLED{group:"capture",
hint:"set PAGEHAND_TOOLSET=capture"}`.

---

## 6. Examples

### 6.1 Download and save a CSV

```json
{"name":"page_act","arguments":{"session_id":"s_1","actions":[
  {"kind":"click","selector":"#export"}]}}
```

```json
{"name":"page_wait_for","arguments":{"session_id":"s_1",
 "condition":"download","timeout_ms":15000}}
```

```json
{"name":"page_capture","arguments":{"session_id":"s_1",
 "action":"download_save","download_id":"d_1a2b3c4d"}}
```

### 6.2 Delete one file

```json
{"name":"page_capture","arguments":{"session_id":"s_1",
 "action":"download_delete","download_id":"d_1a2b3c4d"}}
```

### 6.3 Inspect policy after a quota refusal

```json
{"name":"page_capture","arguments":{"session_id":"s_1","action":"download_policy"}}
```

---

*End of API-DOWNLOADS.*

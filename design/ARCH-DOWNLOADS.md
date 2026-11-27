# ARCH — M5 downloads (agent-initiated file capture from the browser)

**Task:** `M5-DOWNLOADS` · **Tier:** PRIME+ · **adoption_mode:** greenfield
**Status:** DESIGN FROZEN at PHASE 0.5 (no production code claimed by this file).
**Standard:** `Mawyxx Prime V7.0.md` (sha256
`ba9a22ab6a31879322491e94bfe08dedb9d7a0316b7b71a6045650ceaa5c513a`), §1.3/§1.3a,
§4.13a.
**Accepted context:** ADR 0026 (consolidated surface), ADR 0059 (toolset split),
ADR 0060 (agent-visible values complete; sinks value-free), ADR 0070 (verified
at-rest protection), ADR 0072 (this slice's decision).
**SSOT split:** behaviour/policy → `docs/CAPTURE.md` §3; tool args/results/errors →
`docs/API-DOWNLOADS.md`; security → `design/SECURITY-DOWNLOADS.md`; locked tests →
`design/TDD-LOCK-DOWNLOADS.md`. This file owns the structure and the maps.

---

## 0. Scope

### In scope

- Capture **browser-initiated** downloads of **any file type and extension**:
  `Content-Disposition: attachment`, a direct file navigation, a `blob:`/`data:`
  URL created by page script, a JS-generated file, repeated/parallel downloads,
  popup-initiated downloads (bounded), iframe/page downloads.
- List, save to a local jail, delete, and report policy/usage through
  **`page_capture`** actions `downloads`, `download_save`, `download_delete`,
  `download_policy`.
- Wait for a download without sleep: `page_wait_for(condition="download")`.
- Quarantine, size/file/quota caps, POSIX `0600` / Windows protected DACL,
  verify-after-write, retention, explicit delete, audit/event metadata.
- Toolset `capture` becomes a real profile (24 of 26 target; not green until
  implemented).

### Out of scope (explicit owner decisions, 2026-11-25)

- `page_trace` (trace/video), `page_scenario`, `page_schema`, `page_eval`.
- `page_capture` screenshot/PDF/permissions actions; `page_dialog`, `page_source`.
- Corporate SSO, multi-tab UI, native handoff console, recovery beyond the
  existing session checkpoint.
- Any raw HTTP client, URL-fetch tool, upload, auto-open, execution, or
  antivirus/CDR pipeline.
- Per-profile download policy overrides (global config only in v1; revisit-if in
  ADR 0072).

`full=30` remains **UNMET / INVESTIGATE**: this slice adds one of the 30 tools
(`page_capture`, downloads subset), not the remaining six.

---

## 1. Design Artifact

```yaml
tier: PRIME+
adoption_mode: greenfield
triggers:
  - untrusted input: suggested filename, download URL, Content-Disposition, page
    script, downloaded bytes, popup page
  - principal/session/token: session-scoped download ids; cookies/auth are used
    by the browser to obtain the file
  - resource id: download_id, session_id, jail path
  - privileged write body: download_save name/overwrite, download_delete all
  - secret/cookie/path: downloaded content may contain secrets/PII; jail path;
    filename is attacker-controlled
  - lifecycle/FSM: observed → in_progress → completed|blocked|failed|canceled →
    saving → saved → deleted|expired
  - performance: 100 files/session, 1 GiB/file, parallel downloads, 4 GiB quota

default_secure:                       # §0.5 — every question is YES
  1_untrusted_input: "yes — filename, URL, bytes, popup content are attacker-controlled"
  2_principal_session_token: "yes — the browser carries cookies/auth; session_id scopes every call"
  3_resource_id_multi_user: "N/A(no multi-tenant) — session is the partition; a foreign download_id is NOT_FOUND"
  4_client_body_patch_privileged_fields: "yes — download_save name/overwrite, download_delete all"
  5_secret_cookie_ci_html_path_upload: "yes — downloaded bytes may be secret/PII; jail path; no upload"

capability_slices:
  - capture-downloads        # observe, list, wait
  - capture-download-jail    # sanitize, publish, hash, protect, delete
  - capture-download-policy  # caps, quota, retention, usage

stack:
  language: Python 3.12 (asyncio, stdio MCP)
  browser: Playwright 1.61 (`page.on("download")`, `accept_downloads`,
           `downloads_path`, `Download.path/save_as/delete/failure/cancel`)
  deps: "stdlib only (hashlib, os, pathlib, unicodedata); no new runtime dependency"
patterns:
  - ports_and_adapters        # DownloadTransfer/DownloadStore behind ports
  - single_writer             # one DownloadService per app; one jail per profile
  - explicit_fsm              # domain/download_state.py
  - atomic_publish            # save_as temp → harden → hash → replace → verify
  - bounded_ring              # download records bounded by max_files
  - no_raw_http               # browser-initiated only

package_form: existing capability packages
  - domain/       download.py, download_name.py, download_state.py
  - ports/        downloads.py
  - application/  downloads.py, download_audit.py, download_views.py
  - adapters/     playwright/download_bridge.py, fs/downloads.py
  - interfaces/   mcp/contract_capture.py, routes_capture.py, server_capture.py
  - composition   composition_capture.py (+ config.py, session wiring)

files_to_touch:
  new:
    - src/pagehand/domain/download.py
    - src/pagehand/domain/download_name.py
    - src/pagehand/domain/download_state.py
    - src/pagehand/ports/downloads.py
    - src/pagehand/application/downloads.py
    - src/pagehand/application/download_audit.py
    - src/pagehand/application/download_views.py
    - src/pagehand/application/download_mime.py
    - src/pagehand/adapters/playwright/download_bridge.py
    - src/pagehand/adapters/fs/downloads.py
    - src/pagehand/interfaces/mcp/contract_capture.py
    - src/pagehand/interfaces/mcp/routes_capture.py
    - src/pagehand/interfaces/mcp/server_capture.py
    - tests/unit/test_m5_download_name.py
    - tests/unit/test_m5_download_state.py
    - tests/unit/test_m5_downloads.py
    - tests/integration/test_m5_downloads.py
    - tests/contract/test_m5_download_contract.py
  modified:
    - src/pagehand/domain/errors.py            # 8 named variants
    - src/pagehand/domain/events.py            # EventKind.DOWNLOAD
    - src/pagehand/application/events.py       # record_download
    - src/pagehand/application/audit.py        # additive bytes field
    - src/pagehand/application/session.py      # session id first; async close hooks
    - src/pagehand/application/session_admin.py# download binder + staging path
    - src/pagehand/application/wait.py         # condition=download
    - src/pagehand/interfaces/mcp/routes.py    # _WAIT_ARGS + page_capture route hook
    - src/pagehand/interfaces/mcp/server_network.py  # wait_tool flat args
    - src/pagehand/ports/browser.py            # accept_downloads/downloads_path
    - src/pagehand/adapters/playwright/driver.py
    - src/pagehand/adapters/playwright/page_handle.py / page_routes.py
    - src/pagehand/ports/ids.py                # download()
    - src/pagehand/adapters/system/ids.py
    - src/pagehand/config.py
    - src/pagehand/composition.py / composition_capture.py
    - src/pagehand/interfaces/mcp/{contract,tools,aux_tools}.py
    - openapi/mcp-tools.yaml
    - prime_check.config.yaml                  # critical_scope + gate map
    - docs/{CAPTURE,TOOLSETS,EVENTS}.md, docs/API-DOWNLOADS.md
    - design/TDD-LOCK-DOWNLOADS.md (this lock)
    - docs/architecture/08-ADR-MAP.md

new_error_variants:
  - DOWNLOAD_BLOCKED        # policy disabled / engine deny
  - DOWNLOAD_NOT_FOUND      # unknown id or other session (IDOR-safe)
  - DOWNLOAD_NOT_READY      # save before completion / from failed|blocked|canceled
  - DOWNLOAD_TOO_LARGE      # per-file cap
  - DOWNLOAD_LIMIT          # max_files or quota
  - DOWNLOAD_FAILED         # engine failure, no staging path
  - DOWNLOAD_SAVE_FAILED    # fs/publish failure after a valid target
  - DOWNLOAD_PATH_INVALID   # unsafe name, symlink, escape, overwrite refusal

new_operations:
  - page_capture(action=downloads)
  - page_capture(action=download_save)
  - page_capture(action=download_delete)
  - page_capture(action=download_policy)
  - page_wait_for(condition="download")

fsm_transitions: see §3
acceptance_criteria: see §14
blast_radius:
  capabilities: [capture-downloads, capture-download-jail, capture-download-policy]
  files: 15 new + 18 modified (above)

test_matrix: design/TDD-LOCK-DOWNLOADS.md
arch: design/ARCH-DOWNLOADS.md
security: design/SECURITY-DOWNLOADS.md
perf_lock: N/A(no latency/throughput budget; caps are correctness bounds)

test_taxonomy_map:
  unit: APPLIED
  integration: APPLIED (real Chromium + loopback HTTP)
  contract: APPLIED
  negative: APPLIED
  access_control: APPLIED (session IDOR)
  state_transition: APPLIED
  boundary: APPLIED
  concurrency: APPLIED
  idempotency: APPLIED
  observability: APPLIED
  property: APPLIED (name sanitizer)
  performance: N/A(no hot path; caps are bounded I/O)
  load/soak/spike: N/A(no service; local browser)
  client: N/A(no UI)

contract_surface_map:
  outbound: DownloadTransfer, DownloadStore, SecureFile (reused), Clock, IdGenerator
  inbound: N/A(single MCP entry, no second presentation)
  dto_acl: DownloadRecord → tool result; raw filename never enters a path
  api: page_capture + page_wait_for(download)
  events: download (EventKind.DOWNLOAD)
  strategies: N/A(one jail policy, no provider swap)
  composition_root: composition_capture.py only

behavior_owners:
  - {id: BH-DL-NAME, owner_symbol: "domain.download_name.sanitize_download_name", callers: [application.downloads]}
  - {id: BH-DL-STATE, owner_symbol: "domain.download_state.advance", callers: [application.downloads]}
  - {id: BH-DL-JAIL, owner_symbol: "adapters.fs.downloads.FsDownloadStore.adopt", callers: [application.downloads]}
  - {id: BH-DL-CAPTURE, owner_symbol: "adapters.playwright.download_bridge.DownloadBridge", callers: [composition_capture.bind]}
  - {id: BH-DL-AUDIT, owner_symbol: "application.download_audit.DownloadAudit", callers: [application.downloads]}

secure_continuum_map:
  surfaces: [app/tool boundary, local filesystem jail, browser engine, audit/event sinks]
  threat_channels: [tool input, filename, page script, downloaded bytes, disk]
  header_policy: N/A(no HTTP server)
  cors_csrf: N/A(no browser-facing server)
  ci_permissions_owner: existing `ci-harden-gate`; no workflow change
  authz_owner: SessionRegistry + DownloadService session partition

trust_pipeline_map:
  ops: [downloads, download_save, download_delete, download_policy, wait(download)]
  idor_cases: [session A ↔ session B download_id]
  privileged_fields_stripped: [path, root, owner, mode, mce]
  session_model: in-process session id; one live session per profile

cross_cutting_map:
  authz: SessionRegistry (existing)
  schema: MCP strict arg tables (new `_CAPTURE_ARGS`)
  bounds: domain/bounds.py + download caps (new config fields)
  log/audit: application.download_audit (value-free)
  idempotency: download_save/download_delete state checks
  retention: adapters.fs.downloads.sweep
  error-map: domain/errors.map_exception (existing)

aspect_registry:
  - {id: ASP-DL-1, concern: strict args, owner: routes_capture, kind: boundary, order: 1, scope: page_capture}
  - {id: ASP-DL-2, concern: session authz, owner: SessionRegistry.get, kind: boundary, order: 2, scope: all actions}
  - {id: ASP-DL-3, concern: path safety, owner: FsDownloadStore.adopt, kind: sink, order: 3, scope: save}
  - {id: ASP-DL-4, concern: audit, owner: DownloadAudit, kind: sink, order: 4, scope: observed/completed/saved/deleted}
```

---

## 2. Context map and dependency rules

```
interfaces/mcp (routes_capture, server_capture)
        │  strict args, session_id
        ▼
application/downloads (DownloadService)  ──► application/download_audit
        │            │             │
        │            │             └────────► ports/events (EventService)
        │            └──────────────────────► ports/downloads.DownloadStore
        │                                              │
        ▼                                              ▼
ports/downloads.DownloadTransfer            adapters/fs/downloads.FsDownloadStore
        │                                              │
        ▼                                              ▼
adapters/playwright/download_bridge         adapters/fs/secure_file + win/acl
        │
        ▼
Playwright Page/Download (browser engine)
```

Rules (K1/K3/A35):

- `domain/` owns the name policy, caps decision and FSM; no I/O, no Playwright,
  no `Path.resolve`.
- `application/downloads.py` owns orchestration and records; it depends only on
  ports (`DownloadTransfer`, `DownloadStore`, `Clock`, `IdGenerator`, `SecureFile`
  via the store, `EventService`/`AuditLog`).
- `adapters/playwright/download_bridge.py` is the only Playwright download
  surface; it never sanitizes a name and never decides policy.
- `adapters/fs/downloads.py` is the only writer of the jail; it calls the one
  `SecureFile` owner for harden/verify (ADR 0070) and never uses `chmod`.
- The composition root is the only place that constructs concrete adapters.
- One owner per concern: sanitizer, FSM, jail publish, bridge, audit writer.

---

## 3. Lifecycle (explicit FSM, B06)

```
                 page.on("download")
                         │
                         ▼
                    observed ──────────────► canceled (page closed before body)
                         │
                         ▼
                    in_progress
                    │    │    │
        path() ok   │    │    └────────────► failed (engine error, no path)
                    ▼    │
                completed │
             │      │     └──────────────────► blocked (size/file/quota)
             │      │
  download_save│     └──────────────────────► discarded (session close/TTL)
             ▼
          saving
          │      │
     ok   │      └───────────────────────────► completed (save error, retryable)
          ▼
        saved ──────► deleted (explicit) | expired (retention)
```

Legal transitions (the only ones `domain/download_state.advance` accepts):

| from | event | to |
|---|---|---|
| — | `observe` | `observed` |
| `observed` | `start` | `in_progress` |
| `observed` | `block` | `blocked` (file_limit at observe) |
| `in_progress` | `complete` | `completed` |
| `in_progress` | `fail` | `failed` |
| `in_progress` | `block` | `blocked` |
| `observed`/`in_progress` | `abort` | `canceled` |
| `completed` | `claim_save` | `saving` |
| `saving` | `saved` | `saved` |
| `saving` | `save_failed` | `completed` |
| `completed` | `discard` | `discarded` |
| `saved` | `delete` | `deleted` |
| `saved` | `expire` | `expired` |

Illegal transitions are refused with `DOWNLOAD_NOT_READY` (save-side) or
`DOWNLOAD_NOT_FOUND` (terminal records that retention removed). No reverse
transition is synthesized.

**Terminal re-entry is idempotent, not a second effect:**

- `download_save` on `saved` → same `path`/`bytes`/`sha256`,
  `already_saved=true`, no new file and no second audit row. If the published
  file disappeared out-of-band, the state becomes `expired` and the call is
  `DOWNLOAD_NOT_FOUND` rather than returning a stale path.
- `download_save` on `saving` → `DOWNLOAD_NOT_READY` with `state=saving`.
- `download_save` on `failed`/`blocked`/`canceled` → `DOWNLOAD_NOT_READY` with
  the record's `reason`; `blocked(size_limit)` maps to `DOWNLOAD_TOO_LARGE`,
  `blocked(file_limit|quota_limit)` maps to `DOWNLOAD_LIMIT`.
- `download_save` on `deleted`/`expired`/`discarded` → `DOWNLOAD_NOT_FOUND`
  (the bytes are gone; a second save is not a resurrection).
- `download_delete` on `deleted`/`expired`/unknown → `deleted=false`,
  `already_deleted=true` for a known id; `DOWNLOAD_NOT_FOUND` for an unknown id.
- The FSM never runs a second `Path.unlink` for the same inode.

---

## 4. Capture path

### 4.1 Context options

`BrowserOptions` gains two additive fields:

```python
accept_downloads: bool = False     # secure default; composition enables for capture only
downloads_path: str = ""           # per-session staging directory
```

`accept_downloads` is passed **explicitly** to both `new_context` and
`launch_persistent_context`: the engine default is `true`, so omitting the field
would silently accept downloads for a profile with no capture tool.
`downloads_path` is supported only by `launch_persistent_context` in the installed
Playwright 1.61 (verified from the signature; `Browser.new_context` has no such
parameter). Therefore:

- **Persistent context:** the engine writes the body into the jail staging
  directory `<download_root>/<profile_key>/.staging/<session_id>/<epoch>/`, created `0700` /
  protected DACL **before** the context by
  `DownloadStore.prepare_staging(profile_key, session_id, epoch)`. On POSIX a child file
  inherits the directory's privacy only by path; the final leaf is hardened
  explicitly. On Windows the protected DACL is set on the directory with
  inheritance and re-verified on the leaf.
- **Ephemeral context:** `new_context` has no `downloads_path`, so the engine
  writes to its own temporary directory. This is **not** the jail and PageHand
  does not claim it is. The first durable write is still the `.part` leaf inside
  the jail in `download_save`; the engine temp is deleted by `transfer.delete()`
  after publish/block and by Playwright on browser close. A hard kill can leave
  an OS-temp orphan; it is outside the jail and the quota (residual risk,
  `SECURITY-DOWNLOADS.md` S09).
- `<session_id>` is allocated before `driver.open_page` (today it is allocated
  after; the change is in `SessionRegistry.open` and `resume`).
- `<epoch>` increments on resume; an old persistent epoch is removed by
  `release`/sweep. An ephemeral resume has no PageHand staging epoch and the
  resolver returns an empty path, so `downloads_path` is not passed.
- The staging resolver is injected into `SessionRegistry` at composition, so the
  session layer never imports the filesystem adapter (K1).
- `accept_downloads=false` when `downloads_enabled=false` **or** the active
  profile does not expose `page_capture` (`core`/`state`/`network`): the engine
  denies the download before a `Download` object exists, so PageHand **does not**
  fabricate a `blocked` row and the engine temp directory is not filled for a
  profile with no capture tool. `downloads` reports an empty list and
  `download_policy` reports the effective `enabled=false`.
  `page_wait_for(download)` times out honestly.

### 4.2 Listener and early buffer

- `PlaywrightPage.__init__` registers `page.on("download", ...)` unconditionally
  (the page may auto-download from a persistent profile).
- Before `bind_downloads` is called, the handle keeps a bounded early buffer of
  real `Download` objects (`download_early_max=16`). `bind_downloads` replays
  them in arrival order. Overflow cancels the oldest with `cancel()` and counts
  `early_dropped` (surfaced in `download_policy` as a diagnostic, never as a
  fabricated row).
- `bind_downloads(bridge)` is awaited inside `SessionRegistry.open`/`resume`,
  before the session is returned to the caller — the same ordering as
  `bind_network`.
- `unbind()` removes the listener, cancels monitor tasks, and hands every
  unfinished `Download` to the sink as `abort`; `release` removes the persistent
  staging directory, and the engine removes its own temp directory on browser
  close.

### 4.3 Popups and iframes

- A download can be initiated by a popup. The bridge subscribes to
  `page.on("popup")` and attaches the same sink to the popup page, bounded to
  `download_popup_max=8` live popup pages. Exceeding the bound is a named
  `DOWNLOAD_LIMIT` in `download_policy` diagnostics and the popup is ignored.
- This is download capture completeness, **not** multi-tab support: no tab
  switch/list/recover API is added, and the popup is closed with its opener.
- An iframe download fires on the containing page; no extra binding is needed.

### 4.4 Completion monitor

One `asyncio.Task` per observed download (bounded by `max_files`):

```python
path = await transfer.path()          # waits for the body
if path is None:
    reason = await transfer.failure() or "no_path"
    await sink.on_failed(session_id, download_id, reason)
else:
    size = os.stat(path).st_size
    await sink.on_completed(
        session_id, download_id, DownloadFacts(bytes=size, staging_path=path)
    )
```

`on_observed` is the only synchronous sink method (it runs inside the engine
callback and only allocates the record/id); the completion/failure/abort
callbacks are awaited, so the application can delete an oversized staging copy
through the transfer port before the monitor returns.

- The monitor holds a strong task reference in the bridge's set; `unbind()`
  cancels and awaits it.
- No polling, no `sleep`, no busy loop.
- `failure()` text is mapped to a bounded reason class (`engine_error`,
  `canceled`, `no_path`, `network_error`); it is never copied verbatim into
  audit.

### 4.5 Bridge events and ordering

- `on_observed` is called synchronously from the Playwright callback. It must
  be allocation-only (assign id, create record, emit nothing) and must not
  raise into the engine: an internal failure is recorded as `failed` with
  `reason=bridge_error` and the download is canceled. It returns
  `ObservedDecision{download_id, monitor}`; `monitor=false` (a `file_limit`
  block at observe) means the bridge calls `transfer.cancel()` and starts no
  monitor task, while the blocked row still exists in the fileless ring.
- Completion callbacks may arrive after `close`; the sink first checks that the
  record is not terminal and that the session is still registered. A late
  callback for a released session is dropped and counted, never resurrected.
- Two downloads with the same URL/filename are two records with distinct
  `download_id`s; there is no cross-download dedupe.

---

## 5. Save path (quarantine jail)

### 5.1 Layout

```
<download_root>/
  <profile_key>/                         # sha256(profile_id)[:32] (128-bit); per-profile quota
    .staging/<session_id>/<epoch>/       # persistent engine writes; 0700/protected
    <session_id>/                        # published files; 0700/protected
      <sanitized-name>
```

`profile_key` is `sha256(profile_id.encode("utf-8")).hexdigest()[:32]` (128-bit) — pure,
deterministic, and never a user-controlled directory name. The published
directory is per session; the quota, retention and `download_delete(all=true)`
are per **profile** (the owner), while `downloads`/`download_save` by id are per
session. Files are never placed in a web root and are never served. In an
**ephemeral** context there is no PageHand staging directory: the engine writes to
its own temp directory, and the `.part` leaf in `<session_id>/` is the first
durable write. `.staging/` is a persistent-mode containment, not a claim about
the engine temp.

### 5.2 Name policy (pure)

`domain/download_name.py`:

**Two inputs, two rules.** `suggested_filename` is browser data and goes through
the total sanitizer below (never an error). A caller-supplied `name` is an
agent instruction: it must already be a safe leaf; an unsafe form (`..`,
separator, absolute, NUL/control, Windows-invalid char, reserved device) is
`DOWNLOAD_PATH_INVALID` and is **not** silently rewritten. The sanitizer still
runs on the caller name as defense in depth, but a rewrite never masks a
refused request.

- NFKC normalize; drop `Cc`/`Cf` (control and bidi-override) characters; replace
  `/`, `\`, NUL, `:` and the Windows-invalid `< > " | ? *` with `-`.
- Reject/repair `.`/`..`; strip leading dots; strip trailing dots and spaces.
- Windows reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`,
  `LPT1..9`, with or without an extension) become `<name>-file`.
- Preserve the extension, but never trust it: no allowlist, no execution, no
  MIME decision. Extension is capped at 16 chars; the whole leaf at 180
  characters (Unicode code points, not bytes), truncating the stem but not the
  extension.
- Empty/entirely unsafe → `download-<8 hex of download_id>`.
- Collision under the per-session lock: `stem (1).ext`, `stem (2).ext`, … up to
  100 attempts, then `stem-<download_id>.ext`.
- `suggested_filename` stays in the record **as data** (JSON-escaped); the path
  is built only from the sanitized name.
- `profile_key(profile_id) = sha256(profile_id.encode("utf-8")).hexdigest()[:32]`
  — pure, deterministic, not a user-controlled directory name; it separates
  profiles in the jail and is the quota/retention/`all=true` scope.

`domain/download_name.py` is pure: no `Path.resolve`, no filesystem probe.

### 5.3 Publish order (A14/A61/K5)

1. Session lookup (`SessionRegistry.get`), then record lookup inside that
   session; a foreign id is `DOWNLOAD_NOT_FOUND` (IDOR-safe).
2. Strict args + name bounds (`name` ≤ 180 chars, `overwrite` bool).
3. State check: only `completed` (or `saved` for idempotent return).
4. Policy: enabled, per-file cap already applied at completion, `max_files` and
   quota recount from disk (`DownloadStore.usage`).
5. Acquire the per-session save lock; mark `saving` (claim).
6. Sanitize the requested/suggested name and resolve the final leaf under the
   jail root; reject absolute, `..`, symlinked parent, non-regular existing
   target, `overwrite=false` collision, and a target that is the `path` of
   another live `saved` record (that record must be deleted first).
7. `temp = store.temp_path(profile_key, session_id, download_id)` (inside the
   jail); `await transfer.save_as(temp)`.
8. `saved = store.publish(temp, profile_key, session_id, final_name,
   overwrite=...)` — `SecureFile.harden(temp, FILE)` → streamed sha256 (1 MiB
   chunks) → `os.replace(temp, final)` → independent `SecureFileGuard.prove`.
   A permission failure deletes `final` and returns
   `ARTIFACT_PERMISSION_UNVERIFIED`.
9. On any publish exception: `store.discard(temp, final_if_any)`; state back to
   `completed`; named error. No partial or unverified path is returned.
10. `await transfer.delete()` removes the engine/staging copy.
11. State `saved`; one audit row; one `download` event; return
    `path/bytes/sha256/filename/mime/security`.
12. The claim is always released (`finally`).

The lock is per session. Only this process writes the jail (one live session per
profile), so the check-then-replace is safe under the lock; a symlink or
non-regular target is still rejected, not followed.

### 5.4 Hash and byte facts

- `bytes` = `os.stat(temp).st_size` after `save_as`; `sha256` = streamed over
  the exact temp file; the two are returned together.
- Zero-byte downloads are valid (`bytes=0`, sha256 of empty).
- The staging copy (or the engine temp in ephemeral mode) is hashed/deleted; the
  final copy is verified, not re-hashed.
- Hashing is bounded by `download_max_bytes` (the file already passed the cap),
  so no unbounded read.

### 5.5 No execution / no open / no upload

The slice adds no `os.startfile`, no `subprocess`, no `webbrowser`, no shell, no
network client. The final path is returned to the agent; the agent may read it
with its own tools. PageHand never opens, executes, scans or uploads it.

### 5.6 MIME (optional metadata, never a gate)

`application/download_mime.py` asks the existing network recorder for `response`
records with the exact download URL inside a ±5 s window around `at_ms`. Exactly
one distinct `mime_type` → `mime=<value>, mime_source="network_record"`;
zero or more than one distinct value → `mime=null, mime_source="unknown"`.
No new port: this is an application query over the existing recorder, and the
capture slice owns no second network store. MIME never blocks or renames a
download; the extension is not used either.

---

## 6. Caps, quota, retention

### 6.1 Config (additive to `Config`)

```yaml
downloads_enabled: true                 # effective only in capture/full; false elsewhere
download_root: runtime/downloads
download_max_bytes: 1073741824          # 1 GiB default; hard 4 GiB
download_max_files: 100                 # per session; hard 1000
download_quota_bytes: 4294967296        # 4 GiB per profile; hard 16 GiB
download_retention_ms: 604800000        # 7 days; 1h..30d
download_staging_ttl_ms: 86400000       # 24h; 1h..7d
download_early_max: 16                  # fixed
download_popup_max: 8                   # fixed
download_fileless_max: 64               # fixed ring for blocked/failed/canceled rows
download_sweep_max: 1000                # fixed per sweep pass
```

Validation at composition (`CONFIG_INVALID`): `max_bytes` 1..4 GiB,
`max_files` 1..1000, `quota_bytes >= max_bytes` and ≤16 GiB, retention
1h..30d, staging TTL 1h..7d, `download_root` non-empty and not a filesystem
root, with no `..` component after resolution. The resolved root is created
`0700` / protected DACL before any session. Env names:
`PAGEHAND_DOWNLOADS_ENABLED`, `PAGEHAND_DOWNLOAD_ROOT`,
`PAGEHAND_DOWNLOAD_MAX_BYTES`, `PAGEHAND_DOWNLOAD_MAX_FILES`,
`PAGEHAND_DOWNLOAD_QUOTA_BYTES`, `PAGEHAND_DOWNLOAD_RETENTION_MS`,
`PAGEHAND_DOWNLOAD_STAGING_TTL_MS`.

### 6.2 Decisions (all at the owner, once)

Accounting is explicit so the quota cannot double-count the copy:

- `used_bytes` = **published** bytes; `staging_bytes` = persistent staging (or
  the byte-owning completed records, ephemeral); `used_files` = published files +
  byte-owning records.
- completion admission: `used_bytes + staging_bytes + bytes > quota_bytes` →
  block;
- save admission: `used_bytes + bytes > quota_bytes` → `DOWNLOAD_LIMIT` (the
  staging copy is about to be removed; the transient `.part` is bounded by
  `max_bytes` and is not counted twice).

| Condition | Decision | Result |
|---|---|---|
| `bytes > max_bytes` | block + `transfer.delete()` | `blocked(size_limit)`, no final file |
| `files >= max_files` at observe | block + delete | `blocked(file_limit)` |
| `used_bytes + staging_bytes + bytes > quota` at complete | block + delete | `blocked(quota_limit)` |
| `used_bytes + bytes > quota` at save | refuse, keep record completed | `DOWNLOAD_LIMIT` |
| disabled | engine deny; `download_save` returns `DOWNLOAD_BLOCKED` **before** record lookup (no existence oracle) | no file |
| name unsafe | refuse | `DOWNLOAD_PATH_INVALID` |
| symlink/non-regular target | refuse | `DOWNLOAD_PATH_INVALID` |
| permission unverified | delete | `ARTIFACT_PERMISSION_UNVERIFIED` |

`used_bytes` and `used_files` are **recounted from disk** (bounded walk:
`2 * max_files + staging entries`) rather than trusted from a mutable counter.
The disk is the SSOT; an out-of-band delete cannot make the quota lie.

### 6.2a Record memory bound

`max_files` bounds records that own bytes (`in_progress`, `completed`, `saving`,
`saved`). A fileless terminal record (`blocked`, `failed`, `canceled`,
`discarded`) is kept in a separate ring of `download_fileless_max=64`; when that
ring is full the oldest fileless terminal record is evicted and
`diagnostics.records_evicted` increments. A `saved` record is never evicted.
At observe time, if the byte-owning count is already `max_files`, the download
is blocked immediately (`file_limit`), the transfer is canceled, and the blocked
row goes into the fileless ring — so a hostile page cannot grow memory without
bound. The `downloads` list is therefore at most `max_files + 64` rows.

### 6.3 Retention and delete

- `sweep(now_ms)` runs at composition/startup and on `download_policy` if
  `last_sweep` is older than 1 hour:
  - remove **persistent** staging epoch dirs whose mtime is older than
    `staging_ttl_ms` (the ephemeral engine temp is Playwright's, outside the jail);
  - remove `.part-*` temp leaves older than `staging_ttl_ms` (a crashed publish
    never becomes a file);
  - remove published files under the profile root whose mtime is older than
    `retention_ms`; mark their records `expired`;
  - walk at most `download_sweep_max` entries per pass; a truncated pass sets
    `sweep_truncated=true` in `download_policy`.
- Session close (`release`) removes the session's persistent staging directory
  and marks unfinished records `discarded`; the ephemeral engine temp is deleted
  by the engine on browser close. Published files are retained until retention
  or explicit delete.
- `download_delete`:
  - single id: unlink the published file (only inside the jail), state
    `deleted`, audit `count=1`; a second call is `deleted=false`,
    `already_deleted=true`, no second unlink;
  - `all=true`: delete every published regular file under **this profile's**
    root (`<download_root>/<profile_key>/`), including files from earlier
    sessions of the same profile, bounded by `max_files`, audited once. It skips
    `.staging/` and `.part-*`, refuses symlinks, never follows a directory link,
    and never touches another profile.
- No silent eviction on quota. The agent must delete or the operator raises the
  quota.

---

## 7. Tool surface (summary)

Full contract: `docs/API-DOWNLOADS.md`.

| Action | Args | Result (core) |
|---|---|---|
| `downloads` | `state?`, `since_seq?`, `limit?`, `cursor?` | `downloads[]`, `count`, `next_cursor`, `has_more` |
| `download_save` | `download_id`, `name?`, `overwrite?` | `download_id`, `filename`, `path`, `bytes`, `sha256`, `mime`, `already_saved`, `security` |
| `download_delete` | `download_id?`, `all?` | `deleted`, `files_deleted`, `bytes_freed`, `already_deleted?` |
| `download_policy` | — | `enabled`, caps, `used_*`, `extensions:"any"`, `quarantine:true`, `auto_open:false`, `upload:false`, `execute:false`, `diagnostics` |

`page_wait_for(condition="download")` uses the existing flat wait surface:
`download_id?`, `download_state?` (list), `since_seq?`; it resolves on the first
terminal record, or `WAIT_TIMEOUT` with `condition=download`. Waiters are
futures registered by the service and resolved by the terminal sink callbacks;
the timeout is `asyncio.wait_for` over the remaining budget (no polling/sleep).

Record fields are bounded: `suggested_filename` is capped at 1024 chars
(`suggested_truncated=true` beyond); `url`/`page_url` are capped at 4096 chars
(`url_truncated=true`); a `data:` URL is stored as `data:[omitted]` (the bytes
are the file, not a log field) with `url_kind="data"`, while `blob:` keeps its
`blob:<origin>/<uuid>` form. `url_kind ∈ {http,https,blob,data,other}`.
Omission/truncation is flagged, never silent.

Toolset: `capture` = core 16 + state 3 + network 4 + `page_capture` = **24 of 26
target**; `network` stays 23; `core` 16; `state` 19; `full` 30 target, **UNMET**
(24 after this slice). This is a design target, not a claim that the code is
green.

---

## 8. Ports and adapters

| Port (owner) | Methods | Adapter |
|---|---|---|
| `DownloadTransfer` (`ports/downloads.py`) | `suggested_filename`, `url`, `path`, `failure`, `save_as`, `delete`, `cancel` | `adapters/playwright/download_bridge.PlaywrightDownload` |
| `DownloadSink` (`ports/downloads.py`) | `on_observed` (sync, returns `ObservedDecision{download_id, monitor}`), `on_completed`/`on_failed`/`on_aborted` (async) | implemented by `application/downloads.DownloadService` |
| `DownloadStore` (`ports/downloads.py`) | `prepare_staging`, `temp_path`, `publish`, `discard`, `delete`, `usage`, `remove_staging`, `sweep` | `adapters/fs/downloads.FsDownloadStore` |
| `SecureFile` (`ports/secure_file.py`, ADR 0070) | `harden`, `verify`, `facts` | existing POSIX/Windows backends |
| `EventService` / `AuditLog` | `record_download` / `record` | existing owners |

`DownloadStore.publish(temp, profile_key, session_id, name, *, overwrite)` owns
step 8 of §5.3 (harden → hash → replace → verify) and returns
`SavedDownload{path, filename, bytes, sha256, security}`. The application owns
the sequence `save_as → publish → delete` and the failure cleanup, so the FS
adapter never calls a browser API and the orchestration stays thin (K2).

`Live surface` (A36): each new port is constructed in `composition_capture.py`
and called from `application/downloads.py`; `live-surface-gate` must see both.

---

## 9. Wiring

- `composition_capture.py` constructs `FsDownloadStore(config.download_root,
  max_bytes=..., secure=secure)` and `DownloadService(...)`, then
  `sessions.set_download_binder(bind)` and
  `sessions.set_download_layout(store.prepare_staging)`.
- `SessionRegistry.open` allocates `session_id`, asks the layout resolver for the
  staging path (profile key, session id, epoch 0), passes it through
  `BrowserOptions.downloads_path`, and only then calls `driver.open_page`.
  `Session` gains an additive `download_epoch: int = 0`; `resume` increments it
  and asks for a fresh persistent staging path.
- If `prepare_staging` or `bind_downloads` fails, `open` fails closed
  (`BROWSER_UNAVAILABLE`/`DOWNLOAD_SAVE_FAILED`), the page is closed, and no
  session is registered; a partially bound capture is never returned.
- `bind(session)` creates `DownloadBridge(sink=service, session=session)` and
  awaits `session.page.bind_downloads(bridge)`.
- `SessionRegistry.open`/`resume` call `_bind_downloads(session)` after
  `_bind_network`/`_bind_routes`; `resume` allocates a new staging epoch.
- `SessionRegistry.close` awaits async close hooks (new additive
  `add_async_close_hook`) after `page.close()` and before the session is
  dropped; `DownloadService.release(session_id)` removes staging and finalizes
  records. A cleanup OSError is audited and does not turn a successful close
  into a failure; the startup sweep is the backstop.
- `WaitService` receives `downloads: DownloadService | None`; absent → the
  `download` condition is `TOOL_ACTION_INVALID`, not a fake match.

---

## 10. Quality scenarios

| Stimulus | Source | Response | Measure |
|---|---|---|---|
| Agent clicks a `Content-Disposition` link | page | download appears in `downloads` without polling | exact bytes/name within 5 s of body completion |
| Page creates a `blob:` file and clicks it | page script | same lifecycle | same |
| Agent saves a 1 GiB file | agent | published under jail, sha256, 0600/DACL | ≤ cap, verify passes |
| Agent requests `name="../../etc/passwd"` | agent | `DOWNLOAD_PATH_INVALID`, nothing written outside | zero escape |
| 120 downloads in one session | page | first 100 captured, rest blocked(file_limit) | bounded disk |
| Process killed mid-download | OS | persistent staging orphan removed by startup sweep; ephemeral engine temp is Playwright/OS temp (documented, outside the jail) | no published half-file |
| Session A asks for session B's download | agent | `DOWNLOAD_NOT_FOUND` | no cross-session read |
| Policy disabled | config | engine denies, no fabricated row | honest `enabled=false` |

---

## 11. Invariants

1. A published path is always inside `<download_root>/<profile_key>/<session_id>/`
   and its protection is verified after publish.
2. A `Download` object is never written to the final jail directly; only the
   temp→replace path publishes.
3. `sha256` and `bytes` describe the exact published file.
4. No tool accepts a URL to fetch; the only source is the browser engine.
5. No auto-open, execution, upload or antivirus claim.
6. Download ids are session-scoped; a foreign id is indistinguishable from a
   missing one.
7. The record set is bounded by `max_files + 64`; the disk is bounded by
   `max_bytes × max_files` (and the quota).
8. Audit/trace/evidence rows carry ids, states, sizes and reason classes only —
   never the filename, URL or content. The agent-visible `download` event may
   carry `suggested_filename` (it is data), but never the URL or content.
9. A failed transition leaves the record in its previous legal state; no
   terminal state is fabricated.
10. `page_wait_for(download)` never returns `matched=true` without a real
    terminal record.

---

## 12. Consistency and evolution

- Cross-aggregate: none. One session = one aggregate for downloads; no outbox.
- Download records are **process-scoped** (in-memory, bounded); there is no
  durable download ledger in v1. The published file and the disk walk are the
  durable facts, so a restart loses ids but not bytes, and retention/`all=true`
  can still clean them.
- Read model: the in-memory record list is the read model; disk usage is
  recomputed, not projected.
- Evolution: per-profile policy (profile schema + UI) is a separate ADR; a
  streaming pre-write cap via CDP is a separate ADR if the completion-time cap
  proves insufficient; upload/AV is out of scope.
- Expand/contract: new actions are additive; no existing action changes shape.

---

## 13. Decisions and anti-patterns

- ADR 0072 records the choice (`page_capture` + Playwright event + quarantine
  jail) against a separate tool, a raw HTTP client, and CDP-driven download
  behaviour.
- ADR 0026/0059 are respected: no new top-level tool; `page_capture` is the
  canonical owner for capture.
- Anti-patterns rejected: `page_download(url)`; `httpx.get`; writing directly
  to the final path; trusting `suggested_filename`; trusting the extension;
  auto-open; silently deleting saved files on quota; background upload/scan;
  storing the filename/URL in audit; using `shutil.copy` without
  `SecureFile`.

---

## 14. Acceptance criteria (oracle + test)

| AC | Statement | Oracle | Locked tests |
|---|---|---|---|
| AC-DL-01 | A browser-initiated download (attachment, direct file, blob, JS) appears with exact name/url/bytes | `json_body` + `fs` | T-1006…T-1015 |
| AC-DL-02 | `download_save` publishes exact bytes with sha256 and verified protection | `fs` + `state` | T-1021, T-1022, T-1041, T-1042, T-1051, T-1052 |
| AC-DL-03 | Any extension is accepted; nothing is executed/opened/uploaded | `state` + static gate | T-1025, T-1050, T-1055 |
| AC-DL-04 | Traversal/absolute/reserved/symlink names never publish outside the jail | `fs` + `error_id` | T-1020, T-1024, T-1026…T-1030 |
| AC-DL-05 | Per-file/file-count/quota caps block and delete, never truncate | `fs` + `state` | T-1004, T-1005, T-1031…T-1035, T-1053 |
| AC-DL-06 | Session isolation by id: A cannot list/save/delete B's download; `all=true` cannot cross a profile | `error_id` | T-1044, T-1045 |
| AC-DL-07 | Retention and explicit delete remove files; second delete is idempotent | `fs` + `json_body` | T-1036…T-1039 |
| AC-DL-08 | `wait_for(download)` resolves without sleep and times out honestly | `state` | T-1048, T-1049 |
| AC-DL-09 | Only browser-initiated downloads; no URL-fetch parameter exists | `error_id` + schema | T-1001, T-1003, T-1055 |
| AC-DL-10 | Audit/trace/evidence value boundary holds; the agent event carries only download metadata | `json_body` | T-1016, T-1046, T-1047 |
| AC-DL-11 | Toolset counts truthful; `full` not claimed | `json_body` | T-1000, T-1002, T-1054, T-1056 |
| AC-DL-12 | Close/crash leaves no unfinished staging file beyond TTL | `fs` | T-1039, T-1040 |

---

## 15. Implementation order (after M4 residual closes)

**Precondition:** M4 residual Steps 5–8 are green (`prime_check --strict` exit 0,
fresh Verifier). This design can be reviewed and frozen now; production code
starts only after that gate, so the two changes do not overlap.

| Phase | Work | First locked tests (fail first) | Gate |
|---|---|---|---|
| D0 | `domain/errors` variants, `domain/download_name`, `domain/download_state` | T-1020, T-1026, T-1029, T-1030, T-1031 | `unit`, `param-bounds-gate` |
| D1 | `ports/downloads`, `adapters/fs/downloads` (prepare/temp/publish/discard/delete/usage/sweep) | T-1021, T-1022, T-1024, T-1032…T-1038, T-1041, T-1051, T-1052 | `path-escape-gate`, `atomicity-gate`, `retention-gate` |
| D2 | `adapters/playwright/download_bridge`, page handle bind/early buffer, driver options, session layout/binder | T-1007…T-1015, T-1039, T-1040 | `live-surface-gate`, `crash-recovery` (cleanup) |
| D3 | `application/downloads`, `download_audit`, `download_views`, `download_mime`, wait condition | T-1005, T-1016…T-1019, T-1044…T-1050 | `trust-pipeline-gate`, `pii-log-scan` |
| D4 | `page_capture` interface + registry/toolset counts + `page_capabilities` | T-1000…T-1004, T-1054, T-1056 | `spec-parity-gate`, `param-bounds-gate` |
| D5 | Composition wiring, config/env validation, startup sweep | T-1005, T-1037, T-1039 | `config-valid`, `retention-gate` |
| D6 | Docs (already designed), openapi, critical_scope, evidence; FULL run | all | `coverage-critical-100`, `evidence-block`, FULL `--strict` |

Rules for every phase: lock first (fail for the right reason), then implement;
no test weakened to pass; no gate green without a real check; `critical_scope`
includes `domain/download*.py`, `application/download*.py`,
`adapters/fs/downloads.py`; `adapters/playwright/download_bridge.py` and
`ports/downloads.py` stay rest-scope (platform/adapter and declarations,
following the `ports/network.py` precedent).

---

*End of ARCH-DOWNLOADS.*

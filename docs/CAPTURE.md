# CAPTURE — downloads (implemented M5), screenshots/PDF/permissions (out of scope)

**Status:** downloads **implemented** (M5-DOWNLOADS, 2026-11-26); screenshot/PDF/
upload/permission/dialog sections remain historical design · **Tier:** PRIME+ · **SSOT for:**
download capture/policy and the historical screenshot/PDF/upload/permission design. Dialogs
are owned by `ARCH-pagehand.md` §7.4 and the `dialog` action in `ACTION-DSL.md`.

**Owner decision (2026-11-25):** the only capture capability in the M5 slice is
**downloads** (`M5-DOWNLOADS`, ADR 0072; implemented 2026-11-26). Screenshots, PDF, permissions, dialogs,
`page_source`, trace/video, scenario, schema registry and eval are **out of scope**;
their sections below are kept as historical design, not as an implemented claim.
Uploads remain an `page_act` action (not a `page_capture` action) and are outside this
slice.

Screenshots were secondary to the text model (`ARCH` §1); they are not part of the
current slice.

---

## 1. Screenshots

`page_capture(action=screenshot, session_id, tab_id?, full_page=false, element_id?, format="png",
quality=80, mask="off", max_width=1600)`.

- Viewport by default; `full_page=true` bounded by `max_height` (default 10000 px).
- `element_id` captures one element (bounding box), if visible.
- Formats: `png` (default), `jpeg` (quality 1..100).
- Size cap 5 MB; larger → downscale and `scaled=true`.
- `mask=off|passwords|all` affects overlay values only; the raw screenshot is unchanged.
- Path `runtime/screenshots/<session_id>/<snapshot_id>.<ext>`; POSIX `0600` / Windows protected DACL.
- Evidence only when `finding_id`/`evidence=true` is supplied.
- Screenshots are sensitive; they may contain secrets/PII.

---

## 2. PDF / print

`page_capture(action=pdf, session_id, tab_id?, format="A4", landscape=false, print_background=true,
margin="10mm")`.

- Uses Chromium print; path `runtime/pdf/<session_id>/<ts>.pdf`; cap 50 MB.
- `page_capture(action=pdf)` is a capture artifact, not a page representation; text model remains primary.
- No automatic evidence; POSIX `0600` / Windows protected DACL.

---

## 3. Downloads

**Status:** implemented (M5-DOWNLOADS, 2026-11-26; ADR 0072). **SSOT for behaviour/policy.**
Tool args/results/errors live in `docs/API-DOWNLOADS.md`; structure in
`design/ARCH-DOWNLOADS.md`; security in `design/SECURITY-DOWNLOADS.md`; locked tests in
`design/TDD-LOCK-DOWNLOADS.md`; decision in ADR 0072.

### 3.1 What is captured

Downloads are **browser-initiated only**. There is no URL/path parameter and no raw
HTTP client. The source is Playwright `page.on("download")`, which covers:

- `Content-Disposition: attachment`;
- a direct file navigation (a URL that the engine turns into a download);
- a `blob:`/`data:` file created by page script and clicked/downloaded;
- a JS-generated file;
- repeated and parallel downloads (each is a distinct `download_id`);
- iframe and popup-initiated downloads (popups bounded to 8 live pages).

**Persistent context:** the engine writes the body into a private staging directory inside
the jail:

```
<download_root>/<profile_key>/.staging/<session_id>/<epoch>/
```

**Ephemeral context:** Playwright's `new_context` has no `downloads_path`, so the engine
writes to its own temporary directory. That directory is **not** the jail and PageHand
does not claim it is; the first durable write is the `.part` leaf inside the jail in
`download_save`, and the engine temp is deleted after publish/block and on browser close.
A hard kill can leave an OS-temp orphan outside the jail and the quota (stated residual
risk, ADR 0072 / `SECURITY-DOWNLOADS.md` S09). `download_policy` reports this as
`staging_mode:"engine_temp"` + `engine_temp_outside_jail:true`; a persistent context
reports `staging_mode:"persistent"` + `engine_temp_outside_jail:false`.

`<session_id>` is allocated before the browser context is created; `resume` starts a new
epoch. `accept_downloads` is `true` only when `downloads_enabled` is true **and** the
active profile exposes `page_capture` (`capture`/`full`); elsewhere it is false, so a page
download cannot fill the engine temp directory for a profile with no capture tool. When
it is false the engine denies the download before a `Download` object exists, so the tool
reports an empty list and `enabled=false`; it does **not** fabricate a `blocked` row.

The listener is installed at page construction and buffers up to 16 early `Download`
objects until `bind_downloads` replays them in arrival order; overflow is canceled and
counted as `early_dropped`.

### 3.2 Names and paths

- `suggested_filename` is untrusted data. The path is built only from a sanitized name:
  NFKC, control/bidi characters removed, `/`/`\`/NUL/`:` and the Windows-invalid
  `< > " | ? *` replaced, `.`/`..` repaired,
  leading dots stripped, trailing dots/spaces stripped, Windows reserved device names
  (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`) repaired, extension preserved but
  never trusted, 180 code points max (extension ≤16).
- An empty/wholly unsafe name becomes `download-<8 hex of download_id>`.
- Collisions under the per-session save lock become `stem (1).ext`, … up to 100
  attempts, then `stem-<download_id>.ext`. `overwrite=false` never truncates;
  `overwrite=true` replaces only a regular file inside the jail, never a target that is
  another live `saved` record's path (delete that record first), and is audited.
- The final path is `<download_root>/<profile_key>/<session_id>/<sanitized>`; absolute
  paths, `..`, symlinked parents/targets and non-regular targets are
  `DOWNLOAD_PATH_INVALID`. Windows junctions/reparse points are refused exactly like
  symlinks (`os.path.isjunction` / `FILE_ATTRIBUTE_REPARSE_POINT`), never followed.
- **Any extension is accepted** (`.exe`, `.ps1`, `.sh`, `.jar`, no extension, `.tar.gz`).
  Extension/MIME is not a safety gate because the file is never opened or executed.

### 3.3 Save (`download_save`)

Publication is a second, explicit step; capture alone never publishes a file.

1. session lookup → record lookup **inside that session**;
2. state must be `completed` (or `saved` for an idempotent return);
3. policy (enabled, file cap, quota recounted from disk);
4. per-session save lock; state `saving`;
5. sanitize/resolve the target under the jail;
6. `Download.save_as(<jail>/<profile>/<session>/.part-<id>)`;
7. `SecureFile.harden(temp, FILE)` → streamed sha256 → `os.replace(temp, final)`;
8. independent `SecureFileGuard.prove(final, FILE)`;
9. delete the engine/staging copy; state `saved`; one audit row; one `download` event.

A failure deletes the temp/final leaf, keeps the record `completed`, and returns a named
error. No unverified or partial path is ever returned. `bytes`/`sha256` describe the
exact published file; zero bytes is valid.

### 3.4 Caps and quota

| Bound | Default | Hard cap |
|---|---|---|
| per file (`max_bytes`) | 1 GiB | 4 GiB |
| files per session (`max_files`) | 100 | 1000 |
| profile quota (`quota_bytes`) | 4 GiB | 16 GiB |
| published retention | 7 days | 30 days |
| staging TTL | 24 h | 7 days |
| list page (`limit`) | 50 | 200 |

- A body over `max_bytes` becomes `blocked(size_limit)`; the staging copy is deleted and
  no final file exists. The cap is applied at completion, not byte-by-byte (honest
  trade-off, ADR 0072).
- `max_files` blocks the next download (`blocked(file_limit)`); saved files are never
  silently evicted.
- The record set is bounded: at most `max_files` byte-owning rows plus 64 fileless
  terminal rows; older fileless rows are evicted and counted as `records_evicted`.
  A hostile page therefore cannot grow memory without bound.
- `quota_bytes` counts persistent staging + published bytes; the disk is the SSOT (recounted),
  not an in-memory counter. For an ephemeral context the engine temp is outside the jail and
  outside `quota_bytes` (bounded by `max_bytes × max_files` concurrently; residual risk).
- Completion admission counts `published + staging + new`; save admission counts
  `published + new` (the staging copy is about to be removed), so the copy is not
  double-counted.
- A save over quota is `DOWNLOAD_LIMIT`; the record stays `completed`.
- The agent cannot change caps/root/retention: `download_policy` is read-only.

### 3.5 Retention and delete

- Published files older than `retention_ms` are expired and deleted by a bounded sweep
  (`sweep_max=1000` entries/pass, `sweep_truncated=true` if more remain).
- Session close removes the session's persistent staging directory (the ephemeral engine
  temp is Playwright's, deleted on browser close) and marks unfinished records
  `discarded`/`canceled`; published files survive.
- **Suspend/resume:** suspend finalizes the *unsaved* records the same way but keeps
  `saved` records and their ids/paths in the session ledger; resume does not clear the
  ledger, so a saved download remains listable and `download_save` is idempotent
  (`already_saved=true`). Close still runs the full release and drops the ledger.
- The startup sweep removes persistent staging epochs and `.part-*` temp leaves older
  than `staging_ttl_ms`.
- `download_delete(download_id)` unlinks the published file now; a second call is
  `deleted=false`/`already_deleted=true` (no second unlink, no second audit row).
- `download_delete(all=true)` is **profile-scoped** (all published files under
  `<download_root>/<profile_key>/`, including earlier sessions of the same profile), bounded
  by `max_files`, audited once, and never touches another profile or the staging area.
  When the bound stops the pass the result is `truncated=true` with `remaining` = published
  leaves left, so a second call finishes; a live file left by a truncated pass stays
  `saved`. A current-session `saved` record whose path is actually gone becomes
  `deleted` (no stale saved path). A sibling live session of the same profile is
  impossible (`PROFILE_BUSY`), so no other live ledger can name a path under that key.
- Records are **process-scoped**: a restart loses download ids, while published files
  remain, count toward the quota and are cleaned by retention or `all=true`.

### 3.6 Safety

- No auto-open, no execution, no upload, no shell, no antivirus claim. Downloaded bytes
  are untrusted data; PageHand never parses or previews them.
- The final leaf is POSIX `0600` / Windows protected DACL (owner + SYSTEM +
  Administrators), verified after publish (ADR 0070). A non-NTFS volume or unreadable
  DACL fails closed.
- Audit/trace/evidence carry `download_id`, state, bytes and a bounded reason class
  only — never the filename, URL or content. The agent-visible `download` event may also
  carry `suggested_filename` as data, but never the URL or content.
- A foreign `download_id` is `DOWNLOAD_NOT_FOUND` (no cross-session existence oracle).

### 3.7 Errors

`DOWNLOAD_BLOCKED`, `DOWNLOAD_NOT_FOUND`, `DOWNLOAD_NOT_READY`,
`DOWNLOAD_TOO_LARGE`, `DOWNLOAD_LIMIT`, `DOWNLOAD_FAILED`,
`DOWNLOAD_SAVE_FAILED`, `DOWNLOAD_PATH_INVALID`, plus the reused
`ARTIFACT_PERMISSION_UNVERIFIED` and the existing schema/session/toolset errors.
Full table: `docs/API-DOWNLOADS.md` §4.

### 3.8 Waiting

`page_wait_for(condition="download")` resolves on the first terminal record
(`completed|saved|failed|blocked|canceled`) matching `download_id`/`download_state`/`since_seq`.
A `failed`/`blocked` record is a valid match; the caller reads `state`/`reason`.
Timeout is `WAIT_TIMEOUT{condition:"download"}`; it never returns `matched=true`
without a real record. No sleep/poll.

### 3.9 What is not claimed

Screenshots, PDF, permissions, dialogs, `page_source`, trace/video, scenario, schema
registry, eval, upload, per-profile policy, AV scanning and a pre-write byte cap are
not part of this slice. `full=30` remains UNMET.

Also not claimed: **forcing** a download of a resource the browser decided to render
inline (for example a PDF opened in the viewer, an image, or an HTML page). Only the
engine's own download decision produces a record; PageHand does not add a "fetch this URL"
action because that would be a raw HTTP client and an SSRF/exfiltration surface.

---

## 4. Uploads

- Roots: `upload_roots[]` (default `runtime/uploads`); `file_ref` must resolve inside.
- `page_act` action `upload` with `element_id` + `file_ref`; multiple files allowed for
  `multiple` inputs.
- Size limit 10 MB per file (config), MIME allowlist optional.
- File chooser handled natively; no shell-out; no symlink escape.
- Upload path is audited (path only, not content).

---

## 5. Permissions

Default: deny camera, microphone, geolocation, clipboard read/write, notifications,
midi, usb, serial, hid.

Config `permissions.grant[]` may allow specific origins/features for a profile:

```yaml
permissions:
  grant:
    - {origin: "https://app.example.com", features: ["geolocation"]}
```

- `page_capture(action=permissions, session_id)` reports current grants and denied requests.
- A denied permission request is visible in console/events; it never silently changes.
- Clipboard write is allowed only if granted; clipboard read is never automatic.

---

## 6. Dialogs

`alert`, `confirm`, `prompt`, `beforeunload` are queued; `page_dialog(action=accept/dismiss,
prompt_text)` resolves. An unanswered dialog blocks actions with `DIALOG_PENDING`.
`beforeunload` is auto-dismissed unless the action is `navigate/reload/close`, where the
agent must confirm.

---

## 7. Limits

Rows marked **(out of scope)** are historical design and are not implemented by
this slice.

| Item | Default | Cap |
|---|---|---|
| download per file | 1 GiB | 4 GiB |
| downloads per session | 100 files | 1000 files |
| download quota per profile | 4 GiB | 16 GiB |
| download retention | 7 days | 30 days |
| download staging TTL | 24 h | 7 days |
| download list page | 50 | 200 |
| screenshot (out of scope) | 5 MB | 10 MB |
| full-page height (out of scope) | 10000 px | 20000 px |
| PDF (out of scope) | 50 MB | 100 MB |
| upload per file (page_act, not capture) | 10 MB | 50 MB |
| permissions grants (out of scope) | 10 | 50 |

---

## 8. Tests

Downloads (locked plan: `design/TDD-LOCK-DOWNLOADS.md`):

- attachment, direct file navigation, `blob:`/`data:` and JS-generated downloads each
  produce one exact record; parallel/repeated downloads stay distinct;
- `download_save` publishes exact bytes with sha256 and a verified `0600`/protected DACL;
  a failed publish leaves no `.part`/final file and keeps the record retryable;
- any extension (`.exe`, `.ps1`, `.sh`, `.jar`, none) is accepted and never executed;
- traversal/absolute/reserved/symlink/non-regular names never escape the jail;
- per-file, file-count and quota caps block and delete; saved files are never evicted;
- session A cannot list/save/delete session B's download;
- retention deletes at the exact age boundary; `download_delete` is idempotent and
  `all=true` is profile-scoped;
- close removes staging and finalizes unfinished records; a crash leaves no publishable
  half-file after the startup sweep;
- `page_wait_for(download)` resolves without sleep and times out honestly;
- audit/event rows carry ids/states/sizes/reason classes only;
- toolset/protocol parity: capture 24 of 26, full 30 UNMET.

Screenshots/PDF/upload/permissions/dialogs are not tested by this slice because they are
out of scope.

---

## 9. Anti-patterns

- Screenshot as the only page representation (historical).
- Raw HTTP download (`httpx`/`requests`) or a URL parameter — the browser is the source.
- Writing the engine's temporary file directly to the final path.
- Trusting `suggested_filename`, the extension or the MIME type.
- Auto-open, auto-execute, auto-upload, or a shell-out to a scanner.
- An extension allowlist sold as a security control.
- Storing the filename/URL/content in audit, trace or evidence.
- Silently deleting saved files to make quota room.
- A `download` wait that returns `matched=true` without a record.

---

*End of CAPTURE.*

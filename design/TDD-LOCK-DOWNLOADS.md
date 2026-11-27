# TDD-LOCK — M5-DOWNLOADS (browser-initiated file capture)

**Status:** FROZEN at PHASE 0.5 (design), before any production code of this slice.
**Tier:** PRIME+ · **adoption_mode:** greenfield.
**Source:** `docs/TDD-LOCK-pagehand.md` T-325 (download policy) + derived entries
T-1000…T-1056. This file **claims** T-325 for the downloads slice; T-327
(history/timeline export) remains outside it.
**Rule:** each entry is a blueprint: behaviour × input × oracle × expected. A
locked test may be weakened/renamed/deleted only with an ADR + reason; adding
tests is free. Every entry maps to one test function named
`test_<id lower, underscore>_<slug>` in the family directory.
**Machine-readable twin:** the YAML blocks below are the source.
**Id space:** M5 downloads uses T-1000…T-1056 (M3 ≤T-721; M4 T-800…T-974).
**Not claimed:** trace/video, screenshot/PDF, permissions, dialogs, source,
scenario, schema registry, eval, upload, per-profile policy, pre-write CDP cap
(ADR 0072 revisit-if).

**Amended inherited oracles (ADR 0072).** Two inherited tests encoded the old
"disabled by default / extension allowlist" design and cannot stay literal:

- **T-238** (`payload.exe` → `DOWNLOAD_BLOCKED`): the extension is no longer a
  gate. The amended oracle is "the file is never executed/opened; a policy-blocked
  save is `DOWNLOAD_BLOCKED`, an enabled save is published inert under the jail
  with verified protection; no process/shell/upload". Claimed by T-1025, T-1055.
- **T-325** ("no global enable"): v1 policy is process-wide config, and the
  opt-in **`capture` toolset** is the enable boundary; a per-profile override is
  deferred. The caps/retention/`DOWNLOAD_LIMIT`/cleanup clauses stay. Claimed by
  T-1005, T-1032, T-1033, T-1036.

Both amendments are authorised by ADR 0072 (OPTIONS 5, TRADE-OFF "no per-profile
policy"), not by editing a test to pass.

---

## A. Surface, toolset and schema

```yaml
- id: T-1000
  family: contract
  behavior/op: page_capture is registered only in the capture profile and exposes exactly the four download actions
  input: {class: valid, concrete: "PAGEHAND_TOOLSET=capture; PAGEHAND_TOOLSET=network"}
  action: list tools; call page_capture(action=downloads)
  oracle: {kind: json_body, assert: "capture tools include page_capture; network tools do not; capture profile count is 24 implemented of 26 target; full remains 30/UNMET"}
  expected: "capture is an opt-in profile; network stays 23 tools"
  priority: P0
  links: AC-DL-11 · A35 · A36 · ADR 0059 · ADR 0072
  fails_first: "page_capture is exposed under network or core, or the profile counts claim 30"

- id: T-1001
  family: negative
  behavior/op: each action has a frozen argument set; unknown/foreign fields fail before a claim
  input: {class: invalid, concrete: "{action:download_save, session_id, download_id, path:'/tmp/x'}; {action:downloads, url:'http://x'}"}
  action: page_capture(...)
  oracle: {kind: error_id, assert: "TOOL_ACTION_INVALID with details.param and the allowed fields; no record/state change; no download is invented"}
  expected: "no path/url input exists; strict action table"
  priority: P0
  links: AC-DL-09 · A18 · A41 · A42
  fails_first: "an unknown field is ignored or a URL-fetch path is accepted"

- id: T-1002
  family: negative
  behavior/op: an unknown action is refused with the implemented action list
  input: {class: invalid, concrete: "action='pdf' (out of scope), action='screenshot'"}
  action: page_capture(action=pdf)
  oracle: {kind: error_id, assert: "TOOL_ACTION_INVALID; details.allowed == [downloads, download_save, download_delete, download_policy]; no PDF is produced"}
  expected: "unimplemented capture actions are not silently accepted"
  priority: P0
  links: AC-DL-11 · A03 · A22
  fails_first: "action enum includes screenshot/pdf or returns an empty success"

- id: T-1003
  family: negative
  behavior/op: a disabled toolset returns TOOL_DISABLED and never touches the jail
  input: {class: invalid, concrete: "PAGEHAND_TOOLSET=core; a jail with one file"}
  action: page_capture(action=download_delete, session_id=s_1, all=true)
  oracle: {kind: error_id, assert: "TOOL_DISABLED{group:'capture',hint}; the file still exists; no audit row"}
  expected: "toolset gating precedes any side effect"
  priority: P0
  links: AC-DL-09 · A02 · A40
  fails_first: "a core toolset can delete downloads"

- id: T-1004
  family: boundary
  behavior/op: limit/name/timeout bounds are enforced at the boundary
  input: {class: boundary, concrete: "limit=0, limit=201; name='a'*201; timeout_ms=0 and 10^9"}
  action: page_capture(downloads, limit=...); download_save(name=...); page_wait_for(download, timeout_ms=...)
  oracle: {kind: error_id, assert: "limit 0/201 -> LIMIT_EXCEEDED; name 201 -> SCHEMA_INVALID; timeout 0/10^9 -> LIMIT_EXCEEDED; no dispatch"}
  expected: "explicit min/max, inclusive boundaries"
  priority: P0
  links: AC-DL-05 · A42
  fails_first: "unbounded limit/name/timeout reaches the service"

- id: T-1005
  family: contract
  behavior/op: download_policy is read-only and reports effective config plus disk usage
  input: {class: valid, concrete: "2 saved files (3 MiB), 1 staging file, caps 1 GiB/100/4 GiB, retention 7d"}
  action: page_capture(action=download_policy, session_id=s_1)
  oracle: {kind: json_body, assert: "enabled,max_bytes,max_files,quota_bytes,retention_ms,used_files,used_bytes,staging_bytes match; extensions='any'; quarantine=true; auto_open=false; upload=false; execute=false; no write action field accepted"}
  expected: "the agent can see the policy and its usage without changing it"
  priority: P1
  links: AC-DL-05 · A36 · A21
  fails_first: "policy reports the requested caps while disk exceeds them, or accepts a setter"

- id: T-1006
  family: contract
  behavior/op: every download result has a stable shape and no secret-masking of the agent view
  input: {class: valid, concrete: "one saved download with a query-bearing URL"}
  action: page_capture(action=downloads); page_capture(action=download_save)
  oracle: {kind: json_body, assert: "record has download_id,seq,state,suggested_filename,filename,url,page_url,at_ms,completed_ms,bytes,sha256,mime,mime_source,path,reason; the URL is complete (not query-masked); saved result has path/bytes/sha256/security"}
  expected: "complete agent-visible values, stable fields"
  priority: P1
  links: AC-DL-01 · ADR 0060 · A21
  fails_first: "a field is renamed per action or the URL is silently redacted in the tool result"
```

---

## B. Observe and capture

```yaml
- id: T-1007
  family: integration
  behavior/op: a Content-Disposition attachment becomes a completed record with exact facts
  input: {class: valid, concrete: "loopback GET /file.bin -> 200, Content-Disposition: attachment; filename=report.zip, body 4096 bytes"}
  action: navigate/click; then page_capture(action=downloads)
  oracle: {kind: json_body, assert: "one record state=completed, suggested_filename='report.zip', url ends /file.bin, bytes=4096, sha256=sha256(body), no polling/sleep in the test"}
  expected: "the browser signal is the only source; exact bytes"
  priority: P0
  links: AC-DL-01 · T-325 · A12a integration · ADR 0072
  fails_first: "no record, a fabricated zero-byte record, or a name from the URL instead of Content-Disposition"

- id: T-1008
  family: integration
  behavior/op: a direct file navigation is captured
  input: {class: valid, concrete: "page.goto('http://127.0.0.1:PORT/archive.tar.gz')"}
  action: goto; page_wait_for(condition=download); page_capture(downloads)
  oracle: {kind: json_body, assert: "state=completed; suggested_filename='archive.tar.gz'; bytes = body length; page_url is the opener/blank page"}
  expected: "navigation-triggered download is not mistaken for a page load"
  priority: P0
  links: AC-DL-01 · A12a integration
  fails_first: "a navigation error or no download record"

- id: T-1009
  family: integration
  behavior/op: a page-created blob download is captured with its bytes
  input: {class: valid, concrete: "script creates new Blob(['abc']) and clicks an <a download='x.txt'>"}
  action: click; page_wait_for(download); page_capture(download_save)
  oracle: {kind: fs, assert: "saved bytes == b'abc'; sha256 matches; filename ends .txt; no file:// or data: URL is fetched by PageHand; a data: download records url='data:[omitted]' with url_kind='data' and still saves the exact bytes"}
  expected: "JS-generated files are real downloads, not a separate path"
  priority: P0
  links: AC-DL-01 · A61 · ADR 0072
  fails_first: "blob downloads are missed or written by a raw HTTP path"

- id: T-1010
  family: integration
  behavior/op: parallel and repeated downloads are distinct records
  input: {class: boundary, concrete: "3 concurrent downloads of the same URL/name"}
  action: trigger 3; page_capture(downloads); save all
  oracle: {kind: json_body, assert: "3 distinct download_id/seq; 3 published files with collision suffixes; 3 hashes equal; no dedupe/merge"}
  expected: "one record per browser download"
  priority: P1
  links: AC-DL-01 · A14
  fails_first: "one id for three downloads or a lost download"

- id: T-1011
  family: edge
  behavior/op: an event that arrives before the bridge is bound is replayed in order
  input: {class: boundary, concrete: "persistent page auto-downloads during open; bind_downloads is called after init"}
  action: open the page; then bind; page_capture(downloads)
  oracle: {kind: json_body, assert: "the early download is present once, state=completed; beyond 16 early downloads the oldest is canceled and early_dropped counts the overflow"}
  expected: "no lost first download; bounded buffer"
  priority: P1
  links: AC-DL-01 · A14 · ADR 0072
  fails_first: "the first download is dropped silently"

- id: T-1012
  family: integration
  behavior/op: a popup-initiated download is captured through the same sink
  input: {class: edge, concrete: "window.open('/p'); the popup clicks a download link"}
  action: trigger; page_wait_for(download); page_capture(downloads)
  oracle: {kind: json_body, assert: "one completed record with page_url = popup URL; popup is closed with its opener; no tab API is required"}
  expected: "download completeness without multi-tab support"
  priority: P2
  links: AC-DL-01 · A33
  fails_first: "popup downloads are invisible"

- id: T-1013
  family: integration
  behavior/op: a zero-byte download is valid
  input: {class: boundary, concrete: "Content-Length: 0, attachment filename=empty.dat"}
  action: page_capture(downloads); download_save
  oracle: {kind: fs, assert: "state=completed, bytes=0, sha256=e3b0c442...b855 (empty), file exists with size 0"}
  expected: "zero is not an error"
  priority: P1
  links: AC-DL-01 · A42
  fails_first: "0 bytes is treated as failed or omitted"

- id: T-1014
  family: negative
  behavior/op: an engine download failure is a failed record with a bounded reason and no file
  input: {class: invalid, concrete: "server closes the connection mid-body"}
  action: trigger; page_wait_for(download); page_capture(downloads)
  oracle: {kind: json_body, assert: "state=failed; reason in {engine_error,no_path,network_error}; no path; bytes absent; no staging file remains"}
  expected: "honest failure, no synthetic completion"
  priority: P0
  links: AC-DL-01 · A10
  fails_first: "a failed body is reported completed with 0 bytes"

- id: T-1015
  family: state_transition
  behavior/op: a canceled/aborted download is terminal and cannot be saved
  input: {class: invalid, concrete: "page closes while the body is in progress"}
  action: close the page; page_capture(download_save, id)
  oracle: {kind: error_id, assert: "state=canceled; save -> DOWNLOAD_NOT_READY{state:'canceled'}; no published file"}
  expected: "terminal abort, no resurrection"
  priority: P0
  links: AC-DL-01 · B06
  fails_first: "save succeeds after cancel or the record disappears without a state"

- id: T-1016
  family: observability
  behavior/op: a download event is emitted once per terminal state with metadata only
  input: {class: valid, concrete: "one completed + saved download"}
  action: page_read(mode=events, kinds=[download])
  oracle: {kind: json_body, assert: "events carry download_id,state,bytes,suggested_filename,at_ms; no page content/body; one completed and one saved event, no duplicate per transition"}
  expected: "the event ring mirrors the lifecycle"
  priority: P2
  links: AC-DL-10 · A65 · EVENTS
  fails_first: "no download event or a duplicate per callback"
```

---

## C. Listing

```yaml
- id: T-1017
  family: boundary
  behavior/op: downloads are listed newest-first with exact seq paging
  input: {class: boundary, concrete: "5 records; limit=2"}
  action: page_capture(downloads, limit=2); repeat with cursor
  oracle: {kind: json_body, assert: "pages [5,4],[3,2],[1]; next_cursor null on the last; has_more correct; no duplicate/missing id"}
  expected: "stable cursor pagination"
  priority: P1
  links: AC-DL-01 · A50
  fails_first: "offset drift or a cursor that repeats/skips"

- id: T-1018
  family: boundary
  behavior/op: since_seq and state filters are exact
  input: {class: boundary, concrete: "states completed, saved, failed, blocked"}
  action: page_capture(downloads, state=['failed'], since_seq=3)
  oracle: {kind: json_body, assert: "only seq>3 with state=failed; completed/saved/blocked absent"}
  expected: "AND filters, exact state enum"
  priority: P1
  links: AC-DL-01 · A48
  fails_first: "state is a substring/prefix match or since_seq is ignored"

- id: T-1019
  family: negative
  behavior/op: an unknown state value is refused before the list
  input: {class: invalid, concrete: "state=['done']"}
  action: page_capture(downloads, state=['done'])
  oracle: {kind: error_id, assert: "SCHEMA_INVALID/TOOL_ACTION_INVALID with the allowed state enum; no list returned"}
  expected: "no silent empty result for a typo"
  priority: P1
  links: AC-DL-01 · A18
  fails_first: "an unknown state returns an empty list"
```

---

## D. Save, name and path

```yaml
- id: T-1020
  family: unit
  behavior/op: the name sanitizer is a pure, total function
  input: {class: property, concrete: "generated strings: separators, NUL, C0/C1, bidi, dots, spaces, 10k chars, unicode, reserved names"}
  action: sanitize_download_name(value, fallback)
  oracle: {kind: state, assert: "result is non-empty, <=180 chars, no '/', '\\', NUL, ':', '<', '>', '\"', '|', '?', '*', control/bidi char, not '.', '..', not a Windows reserved device, no trailing dot/space; extension <=16 preserved when possible"}
  expected: "one total owner, no exception for hostile names"
  priority: P0
  links: AC-DL-04 · A42 · B12 · CAPTURE-3
  fails_first: "a name with '..' or a trailing dot passes through"

- id: T-1021
  family: integration
  behavior/op: download_save publishes exact bytes to the jail and returns the hash
  input: {class: valid, concrete: "completed 4096-byte record; name omitted"}
  action: download_save(download_id)
  oracle: {kind: fs, assert: "path is <root>/<profile>/<session>/<sanitized>; size=4096; sha256=sha256(bytes); security.verified=true; state=saved; already_saved=false"}
  expected: "the returned path is the file the agent can read"
  priority: P0
  links: AC-DL-02 · A34 · ADR 0070
  fails_first: "the path is outside the session jail, bytes differ, or the mode is unverified"

- id: T-1022
  family: concurrency
  behavior/op: a failed publish leaves no partial/final file and keeps the record retryable
  input: {class: invalid, concrete: "injected OSError on os.replace and on harden"}
  action: download_save(download_id)
  oracle: {kind: fs, assert: "no .part-* or final file; state=completed; DOWNLOAD_SAVE_FAILED or ARTIFACT_PERMISSION_UNVERIFIED; a second save succeeds"}
  expected: "temp cleanup in finally; no half-published file"
  priority: P0
  links: AC-DL-02 · A14 · A10
  fails_first: "a .part file remains or the state sticks at saving"

- id: T-1023
  family: contract
  behavior/op: a caller-supplied safe name is honored; the suggested name is the fallback
  input: {class: valid, concrete: "suggested='report.zip', name='q4 report.zip'"}
  action: download_save(download_id, name=...)
  oracle: {kind: json_body, assert: "filename='q4 report.zip'; path ends with it; suggested_filename still 'report.zip' in the record"}
  expected: "display name vs path name are both visible"
  priority: P1
  links: AC-DL-02 · A34
  fails_first: "the caller name is ignored or the raw suggested name is used as a path"

- id: T-1024
  family: boundary
  behavior/op: collisions get deterministic suffixes and never overwrite by default
  input: {class: boundary, concrete: "two saves with the same name; then overwrite=true"}
  action: download_save twice
  oracle: {kind: fs, assert: "second path 'name (1).ext'; first bytes unchanged; overwrite=true replaces only the target file and is audited; overwrite=false never truncates; overwrite of another live saved record's path -> DOWNLOAD_PATH_INVALID"}
  expected: "no silent overwrite"
  priority: P0
  links: AC-DL-04 · A14 · A61
  fails_first: "the second save overwrites the first"

- id: T-1025
  family: boundary
  behavior/op: any extension is accepted, including executables and no-extension names
  input: {class: boundary, concrete: "names: a.exe, b.ps1, c.sh, d.jar, e, f.tar.gz"}
  action: save each
  oracle: {kind: fs, assert: "all six published with their exact bytes; no allowlist rejection; no execution/open call; sha256 matches"}
  expected: "extension is not a policy gate"
  priority: P0
  links: AC-DL-03 · A61 · ADR 0072
  fails_first: "a .exe is blocked by an extension allowlist"

- id: T-1026
  family: security
  behavior/op: traversal, absolute and reserved names never publish outside the jail
  input: {class: malicious, concrete: "caller name '../../escape.txt', '/abs/x', '..\\x', 'C:\\x', '..', '.'; suggested 'CON'"}
  action: download_save(name=...) / save with the suggested name
  oracle: {kind: fs, assert: "no file outside <root>/<profile>/<session>; caller unsafe forms -> DOWNLOAD_PATH_INVALID; suggested 'CON' -> CON-file; suggested '.'/'..' -> fallback name; error has no absolute outside path"}
  expected: "one resolve-under-root cut; caller names are strict, browser names are sanitized"
  priority: P0
  links: AC-DL-04 · A41 · path-escape-gate
  fails_first: "a '../' caller name writes outside the root or is silently rewritten"

- id: T-1027
  family: security
  behavior/op: a symlinked parent or target is refused, not followed
  input: {class: malicious, concrete: "<root>/<session> -> /tmp/outside; or final leaf is a symlink"}
  action: download_save
  oracle: {kind: fs, assert: "DOWNLOAD_PATH_INVALID; no write to /tmp/outside; existing symlink unchanged"}
  expected: "lstat/resolve check on every component"
  priority: P0
  links: AC-DL-04 · A41 · CWE-59
  fails_first: "save follows the symlink"

- id: T-1028
  family: security
  behavior/op: a non-regular existing target (dir/fifo/device) is refused
  input: {class: malicious, concrete: "final path is an existing directory"}
  action: download_save
  oracle: {kind: fs, assert: "DOWNLOAD_PATH_INVALID; directory/special file untouched; no partial .part remains"}
  expected: "regular-file-only publish"
  priority: P0
  links: AC-DL-04 · A61
  fails_first: "os.replace fails uncleaned or replaces a directory"

- id: T-1029
  family: boundary
  behavior/op: name length and unicode boundaries are exact
  input: {class: boundary, concrete: "suggested 179/180/181 chars; caller name 181; 4-byte emoji at the cut; RTL override"}
  action: save
  oracle: {kind: fs, assert: "suggested <=180 code points, no split surrogate, extension preserved, bidi stripped; suggested 181 is truncated, not rejected; caller name 181 -> SCHEMA_INVALID (schema max 180); 201-char request is SCHEMA_INVALID"}
  expected: "no crash on a code-point cut; caller vs suggested rules differ"
  priority: P1
  links: AC-DL-04 · A42 · A58
  fails_first: "a unicode cut raises or a caller name is silently truncated"

- id: T-1030
  family: property
  behavior/op: the sanitizer never returns a path separator or a reserved device for any generated input
  input: {class: property, concrete: "hypothesis-like generated alphabet incl. '/', '\\', ':', '*', '?', '\"', '<', '>', '|', '.', NUL, bidi, reserved stems"}
  action: sanitize_download_name over 1000 cases
  oracle: {kind: state, assert: "for every case: no separator or Windows-invalid char, no reserved stem, not empty, no trailing dot/space; idempotent (sanitize(sanitize(x)) == sanitize(x))"}
  expected: "total + idempotent policy"
  priority: P1
  links: AC-DL-04 · B12 · A39
  fails_first: "one generated case escapes the alphabet"

- id: T-1031
  family: negative
  behavior/op: saving a record in a non-savable state is refused with the exact state
  input: {class: invalid, concrete: "observed/in_progress/saving/failed/blocked/canceled; deleted/expired"}
  action: download_save
  oracle: {kind: error_id, assert: "DOWNLOAD_NOT_READY with details.state for the first group; blocked(size_limit)->DOWNLOAD_TOO_LARGE; blocked(file_limit|quota_limit)->DOWNLOAD_LIMIT; deleted/expired -> DOWNLOAD_NOT_FOUND; no file"}
  expected: "one state gate, no file on refusal"
  priority: P0
  links: AC-DL-05 · B06 · A10
  fails_first: "save from in_progress returns a partial file or resurrects a deleted record"
```

---

## E. Caps, quota and retention

```yaml
- id: T-1032
  family: boundary
  behavior/op: the per-file cap blocks at max and accepts max-1
  input: {class: boundary, concrete: "max_bytes=1024; bodies 1023 and 1024 and 1025"}
  action: trigger; page_capture(downloads)
  oracle: {kind: fs, assert: "1023/1024 completed; 1025 blocked(size_limit) with observed bytes; staging copy deleted; no final file; no truncation"}
  expected: "inclusive cap, no truncation"
  priority: P0
  links: AC-DL-05 · T-325 · A42
  fails_first: "an oversized file is published/truncated/saved"

- id: T-1033
  family: boundary
  behavior/op: max_files blocks the next download, never evicts a saved file, and the record set stays bounded
  input: {class: boundary, concrete: "max_files=2; 3 byte-owning downloads; then 100 more triggers"}
  action: trigger; page_capture(downloads); download_policy
  oracle: {kind: json_body, assert: "first 2 completed/saved; third blocked(file_limit); saved files still exist; DOWNLOAD_LIMIT on save; downloads length <= max_files+64; diagnostics.records_evicted grows for the extra fileless rows; no saved row is evicted"}
  expected: "bounded record set and disk, no data loss"
  priority: P0
  links: AC-DL-05 · T-325 · A14 · A42
  fails_first: "the oldest saved file is deleted to make room or memory grows with every trigger"

- id: T-1034
  family: boundary
  behavior/op: the profile quota is recounted from disk before save
  input: {class: boundary, concrete: "quota=4 MiB; 3.5 MiB saved out-of-band; a 1 MiB completed record"}
  action: download_save
  oracle: {kind: error_id, assert: "DOWNLOAD_LIMIT{used_bytes:3670016,quota_bytes:4194304}; record stays completed; no file added"}
  expected: "disk truth, not a stale counter"
  priority: P0
  links: AC-DL-05 · A42 · A63
  fails_first: "the save succeeds because an in-memory counter was reset"

- id: T-1035
  family: boundary
  behavior/op: quota accounting includes persistent staging and published bytes
  input: {class: boundary, concrete: "persistent context: one 2 MiB staging + one 2 MiB saved; quota 4 MiB; new 1 byte"}
  action: complete the new download
  oracle: {kind: json_body, assert: "blocked(quota_limit); staging deleted; used_bytes+staging_bytes includes both; no final file"}
  expected: "persistent staging is not free space; ephemeral engine temp is outside the jail (documented)"
  priority: P1
  links: AC-DL-05 · A42
  fails_first: "staging bytes are ignored"

- id: T-1036
  family: state_transition
  behavior/op: retention expires only files older than the policy and marks records
  input: {class: boundary, concrete: "retention=7d; files at 6d23h, 7d, 7d+1s; fake clock"}
  action: sweep(now_ms)
  oracle: {kind: fs, assert: "6d23h kept; 7d/7d+1s expired+deleted; records expired; sweep_truncated=false"}
  expected: "exact age boundary, fake clock"
  priority: P1
  links: AC-DL-07 · A63 · retention-gate
  fails_first: "a 6-day file is deleted or a 7-day+ file survives"

- id: T-1037
  family: boundary
  behavior/op: the sweep is bounded and reports truncation
  input: {class: boundary, concrete: "sweep_max=1000; 1500 expired files"}
  action: sweep
  oracle: {kind: json_body, assert: "1000 removed in one pass; sweep_truncated=true; a second pass removes the rest; no unbounded walk"}
  expected: "bounded maintenance"
  priority: P2
  links: AC-DL-07 · A48
  fails_first: "sweep walks an unbounded directory silently"

- id: T-1038
  family: integration
  behavior/op: explicit delete removes bytes now and is idempotent
  input: {class: valid, concrete: "one saved file; delete twice"}
  action: download_delete(id); download_delete(id)
  oracle: {kind: fs, assert: "first deleted=true, files_deleted=1, bytes_freed=size; second deleted=false, already_deleted=true; file gone; one audit row for the real delete; an out-of-band-missing file -> deleted=false/already_deleted=true/state=deleted, no error"}
  expected: "idempotent delete, no second unlink"
  priority: P0
  links: AC-DL-07 · A14 · A63
  fails_first: "the second delete errors or reports deleted=true"

- id: T-1039
  family: integration
  behavior/op: session close removes PageHand staging and finalizes unfinished records
  input: {class: valid, concrete: "persistent context: one completed (unsaved), one in_progress, one saved"}
  action: page_session(close); inspect fs/records
  oracle: {kind: fs, assert: "persistent staging dir gone; completed -> discarded; in_progress -> canceled; saved file remains; no record claims saved for a deleted file; ephemeral mode: no .part remains and the engine temp is gone with the browser"}
  expected: "close is a real cleanup, saved files survive"
  priority: P0
  links: AC-DL-12 · A14 · A63
  fails_first: "staging files survive close or a saved file is deleted"

- id: T-1040
  family: crash_recovery
  behavior/op: a process crash leaves no publishable half-file and the startup sweep removes the orphan
  input: {class: boundary, concrete: "kill -9 during save_as into .part; restart with a fake clock beyond staging_ttl"}
  action: restart; sweep; download_policy
  oracle: {kind: fs, assert: "no .part file after sweep; no record resurrected; orphan staging dir removed; usage recounts to 0"}
  expected: "crash-safe cleanup, no durable download claims"
  priority: P1
  links: AC-DL-12 · A14 · ADR 0069 (process-crash honesty)
  fails_first: "a .part file is published as complete after restart"

- id: T-1041
  family: boundary
  behavior/op: a second save of an already-saved record returns the same facts without a second file/audit
  input: {class: idempotency, concrete: "save; save again with the same id"}
  action: download_save twice
  oracle: {kind: json_body, assert: "same path/bytes/sha256; already_saved=true; file mtime unchanged; one saved audit row; if the file was deleted out-of-band -> DOWNLOAD_NOT_FOUND and state=expired"}
  expected: "idempotent save, no duplicate side effect"
  priority: P0
  links: AC-DL-02 · A14
  fails_first: "the second save writes 'name (1).ext' or a second audit row"
```

---

## F. Concurrency, session isolation, sinks

```yaml
- id: T-1042
  family: concurrency
  behavior/op: two concurrent saves of the same record produce one file and one claim
  input: {class: concurrency, concrete: "asyncio.gather(save, save)"}
  action: two download_save calls
  oracle: {kind: fs, assert: "one published file; one save succeeded, the other returned already_saved or DOWNLOAD_NOT_READY{state:'saving'}; no .part residue; one audit row"}
  expected: "atomic claim under the per-session lock"
  priority: P0
  links: AC-DL-02 · A14
  fails_first: "two files or a corrupt interleaved write"

- id: T-1043
  family: concurrency
  behavior/op: the save lock never blocks the event loop across an await
  input: {class: concurrency, concrete: "a slow save_as (100 ms) while another download completes"}
  action: save + observe the second record
  oracle: {kind: state, assert: "the second completion is recorded while the first save is in flight; no lock held across the browser copy beyond the critical section"}
  expected: "lock scope is the publish, not the whole service"
  priority: P1
  links: AC-DL-02 · A14
  fails_first: "a global lock serializes capture and save"

- id: T-1044
  family: access_control
  behavior/op: session A cannot list, save or delete session B's download
  input: {class: malicious, concrete: "two sessions; A uses B's download_id"}
  action: page_capture(downloads/download_save/download_delete) in A
  oracle: {kind: error_id, assert: "list does not include B; save/delete -> DOWNLOAD_NOT_FOUND; B's file/state unchanged; no existence oracle"}
  expected: "session-scoped ids, IDOR closed"
  priority: P0
  links: AC-DL-06 · A41 · idor-ownership-gate
  fails_first: "A can save or delete B's file"

- id: T-1045
  family: boundary
  behavior/op: download_delete(all=true) is profile-scoped and bounded
  input: {class: boundary, concrete: "two profiles: A has 2 files (one from an earlier session of A), B has 2; A calls all=true"}
  action: download_delete(all=true)
  oracle: {kind: fs, assert: "both of A's files (including the earlier session) removed; B's 2 untouched; deleted=2; bytes_freed sum; one audit row; a second call deleted=0; .staging/.part/symlink untouched"}
  expected: "owner-level cleanup without cross-profile access"
  priority: P0
  links: AC-DL-06 · AC-DL-07 · A41 · A63
  fails_first: "all=true wipes the whole root or cannot clean an earlier session's files"

- id: T-1046
  family: observability
  behavior/op: audit rows are value-free and one per real transition
  input: {class: valid, concrete: "download with suggested='secret customer name.pdf', url='?token=abc'"}
  action: complete + save; read audit tail
  oracle: {kind: json_body, assert: "row has target_id=download_id, mode=state, count, bytes, reason class; no filename/url/token/body substring anywhere in audit/trace/evidence"}
  expected: "value-free sinks, complete agent view"
  priority: P0
  links: AC-DL-10 · ADR 0060 · A19 · pii-log-scan
  fails_first: "the filename or token appears in audit"

- id: T-1047
  family: observability
  behavior/op: metrics have bounded labels only
  input: {class: valid, concrete: "100 downloads with distinct filenames"}
  action: read aggregate counters
  oracle: {kind: json_body, assert: "labels are state/kind only; no filename/download_id/host label; counters increase by the exact count"}
  expected: "no cardinality bomb"
  priority: P2
  links: AC-DL-10 · B03
  fails_first: "a per-file label is created"

- id: T-1048
  family: integration
  behavior/op: page_wait_for(download) resolves on a terminal record without sleep
  input: {class: valid, concrete: "download completes after 50 ms; timeout 2 s"}
  action: page_wait_for(condition='download', download_state=['completed'])
  oracle: {kind: json_body, assert: "matched=true, download_id/state/bytes exact, elapsed_ms < timeout; the test contains no sleep; a second wait with since_seq works"}
  expected: "event-driven wait"
  priority: P0
  links: AC-DL-08 · A12a · §4.9
  fails_first: "the wait polls/sleeps or returns matched=true with no record"

- id: T-1049
  family: negative
  behavior/op: the download wait times out honestly and names the condition
  input: {class: invalid, concrete: "no download within 100 ms"}
  action: page_wait_for(condition='download', timeout_ms=100)
  oracle: {kind: error_id, assert: "WAIT_TIMEOUT{condition:'download',timeout_ms:100,seen:0}; matched is never true; no fabricated record"}
  expected: "no fake match"
  priority: P0
  links: AC-DL-08 · A10
  fails_first: "a timeout returns matched=true"

- id: T-1050
  family: contract
  behavior/op: MIME is taken only from a unique network record and never gates policy
  input: {class: edge, concrete: "one matching response text/plain; then two candidates; then none"}
  action: complete; read record
  oracle: {kind: json_body, assert: "unique -> mime='text/plain', mime_source='network_record'; ambiguous/none -> mime=null, mime_source='unknown'; saving the .exe still succeeds"}
  expected: "MIME is metadata, not a gate"
  priority: P2
  links: AC-DL-03 · A34
  fails_first: "MIME blocks an executable or is guessed from the extension"
```

---

## G. Protection, regression and spec

```yaml
- id: T-1051
  family: security
  behavior/op: POSIX published leaves are exactly 0600 and the directory 0700
  input: {class: valid, concrete: "save on POSIX"}
  action: stat the path and its parent
  oracle: {kind: fs, assert: "stat.S_IMODE(file)==0o600; dir==0o700; security.verified=true; no group/other bit"}
  expected: "ADR 0070 owner, not a chmod copy"
  priority: P0
  links: AC-DL-02 · A16 · ADR 0070
  fails_first: "mode 0644 or unverified"

- id: T-1052
  family: security
  behavior/op: a Windows save gets a protected DACL or fails closed
  input: {class: valid, concrete: "Windows job: save; then remove the ACL API availability"}
  action: save; assert ACL; then inject an ACL failure
  oracle: {kind: fs, assert: "aces are owner+SYSTEM+Administrators full control, protected, no inherited ACE; unavailable API -> ARTIFACT_PERMISSION_UNVERIFIED and the target is deleted"}
  expected: "verified Windows floor, fail closed"
  priority: P0
  links: AC-DL-02 · A16 · ADR 0070
  fails_first: "an inherited Users ACE is accepted"

- id: T-1053
  family: contract
  behavior/op: page_capture rejects a save when the policy is disabled but still reports the empty list
  input: {class: invalid, concrete: "downloads_enabled=false; a page tries to download"}
  action: page_capture(downloads); download_save(fake id)
  oracle: {kind: error_id, assert: "downloads returns [] with policy.enabled=false; save -> DOWNLOAD_BLOCKED; no fabricated blocked row; wait times out"}
  expected: "engine deny is honest"
  priority: P0
  links: AC-DL-05 · A46 · A22
  fails_first: "a synthetic blocked record or a save succeeds"

- id: T-1054
  family: contract
  behavior/op: spec parity across openapi, API doc, TOOLSETS and the registry
  input: {class: valid, concrete: "page_capture is in all four sources"}
  action: spec-parity-gate + contract test
  oracle: {kind: json_body, assert: "tool names/actions/args/results agree; counts are core16/state19/network23/capture24(of 26)/full30 UNMET; no source claims screenshot/pdf/permissions implemented"}
  expected: "one contract, four views"
  priority: P0
  links: AC-DL-11 · A21 · A47
  fails_first: "openapi says 23 or claims 26/30 green"

- id: T-1055
  family: security
  behavior/op: no execution/open/upload/raw-HTTP path exists in the slice
  input: {class: malicious, concrete: "static scan of the new modules"}
  action: grep/AST gate
  oracle: {kind: error_id, assert: "no os.startfile, subprocess, webbrowser, shell=True, httpx/requests, upload call in download modules; the only URL use is recording"}
  expected: "quarantine only"
  priority: P0
  links: AC-DL-03 · AC-DL-09 · A16 · ADR 0072
  fails_first: "a download helper opens the file or fetches a URL"

- id: T-1056
  family: regression
  behavior/op: the existing core/state/network surfaces are unchanged by the capture slice
  input: {class: valid, concrete: "the FULL suite before/after"}
  action: pytest + targeted M4 tests
  oracle: {kind: json_body, assert: "no M1–M4 test changes its claim; network still 23; page_ws/page_net/page_route/page_transport results unchanged; full --strict exit 0"}
  expected: "additive slice, no regression"
  priority: P0
  links: AC-DL-11 · A33 · A30
  fails_first: "a network test or profile count changes"
```

---

## Inherited map

| Inherited | Stays locked | M5 entry that claims precision | Note |
|---|---|---|---|
| T-238 | yes | T-1025, T-1055 | oracle amended by ADR 0072: an executable extension is stored inert, not blocked by extension |
| T-325 | yes | T-1005, T-1032, T-1033, T-1036 | download policy/caps/retention; **claimed by this slice**; "no global enable" amended to "the capture toolset is the enable boundary" (ADR 0072) |
| T-327 | yes | — | history/timeline export stays outside this slice |

**Not claimed:** T-1050 is metadata-only; no trace/video/screenshot/PDF/permissions/
dialog/source/scenario/schema/eval/upload; no per-profile policy; no pre-write CDP
cap (ADR 0072).

---

## AC → test map

| AC | Tests |
|---|---|
| AC-DL-01 | T-1006, T-1007, T-1008, T-1009, T-1010, T-1011, T-1012, T-1013, T-1014, T-1015 |
| AC-DL-02 | T-1021, T-1022, T-1041, T-1042, T-1051, T-1052 |
| AC-DL-03 | T-1025, T-1050, T-1055 |
| AC-DL-04 | T-1020, T-1024, T-1026, T-1027, T-1028, T-1029, T-1030 |
| AC-DL-05 | T-1004, T-1005, T-1031, T-1032, T-1033, T-1034, T-1035, T-1053 |
| AC-DL-06 | T-1044, T-1045 |
| AC-DL-07 | T-1036, T-1037, T-1038, T-1039 |
| AC-DL-08 | T-1048, T-1049 |
| AC-DL-09 | T-1001, T-1003, T-1055 |
| AC-DL-10 | T-1016, T-1046, T-1047 |
| AC-DL-11 | T-1000, T-1002, T-1054, T-1056 |
| AC-DL-12 | T-1039, T-1040 |

---

*End of TDD-LOCK-DOWNLOADS.*

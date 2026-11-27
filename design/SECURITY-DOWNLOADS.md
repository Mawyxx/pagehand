# SECURITY — M5 downloads (browser-initiated file capture)

**Task:** `M5-DOWNLOADS` · **Tier:** PRIME+ · **Status:** DESIGN (PHASE 0.5; the
PHASE 4.5 re-check runs against the implementation).
**Owner:** Builder of the slice; Guardian verifies; a fresh Verifier signs the
FULL run.
**Scope:** `page_capture` download actions, `page_wait_for(condition="download")`,
the Playwright download bridge, the local jail, retention and delete.
**Accepted decisions:** ADR 0060 (agent-visible values complete; logs/audit/trace/
evidence value-free), ADR 0070 (verified at-rest protection), ADR 0072 (download
quarantine jail). This file starts at `SEC-DL-001`; earlier `SEC-xxx` ids keep
their owners.

---

## S00 — Axioms applied

| Axiom | Application |
|---|---|
| assume breach | the filename, URL, `Content-Disposition`, page script and the bytes themselves are attacker-controlled |
| deny by default | downloads exist only under the `capture` toolset; a disabled policy is an engine deny; save is a second explicit step; no auto-open/execute/upload |
| least privilege | one jail per session, only published leaves are agent-visible; no shell, no raw HTTP client, no upload channel |
| complete mediation | toolset gate → strict schema → session authz → download id lookup → state check → policy → jail publish → verified path |
| defense in depth | name sanitizer **and** resolve-under-root **and** symlink refusal **and** `SecureFile` read-back; engine allow **and** tool policy |
| fail closed | unsafe name, symlink, unverified protection, quota, disabled policy, missing staging → named error, nothing published |
| secure defaults | `downloads_enabled=true` only inside the opt-in `capture` toolset; files are quarantined and not published until `download_save`; retention 7 days |
| minimize surface/data | one tool, four actions; bounded file count/bytes/quota; no filename/URL copied into audit |
| separation of duties | bridge captures, service decides, store publishes, `SecureFile` proves; no single module both captures and publishes |
| verifiable security | every control maps to a locked test with an observable oracle |
| privacy by design | retention + explicit delete + value-free sinks; the filename is data, never a path |

---

## S01 — Assets, data classes, trust boundaries

### Assets

| Asset | Class | Where | Protection |
|---|---|---|---|
| downloaded file bytes | **secret/PII/unknown** | engine temp (ephemeral) or persistent staging → published jail | engine temp is OS-managed and outside our control; persistent staging `0700`/protected dir; published leaf `0600`/protected DACL; verified; no upload |
| suggested filename | **untrusted data** | tool result, event | sanitized for the path; returned as JSON-escaped data; never a path component |
| download URL | **confidential** (may contain tokens in query) | tool result, record | complete to the agent (ADR 0060); redacted in sinks; never in audit |
| page/opener URL | confidential | record | redacted in sinks; complete in the tool result |
| `sha256`/`bytes` | internal | tool result, audit | allowed in audit (content fingerprint, not content) |
| download id / session id | internal | all surfaces | opaque; session-scoped |
| jail path | internal | tool result | absolute path is agent-visible by necessity; never accepted back as input |
| audit/trace/evidence | internal | sinks | ids, states, sizes, reason classes only; **no filename/url/content** |
| config root/caps | internal | config | operator-owned; not writable through the tool |

### Trust boundaries

```
untrusted browser page ──► Playwright Download object ──► DownloadBridge
                                                               │ (data only)
                                                               ▼
agent (MCP client) ──► page_capture strict args ──► DownloadService ──► FsDownloadStore
                                                               │              │
                                                               ▼              ▼
                                                        audit/events     jail + SecureFile
```

1. **Page → bridge:** filename, URL, bytes, popup page are data. The bridge never
   interprets them as instructions (prompt injection, §1.11.6).
2. **Agent → tool:** `download_id`, `name`, `overwrite`, `all` are untrusted
   input; strict action/arg tables and bounds run first.
3. **Service → store:** only a sanitized leaf and a claimed record cross; the
   store resolves under the root.
4. **Store → OS:** `SecureFile` is the only protection mechanism.
5. **Sinks:** audit/trace/evidence are value-free; the agent-visible `download`
   event carries only `download_id`/`state`/`bytes`/`suggested_filename`; the tool
   result is the complete view.

---

## S02 — Threat model (STRIDE per boundary)

### A. Page → bridge (download source)

| Threat | Example | Control | Test |
|---|---|---|---|
| Spoofing | a page triggers a download from an unexpected origin | the browser's own origin/cookie policy decides; PageHand does not add a second origin claim; the record carries `page_url`/`url` as data | T-1007 |
| Tampering | `Content-Disposition` filename with `../../` / NUL / RTL override | sanitizer; path built only from the sanitized name; control/bidi chars removed | T-1026, T-1030 |
| Repudiation | "I never downloaded that" | one audit row per observed/completed/saved with ids/sizes | T-1046 |
| Information disclosure | page reads another origin's file | browser sandbox/origin policy unchanged; no `file://` support added | T-1009 |
| DoS | 10 000 tiny downloads / 1 giant file | `max_files`, `max_bytes`, quota, bounded record list | T-1032…T-1035 |
| Elevation | filename `CON`/`..`/absolute path | reserved-name repair; absolute/`..` rejected; symlink refused | T-1026…T-1029 |

### B. Agent → tool

| Threat | Example | Control | Test |
|---|---|---|---|
| Spoofing | another session's `download_id` | lookup inside `session_id`; foreign id = `DOWNLOAD_NOT_FOUND` | T-1044 |
| Tampering | `name="../../outside"` | sanitizer + resolve-under-root + `DOWNLOAD_PATH_INVALID` | T-1026 |
| Repudiation | save without a trace | audit row with `download_id`, bytes, state | T-1046 |
| Information disclosure | list/save another session's file | session partition; no profile-wide list | T-1044 |
| DoS | `limit=10^9`, `name=10^9` | bounds (`limit` 1..200, `name` ≤180); `LIMIT_EXCEEDED`/`SCHEMA_INVALID` | T-1004, T-1018 |
| Elevation | pass `path`/`root` to write anywhere | those fields do not exist in the action schema; unknown arg = `TOOL_ACTION_INVALID` | T-1001 |

### C. Service → jail

| Threat | Example | Control | Test |
|---|---|---|---|
| Path traversal | symlinked `runtime/downloads/<session>` | resolve under root; every existing parent must not be a symlink; `DOWNLOAD_PATH_INVALID` | T-1027 |
| TOCTOU | target swapped between check and replace | per-session save lock; temp→replace in the same dir; non-regular target refused; overwrite explicit | T-1028, T-1038 |
| Partial write | crash during `save_as` | publish via `.part-*`; final only after hash+replace; failed temp deleted | T-1022, T-1040 |
| Wrong permissions | POSIX umask / Windows inherited ACE | `SecureFile.harden` + independent `prove`; failure deletes the target | T-1051, T-1052 |
| Disk exhaustion | quota bypass via many sessions | quota is per profile; staging + published counted; `DOWNLOAD_LIMIT` | T-1035 |

### D. Sinks

| Threat | Example | Control | Test |
|---|---|---|---|
| Secret leakage | audit stores `suggested_filename`/URL | fixed audit fields: id/state/bytes/reason class only | T-1046 |
| Cardinality bomb | metric label = filename | no per-file metric label; aggregate counters only | T-1047 |
| Injection into logs | filename with newline/ANSI | filename never reaches an audit/trace/evidence sink; reasons are enumerated classes; the agent event carries it as JSON-escaped data only | T-1030, T-1046 |

---

## S03 — Identity, session, authorization

- The principal is the MCP client process. There is no multi-tenant auth; the
  session id is the partition, exactly as for `page_net`/`page_ws`.
- Every action calls `SessionRegistry.get(session_id)` first; a missing/expired
  session is `SESSION_NOT_FOUND`/`SESSION_EXPIRED` before any file operation.
- `download_id` is resolved **inside** the session's record map. A valid id from
  another session is `DOWNLOAD_NOT_FOUND` (no existence oracle, no cross-read).
- `download_delete(all=true)` is **profile-scoped**: it clears published files
  under `<root>/<profile_key>/`, including earlier sessions of the same profile.
  It cannot cross a profile boundary (a different profile has a different root).
  The cleanup is audited once and is the owner's explicit "clear my downloads".
- An operator (not the agent) owns `download_root`, caps and retention. No tool
  action changes policy in v1; `download_policy` is read-only. This closes the
  "agent raises its own cap" path.
- Absolute jail paths are returned to the agent (it needs the file), but no
  action accepts a path as input.

---

## S04 — Secure code and safe defaults

- **One tool, one owner.** `page_capture` owns capture; no `page_download`, no
  URL fetch, no HTTP client.
- **Strict args.** Each action has a frozen argument set; unknown/foreign fields
  are `TOOL_ACTION_INVALID` before a dispatch claim (same pattern as
  `routes_network.py`).
- **Bounds at the boundary.** `limit`, `name`, `timeout_ms`, caps, retention and
  quota are validated in the schema/config before use (A42).
- **No trust in the extension or MIME.** Any extension is accepted; nothing is
  executed; MIME is `null`/`unknown` unless a unique network record supplies it,
  and it never gates a decision.
- **No execution/open/upload.** A static gate rejects `os.startfile`,
  `subprocess`, `webbrowser`, `shell=True`, `httpx`/`requests` in the download
  modules.
- **Fail closed.** Disabled policy, unsafe name, symlink, quota, unverified
  protection, missing staging → named error; no partial publish.
- **No swallowing.** Every expected failure is a named `Download*` variant;
  adapter exceptions are mapped at the boundary; cleanup runs in `finally`.

---

## S05 — Data, crypto, privacy

- At-rest protection is ADR 0070: POSIX `0600`/`0700` with exact-stat read-back;
  Windows protected DACL (owner + SYSTEM + Administrators) with ACE re-read.
  A non-NTFS volume or unreadable DACL fails closed.
- `sha256` is computed over the exact published bytes; it is a fingerprint, not
  encryption. The files are **not** encrypted; the jail's protection is the
  access-control floor. This is stated honestly and is a revisit-if for an
  encrypted jail.
- Retention: 7 days default (1h..30d), applied to published files; staging TTL
  24h (1h..7d). Explicit `download_delete` removes bytes immediately.
- The audit log retains ids/states/sizes/reasons only. The filename and URL are
  **not** copied there; the agent-visible tool result is the only place they
  appear.
- Downloaded content is untrusted data. PageHand does not parse it, preview it,
  scan it or send it anywhere. The agent must treat it as untrusted.

---

## S06 — Supply chain and infrastructure

- No new runtime dependency; stdlib only. No new CI workflow is needed for the
  slice; `ci-harden-gate` is unchanged.
- The Windows ACL path is the existing FFI surface (ADR 0070); no new native
  code and no new `unsafe`/`ctypes` block.
- The jail is local-only; no network egress is added, so `ssrf-gate` is not
  engaged. `path-escape-gate` and `retention-gate` are engaged.

---

## S07 — Detection and response

- Aggregate counters: `downloads_observed`, `completed`, `blocked`, `failed`,
  `saved`, `deleted`, `expired`, `bytes_in`, `bytes_published`. No filename/URL
  labels.
- One audit row on observe/complete/save/delete with `target_id=download_id`,
  `mode=<state>`, `count=files`, `bytes=<n>` (additive field), `reason` class.
- `download_policy.diagnostics` exposes bounded counters (`early_dropped`,
  `popup_rejected`, `sweep_truncated`, `late_callbacks`) so an operator can see
  a degraded capture without a value leak.
- Runbook: if the jail is compromised, stop the process, rotate any secrets that
  may have been downloaded, delete the jail, and lower `download_max_bytes`;
  the existing rotate/revoke runbook (B13) applies.

---

## S08 — Security testing and evidence

| Control | Gate / test |
|---|---|
| path traversal / absolute / symlink / reserved names | `path-escape-gate` + T-1026…T-1030 |
| session IDOR | `trust-pipeline-gate` + T-1044 |
| bounds (limit/name/caps) | `param-bounds-gate` + T-1018, T-1031 |
| quota/file cap | T-1032…T-1035 |
| verified at-rest protection | `secure-file` tests + T-1051, T-1052 |
| retention/delete | `retention-gate` + T-1036…T-1039 |
| no execution/open/upload | `upload-safety-gate`? no; a dedicated AST check + T-1055 |
| audit value boundary | `pii-log-scan` + T-1046, T-1047 |
| spec parity | `spec-parity-gate` + T-1054 |
| coverage | `coverage-critical-100` on the new domain/application/fs owners |

Evidence keys: `downloads: APPLIED:<tests>` · `retention: APPLIED` ·
`path_escape: APPLIED` · `security_ac: AC-DL-…` · `residual_risks` below.

---

## S09 — Governance and residual risks

### Residual risks (stated, not hidden)

1. **Completion-time size cap.** Playwright writes the body before
   `download.path()` resolves; a file larger than `max_bytes` is deleted at
   completion, not prevented byte-by-byte. In persistent mode the body is in the
   jail staging directory; in ephemeral mode it is in the engine's OS temp
   directory, outside the jail and the quota. The file is never published, and
   `max_bytes × max_files` bounds concurrent temp growth. A CDP
   `Browser.downloadProgress` pre-write cancel is a revisit-if.
2. **Disk quota is application-level, not an OS quota.** A hostile page can fill
   the volume up to the configured quota plus one in-flight file (persistent),
   or up to `max_bytes × max_files` in the engine temp (ephemeral). Mitigation:
   `max_bytes`, `max_files`, `quota_bytes`, staging TTL; an operator can set an
   OS quota or a small volume.
3. **No antivirus/CDR.** A downloaded executable is stored as inert bytes and
   never executed or opened; the agent may still copy it elsewhere. The tool
   does not claim safety of the content.
4. **No per-profile policy in v1.** Global config only. A second profile shares
   the caps; a per-profile override is a separate ADR.
5. **Popup capture is bounded.** More than 8 live popup pages are not captured;
   the diagnostic counter is honest. Multi-tab/popup lifecycle remains M6.
6. **Windows Administrators/SYSTEM can read the jail by design** (ADR 0070's
   platform floor); this is not owner-exclusive encryption.
7. **Filename is data.** A homoglyph/RTL name can still deceive a human reading
   the result; the sanitized `filename` and the raw `suggested_filename` are
   both returned so the difference is visible. The path uses only the sanitized
   form.
8. **`sha256` is not a malware verdict.** It proves integrity, not safety.
9. **No force-download of an inline resource.** If the browser renders a PDF,
   image or HTML page instead of downloading it, no `Download` event exists and
   PageHand does not fetch the URL itself. The agent can follow a link the page
   provides as a download, but cannot turn an arbitrary rendered resource into a
   file without a raw HTTP client (out of scope by ADR 0072).
10. **Download records are process-scoped.** A restart loses `download_id`s; the
    published files remain on disk, count toward the profile quota, and are
    cleaned by retention or `download_delete(all=true)`. There is no durable
    download ledger in v1.

### Waivers

None. If a control cannot be implemented honestly, it becomes
`SKIPPED(ADR{reason, sunset})`, never a green stub (A22).

---

*End of SECURITY-DOWNLOADS.*

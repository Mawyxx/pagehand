# ADR 0072 — Downloads: browser-initiated capture into a quarantine jail

**Status:** accepted design (implementation follows the M4 close; this ADR is
written at PHASE 0.5 and is the decision record, not a claim that the code is
green).
**Numbering note:** 0071 is the flaky-detector ADR
(`docs/adr/0071-flaky-detector-n10.md`); this ADR remains 0072.

## CONTEXT

The agent can already read a page, act on it, and observe its network, but it
cannot obtain a file the page offers. `page_capture` existed only as a design
target (`docs/CAPTURE.md`), with downloads disabled by default
(`DOWNLOAD_BLOCKED`), an extension allowlist, a 20 MB cap, and a per-profile
enable flag. That design predates the decision that the agent must be able to
download **anything the browser can download** — any extension, attachments,
direct file navigations, `blob:`/`data:` files created by script, JS-generated
files, repeated and parallel downloads.

Constraints that shape the decision:

- Downloads must be **browser-initiated**. A raw HTTP client would bypass the
  browser's cookies, CORS, CSRF, origin policy and TLS state, become an SSRF and
  exfiltration surface, and contradict the project's "no raw HTTP client" line
  (NETWORK §1, ADR 0059).
- The file is untrusted bytes. It must never be opened, executed, scanned with a
  shell, or uploaded.
- The existing at-rest owner is `SecureFile` (ADR 0070): POSIX `0600`/`0700` with
  a read-back; Windows protected DACL with ACE re-read; fail closed. The jail
  must use it, not a new `chmod`.
- The 30-tool surface is fixed (ADR 0026). Downloads are part of
  `page_capture`; a new top-level tool would be a second owner and a surface
  cost.
- Playwright 1.61 exposes `page.on("download")`, `accept_downloads`, and the
  `Download.path/save_as/delete/failure/cancel` API. `downloads_path` exists only
  on `launch_persistent_context` (not on `Browser.new_context`), which is why the
  jail design distinguishes persistent staging from the ephemeral engine temp. It
  does **not** expose a public streaming read (`create_read_stream`) in the
  installed build.
- The toolset profiles are the opt-in boundary: `capture` is a separate profile;
  `core`/`state`/`network` must not gain a file-writing tool silently.

## OPTIONS

1. **A separate `page_download` tool.** Rejected: it duplicates `session_id`,
   strict-args, toolset and tool-result ownership; ADR 0026/0059 put capture in
   `page_capture`; a new tool would make the surface 31 and split the capture
   contract.
2. **A raw HTTP client (`httpx`/`requests`) with a URL parameter.** Rejected: it
   is not a browser download; it bypasses cookies/CORS/origin/TLS, becomes an
   SSRF/exfiltration oracle, and turns the tool into a general fetcher. The
   agent's own terminal remains the way to issue arbitrary HTTP requests.
3. **CDP `Browser.setDownloadBehavior(eventsEnabled=true)` as the primary
   mechanism, cancelling on `Browser.downloadProgress`.** Rejected for v1:
   Playwright already installs its own download behaviour; a second owner
   conflicts, and correlating a CDP `guid` to a Playwright `Download` is
   ambiguous. It is the revisit-if for a pre-write byte cap.
4. **Playwright `page.on("download")` + `downloads_path` inside the jail +
   explicit `download_save` (chosen).** The engine writes the body into a
   private staging directory inside the jail; the application records
   `observed → in_progress → completed`; `download_save` publishes through a
   temp leaf, `SecureFile` harden/verify, sha256 and `os.replace`.
5. **Keep downloads disabled by default and require an extension allowlist.**
   Rejected: the owner requirement is "any file the browser can download"; an
   extension allowlist is security theatre because the tool never executes the
   file. The real controls are quarantine, no publish until explicit save, caps,
   verified protection, retention and delete.

## CHOICE

- `page_capture` gains four actions: `downloads`, `download_save`,
  `download_delete`, `download_policy`; `page_wait_for` gains
  `condition="download"`. No new top-level tool.
- `capture` becomes a real profile: core 16 + state 3 + network 4 +
  `page_capture` = **24 of 26 target**; `full` stays 30 **UNMET**.
- Capture source: `PlaywrightPage` installs `page.on("download")` at
  construction with a bounded early buffer (16); `bind_downloads` attaches the
  bridge inside `SessionRegistry.open/resume`; popup pages are attached
  (bounded 8) for completeness; no multi-tab API.
- Staging: `accept_downloads` from config; `downloads_path =
  <download_root>/<profile_key>/.staging/<session_id>/<epoch>` (0700/protected)
  **for persistent contexts only** — `Browser.new_context` has no `downloads_path`
  in Playwright 1.61, so an ephemeral context uses the engine temp and the
  `.part` jail leaf is the first durable write. The session id is allocated
  before `open_page`; resume increments the persistent epoch.
- Completion: one monitor task per download awaits `Download.path()`, records
  exact bytes, and blocks+deletes on `max_bytes`, `max_files` or quota.
- Publish: `download_save` → per-session lock → sanitized leaf under
  `<download_root>/<profile_key>/<session_id>` → `save_as(.part-*)` →
  `SecureFile.harden` → streamed sha256 → `os.replace` → independent
  `SecureFileGuard.prove` → delete staging. A failure leaves the record
  `completed`; no unverified path is returned.
- Policy: global config (enabled, root, 1 GiB/100 files/4 GiB quota defaults,
  7-day retention, 24 h staging TTL), validated at composition. `download_policy`
  is read-only and recounts usage from disk; the quota, retention and
  `download_delete(all=true)` are profile-scoped.
- Safety: any extension; no execution/open/upload; no URL/path input; traversal
  and symlinks refused; audit/trace/evidence rows carry ids/states/sizes/reason
  classes only, while the agent-visible `download` event may carry
  `suggested_filename`; files are published only inside the profile/session jail
  with verified protection.
- Retention: published files expire after `retention_ms`; staging is removed on
  session close and by the startup sweep; `download_delete` removes bytes now and
  is idempotent.

## REASON

The browser is the only honest download source: it carries the cookies, origin
and TLS state that made the file available. Playwright's download event is the
one signal that covers `Content-Disposition`, direct file navigation and
script-created `blob:`/`data:` files. A separate save step makes publication an
explicit, auditable decision instead of a side effect of a click. The jail plus
`SecureFile` gives a proven at-rest floor, and the disk-truth quota prevents an
in-memory counter from lying after an out-of-band delete. Refusing URL/path
inputs keeps the tool out of the SSRF/exfiltration class.

## TRADE-OFF

- **Completion-time size cap.** Playwright writes the body before
  `download.path()` resolves; a file larger than `max_bytes` is deleted at
  completion, not prevented byte-by-byte. In persistent mode the body is inside
  the jail staging directory; in ephemeral mode it is in the engine's OS temp
  directory, outside the jail and the quota, bounded by `max_bytes × max_files`
  concurrent downloads. The file is never published. A CDP progress cancel is
  the revisit-if.
- **No antivirus/CDR.** The bytes are inert and never executed or opened; the
  tool makes no safety claim about the content.
- **No per-profile policy in v1.** The caps are process-wide; two profiles share
  them. A per-profile override needs a profile schema decision and is deferred.
- **One extra copy.** `save_as` copies staging → temp → final, then deletes
  staging. For a 1 GiB file this is two transient writes inside the jail;
  acceptable because downloads are not a hot path and the disk is bounded by the
  quota.
- **No force-download of an inline resource.** If the engine renders a PDF,
  image or HTML page instead of downloading it, there is no `Download` event and
  PageHand does not fetch the URL itself; that would be a raw HTTP client. The
  agent can only obtain files the browser decides to download (or a link the page
  exposes as a download).
- **Popup capture is bounded.** More than 8 live popup pages are not captured;
  the diagnostic counter is honest. Full multi-tab/popup lifecycle remains M6.
- **Filename is data, not a path.** The agent sees the raw suggested name and
  the sanitized filename; a homoglyph/RTL name can still deceive a human reader,
  but it cannot escape the jail.
- **`full=30` remains UNMET.** This slice adds one tool of the six missing; it
  must not be reported as 30/30.

## REVISIT-IF

- A pre-write byte cap becomes mandatory (hostile 100 GiB body): adopt CDP
  `Browser.setDownloadBehavior(eventsEnabled=true)` + `Browser.downloadProgress`
  cancellation, or an OS quota, and supersede this ADR.
- The installed Playwright exposes a public streaming read
  (`Download.create_read_stream`): stream into the jail with the cap applied
  before the write, and remove the completion-time trade-off.
- Per-profile download policy is required: add it to the profile schema with an
  explicit migration and a new ADR; do not overload the global config.
- Downloads must be encrypted at rest (not only access-controlled): link an
  encrypted-jail ADR; `SecureFile` alone is not encryption.
- Multi-tab/popup lifecycle lands (M6): replace the bounded popup attach with
  the real tab owner instead of extending this ad hoc hook.
- A content scanner/AV becomes a requirement: it must be a separate, bounded,
  non-shell pipeline; this ADR's "never scanned" statement must be amended, not
  silently changed.

## AMENDMENT (M5-D4) — count assertions only

The D4 surface change moves every count assertion from the old implemented
`23` to the honest `24` (`core 16 + state 3 + network 4 + page_capture`) and
pins `capture = 24 of 26 target`, `network = 23`, `full = 24 implemented of the
30 design target, still UNMET`. This is a **count amendment, not a scope
weakening**: `capture` remains PARTIAL (screenshot/PDF/permissions pending),
`trace`/`scenario`/`custom` stay at 23 and never expose `page_capture`
(F-01), and `full` is still not claimed green. `scripts/prime_check.py
check_spec_parity`, `docs/TOOLSETS.md`, `openapi/mcp-tools.yaml` and the
`test_m2/m3/m4_toolset` assertions now spell the same four equalities (T-1057).
No option in this ADR changes; no trade-off is removed.

---

*End of ADR 0072.*

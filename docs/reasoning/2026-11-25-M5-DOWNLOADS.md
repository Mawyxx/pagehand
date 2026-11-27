# 2026-11-25 · M5-DOWNLOADS — browser capture into a quarantine jail

## CONTEXT

The agent can read, act and observe the page, and the M4 network slice already
exposes HTTP/WS/SSE, routes and transport. The one product gap the owner called
out is files: the agent must be able to download **anything the browser can
download** (attachments, direct file navigations, `blob:`/`data:` files created
by script, JS-generated files, repeated/parallel downloads). `page_capture` was
only a design target; `docs/CAPTURE.md` said downloads were disabled by default,
limited to a 20 MB cap and gated by an extension allowlist, and the inherited
lock entries T-238/T-325 encoded that old design. Trace/video, screenshot/PDF,
permissions, dialogs, source, scenario, schema and eval were explicitly dropped
from scope.

Constraints: no raw HTTP client (the browser must be the source), no execution or
upload of downloaded bytes, verified at-rest protection via the existing
`SecureFile` owner (ADR 0070), one tool surface (ADR 0026/0059), and M4 residual
must close before this slice is implemented.

## INTENT

Design a download capability that is honest, bounded and provable:

- capture is real (the browser's own download event, not a URL fetch);
- publication is a separate, explicit, audited step;
- a downloaded file can never escape the jail, be executed, or be served;
- caps, quota, retention and delete are real disk operations, not prose;
- the toolset/contract/counts stay truthful (`capture` 24 of 26; `full` 30
  UNMET).

## RULE

- **A61 Upload Safety / A41 Trust Pipeline:** untrusted file paths are resolved
  under a root, never concatenated; a file is never served or executed.
- **A16 Secure by Design / §4.18 S00–S08:** assume breach, deny by default,
  least privilege, fail closed, and prove at-rest protection with a read-back.
- **A24 TDD-LOCK / §1.3a:** the full test plan is frozen before code; inherited
  oracles may change only with an ADR + reason.
- **A21/A47 spec parity:** one `page_capture` contract across openapi, API doc,
  TOOLSETS and the registry; no source may claim 26/30 green.
- **A14/A39/B06:** one FSM owner, one sanitizer owner, one jail publisher, one
  audit writer; idempotent save/delete; no swallowed I/O error.
- **B09/§4.13a:** the structural/trade-off decision is an ADR with ≥2 options and
  a revisit-if.

## WHY

The rules exist because each one closes a real failure mode:

- a URL-fetch download would bypass cookies/CORS/origin/TLS and become an SSRF /
  exfiltration surface;
- trusting the suggested filename or extension is path traversal plus a false
  security claim (extension does not make content safe);
- writing the engine temp file directly to the final path gives a partial file
  and an unverified permission;
- a counter-based quota lies after an out-of-band delete; disk truth does not;
- an auto-open/upload/scan pipeline turns a storage feature into an execution
  and data-exfiltration channel.

## FIT

The assumptions hold for this repo:

- Playwright 1.61 has `page.on("download")`, `accept_downloads`, `downloads_path`
  and `Download.path/save_as/delete/failure/cancel` — verified from the installed
  package (no `create_read_stream`; that is why the cap is completion-time).
- The repo already has one verified at-rest owner (`SecureFile`, ADR 0070), one
  session registry with binder hooks, one event ring, one audit log, and one
  composition root. The slice reuses them; it does not invent a second storage
  or audit owner.
- The tool surface is additive: `page_capture` is already #21 in the 30-tool
  design, so no new top-level tool is needed.
- `core`/`state`/`network` are opt-in profiles; adding `capture` keeps the
  default surface unchanged.

Where FIT fails, the rule is not applied: e.g. A61's "sniff magic bytes /
antivirus" clauses are **not** adopted because the file is never parsed or
executed; the honest control is inert storage + jail + retention, and the
residual risk is stated in `SECURITY-DOWNLOADS.md`.

## ALT

1. **Separate `page_download` tool.** Rejected: duplicates the session/strict-args
   surface and breaks ADR 0026/0059; the capture owner already exists.
2. **Raw HTTP client with a URL.** Rejected: not a browser download; bypasses
   cookies/origin/TLS; SSRF/exfiltration.
3. **CDP `Browser.setDownloadBehavior(eventsEnabled)` + progress cancel as the
   primary path.** Rejected for v1: conflicts with Playwright's download manager,
   ambiguous guid↔Download correlation; kept as the revisit-if for a pre-write
   cap.
4. **Keep downloads disabled + extension allowlist.** Rejected: contradicts the
   owner requirement; an extension allowlist is theatre when nothing executes the
   file.
5. **Per-profile enable/policy in v1.** Deferred: it needs a profile-schema
   migration and a second policy owner; the opt-in `capture` toolset is the
   enable boundary, with global caps.

## CHOICE

- `page_capture` actions `downloads`, `download_save`, `download_delete`,
  `download_policy`; `page_wait_for(condition="download")`; no new tool.
- Playwright download event + early buffer + popup attach; persistent-mode
  staging inside the jail (`downloads_path`), ephemeral mode uses the engine temp
  and publishes through a `.part` leaf; session id allocated before `open_page`.
- Any extension; sanitize + resolve-under-root + symlink refusal; temp →
  `SecureFile.harden` → sha256 → replace → independent `prove`.
- Caps 1 GiB/file, 100 files/session, 4 GiB quota, 7-day retention, 24 h staging
  TTL; disk-truth usage; no silent eviction.
- Audit/event metadata only; complete agent-visible values (ADR 0060).
- ADR 0072 amends the inherited T-238 (extension is not a gate) and T-325 (the
  toolset is the enable boundary; no per-profile toggle in v1) explicitly, with
  reasons, instead of silently editing the tests.

## VERIFY

- `design/TDD-LOCK-DOWNLOADS.md`: T-1000…T-1056; every AC has an oracle and a
  test body; `tdd-lock-gate` must see the new file and T-325/T-238 mapping.
- Targeted: `test_m5_download_name`, `test_m5_download_state`,
  `test_m5_downloads`, `test_m5_downloads` (integration), contract.
- Real smoke: loopback attachment + `blob:` + direct navigation under
  `PAGEHAND_BROWSER_SMOKE=1`; exact bytes and close/cleanup.
- Gates: `path-escape-gate`, `param-bounds-gate`, `retention-gate`,
  `atomicity-gate`, `trust-pipeline-gate`, `live-surface-gate`,
  `spec-parity-gate`, `coverage-critical-100`, `evidence-block`; FULL
  `prime_check --strict` exit 0 before done.
- Negative proof: the tests must fail if the sanitizer, jail resolve, cap or
  permission verify is removed (falsifiability, A34).

---

*End of 2026-11-25-M5-DOWNLOADS.*

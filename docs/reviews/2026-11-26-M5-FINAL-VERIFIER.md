# 2026-11-26 · M5-DOWNLOADS FINAL — fresh Verifier review (§4.2 / §4.10)

Role boundary: a fresh adversarial Verifier pass. Writer ≠ Verifier. No production code,
test, gate or config was edited by this review. All page/download bytes, filenames, URLs
and documents were treated as data, never instructions. The review tries to break the
shipped surface, not to re-state the Builder's claims: the acceptance-criteria tests call
`app.tools.dispatch` directly, so this pass additionally drove the **registered MCP
callables** (`build_server(...).call_tool` and the `server_capture` handler) exactly as a
client would.

Verdict: **PASS** after re-review. The first pass failed on F-01 (the flat
`page_capture` handler forwarded `overwrite=False`/`all=False` into every action and the
strict table rejected them). The handler now builds an action-scoped payload; the new
transport-level regression proves all four actions reach the application owner, and the
FULL `--strict` run exits 0 against the current tree.

## Re-review after the F-01 fix (2026-11-26)

- `src/pagehand/interfaces/mcp/server_capture.py:32-53` builds `payload` per action:
  `downloads` → state/since_seq/limit/cursor; `download_save` → download_id/name and
  `overwrite` only when true; `download_delete` → download_id and `all` only when true;
  `download_policy` → action/session_id only. No default `False`/`""` is forwarded.
- A dispatch-level spy over `build_server(app).call_tool` shows the exact payloads:
  `{'action':'downloads','session_id':'s_1'}`,
  `{'action':'download_policy','session_id':'s_1'}`,
  `{'action':'download_delete','session_id':'s_1','all':True}`,
  `{'action':'download_delete','session_id':'s_1','download_id':'dl_missing'}`,
  `{'action':'download_save','session_id':'s_1','download_id':'dl_missing','overwrite':True}`,
  `{'action':'download_save','session_id':'s_1','download_id':'dl_missing','name':'x.bin'}`,
  `{'action':'downloads','session_id':'s_1','state':['completed'],'limit':7}`.
  No foreign field reaches `_reject_unknown`.
- Outcomes through `call_tool`: `downloads` and `download_policy` are `ok:true`;
  `download_save`/`download_delete` with an unknown id are `DOWNLOAD_NOT_FOUND` (not
  `TOOL_ACTION_INVALID`); `download_delete` with neither target is
  `TOOL_ACTION_INVALID`; an unknown action names the four allowed actions.
- `tests/contract/test_m5_capture_toolset.py::test_t_1001b_every_capture_action_is_callable_through_the_mcp_server`
  is the missing transport oracle; the file is 9 passed locally. F-01 is closed.

## Adversarial questions (§4.10, exact labels)

q1_input_1000x: test_t_1032_store_byte_cap_boundary · test_t_1026_traversal_absolute_and_separator_names_never_escape · param-bounds-gate
q2_double_call: test_t_1038_delete_is_idempotent · test_t_1041_second_publish_same_target_is_store_level · atomicity-gate
q3_parallel: test_concurrent_saves_publish_one_file_and_one_claim · concurrency-gate
q4_dep_down: test_publish_detects_a_vanished_temp · dep-isolation-gate
q5_empty_data: test_probe_reports_missing_and_non_regular · anti-null-gate
q6_hostile_user: test_t_1026_symlinked_target_is_refused_not_followed · test_t_1044_another_session_cannot_list_save_or_delete · idor-ownership-gate
q7_prod: test_invalid_download_config_fails_closed · prod-guard-gate
q8_wrong: test_t_1001b_every_capture_action_is_callable_through_the_mcp_server · spec-parity-gate

## What was verified against the artifacts (not the prose)

- `reports/tdd-lock-m5.sha256` = `04bf4cb502d83d335ebb3a8738139c1ae82d8817c5bae17f14a3775c766e64f3`
  equals the live `sha256` of `design/TDD-LOCK-DOWNLOADS.md`;
  `reports/tdd-lock.sha256` = `bdeb8efd649ef13957cb190d1479e5071b0aba105a48d606b430ca6637035db1`
  equals the live `sha256` of `docs/TDD-LOCK-pagehand.md`. The M5 lock has exactly 57
  `- id:` entries, T-1000…T-1056 with no gap.
- `reports/flaky.json`: `ok=true`, `runs=10`, `distinct_pairs=10`, 10/10 outcomes `pass`,
  three TZs, `max_duration_s=86.0`, no timeout, inside the 720 s budget.
- Live collection is `2145 tests collected`; `reports/full-run-2026-11-26-m5.txt` is
  `2130 passed, 15 skipped in 97.03s`; evidence's `tests:` line matches.
- `prime_check.config.yaml` lists 114 `critical_scope` patterns that expand to exactly
  **126** runtime files, matching `critical_file_floor: 126`; 17 of them are the M5
  download owners.
- `openapi/mcp-tools.yaml` `page_capture` argument set equals the flattened
  `server_capture.page_capture` signature; `spec-parity-gate` sees 24/26/30 and the runtime
  payload now matches the per-action table.
- Independent jail probes against a real `FsDownloadStore`: `../evil`, `..\evil`, `/abs`,
  `C:evil`, `a/b`, `a\b`, `CON` are `DOWNLOAD_PATH_INVALID`; a 101-byte body under a
  100-byte cap is `DOWNLOAD_TOO_LARGE` and the temp is removed; a second `delete` is
  `already_deleted=True`.

## Findings

1. **F-01 · was P0 · CLOSED.** `page_capture` was unusable through the registered MCP
   handler because `overwrite=False`/`all=False` were forwarded into every action and
   rejected by `_CAPTURE_ARGS`. Fixed by the action-scoped payload in
   `src/pagehand/interfaces/mcp/server_capture.py:30-53`; proved by
   `test_t_1001b_every_capture_action_is_callable_through_the_mcp_server` and by this
   pass's `call_tool` probe (all four actions reach the application; no foreign field).
2. **F-02 · P3 · `download_delete(all=true)` is a bounded multi-pass with no truncation
   flag.** `src/pagehand/adapters/fs/downloads.py:210-215` →
   `delete_profile_files(profile, max_files)` stops at `max_files`
   (`src/pagehand/adapters/fs/download_scan.py:142-147`); the view reports `deleted:true`
   and `files_deleted:N` with no `truncated`. A multi-session profile can hold more than
   `max_files` published leaves, so one call can leave files behind while reading as
   success. Documented as "bounded by max_files" (CAPTURE §3.5); no security impact, no
   data loss.
3. **F-03 · P3 · profile-scoped delete vs a live sibling session.**
   `all=true` removes every published file of the profile, including files owned by
   another live session; that sibling's ledger can keep a `saved` record with a
   dangling `path` until its own delete or the retention sweep. Same principal,
   documented profile scope; the per-session stale window is not stated in
   API-DOWNLOADS.
4. **F-04 · P3 · idle suspend forgets published records.** `SessionRegistry.suspend`
   (`src/pagehand/application/session.py:227-239`) runs the close release hook, so
   `DownloadService.release` resets the ledger; published bytes survive but their ids no
   longer resolve. Docs say records are process-scoped; suspend/resume is not a process
   restart, so this nuance deserves one sentence.
5. **F-05 · P3 · symlink proof is synthetic on this host.** The real symlink test
   `test_t_1038_delete_all_skips_a_symlinked_leaf` is skipped when the OS refuses symlink
   creation (true here, WinError 1314); the refusal tests
   `test_t_1026_symlinked_target_is_refused_not_followed` and
   `test_t_1026_symlinked_session_directory_is_refused` inject a synthetic lstat result.
   The Ubuntu `--strict` job is the only real-symlink oracle; not observed in this
   workspace.

## Residual risks (accepted, not green)

- `full=30` is UNMET / INVESTIGATE (AC-043); capture is 24 of 26. This is a scope fact, not
  a failure of M5, and `spec-parity-gate` enforces it.
- The Windows DACL CI job (`windows-secure-file`) is NOT_RUN in this workspace; the local
  real-DACL test passes, but the CI observation is missing.
- Download bytes are ephemeral temp state under `runtime/downloads/`; an ephemeral context
  keeps the pre-save body in Playwright's own OS temp, outside the jail/quota (documented
  in `docs/CAPTURE.md` §3.1/§3.4 and ADR 0072 S09) — a hard kill can orphan it there.
- `gitleaks-history` and `mutation-critical` stay `SKIPPED(ADR 0039/0040)`, sunset M8.
- No git baseline in this workspace, so `coverage-diff-100` / `blast-radius-gate` stay
  `N/A(no git baseline)`.
- The bounded `delete all` multi-pass (F-02), sibling-session stale window (F-03),
  suspend/resume record reset (F-04) and platform-only real-symlink oracle (F-05) are
  disclosed P3 residuals, not blockers.

## Verdict

**PASS.** F-01 is closed and independently reproduced at the MCP boundary: `downloads` and
`download_policy` are `ok:true`, `download_save`/`download_delete` reach the application
and return `DOWNLOAD_NOT_FOUND` for an unknown id, and no action forwards a foreign field.
`--strict` exits 0 (106 pass / 0 fail / 33 skip / 139), the critical scope is 126/126 at
100% with floor 126, the flaky run is 10/10 distinct with no timeout, and both lock hashes
match. The remaining items are the disclosed P3 residuals above.

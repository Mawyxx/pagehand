# RUNBOOK — M5 downloads (quarantine jail, caps, retention)

**Status:** current for M5 (2026-11-26) · **Tier:** PRIME+ · **Owner:** operator on call.
**Scope:** `page_capture` (`downloads`, `download_save`, `download_delete`,
`download_policy`), `page_wait_for(condition=download)`, the jail
`runtime/downloads/<profile_key>/<session_id>/`, caps/quota/retention, the staging sweep,
and the downloads critical-coverage slice. Design: `design/ARCH-DOWNLOADS.md`; contract:
`docs/API-DOWNLOADS.md`; behaviour: `docs/CAPTURE.md` §3; decision: ADR 0072.

---

## 1. Pre-flight

```
python -V                                              # 3.12.x
python -m pip install -e ".[dev]"
python -m scripts.prime_check --list | tail -3          # 139 registered
python -m scripts.prime_check --only tdd-lock-gate      # M5 lock 57 + hash
python -m scripts.prime_check --only intent-lock-gate   # AC-DL-01…12 traced
```

- `page_capture` exists **only** under `PAGEHAND_TOOLSET=capture`; under `core` / `state` /
  `network` it returns `TOOL_DISABLED{group:"capture"}` and touches no jail path.
- Config is validated at startup: a cap outside its hard bound is `CONFIG_INVALID`
  (`downloads.max_bytes`, `max_files`, `quota_bytes`, `retention_ms`, `staging_ttl_ms`).
- No URL/path parameter exists on any action. A download is only what the browser
  initiated. Do not add one "to debug".

## 2. Readiness and health

| Check | Command / tool | Expected |
|---|---|---|
| Policy + usage | `page_capture(action=download_policy, session_id=…)` | caps, quota, `retention_ms`, `used_files`, `used_bytes`, `staging_mode`, `engine_temp_outside_jail`, `quarantine:true` |
| Session records | `page_capture(action=downloads, session_id=…)` | newest first; `state` enum; `path:null` until saved |
| Wait without sleep | `page_wait_for(condition=download, timeout_ms=…)` | resolves on a terminal download or a named timeout |
| Evidence honesty | `python -m scripts.prime_check --only evidence-block` | `PASS`; tests counter equals live collection |
| Critical coverage | `python -m scripts.prime_check --only coverage-critical-100` | `critical files=126 floor=126 at 100%` |
| Full gate | `python -m scripts.prime_check --strict` | exit 0 |
| Windows DACL | GitHub `windows-secure-file` job | PASS; if NOT_RUN, record it as an unverified residual |

## 3. Operating the jail

- Jail layout is `<download_root>/<profile_key>/<session_id>/<sanitized>`;
  `profile_key = sha256(profile_id)[:32]` (128-bit). `all=true` never crosses a profile and
  never touches another session's staging epoch.
- Publish order is **temp → harden (0600 / protected DACL) → sha256 → replace → verify**.
  A publish failure leaves the record `completed` and returns a named error; **no partial
  or unverified path is ever returned**. `ARTIFACT_PERMISSION_UNVERIFIED` means the target
  was removed — stop publishing and fix the ACL backend/volume.
- `overwrite=false` never truncates: collisions become `stem (1).ext` … then
  `stem-<download_id>.ext`. `overwrite=true` replaces only a regular file inside the jail
  and is audited; it is refused when the target is another live `saved` record's path.
- Deletion is idempotent: a second `download_delete` returns `already_deleted:true` and
  frees 0 bytes. A file removed out-of-band is reported as already deleted, never as freed.
- `delete(all=true)` is bounded by `max_files`; a truncated pass returns
  `truncated:true` and `remaining` (published leaves left) — run it again to finish. A
  live file left by a truncated pass stays `saved`; only a record whose path is actually
  gone becomes `deleted`, so the current ledger never shows a stale saved path.
- A Windows junction/reparse-point parent is refused with `DOWNLOAD_PATH_INVALID`; do not
  "fix" it by resolving the junction (that would leave the jail).
- `suspend`/`resume` keeps `saved` records and their ids across the pause (resume does not
  clear the ledger); `close` is the full release and drops the ledger. After a resume,
  `download_save` on a saved id returns `already_saved=true` instead of writing again.
- For an ephemeral context the pre-save body is Playwright's temp, **outside** the jail
  and quota (`download_policy` → `staging_mode:"engine_temp"`,
  `engine_temp_outside_jail:true`). Only the `download_save` `.part` leaf is jailed; do
  not claim otherwise.
- A `.part`/staging leaf left by a crash is removed by the startup sweep and the bounded
  TTL sweep; it never becomes a published file.

## 4. Caps, quota, retention

- Per-file `max_bytes`, per-session `max_files`, per-profile `quota_bytes`,
  `retention_ms`, `staging_ttl_ms` are process-wide config in v1 (per-profile override is
  deferred; ADR 0072 revisit-if).
- A cap hit sets the record `blocked` with a bounded `reason`
  (`size_limit|file_limit|quota_limit`) and deletes the bytes; it never truncates a file.
- Retention and explicit delete remove files; the record moves to `expired` / `deleted`.
- `page_capture(action=download_policy)` is the read-only truth; do not infer usage from
  `du` on the root — the staging and published subtrees are reported separately.

## 5. Critical scope ratchet

- `coverage.critical_file_floor: 126` is a floor. The 17 M5 owners (domain/download*,
  application/download*, adapters/fs/download*) are measured at **100% line+branch**.
  Adding a critical file raises the floor in the same change set; removing one or lowering
  the floor needs an ADR with `reason` + `sunset`.
- The Playwright bridge (`adapters/playwright/download_bridge.py`) and the MCP
  transport/routes stay in rest scope with disclosed residuals; they are not a policy owner.

## 6. Verify a change

```
ruff check src tests scripts
ruff format --check src tests scripts
mypy src scripts
python -m pytest -q -o addopts=
python -m scripts.prime_check --only tdd-lock-gate
python -m scripts.prime_check --only intent-lock-gate
python -m scripts.prime_check --only coverage-critical-100
python -m scripts.prime_check --strict
```

`design/TDD-LOCK-DOWNLOADS.md` is frozen: `reports/tdd-lock-m5.sha256` must match. Weakening,
renaming or deleting a locked test requires ADR 0072/its successor + a regenerated hash;
adding tests is free.

## 7. Rollback (no git baseline)

1. Stop the process; do not delete the jail while a session is live.
2. Restore the changed files from the last known good copy, including
   `prime_check.config.yaml` (`critical_file_floor`), `scripts/prime_check.py`,
   `design/TDD-LOCK-DOWNLOADS.md` + `reports/tdd-lock-m5.sha256`, `tests/unit/test_m5_*`.
3. Remove `runtime/downloads/` only if the change corrupted it; otherwise preserve it for
   the post-mortem (the records name ids/states, never content).
4. Re-run `--only tdd-lock-gate`, `--only intent-lock-gate`, `--only coverage-critical-100`,
   then `--strict`. Exit 0 is required before serving again.
5. A production bug needs a new gate in the same change set (A22 Bug→Gate).

## 8. Incident notes

| Symptom | First check | Action |
|---|---|---|
| `DOWNLOAD_BLOCKED` | `downloads_enabled` + `PAGEHAND_TOOLSET` | enable the capture toolset/config; never fetch the URL by hand |
| `DOWNLOAD_LIMIT` / `DOWNLOAD_TOO_LARGE` | `download_policy` usage + cap | delete old files or raise a cap (config); never truncate |
| `DOWNLOAD_PATH_INVALID` | the client `name` (strict leaf) vs the browser `suggested_filename` (sanitized) | use a safe leaf; the path is always under the jail |
| `DOWNLOAD_PATH_INVALID` on a junction | a session/profile directory is a Windows junction/reparse point | remove the junction; never resolve or follow it |
| `download_delete(all=true)` returns `truncated:true` | `max_files` bound stopped the pass | run `all=true` again; `remaining` says how many leaves are left |
| `ARTIFACT_PERMISSION_UNVERIFIED` | mode / DACL read-back | stop publishing; fix backend/volume; the target was removed |
| `DOWNLOAD_NOT_FOUND` after `already_saved` | file disappeared out-of-band | re-save; a stale path is never returned |
| `DOWNLOAD_NOT_READY` | record `state` in `downloads` | wait for `completed`; do not save an `observed`/`failed` record |
| Wait timeout | `page_wait_for(condition=download)` returned no new terminal record | trigger the download again; do not sleep-loop |

## 9. Known residuals

- `full=30` is UNMET/INVESTIGATE (AC-043); screenshot/PDF/permissions and the other capture
  tools remain pending. `capture` is 24 of 26 target, not green.
- Downloads are **ephemeral temp state**: the jail lives under `runtime/downloads/`; a crash
  can leave a staging `.part` that the TTL/startup sweep removes. For an ephemeral context
  the pre-save body is Playwright's temp **outside** the jail and quota; no jail is claimed
  for it. This is bounded, not a durable archive — copy anything that must survive.
- The Windows CI DACL job is NOT_RUN in this workspace; local Windows DACL tests pass, but
  the CI job remains an unverified claim.
- Per-profile download policy is deferred (global config only; ADR 0072).
- `gitleaks-history` and `mutation-critical` remain SKIPPED(ADR 0039/0040), sunset M8.

---

*End of RUNBOOK-M5.*

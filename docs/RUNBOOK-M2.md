# RUNBOOK — M2 operations (B13)

**Scope:** the M2 build of PageHand (MCP stdio server, 16 tools, process-only stores).
**Tier:** PRIME+ · **Owner:** Builder/Verifier of the change set · **Last verified:** 2026-11-09 (M3-S4).

Everything below is executable in this repository. This workspace has **no git history**;
rollback is file restoration, not `git revert` (§5).

---

## 1. Health and readiness

The server has no network listener; "readiness" means "the process built an App and can open
a session".

| Check | Command | PASS signal |
|---|---|---|
| process health CLI | `pagehand-health` | JSON with `toolset`, `engine`, `sessions`, `degraded:false` |
| MCP health | `page_meta(mode="health")` | `{"sessions":[…],"degraded":false}` in `data` |
| audit ring | `page_meta(mode="history")` | bounded `history[]` with `tool/action/result` |
| browser session | `page_session(action="open")` then `page_read(mode="observe")` | `session.state` + a `page` object or a named `BROWSER_UNAVAILABLE` |
| capability map | `page_capabilities` | `tools` = 16 names, `profiles.core=16`, `full_status=INVESTIGATE` |

`degraded:false` is a constant in M2: there is no partial-degradation mode yet. Do **not**
read it as "all external sites are healthy"; it means the local App is wired.

Readiness of a page (not the process) is `page.ready_state` + `page.page_errors`; write
actions are gated by `STABILITY.md` readiness rules and return `PAGE_NOT_READY` /
`NAVIGATION_IN_PROGRESS` with `retryable:true`.

**Troubleshooting**

| Symptom | First check | Fix |
|---|---|---|
| `BROWSER_UNAVAILABLE` | `PAGEHAND_REAL_IO` unset/false | set `PAGEHAND_REAL_IO=true` and install Playwright browsers |
| `CONFIG_INVALID` | env values (`PAGEHAND_*`) | correct the value; the default toolset is `core` |
| `SESSION_NOT_FOUND` | session was closed or process restarted | open a new session (§6: stores are process-only) |
| `HANDOFF_UNAVAILABLE` | `page_handoff(action="request")` | expected in M2; use `autonomy=assisted` only when M3/M7 lands |
| `TOOL_DISABLED` for `page_tabs(action="open")` | multi-tab is M6 | use one session per tab need |
| `EXTRACT_REGEX_TIMEOUT` | a schema regex is pathological | simplify the regex; the timeout is the protection |

---

## 2. Tests and gates

Run the same commands locally and in CI (`.github/workflows/ci.yml`).

```bash
python -m pip install -e ".[dev]"
ruff check src tests scripts
ruff format --check src tests scripts
mypy src
python -m pytest -q                     # 686 passed, 7 skipped (693 collected)
python -m scripts.prime_check            # 102 PASS / 0 FAIL / 37 SKIP / 139 registered
python -m scripts.prime_check --strict   # non-N/A skips must be zero
python -m scripts.prime_check --evidence # prints reports/evidence.md (UTF-8 safe)
```

Targeted loops:

```bash
python -m pytest tests/unit -q
python -m pytest tests/integration -q
python -m pytest tests/contract -q
python -m pytest tests/security -q
python -m scripts.prime_check --only coverage-critical-100
python -m scripts.prime_check --only coverage-rest-90
python -m scripts.prime_check --only spec-parity-gate
python -m scripts.prime_check --only decision-log-gate
```

Optional real-browser smoke (7 tests; skipped without the flag):

```bash
PAGEHAND_BROWSER_SMOKE=1 python -m pytest tests/integration/test_playwright_smoke.py -q
```

Rules of the loop (A30): red → fix → re-run until exit 0. Three identical failures on the
same patch → redesign + ADR, then continue. Never leave a red gate for the next role.

---

## 3. Reports

Regenerate after a green run:

```bash
python -m scripts.prime_check --report reports/
python -m scripts.prime_check --json > reports/.prime-check-full.tmp && mv reports/.prime-check-full.tmp reports/prime-check-full.json
python -m scripts.prime_check > reports/prime-check-full.txt
python -m scripts.prime_check --strict > reports/prime-check-strict.txt
python -m coverage report --format=total > reports/coverage-baseline.txt
python -m scripts.prime_check --evidence > /dev/null   # refresh reports/evidence.md if edited
```

`reports/evidence.md` is the handoff artifact (A26/B14). Its counters must match the live
run: `steps_green = steps_registered − steps_skipped`, every skipped gate named under
`skip_reasons`, and `coverage_critical` states **line+branch**.

---

## 4. Artifact retention and purge

Artifacts are redacted NDJSON manifests written only when a collection overflows the inline
budget.

| Property | Value |
|---|---|
| root | `PAGEHAND_ARTIFACT_ROOT` (default `runtime/artifacts`) |
| cap | 8 MB per artifact; 10 000 rows |
| protection | POSIX `0600` file / `0700` directory; Windows protected DACL (verified) |
| naming | sanitized leaf under the root only; path escapes are rejected |
| retention | `PAGEHAND_ARTIFACT_RETENTION_MS` (default 7 days) |
| automatic purge | `ArtifactService.purge` runs on `App.close()` |
| explicit delete | `ArtifactService.delete(name)` (no MCP tool exposes delete in M2) |

Manual purge (same policy as the service; run from the repo root):

```bash
python - <<'PY'
from pathlib import Path
from pagehand.adapters.fs.artifacts import FsArtifactStore
from pagehand.adapters.system.clock import SystemClock
store = FsArtifactStore(Path("runtime/artifacts"))
print(store.purge(older_than_ms=7*24*60*60*1000, now_ms=SystemClock().now_ms()))
PY
```

Delete one artifact by its manifest leaf:

```bash
python - <<'PY'
from pathlib import Path
from pagehand.adapters.fs.artifacts import FsArtifactStore
print(FsArtifactStore(Path("runtime/artifacts")).delete("collect-adhoc.ndjson"))
PY
```

**Privacy:** artifacts may contain non-secret PII (ADR 0038). Retention is the control; do
not copy an artifact into chat/evidence. Redaction removes secret-shaped keys, not all PII.

---

## 5. Rollback (no git in this workspace)

The workspace has no `.git` (`.gitignore` only). Rollback is restoring the previous file
content, then re-running the gates.

1. **Know what changed.** M2-FIX6 touched:
   `prime_check.config.yaml`, `scripts/prime_check.py`,
   `src/pagehand/domain/actions.py`, `src/pagehand/domain/action_fields.py`,
   `tests/unit/test_fix5_checker.py`, plus new tests and docs/spec files
   (`docs/API-M2.md`, `openapi/mcp-tools.yaml`, `docs/RUNBOOK-M2.md`, …).
2. **Restore a file** from the operator's pre-change copy (a timestamped snapshot outside
   the repo, e.g. `%TEMP%\pagehand-backup-<timestamp>\`). Copy it back preserving paths.
3. **Or reverse a code change in place**:
   - remove `check_keys(raw)` from `parse_action` and the `RESERVED_KEYS` block, or restore
     the previous `action_fields.py`;
   - restore the previous `critical_scope`/`architecture` block in `prime_check.config.yaml`;
   - restore `check_spec_parity` if the spec files are removed.
4. **Re-run** in this order: `ruff check` → `mypy src` → `pytest -q` → `prime_check` →
   `prime_check --strict`. Exit 0 is the rollback success oracle.
5. **Delete new files** only if they are part of the change (`docs/API-M2.md`,
   `openapi/mcp-tools.yaml`, `docs/RUNBOOK-M2.md`, `tests/unit/test_fix6_*`,
   `docs/reviews/2026-11-08-M2-final.md`).

Rollback is reversible: no schema migration, no data file format change, no daemon to drain.

---

## 6. Durability = process (M2 limits)

Every M2 store is in memory and reports `durability: "process"` in its payload:

| Store | Lost on restart | Owner |
|---|---|---|
| sessions / tabs | yes (browser context closes) | `SessionRegistry` |
| tasks / ledger / plans | yes | `TaskStore` |
| jobs / progress / results | yes | `JobStore` |
| schemas | yes | `MemorySchemaStore` / `SchemaRegistry` |
| dispatch ledger / idempotency | yes | `DispatchLedger` |
| extraction cache / index | yes | `ExtractionCache`, `ExtractionIndex` |
| artifacts | **no** (files stay) but manifests are not indexed | `FsArtifactStore` |

Consequences:

- A process restart invalidates every `session_id`, `task_id`, `job_id`, schema name and
  `dispatch_id`. Callers must re-open and re-plan; a restart is **not** a resume.
- `page_reconcile` after a restart returns `unknown` with `reason: dispatch_not_found`
  (the ledger is gone). Do not re-click a mutation whose reconcile is unknown after a
  restart; re-read the page and decide from observed state.
- Artifacts survive but nothing lists them; keep the manifest path from the previous
  response if the rows are still needed.
- M3 adds SQLite for task/schema/dispatch; M3-S1 ships the durable profile/key foundation
  behind `PAGEHAND_DURABLE_PROFILES=true` (§9). Task/schema/dispatch remain process-only until
  their slices; do not promise durable long work before then.

---

## 7. Secret rotation / revocation on suspected leak

M2 has **no at-rest secret store** and no long-lived PageHand credential:

- `PAGEHAND_MASTER_KEY` is a reserved name for M3 encrypted profile state and is **not
  read** by M2 code. Setting or rotating it changes nothing in M2.
- Action payloads accept no `secret_ref`/`secret_handle` in M2 (rejected).
- `page_task(action="note")` refuses secret-shaped text; artifacts are redacted; logs carry
  no values.

If a secret is suspected leaked through the repository, an artifact, a log or chat:

1. **Stop the line.** Do not paste the value into an issue/chat/evidence; refer to it by
   env-var name.
2. **Revoke** the credential at the provider (API key, token, webhook secret) first;
   rotation without revocation leaves the leaked value valid.
3. **Rotate** the replacement into the secret manager / env, never into source:
   `PAGEHAND_MASTER_KEY` only when M3 encryption is enabled; provider keys as
   `PAGEHAND_*` env refs.
4. **Scrub** the artifact/workspace copy that held the value; if it was committed, treat the
   history as compromised (this workspace has no git, so delete the copied file and its
   backups).
5. **Verify** with `python -m scripts.prime_check --only no-secrets` and
   `--only channel-secret-gate`; then re-run FULL.
6. **Record** a postmortem + Bug→Gate entry (A22/§4.3). `gitleaks-history` is
   `SKIPPED(no gitleaks binary, sunset M8)` (ADR 0039) — do not claim it ran.

---

## 8. Change freeze / stop-the-line

- Red gate anywhere → fix before new work (A30).
- `full` profile (30 tools), coordinates, right-click options, per-action extraction,
  secret refs and durable stores are **not M2**. Do not enable them by documentation.
- Perf rows stay deferred (ADR 0034/0037, sunset M8); never convert a structural test into
  a latency claim.

---

*End of RUNBOOK-M2.*

## 8. Known carry-over to M3 (P2/P3, not merge-blocking per V7.0 §3.3)

Status after M3-S1: **all listed P2/P3 items are closed or explicitly deferred to a named
slice**. The M2 numbers remain historical; M3-S1 numbers live in `reports/evidence.md`.

- [x] **P2 · dialog allowlist** — `action.type=dialog` now requires `value ∈ {accept,dismiss}`
  in `domain.parse_action` before any dispatch claim; any other value is
  `TOOL_ACTION_INVALID` with `param=value` (T-610/T-611).
- [x] **P2 · ACTION-DSL doc drift** — `click` accepts `ready=load|interactive|complete`
  (same parser path as `wait`); `docs/ACTION-DSL.md` §2.3 matches
  `domain/action_fields.post_click_condition` (T-605).
- [x] **P2 · checker depth** — `err-variant-gate` now requires a test that reaches the
  producer/return site (call graph + tool-route expansion, not a token check); `intent-lock-gate`
  requires at least one mapped test body to assert an oracle token; both fail on name-only
  locks (T-613/T-614).
- [x] **P2 · collect mid-pagination auth** — `CollectService` re-checks `AuthGate` after the
  next-page click and before the next extract; a challenge stops with `stop_reason=
  auth_required` and never extracts the challenge page (T-612).
- [x] **P3 · coverage ratchet granularity** — `coverage-ratchet` reads
  `coverage json` `totals.percent_covered` (full float), never the integer-rounded
  `--format=total`; 95.29 vs 95.30 is a real failure (T-615).
- [x] **P3 · report freshness** — `evidence-block` compares the evidence counter and
  `reports/prime-check-full.json` with the live registry; stale 99/40 counters fail after a
  registry change (T-616).
- [x] **M3-S2 · state vault/merge** — cookies + localStorage are captured through
  `storage_state`, sessionStorage is never persisted, IDB/CacheStorage report the carrier
  truth, and the live-wins merge propagates deletions (T-213/T-214; ADR 0045).
- [x] **M3-S2 · checkpoint/lease/idle** — pure 10-action/60 s policy with explicit tick,
  monotonic seq (failed write keeps `n-1`), idle suspend/resume, read/write leases with
  TTL/heartbeat/pin and audited force (T-306/T-307/T-312/T-386/T-391; ADR 0046).
- [x] **M3-S2 · 24 h** — FakeClock + App rebuild on the same `db_path` restores cookies and
  the persistent IDB carrier with no default `SESSION_EXPIRED` (T-404).
- [ ] **Deferred** — `page_storage`/`page_profile`/`page_secret` tools and export/import
  bundles (S3), handoff pause producers (S3/S4), lossy IDB export (S5).

---

## 9. M3-S1 operations (durable profiles, keys, migrations)

M3-S1 is opt-in per process: `PAGEHAND_DURABLE_PROFILES=true` selects SQLite; the default
remains the in-memory store so M2 tests and degraded runs do not create files. The tool
surface is unchanged (16 tools).

| Setting | Default | Meaning |
|---|---|---|
| `PAGEHAND_DB_PATH` | `runtime/pagehand.db` | SQLite file; parent dir and file are created private (POSIX `0700`/`0600`; Windows protected DACL), sidecars included |
| `PAGEHAND_DURABLE_PROFILES` | `false` | `true` selects `SqliteProfileStore` |
| `PAGEHAND_KEY_BACKEND` | `none` | `auto`, `keyring`, `encrypted_file`, `env`, or `none` |
| `PAGEHAND_KEY_ROOT` | `runtime/keys` | sealed master file directory |
| `PAGEHAND_MASTER_KEY` | unset | 32-byte base64/hex; seals the key file and enables dev env |
| `PAGEHAND_DEV_KEYS` | `false` | required for the dev env backend; forbidden in prod |
| `PAGEHAND_APP_ENV` | `development` | `production`/`staging` refuses dev keys |

Checks before enabling durable mode:

```bash
python -m scripts.prime_check --only migration-path-only
python -m scripts.prime_check --only schema-drift
python -m scripts.prime_check --only crypto-params-gate
python -m scripts.prime_check --only coverage-critical-100
python -m pytest tests/integration/test_m3_profile_sqlite.py -q
```

**Backup / restore.** Stop the process (or accept a WAL snapshot), copy
`runtime/pagehand.db` plus any `-wal`/`-shm` siblings, and the sealed
`runtime/keys/master.key.enc` if the file backend is used. Restore all three together; a key
file without its DB (or vice versa) yields `KEY_MISMATCH`/`KEY_BACKEND_UNAVAILABLE`, never
plaintext.

**Schema downgrade.** A build refuses a database whose `user_version` is newer than its
highest migration (`DB_SCHEMA_UNSUPPORTED`). Restore a backup; do not edit `user_version` by
hand.

**Key rotation.** `KeyService.rotate(profile_id)` rewraps the same DEK with a new `key_id`;
profile payloads are not rewritten (AAD excludes `key_id`). Rotate the backend master by
restoring/creating the keyring entry or sealed file, then re-run `crypto-params-gate`.

**Rollback.** Revert the listed files, delete `runtime/pagehand.db` (and WAL siblings) if the
new schema must not be kept, restore the previous key file, then run
`ruff` → `mypy` → `pytest` → `prime_check` → `--strict`. The migration is additive; no M2
store is migrated in S1.

Deferred to later M3 slices: encrypted `profile_state`/checkpoints (S2), state toolset and
session pause/lease/handoff producers (S3), secret origin binding (S4), IndexedDB export (S5).


---

## 10. M3-S2 operations (state, checkpoint, lease, 24 h)

M3-S2 is active when both durable profiles and a key backend are configured. Without a key
backend the checkpoint service is disabled (`checkpoints.enabled=false`); `App.close` still
closes sessions cleanly and no state file is written.

| Setting | Default | Meaning |
|---|---|---|
| `PAGEHAND_CONTEXT_MODE` | `ephemeral` | `persistent` keeps native IDB/cache/service-worker state |
| `PAGEHAND_PERSISTENT_ROOT` | `runtime/profiles` | one private directory per persistent profile (POSIX `0700`; Windows protected DACL) |
| `PAGEHAND_STATE_BUDGET_BYTES` | `5242880` | compressed checkpoint budget; cap 64 MB |
| `PAGEHAND_IDLE_TIMEOUT_MS` | `1800000` | idle → checkpoint + suspend; `0` disables |
| `PAGEHAND_MAX_LIFETIME_MS` | `0` | `0` = no hard lifetime; a cap expires recoverably |
| `PAGEHAND_CHECKPOINT_EVERY_ACTIONS` | `10` | autosave action threshold |
| `PAGEHAND_CHECKPOINT_EVERY_MS` | `60000` | autosave time threshold |
| `PAGEHAND_PIN_TTL_MS` | `86400000` | default pin (cap 7 d) |
| `PAGEHAND_READ_LEASE_TTL_MS` | `60000` | read lease TTL (cap 5 min) |
| `PAGEHAND_WRITE_LEASE_TTL_MS` | `30000` | write lease TTL (cap 5 min) |

**Checkpoint / recovery.**

```bash
# force a checkpoint and inspect seq/bytes/consistent
page_session(action="checkpoint", session_id="s_1")

# recover the latest valid checkpoint (profile must exist and have state)
page_session(action="recover", profile_id="p_1")
# => {recovered, checkpoint_seq, consistent, last_url, tabs, lag_ms, warnings[]}

# idle-suspended session: reopen a page and restore the checkpoint
page_session(action="resume", session_id="s_1")
```

`seq` is monotonic; apply only if `seq > last`. A failed write keeps the previous row/seq and
returns `STATE_WRITE_FAILED`, `STORAGE_TOO_LARGE` (with breakdown) or `CHECKPOINT_FAILED`.
Tamper/AAD mismatch is `STATE_CORRUPT`; a newer payload version is
`STATE_VERSION_UNSUPPORTED`. Disk → live happens only through `recover`/`resume`.

**Close order.** `page_session(close)` checkpoints first (when enabled), then closes the
page and clears schemas/tasks/jobs. `App.close()` checkpoints all live sessions, purges
artifacts, closes sessions, closes the profile store and driver; a checkpoint failure is
re-raised after cleanup (never swallowed).

**Leases.** One write lease per session; readers coexist. A second writer gets
`SESSION_LEASED{owner, expires_at}`; `force=true` is audited and returns `SESSION_BUSY`
while an action/handoff is in flight. Heartbeat renews; expiry is reclaimable after TTL.

**Verification.**

```bash
python -m pytest tests/unit/test_m3_state.py tests/unit/test_m3_checkpoint.py   tests/unit/test_m3_leases.py -q
python -m pytest tests/integration/test_m3_state_sqlite.py   tests/integration/test_m3_resume_24h.py -q
python -m scripts.prime_check --only coverage-critical-100
python -m scripts.prime_check --only coverage-rest-90
python -m scripts.prime_check --only tx-isolation-gate
python -m scripts.prime_check --only ttl-gate
```

**Backup / restore.** Stop the process (or accept a WAL snapshot), copy
`runtime/pagehand.db` plus `-wal`/`-shm`, the sealed `runtime/keys/master.key.enc` if used,
and `runtime/profiles/<profile_id>/` for persistent profiles. Restore them together; a
mismatched key yields `KEY_MISMATCH`/`STATE_CORRUPT`, never plaintext.

**Rollback.** Revert the M3-S2 files, delete `runtime/pagehand.db` and `runtime/profiles/`
if the new schema/state must not be kept, restore the previous key file, then run
`ruff` → `mypy` → `pytest` → `prime_check` → `--strict`.

---

## 11. M3-S3 operations (state toolset, bundles, secrets)

`PAGEHAND_TOOLSET=state` exposes the three state tools in addition to core:
`page_profile`, `page_storage`, `page_secret`. Under `core` they return
`TOOL_DISABLED{group:"state",hint}` and never execute. `page_capabilities` reports
`core=16`, `state=19`, `network=23`, `full=30` (design; UNMET/INVESTIGATE).

| Setting | Default | Meaning |
|---|---|---|
| `PAGEHAND_STATE_BUNDLE_ROOT` | `runtime/state` | jailed private bundle directory (POSIX `0600`/`0700`; Windows protected DACL) |
| `PAGEHAND_SECRET_ROOT` | `runtime/secrets` | jailed secret file leaves |
| `PAGEHAND_PASSPHRASE` | unset | default bundle passphrase env var |
| `PAGEHAND_PROFILE_LIST_DEFAULT` | `50` | `page_profile(list)` page size |
| `PAGEHAND_PROFILE_LIST_MAX` | `200` | hard page-size cap |

**Profiles.**

```bash
# idempotent create / inspect / bounded listing
page_profile(action="ensure", name="work")
page_profile(action="get", profile_name="work")
page_profile(action="list", limit=50, offset=0)
# archive is explicit; delete of a live profile needs force (audited)
page_profile(action="archive", profile_id="p_1")
page_profile(action="delete", profile_id="p_1", force=true)
# clone requires a checkpoint for a live source and a fresh name
page_session(action="checkpoint", session_id="s_1")
page_profile(action="clone", profile_id="p_1", name="copy")
page_profile(action="rotate_key", profile_id="p_1")
```

**State bundles.** Export/import requires a passphrase reference (env var name; the value
is never a tool argument). `mode=merge` unions keys (bundle wins per key);
`mode=replace` is authoritative. Wrong pass/tamper is `KEY_MISMATCH`/`STATE_CORRUPT`; a
newer version is `STATE_VERSION_UNSUPPORTED`; a failed import writes no state. Files are
private leaves under the bundle root (POSIX `0600`; Windows protected DACL); `../` is `POLICY_BLOCKED`.

```bash
PAGEHAND_PASSPHRASE='operator-passphrase' page_profile(action="export", profile_id="p_1")
page_profile(action="import", bundle="b_1-p_1.bin", name="restored", mode="merge")
page_storage(action="state_export", profile_id="p_1")
page_storage(action="state_import", bundle="b_1-p_1.bin", mode="replace")
page_storage(action="state_prune", profile_id="p_1", origins=["https://old.test"], carriers=["caches"])
```

**Storage.** Live session tools use the current page; a closed profile uses persisted state
and checkpoints a new `seq`. `sessionStorage` is live-only. IndexedDB/cache require
`context_mode=persistent`; an ephemeral profile returns `IDB_EXPORT_UNSUPPORTED` (never an
empty success). Values are bounded; over budget is `STORAGE_TOO_LARGE{breakdown}`.

**Secrets.** Supply the value through the operator channel, never the tool argument:

```bash
export SITE_PASSWORD='…'          # read by the env secret source
page_secret(action="add", source="env", name="SITE_PASSWORD",
             allowed_origins=["https://app.test"], allowed_fields=["password"])
page_secret(action="fill", handle="sec_1", session_id="s_1", element_id="el_pw", field="password")
page_secret(action="revoke", handle="sec_2")
```

Handles are memory-only, default 5 min (cap 1 h), single-use, and zeroized on use, revoke or
expiry. A fill on another origin is `SECRET_ORIGIN_MISMATCH` with an audit row that contains
no value. `source=prompt` is `HANDOFF_UNAVAILABLE` until the native handoff slice.

**Verification.**

```bash
python -m pytest tests/unit/test_m3_tools.py tests/unit/test_m3_secrets.py   tests/unit/test_m3_export.py -q
python -m pytest tests/integration/test_m3_state_tools.py   tests/integration/test_m3_profile_tools.py -q
python -m pytest tests/contract/test_m3_toolset.py -q
python -m scripts.prime_check --only spec-parity-gate
python -m scripts.prime_check --only path-escape-gate
python -m scripts.prime_check --only err-variant-gate
```

**Rollback.** Revert the S3 files listed in `reports/evidence.md`, delete `runtime/state/`
bundles and any `runtime/secrets/` files, then run
`ruff` → `mypy` → `pytest` → `prime_check` → `--strict`. Rotate any passphrase that was
exported or pasted anywhere; the bundle must be re-created after rotation.

---

## 12. M3-S4 operations (handoff, egress, auth epoch, durable dispatch)

**Handoff (assisted/supervised only).** `autonomy=full` refuses with `HANDOFF_DISABLED`;
the agent never blocks on a human.

```text
# blocking by default: returns only completed|timeout|aborted|cancelled|failed
page_handoff(action="request", session_id="s_1", reason="captcha", wait=true)
# short client timeout: returns handoff_id + console_url, then attach blocks
page_handoff(action="request", session_id="s_1", reason="mfa", wait=false)
page_handoff(action="attach", handoff_id="h_1")
page_handoff(action="status", handoff_id="h_1")   # diagnostics only
page_handoff(action="cancel", handoff_id="h_1")   # blocked call -> HANDOFF_CANCELLED
page_session(action="pause", session_id="s_1", reason="auth")  # alias, wait=false
page_session(action="resume", session_id="s_1")   # allowed while paused
```

- The console URL carries a 256-bit `handoff_token` in the fragment. The console-only
  `resume_token` is never in a tool result or the URL.
- `url_fallback` is loopback (`127.0.0.1`). `remote_display` requires
  `PAGEHAND_HANDOFF_ALLOW_REMOTE=true`, a TLS URL and an allowlist; otherwise
  `HANDOFF_DENIED`. Never expose the URL publicly.
- Return order is checkpoint → snapshot/diff/note → resumed. A checkpoint failure is
  `HANDOFF_FAILED` and leaves the session paused. Terminal states are recoverable:
  `page_session(resume|close)` or a new handoff (no stale `HANDOFF_BUSY`).
- Duplicate request → `HANDOFF_BUSY{handoff_id,attachable}`; `attach=true` joins. The write
  lease is pinned for the whole handoff: a second writer sees `SESSION_LEASED{owner,
  expires_at}` and `force` sees `SESSION_BUSY`.
- Client disconnect → `detached`; the console continues. `attach` replays the stored result
  for `result_ttl_ms` (default/cap 10/30 min), then `HANDOFF_RESULT_EXPIRED`.

**Egress.** `PAGEHAND_EGRESS_ALLOW_PRIVATE=true` is the only audited opt-in. Every
navigation (nav/action/extract/link invoke) denies loopback, private, link-local, ULA and
metadata after resolving all addresses; DNS failure is fail-closed. A blocked target is
`POLICY_BLOCKED` and nothing is dispatched. Set `PAGEHAND_EGRESS_DNS_TIMEOUT_MS` only if DNS
is slower than 2 s.

**Auth epoch.** `page_profile(action="rotate_auth", profile_name="work")` advances the
epoch and audits metadata. A checkpoint written before rotation is `AUTH_STALE`; the same
rejected epoch is `AUTH_CONFLICT`; clone of a rotating profile is `AUTH_CONFLICT`.
Rotation also deletes the profile's persistent `user_data_dir` before the epoch moves, so
persistent cookies do not survive a restart; if the directory cannot be cleared the call
fails with `STATE_WRITE_FAILED` and the epoch stays unchanged. Re-authenticate and
checkpoint again; never reuse an old bundle.

**Durable dispatch.** With `PAGEHAND_DURABLE_PROFILES=true`, `dispatch_log` (migration 002)
stores key/digest/status only. After a restart a committed key replays with
`replayed:true, dispatched:false` (no second POST); a released row reconciles
`not_applied`. The table contains no payload values.

**Verification.**

```bash
python -m pytest tests/unit/test_m3_handoff.py tests/unit/test_m3_egress.py \
  tests/unit/test_m3_redaction.py tests/unit/test_m3_auth_rotation.py -q
python -m pytest tests/integration/test_m3_handoff_flow.py \
  tests/integration/test_m3_dispatch_sqlite.py -q
python -m scripts.prime_check --only session-token-gate
python -m scripts.prime_check --only ssrf-gate
python -m scripts.prime_check --only path-escape-gate
python -m scripts.prime_check --only coverage-critical-100
python -m scripts.prime_check --only decision-log-gate
```

**Rollback.** Revert the S4 files listed in `reports/evidence.md`; the two additive
migrations (002/003) are not destructive. A database written by S4 is readable by S3 only
after restoring a pre-S4 backup (the S1 migration guard refuses a newer `user_version`).
Revoke any handoff/resume token by closing the process; tokens are memory-only.

# 2026-11-16 · M4-RESIDUAL-STEP4 — recording supervisor gates, recount and evidence

## CONTEXT

Guardian Step 3/4 review of M4-RESIDUAL-STEP4 (recording supervisor, ADR 0069)
accepted the killed-child oracle but found the *gates* and *evidence* did not
cover the slice:

- **F-006** — the evidence still read as if T-903 were deferred to M5 and the
  Step 3 section did not record the unit count + real smoke.
- **F-007** — `crash-recovery-gate` only inspected the M2 dispatch claim and
  `test_m2_tasks.py`; `FsRecordingSupervisor`, `RecordingMachine` and
  `test_m4_recording_crash.py` were outside every deterministic gate, so a
  deleted/renamed recovery owner would not fail a gate.
- **F-008** — the join doc/ADR claimed a `record_missing` capture reason that
  the code never emits (no connection exists to name).
- **F-009** — `page_net(action=stats)` returns `recording_owner`,
  `interrupted_records`, `interrupted_at_ms`, `recovery{...}` and the
  `recording` enum, but the openapi result did not declare them and no parity
  check compared the two.
- **F-015** — `NetworkRetention.delete_session` deleted a session segment
  without recalculating the marker's interrupted-record set, leaving a stale
  list after an explicit delete.
- **F-016** — no heartbeat/no-lock/injected-OSError tests existed and ADR 0069
  had no row in `docs/architecture/08-ADR-MAP.md`.

## INTENT

Make the Step 4 crash-recovery slice provable by deterministic commands, keep
the spec and the runtime payload in agreement, and stop the marker from
reporting a record set that a delete already removed.

## RULE

- A22 Checker / §4.3 Bug→Gate: a semantic gate must inspect the real owners
  and the real oracle, never `path.exists()`; a renamed owner must turn it red.
- A21/A47 spec parity: the openapi result is the contract; the runtime payload
  is a subset of it, enforced both by the gate and a contract test.
- A14/A63: a delete that changes the recovered set must update the owner that
  publishes it (recount), not leave two truths.
- A34: the oracle is the killed child's exact record set and the marker fact,
  asserted in the test body.
- A26: the evidence block states the counters that were actually measured.

## WHY

Step 4's whole value is that a *real* process crash is reported honestly. If
the gate cannot see the supervisor, a refactor can quietly delete the lock,
the tail repair or the recount and every gate stays green — the exact fake-green
failure the standard forbids. The same argument applies to the spec: a stats
payload that the spec does not declare is drift, and drift is how a consumer
starts guessing.

## FIT

- The Step 4 owners (`application/recording.py`, `adapters/fs/recording_state.py`)
  already exist and are 100% covered in critical scope; the gate can name them
  without a new test family.
- The crash oracle is cross-process (`Popen.kill`), so the gate checks the
  oracle's mechanism tokens (`Popen`, `kill(`, `READY`, `crash_worker`) plus the
  three locked test names — cheap and hard to fake, while the live test run
  remains the behavioural proof.
- `NetworkRetention` is the one owner of explicit deletion and already holds the
  recorder; adding the supervisor as an optional collaborator is the minimal
  cut and keeps every other caller unchanged (N/A path is the false branch).
- The openapi page_net result already carries the export fields; the stats
  fields belong to the same result object, so no new schema is needed.

## ALT

1. **Add an M4 test map and leave `check_crash_recovery` untouched** (the other
   option the finding allowed). Rejected: a map is documentation; the gate
   would still pass if the supervisor module were deleted. Extending the gate
   is the smaller, honest change.
2. **Expose the SSE producer counters on `page_ws` to resolve F-008.** Rejected
   for this pass (see the Step 3 reasoning): it needs a new per-session registry
   and a new result surface; removing the dead claim is the honest minimum.
3. **Recount inside `NetworkService.delete_session` only.** Rejected: the
   deletion owner is `NetworkRetention`; putting the recount in the caller would
   leave the direct-retention path stale (two truths again).
4. **Assert the openapi stats shape only in the gate (no contract test)**.
   Rejected: the gate reads YAML text/shape, the contract test drives the live
   tool — both directions of A21 need proof.

## CHOICE

- `check_crash_recovery` now also verifies `RecordingMachine.begin/claim/
  release/attach_recovery`, `FsRecordingSupervisor.recover/claim/heartbeat/
  release/recount` + `_scan_segment`/`_truncate`/`LOCK_NAME`/`STATE_NAME`, the
  real killed-child tokens and the three locked oracle names with an assertion.
- `spec-parity-gate` requires the five page_net stats fields, the
  `on|interrupted|degraded` enum and `recovery{tail_repaired,scan_truncated}`;
  `test_net_stats_result_matches_the_declared_schema` asserts the live payload
  is a subset of the spec (it also surfaced and fixed the undeclared
  `disk_path`).
- `NetworkRetention(recording=...)` recounts after `delete_session` clears the
  segment; `composition_network.py` passes the supervisor.
- ADR 0069 gained its ADR-map row; evidence sections that still described SSE as
  deferred are marked superseded and the Step 3/4 sections carry the measured
  counts.

## VERIFY

- `tests/integration/test_m4_recording_crash.py` — `test_t961_killed_child_is_reported_interrupted_by_the_parent`,
  `test_t966_health_after_crash_reports_the_interrupted_fact`,
  `test_t967_durable_config_off_and_on_controls_the_supervisor` (real child,
  `Popen.kill`), plus the clear/recount and live-writer oracles.
- `tests/unit/test_m4_net_retention.py::test_delete_session_recounts_a_recovered_marker`
  (F-015) and `tests/unit/test_recording_state.py` heartbeat/no-lock/injected
  `os.fsync` and unlock-failure tests (F-016).
- `python -m scripts.prime_check --only crash-recovery-gate`,
  `--only spec-parity-gate`,
  `tests/contract/test_m4_toolset.py::test_net_stats_result_matches_the_declared_schema`,
  `--only evidence-block`, then full `python -m scripts.prime_check --strict`.

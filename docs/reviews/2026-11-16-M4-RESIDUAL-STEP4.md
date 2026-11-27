# 2026-11-16 · M4-RESIDUAL-STEP4 — adversarial review (recording supervisor)

Scope: the Guardian Step 3/4 P2 fixes on ADR 0069 (F-006…F-009, F-015, F-016).
Writer ≠ reviewer: this pass tries to break the gate and the evidence claims.

q1_input_1000x: test_t965_recovery_is_idempotent_and_bounds_reported_ids (bounded interrupted ids + exact count), test_delete_session_recounts_a_recovered_marker
q2_double_call: test_t965_recovery_is_idempotent_and_bounds_reported_ids (recover twice is one report), test_heartbeat_before_recover_and_after_release_writes_nothing (double release writes nothing)
q3_parallel: test_t964_second_writer_is_degraded_and_writes_nothing (a second supervisor cannot take the lock), test_retention_sweep_refuses_a_live_writer_segment
q4_dep_down: test_a_marker_write_failure_is_a_named_artifact_error, test_a_tail_repair_fsync_failure_is_a_named_artifact_error, test_a_lock_release_failure_is_a_named_artifact_error
q5_empty_data: test_marker_round_trips_through_the_wire_shape (a corrupt/incomplete marker is an interruption, never invented), test_untrusted_marker_values_are_rejected
q6_hostile_user: test_t966_health_after_crash_reports_the_interrupted_fact (ids/counts only, no url/body), test_t967_durable_config_off_and_on_controls_the_supervisor
q7_prod: crash-recovery-gate (now inspects RecordingMachine + FsRecordingSupervisor + the killed-child oracle), spec-parity-gate (page_net stats fields + recording enum), evidence-block
q8_wrong: docs/reasoning/2026-11-16-M4-RESIDUAL-STEP4.md §VERIFY (the gate would still pass if the supervisor were deleted — the counter-example this change closes) + test_net_stats_result_matches_the_declared_schema

## Findings this pass raised (all fixed in the same change set)

1. **`disk_path` was undeclared in the openapi page_net result.** The new
   runtime↔spec parity test found it immediately; added to the spec. Without
   the parity assertion the drift was invisible to every gate.
2. **`NetworkRetention.delete_session` left the marker stale.** After an
   explicit delete the marker still listed a removed record; the supervisor is
   now a collaborator and the recount is asserted by a test.
3. **`crash-recovery-gate` could not see Step 4.** The gate only named the M2
   dispatch claim; a deleted supervisor owner would have stayed green. It now
   checks the owners, the real-kill mechanism tokens and the three locked
   oracle names.
4. **ADR 0069 had no ADR-map row** and the old M4-NET2B/REGISTER evidence still
   read as if SSE/T-857 were deferred to M5; both marked superseded.

## Not claimed

- Power-loss safety is not claimed (process-crash safety only, ADR 0069).
- The surviving `os.fsync`/unlock failure tests inject the OS error; the real
  disk-full path is not exercised (the code is the same branch, and the rest
  scope residual is disclosed in `prime_check.config.yaml`).
- F-008's producer-stats surface was not added; the dead `record_missing`
  claim was removed instead (see the Step 3 reasoning ALT 4).

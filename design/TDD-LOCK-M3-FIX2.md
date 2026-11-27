# TDD-LOCK — M3-FIX2

Frozen plan for the Guardian P1/P2/P3 re-audit fix. Every entry names an
observable oracle and the test that asserts it. The M3-S2 lock is untouched.

```yaml
- id: T-700
  family: state_transition
  behavior/op: RuntimeAspect.around / page_act
  input: {class: max+1, concrete: state_budget_bytes=8, checkpoint_every_actions=1}
  action: dispatch page_act click on an actionable button
  oracle: {kind: json_body, assert: "ok=true; dispatched=true; state_write_failed=true; state_error=STORAGE_TOO_LARGE; safe_to_retry_action=false"}
  expected: committed action result survives the autosave failure
  priority: P0
  links: A14 · A10 · AC-FIX2-1
  fails_first: "the finally tick replaces the result with a STORAGE_TOO_LARGE error"
- id: T-701
  family: negative
  behavior/op: RuntimeAspect.around / adapter tick crash
  input: {class: valid, concrete: checkpoint tick raises RuntimeError}
  action: dispatch page_act
  oracle: {kind: json_body, assert: "state_error=INTERNAL_ERROR; dispatched=true"}
  expected: adapter exception becomes a warning, not a masked success/failure
  priority: P0
  links: A10 · A44 · AC-FIX2-1
  fails_first: "tick exception escapes the aspect and the action result is lost"
- id: T-702
  family: negative
  behavior/op: RuntimeAspect.around / error path
  input: {class: invalid, concrete: unknown action type + failing tick}
  action: dispatch page_act
  oracle: {kind: error_id, assert: "TOOL_ACTION_INVALID details.state_write_failed=true"}
  expected: the original action error wins; checkpoint truth is attached
  priority: P1
  links: A10 · CWE-703 · AC-FIX2-1
  fails_first: "checkpoint error replaces TOOL_ACTION_INVALID"
- id: T-703
  family: boundary
  behavior/op: RuntimeAspect warning list
  input: {class: duplicate, concrete: call result already has warnings:["keep-me"]}
  action: around with a checkpoint failure
  oracle: {kind: json_body, assert: "warnings == ['keep-me', {code, message: state_write_failed}]"}
  expected: existing warnings are preserved and extended
  priority: P2
  links: A10 · AC-FIX2-1
  fails_first: "the warning list is overwritten or the result is replaced"
- id: T-704
  family: negative
  behavior/op: RuntimeAspect lease settle
  input: {class: timeout, concrete: LeaseRegistry.end_action raises SESSION_LEASED}
  action: dispatch page_act
  oracle: {kind: json_body, assert: "ok=true; warnings contain lease_release_failed"}
  expected: cleanup failure never masks the committed page effect
  priority: P1
  links: A14 · A10 · AC-FIX2-1
  fails_first: "end_action exception escapes finally and replaces the result"
- id: T-705
  family: concurrency
  behavior/op: CheckpointService.suspend_idle / App.sweep
  input: {class: concurrent, concrete: blocking page click + clock advance}
  action: sweep while page_act is awaiting the click
  oracle: {kind: state, assert: "session phase ACTIVE; page.closed=false; suspended list empty"}
  expected: an in-flight action is never suspended or closed
  priority: P0
  links: A14 · A65 · AC-FIX2-2
  fails_first: "idle_candidates ignores in_flight and closes the page"
- id: T-706
  family: state_transition
  behavior/op: CheckpointService.suspend_idle / task
  input: {class: valid, concrete: active task then finish}
  action: sweep before and after task finish
  oracle: {kind: state, assert: "not suspended while task active; suspended after finish"}
  expected: a live task blocks the idle sweep until it settles
  priority: P0
  links: A14 · A65 · AC-FIX2-2
  fails_first: "a task-owned session is suspended mid-run"
- id: T-707
  family: boundary
  behavior/op: SessionRegistry.is_busy
  input: {class: edge, concrete: in_flight=1 | lease in_flight=1 | probe true}
  action: evaluate is_busy and idle_candidates
  oracle: {kind: state, assert: "true for each busy source, false when settled"}
  expected: one predicate covers lease, action and task/job sources
  priority: P1
  links: A14 · A39 · AC-FIX2-2
  fails_first: "lease in-flight or probe is not consulted"
- id: T-708
  family: concurrency
  behavior/op: CheckpointService.suspend_idle re-check
  input: {class: concurrent, concrete: force() flips in_flight to 1}
  action: sweep after candidate selection
  oracle: {kind: state, assert: "not suspended; page not closed"}
  expected: a task starting during the force await is not closed under itself
  priority: P1
  links: A14 · A53 · AC-FIX2-2
  fails_first: "no re-check after the await"
- id: T-709
  family: security
  behavior/op: dispatch digest / six-digit OTP
  input: {class: malicious, concrete: OTP 123456, 1e6 candidate loop}
  action: digest_payload then offline brute force
  oracle: {kind: state, assert: "digest is keyed 64-hex; no sha256(candidate) matches"}
  expected: persistent digest is not a short-secret oracle
  priority: P0
  links: A19 · A41 · CWE-916 · AC-FIX2-3
  fails_first: "digest equals sha256(payload with value)"
- id: T-710
  family: security
  behavior/op: page_secret fill / dispatch_log
  input: {class: valid, concrete: OTP 123456, handle sec_1}
  action: fill then read SQLite dispatch_log
  oracle: {kind: db_row, assert: "digest == digest_payload({opaque: handle}); OTP absent"}
  expected: only the opaque handle enters the durable digest
  priority: P0
  links: A19 · A41 · T-395 · AC-FIX2-3
  fails_first: "digest is derived from the clear-text OTP"
- id: T-711
  family: idempotency
  behavior/op: DispatchLedger replay
  input: {class: duplicate, concrete: same key in-process vs foreign key id}
  action: claim same key with same/different digest, then foreign digest
  oracle: {kind: error_id, assert: "same-process conflict=IDEMPOTENCY_CONFLICT; foreign=EXISTING"}
  expected: unverifiable cross-process digests never produce a false conflict
  priority: P1
  links: A14 · ADR 0052 · AC-FIX2-3
  fails_first: "every restart turns a committed key into a conflict"
- id: T-712
  family: injection
  behavior/op: masked select snapshot
  input: {class: malicious, concrete: OTP select option value}
  action: build_element + page_read snapshot
  oracle: {kind: json_body, assert: "option value/label null; secret option absent; *** present"}
  expected: masked options never reach a snapshot
  priority: P1
  links: A18 · A41 · CWE-200 · AC-FIX2-4
  fails_first: "options pass through mapping/Element unchanged"
- id: T-713
  family: access_control
  behavior/op: page_profile rotate_auth + page_session checkpoint
  input: {class: valid, concrete: epoch 0 cookie, rotate to epoch 1, open+checkpoint}
  action: recover and list cookies
  oracle: {kind: state, assert: "checkpoint auth_epoch=1; recovered state has no pre-rotation cookie; recover after checkpoint is AUTH_STALE"}
  expected: old disk credentials are never re-stamped and quarantined state stays refused
  priority: P0
  links: A02 · A41 · A19 · ADR 0054 · AC-FIX2-5
  fails_first: "merge_state copies the stale blob into the new epoch"
- id: T-714
  family: state_transition
  behavior/op: page_session open attach / suspended
  input: {class: invalid, concrete: phase SUSPENDED, closed page}
  action: open attach + page_read + page_act then resume
  oracle: {kind: error_id, assert: "SESSION_PAUSED recoverable=true; resume returns ACTIVE; read succeeds"}
  expected: a suspended session is never returned as live
  priority: P1
  links: A10 · B06 · AC-FIX2-6
  fails_first: "attach returns the suspended session with a closed page"
- id: T-715
  family: access_control
  behavior/op: page_secret fill field binding
  input: {class: malicious, concrete: element email, allowlist password, caller field password}
  action: fill
  oracle: {kind: error_id, assert: "SECRET_HANDLE_INVALID details.resolved=email"}
  expected: binding uses the resolved element identity, not the caller string
  priority: P1
  links: A41 · A19 · AC-FIX2-9
  fails_first: "caller-provided field bypasses the element identity"
- id: T-716
  family: TTL
  behavior/op: HandoffCoordinator.expire
  input: {class: max+1, concrete: result_ttl_ms=500, 132 terminal handoffs}
  action: cancel, advance clock, expire
  oracle: {kind: state, assert: "evicted at TTL; _handoffs <= 128; last_by_session cleared"}
  expected: terminal handoffs never accumulate after their result window
  priority: P1
  links: A63 · A14 · ADR 0055 · AC-FIX2-7
  fails_first: "terminal rows and token mappings grow without bound"
- id: T-717
  family: contract
  behavior/op: page_session ttl_ms
  input: {class: invalid, concrete: ttl_ms on action=open}
  action: dispatch page_session
  oracle: {kind: error_id, assert: "TOOL_ACTION_INVALID scoped_to=[pin]"}
  expected: documented TTL scope equals runtime scope
  priority: P3
  links: A21 · A50 · AC-FIX2-9
  fails_first: "ttl_ms is silently ignored on open"
- id: T-718
  family: unit
  behavior/op: checker behavior-ssot clone fingerprint
  input: {class: malicious, concrete: two 9-statement identical bodies}
  action: check_behavior_ssot on a temp source tree
  oracle: {kind: state, assert: "FAIL clone clusters"}
  expected: the gate parses AST fingerprints, not names only
  priority: P2
  links: A22 · A39 · AC-FIX2-8
  fails_first: "identifier count passes two clones"
- id: T-719
  family: contract
  behavior/op: checker live-surface
  input: {class: invalid, concrete: port with no construction / no call site}
  action: check_live_surface with an AST stub
  oracle: {kind: state, assert: "FAIL no implementation constructed / no application call site"}
  expected: the gate requires construction and a call site
  priority: P2
  links: A22 · A36 · AC-FIX2-8
  fails_first: "identifier presence passes a dead port"
- id: T-720
  family: contract
  behavior/op: checker adversarial references
  input: {class: invalid, concrete: review cites test_does_not_exist_anywhere}
  action: check_adversarial
  oracle: {kind: state, assert: "FAIL unknown test"}
  expected: every referenced test name exists in tests/
  priority: P2
  links: A22 · A26 · AC-FIX2-8
  fails_first: "any test-shaped token passes"
- id: T-721
  family: boundary
  behavior/op: checker critical_scope coverage
  input: {class: invalid, concrete: glob matching zero files}
  action: check_coverage_critical
  oracle: {kind: state, assert: "FAIL match no file"}
  expected: a zero-match critical pattern cannot silently shrink 100%
  priority: P2
  links: A22 · A25 · AC-FIX2-8
  fails_first: "the pattern is ignored and coverage passes"
```

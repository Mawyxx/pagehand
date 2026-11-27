# TDD-LOCK — M3-FIX3

# behavior × input × oracle × expected; one entry per Verifier finding.

- id: F3-401
  family: security
  behavior/op: read/act/invoke/nav envelopes
  input: {class: malicious, concrete: "https://app.test/reset?token=TOPSECRET999#access_token=TOPSECRET999 in href, action, page_errors[].url, navigation"}
  action: page_read (all modes), page_act, page_invoke, page_nav
  oracle: {kind: json_body, assert: "TOPSECRET999 absent from every tool data envelope"}
  expected: one redaction owner masks href/action plus the full envelope at the router
  priority: P0
  links: A19 · A41 · T-632
  fails_first: element attributes.href / target.href / form action survived observe/snapshot

- id: F3-402
  family: state_transition
  behavior/op: rotate_auth with a registered live session
  input: {class: invalid, concrete: "open → checkpoint → rotate_auth"}
  action: page_profile rotate_auth
  oracle: {kind: error_id, assert: "PROFILE_BUSY{recoverable, hint}; auth_epoch unchanged"}
  expected: refusal; checkpoint re-stamps are impossible without reauth
  priority: P0
  links: A41 · T-632
  fails_first: revoked cookie was stamped with the new epoch and restored after restart

- id: F3-403
  family: idempotency
  behavior/op: ephemeral localStorage reopen
  input: {class: boundary, concrete: "checkpoint localStorage → close → new app → open → goto"}
  action: page_nav goto
  oracle: {kind: state, assert: "localStorage value is present after the first matching goto"}
  expected: navigate=False defers origins, the first navigation applies them
  priority: P1
  links: A14 · T-632
  fails_first: Fake/real page skipped non-current origins and localStorage was None

- id: F3-404
  family: concurrency
  behavior/op: profile seq allocator
  input: {class: boundary, concrete: "live checkpoint seq 1 → profile write → live checkpoint"}
  action: page_storage + page_session checkpoint
  oracle: {kind: state, assert: "seqs 1,2,3 monotonic; sid/live/disk cookies all present"}
  expected: max(stored, session)+1 and no cookie loss
  priority: P1
  links: A14 · T-632
  fails_first: profile write used seq 1 and the next live checkpoint reused 3

- id: F3-405
  family: negative
  behavior/op: expire_due with busy work
  input: {class: boundary, concrete: "in_flight=1 and lifetime elapsed"}
  action: CheckpointService.expire_due
  oracle: {kind: error_id, assert: "session stays ACTIVE; no SESSION_EXPIRED"}
  expected: busy sessions are skipped, including after the forced checkpoint
  priority: P2
  links: A14 · T-632
  fails_first: the sweep transitioned a session with work in flight

- id: F3-406
  family: unit
  behavior/op: strict tool argument allowlists
  input: {class: invalid, concrete: "bogus key on page_act/page_read/page_nav/page_storage"}
  action: tool dispatch
  oracle: {kind: error_id, assert: TOOL_ACTION_INVALID before any side effect}
  expected: allowlist rejection
  priority: P2
  links: A18 · T-632
  fails_first: unknown arguments were silently ignored

- id: F3-407
  family: security
  behavior/op: sensitive deny-list consistency
  input: {class: malicious, concrete: "extract field name otp with value 654321"}
  action: page_extract + page_collect artifact
  oracle: {kind: json_body, assert: "masked '***' and 654321 absent from the artifact file"}
  expected: redact.is_sensitive owns otp/one-time/card/cvv/ssn/pin for masks
  priority: P2
  links: A19 · T-632
  fails_first: only password/token keys were masked; otp extract was plaintext

- id: F3-408
  family: unit
  behavior/op: central config guard
  input: {class: invalid, concrete: "APP_ENV=production + PAGEHAND_TESTING_MODE=1"}
  action: load_config / EnvBackend
  oracle: {kind: error_id, assert: "CONFIG_INVALID from the central owner"}
  expected: one AST-checkable dangerous-flag owner; no duplicate refusal string
  priority: P2
  links: A46 · prod-guard-gate
  fails_first: prod-guard-gate was a 3-token grep

- id: F3-409
  family: contract
  behavior/op: reload_state + live/allow_persisted
  input: {class: valid, concrete: "newer disk checkpoint; missing and stale blobs"}
  action: page_session reload_state, page_storage live/allow_persisted
  oracle: {kind: json_body, assert: "reloaded true/false with reason; PROFILE_BUSY without allow_persisted"}
  expected: documented behavior matches code and OpenAPI
  priority: P2
  links: A21 · T-632
  fails_first: docs claimed actions and arguments that did not exist

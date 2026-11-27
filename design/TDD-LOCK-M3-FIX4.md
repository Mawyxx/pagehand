# TDD-LOCK — M3-FIX4

# behavior × input × oracle × expected; one entry per Verifier finding (frozen before code).

- id: F4-401
  family: security
  behavior/op: router envelope + meta for read/act/invoke/nav
  input: {class: malicious, concrete: "https://app.test/reset?token=TOPSECRET999#access_token=TOPSECRET999"}
  action: page_read observe/snapshot, page_act, page_invoke, page_nav
  oracle: {kind: json_body, assert: "TOPSECRET999 absent from json.dumps(result.to_dict()) including meta.url/final_url/navigation"}
  expected: meta is derived from the cleaned payload, one redaction owner
  priority: P0
  links: A16 · A19 · A65
  fails_first: meta copied page.url/final_url/navigation from raw data

- id: F4-402
  family: security
  behavior/op: sensitive query deny-list
  input: {class: malicious, concrete: "accessToken/user_token/refreshToken/client_secret/SAMLResponse/assertion/ticket"}
  action: redact_url / page_nav
  oracle: {kind: json_body, assert: "every credential value masked; q=visible preserved"}
  expected: is_sensitive plus an explicit OAuth/SAML set owns query masking
  priority: P0
  links: A19 · A41
  fails_first: camelCase accessToken and user_token were forwarded

- id: F4-403
  family: state_transition
  behavior/op: rotate_auth on a closed persistent profile
  input: {class: valid, concrete: "persistent home with sentinel Cookies file"}
  action: page_profile rotate_auth
  oracle: {kind: fs, assert: "persistent_home_cleared=true and the home directory no longer exists"}
  expected: credentials destroyed before the epoch advances
  priority: P0
  links: A20 · A41
  fails_first: epoch advanced while the cookie directory survived restart

- id: F4-404
  family: negative
  behavior/op: rotate_auth when the home cannot be removed
  input: {class: invalid, concrete: "ProfileHome.remove raises OSError"}
  action: page_profile rotate_auth
  oracle: {kind: error_id, assert: "STATE_WRITE_FAILED; auth_epoch stays 0; home still present"}
  expected: fail closed, no epoch advance
  priority: P0
  links: A10 · A20
  fails_first: the epoch moved even though revocation could not complete

- id: F4-405
  family: security
  behavior/op: real persistent rotation + restart
  input: {class: malicious, concrete: "document.cookie persist-auth on a persistent context"}
  action: page_profile rotate_auth then page_session open + goto
  oracle: {kind: json_body, assert: "persistent_home_cleared true and document.cookie lacks persist-auth"}
  expected: a persistent cookie cannot survive a rotate + restart
  priority: P0
  links: A16 · A41
  fails_first: the persistent cookie reappeared after rotating the epoch

- id: F4-406
  family: access_control
  behavior/op: page_storage state_import with a live target
  input: {class: invalid, concrete: "open + checkpoint, then import name=src"}
  action: page_storage state_import
  oracle: {kind: error_id, assert: "PROFILE_BUSY{recoverable,session_id}; stored seq unchanged"}
  expected: the live guard is enforced by the bundle owner
  priority: P1
  links: A14 · A41
  fails_first: the route returned before storage.target and wrote anyway

- id: F4-407
  family: access_control
  behavior/op: page_profile import with a live target
  input: {class: invalid, concrete: "profile bundle imported while name=src is live"}
  action: page_profile import
  oracle: {kind: error_id, assert: "PROFILE_BUSY without allow_persisted; success with it"}
  expected: one guard covers both import routes
  priority: P1
  links: A14 · A41
  fails_first: the profile route had no live check at all

- id: F4-408
  family: idempotency
  behavior/op: import checkpoint seq allocation
  input: {class: boundary, concrete: "stored seq 2, live seq 10, allow_persisted import"}
  action: page_storage state_import
  oracle: {kind: json_body, assert: "checkpoint_seq=11; next close checkpoint=12"}
  expected: allocate_seq(max(stored, session)) on every writer
  priority: P1
  links: A14 · A20
  fails_first: import used stored+1 and the next checkpoint jumped/regressed

- id: F4-409
  family: negative
  behavior/op: strict argument allowlists
  input: {class: invalid, concrete: "bogus key on wait_for/tabs/meta/capabilities/job/task/profile"}
  action: tool dispatch
  oracle: {kind: error_id, assert: "TOOL_ACTION_INVALID with details.unknown=[bogus]; documented args accepted"}
  expected: unknown keys rejected before any side effect
  priority: P2
  links: A18 · A42
  fails_first: six routes silently ignored unknown arguments

- id: F4-410
  family: boundary
  behavior/op: fresh about:blank checkpoint and App.close
  input: {class: boundary, concrete: "opaque origin whose sessionStorage raises SecurityError"}
  action: page_session checkpoint / App.close
  oracle: {kind: state, assert: "checkpoint succeeds, no storage probe, close does not raise; real about:blank recovers seq 1"}
  expected: opaque/blank origin is a recoverable no-op
  priority: P2
  links: A10 · A15
  fails_first: SecurityError mapped to INTERNAL_ERROR and close re-raised

- id: F4-411
  family: unit
  behavior/op: PlaywrightDriver.close
  input: {class: boundary, concrete: "persistent mode (context only) and ephemeral (context+browser)"}
  action: driver.close twice, and with a failing context
  oracle: {kind: state, assert: "context/browser closed, playwright stopped, handles None, second call no-op"}
  expected: deterministic teardown; a context failure still closes browser/playwright
  priority: P2
  links: A05a · A10
  fails_first: persistent mode leaked _context because only _browser was closed

- id: F4-412
  family: contract
  behavior/op: FakePage.reload + page_profile help
  input: {class: valid, concrete: "pending localStorage for the current origin; TOOLS page_profile"}
  action: FakePage.reload / TOOLS lookup
  oracle: {kind: state, assert: "pending origin applied on reload; help names rotate_auth"}
  expected: the fake mirrors the real navigation contract and docs match code
  priority: P2
  links: A21 · B11
  fails_first: reload skipped pending localStorage; help omitted rotate_auth

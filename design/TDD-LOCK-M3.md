# TDD-LOCK — M3-S1 (profiles, keys, SQLite, checker depth)

**Status:** frozen at PHASE 0.5 before any M3-S1 production code; extended additively at S4 (T-625…T-632, ADR 0049).

**Source:** M3 scope ranges T-123…126 · T-210…218 · T-300…309 · T-312…319 ·
T-329…339 · T-386…395 · T-404 plus derived T-601…T-617 and S3 additions T-618…T-624.
**Hash:** `reports/tdd-lock-m3.sha256`.

**Rule:** each entry is a blueprint; weakening/renaming/deleting needs ADR; adding is free.
Entries marked `deferred:` are locked for a later M3 slice; their tests are not yet added
and the test matrix records them as deferred, never as green. Every other entry is mapped
to a real test in the machine-readable block at the end.

```yaml
- id: T-123
  family: unit
  behavior/op: ProfilesService.ensure(name) idempotent by name
  input:
    class: valid
    concrete: name="work" twice
  action: ensure twice
  oracle:
    kind: db_row
    assert: same profile_id; profiles row count == 1
  expected: one profile
  priority: P1
  links: AC-024 · A14 · A39
  fails_first: second ensure creates a second row

- id: T-124
  family: state_transition
  behavior/op: Profile.archive from created; archive twice blocked
  input:
    class: valid
    concrete: created profile, now_ms advance
  action: archive(); archive()
  oracle:
    kind: error_id
    assert: second archive -> PROFILE_ARCHIVED; lifecycle archived
  expected: legal edge, illegal re-entry blocked
  priority: P1
  links: AC-023 · B06 · A05
  fails_first: archived profile is archiveable twice

- id: T-125
  family: negative
  behavior/op: delete refuses a live profile unless force is audited
  input:
    class: invalid
    concrete: profile with live session, force=false
  action: delete()
  oracle:
    kind: error_id
    assert: PROFILE_BUSY with session_id + force_required; row still present
  expected: live delete refused
  priority: P0
  links: AC-023 · A63 · A14
  fails_first: live profile silently deleted

- id: T-126
  family: unit
  behavior/op: derived status active|created|suspended is not persisted
  input:
    class: valid
    concrete: profile with/without live session; archived profile
  action: status()
  oracle:
    kind: state
    assert: created -> created; live -> active; archived -> suspended; no status column
  expected: derived only
  priority: P1
  links: AC-023 · A05 · B06
  fails_first: status read from a persisted column

- id: T-210
  family: integration
  behavior/op: SessionRegistry.open resolves profile_name
  input:
    class: valid
    concrete: profile_name="alpha"
  action: open(profile_name=alpha)
  oracle:
    kind: json_body
    assert: session.profile_id == alpha profile id; profile_name == alpha
  expected: session bound to named profile
  priority: P1
  links: AC-024 · A41
  fails_first: name is ignored or duplicated

- id: T-211
  family: integration
  behavior/op: SessionRegistry.open resolves profile_id
  input:
    class: valid
    concrete: profile_id="p_1"
  action: open(profile_id=p_1)
  oracle:
    kind: json_body
    assert: session.profile_id == p_1
  expected: session bound to explicit id
  priority: P1
  links: AC-024 · A41
  fails_first: id is replaced by a random one

- id: T-212
  family: negative
  behavior/op: unknown profile id is named
  input:
    class: invalid
    concrete: profile_id="missing"
  action: ProfilesService.get('missing')
  oracle:
    kind: error_id
    assert: PROFILE_NOT_FOUND
  expected: named failure
  priority: P1
  links: A10 · A41
  fails_first: empty dict or silent default

- id: T-213
  family: negative
  behavior/op: second open without attach is PROFILE_BUSY with attachable
  input:
    class: invalid
    concrete: live session on profile p_1, attach=false
  action: open(profile_id=p_1)
  oracle:
    kind: error_id
    assert: PROFILE_BUSY details session_id=live; attachable is true
  expected: busy and attachable
  priority: P0
  links: AC-021 · A14 · A41
  fails_first: second session silently opened

- id: T-214
  family: integration
  behavior/op: attach=true returns the live session
  input:
    class: valid
    concrete: live session on profile p_1
  action: open(profile_id=p_1, attach=true)
  oracle:
    kind: json_body
    assert: session_id identical to the live one
  expected: lease returned
  priority: P1
  links: AC-021 · A14
  fails_first: new session id or PROFILE_BUSY

- id: T-215
  family: negative
  behavior/op: attach=false refusal does not create a page
  input:
    class: invalid
    concrete: live session, second open attach=false
  action: open twice
  oracle:
    kind: state
    assert: driver pages == 1 after refusal
  expected: no side effect on refusal
  priority: P0
  links: A14 · A43
  fails_first: refusal opened a page first

- id: T-216
  family: integration
  behavior/op: two profiles are isolated
  input:
    class: valid
    concrete: profiles p_1 and p_2
  action: open both
  oracle:
    kind: json_body
    assert: two distinct sessions, each profile_id matches
  expected: no cross-profile reuse
  priority: P1
  links: AC-024 · A41
  fails_first: second profile reuses the first page

- id: T-217
  family: integration
  behavior/op: close releases the profile lock
  input:
    class: valid
    concrete: session closed then reopened
  action: close(); open()
  oracle:
    kind: json_body
    assert: new session id; profile not busy
  expected: lock released
  priority: P1
  links: A14 · A43
  fails_first: closed profile stays busy

- id: T-218
  family: contract
  behavior/op: page_session open keeps the 16-tool envelope
  input:
    class: valid
    concrete: page_session action=open profile_name=alpha
  action: tool dispatch
  oracle:
    kind: json_body
    assert: ok true; data.session.session_id present; no new tool
  expected: surface unchanged
  priority: P1
  links: AC-043 · A21
  fails_first: 17th tool or no session payload

- id: T-300
  family: unit
  behavior/op: AES-256-GCM seal/open round trip
  input:
    class: valid
    concrete: 32-byte key, aad b"profile:p_1"
  action: seal then open
  oracle:
    kind: state
    assert: plaintext recovered byte-for-byte
  expected: round trip
  priority: P0
  links: AC-025 · A19
  fails_first: ciphertext cannot be opened

- id: T-301
  family: unit
  behavior/op: ciphertext tamper fails closed
  input:
    class: invalid
    concrete: flip one ciphertext byte
  action: open(tampered)
  oracle:
    kind: error_id
    assert: KEY_MISMATCH
  expected: tamper detected
  priority: P0
  links: AC-025 · A19 · A16
  fails_first: tampered plaintext returned

- id: T-302
  family: unit
  behavior/op: nonce is unique per seal
  input:
    class: property
    concrete: same key and plaintext sealed twice
  action: seal twice
  oracle:
    kind: state
    assert: nonces differ; ciphertexts differ
  expected: nonce uniqueness
  priority: P0
  links: AC-025 · A19
  fails_first: static nonce

- id: T-303
  family: unit
  behavior/op: scrypt master derivation is deterministic and salted
  input:
    class: valid
    concrete: secret, salt A and salt B
  action: derive_master twice
  oracle:
    kind: state
    assert: same salt same key; different salt different key
  expected: deterministic sealed master
  priority: P1
  links: AC-025 · A19
  fails_first: salt ignored

- id: T-304
  family: unit
  behavior/op: HKDF context separation yields distinct keys
  input:
    class: unit
    concrete: same master, info dek vs state
  action: derive_key twice
  oracle:
    kind: state
    assert: keys differ; length 32
  expected: domain separation
  priority: P1
  links: AC-025 · A19
  fails_first: one key for every purpose

- id: T-305
  family: negative
  behavior/op: no available key backend fails closed
  input:
    class: invalid
    concrete: empty env, no keyring, no key file
  action: build_backend()
  oracle:
    kind: error_id
    assert: KEY_BACKEND_UNAVAILABLE with reasons; no plaintext fallback
  expected: fail closed
  priority: P0
  links: AC-025 · A46 · A19
  fails_first: plaintext key returned

- id: T-306
  family: negative
  behavior/op: env backend requires PAGEHAND_DEV_KEYS and panics in prod
  input:
    class: invalid
    concrete: APP_ENV=production, dev key set
  action: EnvBackend()
  oracle:
    kind: error_id
    assert: CONFIG_INVALID when production; unavailable without dev flag
  expected: dev-only backend
  priority: P0
  links: AC-025 · A46
  fails_first: prod boots with dev key

- id: T-307
  family: negative
  behavior/op: keyring request without a backend is named
  input:
    class: invalid
    concrete: prefer=keyring, probe returns None
  action: build_backend(prefer=keyring)
  oracle:
    kind: error_id
    assert: KEYRING_UNAVAILABLE
  expected: explicit keyring failure
  priority: P1
  links: AC-025 · A46
  fails_first: silent fallback to dev env

- id: T-308
  family: unit
  behavior/op: DEK is wrapped per profile and bound to profile AAD
  input:
    class: invalid
    concrete: wrap for p_1, unwrap with p_2 AAD
  action: unwrap(wrong aad)
  oracle:
    kind: error_id
    assert: KEY_MISMATCH; correct AAD succeeds
  expected: AAD binding
  priority: P0
  links: AC-025 · A19
  fails_first: AAD ignored

- id: T-309
  family: unit
  behavior/op: rotate_key rewraps the DEK without re-encrypting data
  input:
    class: valid
    concrete: existing wrapped DEK and payload
  action: rotate()
  oracle:
    kind: state
    assert: dek identical after unwrap; key_id changes; payload untouched
  expected: rewrap only
  priority: P1
  links: AC-025 · A19
  fails_first: new DEK or payload rewrite

- id: T-312
  family: integration
  behavior/op: SQLite opens WAL + synchronous=FULL + foreign_keys=ON + busy_timeout
  input:
    class: valid
    concrete: tmp db path
  action: connect() pragmas
  oracle:
    kind: db_row
    assert: journal_mode=wal; synchronous=2; foreign_keys=1; busy_timeout>0
  expected: durable pragmas
  priority: P0
  links: AC-024 · A20
  fails_first: default journal/off FKs

- id: T-313
  family: integration
  behavior/op: migration 001 creates the five M3 tables
  input:
    class: valid
    concrete: empty tmp db
  action: migrate()
  oracle:
    kind: db_row
    assert: tables profiles/profile_keys/profile_state/session_manifests/schema_migrations
  expected: schema present
  priority: P0
  links: AC-024 · A20
  fails_first: missing table or DDL in app

- id: T-314
  family: unit
  behavior/op: db file 0600 and directory 0700 are requested
  input:
    class: valid
    concrete: tmp path
  action: connect()
  oracle:
    kind: fs
    assert: file_mode=0o600; dir_mode=0o700 applied
  expected: private store
  priority: P0
  links: AC-024 · A63
  fails_first: world-readable db

- id: T-315
  family: integration
  behavior/op: migrate is idempotent
  input:
    class: valid
    concrete: migrate twice
  action: migrate()
  oracle:
    kind: db_row
    assert: one schema_migrations row per version; user_version unchanged
  expected: idempotent
  priority: P1
  links: A20
  fails_first: duplicate migration row or error

- id: T-316
  family: negative
  behavior/op: newer user_version is rejected
  input:
    class: invalid
    concrete: PRAGMA user_version=99
  action: migrate()
  oracle:
    kind: error_id
    assert: DB_SCHEMA_UNSUPPORTED
  expected: future schema refused
  priority: P0
  links: A20 · A10
  fails_first: silent downgrade

- id: T-317
  family: integration
  behavior/op: foreign keys reject an orphan profile key
  input:
    class: invalid
    concrete: insert profile_keys for absent profile
  action: save_key()
  oracle:
    kind: db_row
    assert: IntegrityError mapped to PROFILE_NOT_FOUND
  expected: FK enforced
  priority: P0
  links: A20 · A41
  fails_first: orphan row accepted

- id: T-318
  family: integration
  behavior/op: concurrent ensure has one winner
  input:
    class: concurrency
    concrete: two connections ensure same name
  action: ensure in parallel
  oracle:
    kind: db_row
    assert: one row; both reads same profile_id
  expected: unique name
  priority: P0
  links: A14 · A20
  fails_first: duplicate profiles

- id: T-319
  family: unit
  behavior/op: no DDL lives in application code
  input:
    class: invalid
    concrete: scan src/*.py
  action: no-ddl-in-app
  oracle:
    kind: state
    assert: no CREATE/ALTER/DROP TABLE in .py; SQL only in migrations
  expected: DDL path only
  priority: P1
  links: A20
  fails_first: DDL in adapter

- id: T-329
  family: unit
  behavior/op: ensure creates lifecycle=created
  input:
    class: valid
    concrete: new name
  action: ensure()
  oracle:
    kind: db_row
    assert: lifecycle created; created_ms set
  expected: created profile
  priority: P1
  links: AC-024 · B06
  fails_first: archived or active persisted

- id: T-330
  family: integration
  behavior/op: SQLite ensure is idempotent by name
  input:
    class: valid
    concrete: same name twice
  action: ensure twice
  oracle:
    kind: db_row
    assert: same profile_id; one row
  expected: idempotent
  priority: P0
  links: A14
  fails_first: second id

- id: T-331
  family: integration
  behavior/op: unique name survives a two-writer race
  input:
    class: concurrency
    concrete: two ensure calls same name
  action: ensure concurrently
  oracle:
    kind: db_row
    assert: one row; no exception escapes
  expected: race safe
  priority: P0
  links: A14 · A20
  fails_first: two rows

- id: T-332
  family: integration
  behavior/op: list hides deleted and includes archived
  input:
    class: valid
    concrete: created + archived + deleted
  action: list()
  oracle:
    kind: json_body
    assert: archived present; deleted absent
  expected: honest listing
  priority: P1
  links: A63 · A20
  fails_first: deleted profile listed

- id: T-333
  family: negative
  behavior/op: get unknown is PROFILE_NOT_FOUND
  input:
    class: invalid
    concrete: unknown id
  action: get()
  oracle:
    kind: error_id
    assert: PROFILE_NOT_FOUND
  expected: named failure
  priority: P1
  links: A10
  fails_first: None returned silently

- id: T-334
  family: state_transition
  behavior/op: archive re-entry is blocked
  input:
    class: invalid
    concrete: archived profile
  action: archive()
  oracle:
    kind: error_id
    assert: PROFILE_ARCHIVED
  expected: terminal re-entry blocked
  priority: P1
  links: B06
  fails_first: archive twice succeeds

- id: T-335
  family: negative
  behavior/op: deleted profile cannot open a session
  input:
    class: invalid
    concrete: lifecycle deleted
  action: open()
  oracle:
    kind: error_id
    assert: PROFILE_ARCHIVED
  expected: no session on deleted
  priority: P0
  links: A41 · B06
  fails_first: session opened

- id: T-336
  family: unit
  behavior/op: delete of archived profile is allowed
  input:
    class: valid
    concrete: archived profile, no live session
  action: delete()
  oracle:
    kind: db_row
    assert: lifecycle deleted; row retained as tombstone
  expected: explicit delete
  priority: P1
  links: A63
  fails_first: archived auto-purged

- id: T-337
  family: contract
  behavior/op: profile_state has ciphertext-only columns
  input:
    class: valid
    concrete: inspect schema
  action: PRAGMA table_info(profile_state)
  oracle:
    kind: db_row
    assert: columns are profile_id/version/nonce/ciphertext/aad/updated_ms; no plaintext
  expected: ciphertext only
  priority: P0
  links: AC-025 · A19
  fails_first: plaintext state column

- id: T-338
  family: integration
  behavior/op: session_manifests references a profile
  input:
    class: valid
    concrete: insert manifest for profile
  action: insert manifest
  oracle:
    kind: db_row
    assert: FK to profiles; probe row stored as blob
  expected: manifest ownership
  priority: P1
  links: A20
  fails_first: unowned manifest

- id: T-339
  family: integration
  behavior/op: profile_keys is one row per profile
  input:
    class: valid
    concrete: ensure DEK twice
  action: ensure_dek twice
  oracle:
    kind: db_row
    assert: one profile_keys row; key_id stable
  expected: single wrapped DEK
  priority: P0
  links: A19
  fails_first: second key row

- id: T-386
  family: state_transition
  behavior/op: SESSION_PAUSED producer before acting on a paused session
  input:
    class: valid
    concrete: session paused by handoff
  action: page_act
  oracle:
    kind: error_id
    assert: SESSION_PAUSED; no dispatch claim
  expected: paused session refused
  priority: P1
  links: AC-017 · A14
  fails_first: action runs while paused
  deferred: S3

- id: T-387
  family: negative
  behavior/op: SESSION_LEASED conflicts report the owner
  input:
    class: invalid
    concrete: two writers, second without lease
  action: page_act
  oracle:
    kind: error_id
    assert: SESSION_LEASED with owner
  expected: lease conflict
  priority: P1
  links: AC-021 · A14
  fails_first: silent double writer
  deferred: S3

- id: T-388
  family: negative
  behavior/op: navigation outside the origin allowlist is refused
  input:
    class: invalid
    concrete: https://evil.example
  action: page_nav goto
  oracle:
    kind: error_id
    assert: ORIGIN_NOT_ALLOWED
  expected: origin policy
  priority: P0
  links: AC-027 · A41
  fails_first: navigation executed
  deferred: S4

- id: T-389
  family: state_transition
  behavior/op: stale auth evidence is named
  input:
    class: invalid
    concrete: challenge appears between pages
  action: page_collect
  oracle:
    kind: error_id
    assert: AUTH_STALE or AUTH_REQUIRED before the next click
  expected: stale auth blocked
  priority: P0
  links: AC-027 · A41
  fails_first: extract of challenge page

- id: T-390
  family: negative
  behavior/op: conflicting auth handoff is named
  input:
    class: invalid
    concrete: two handoffs for one session
  action: page_handoff request twice
  oracle:
    kind: error_id
    assert: AUTH_CONFLICT
  expected: conflict named
  priority: P1
  links: A41
  fails_first: second handoff overwrites first
  deferred: S3

- id: T-391
  family: negative
  behavior/op: secret origin mismatch is refused
  input:
    class: invalid
    concrete: secret issued for origin A used on B
  action: page_act fill secret_handle
  oracle:
    kind: error_id
    assert: SECRET_ORIGIN_MISMATCH
  expected: origin binding
  priority: P0
  links: AC-010 · A41
  fails_first: secret sent cross-origin

- id: T-392
  family: negative
  behavior/op: invalid secret handle is refused
  input:
    class: invalid
    concrete: unknown handle
  action: page_act fill secret_handle
  oracle:
    kind: error_id
    assert: SECRET_HANDLE_INVALID
  expected: handle validation
  priority: P1
  links: A41
  fails_first: raw handle sent to page

- id: T-393
  family: negative
  behavior/op: stale checkpoint is rejected
  input:
    class: invalid
    concrete: checkpoint older than profile state
  action: resume
  oracle:
    kind: error_id
    assert: STALE_CHECKPOINT
  expected: no stale restore
  priority: P0
  links: AC-026 · A20
  fails_first: stale data restored

- id: T-394
  family: negative
  behavior/op: checkpoint failure is honest and bounded
  input:
    class: invalid
    concrete: write fails / state too large
  action: checkpoint save
  oracle:
    kind: error_id
    assert: CHECKPOINT_FAILED or STATE_WRITE_FAILED or STORAGE_TOO_LARGE
  expected: honest checkpoint failure
  priority: P1
  links: AC-026 · A10
  fails_first: silent partial state

- id: T-395
  family: negative
  behavior/op: IndexedDB export without support is named
  input:
    class: invalid
    concrete: engine without IDB export
  action: page_extract idb
  oracle:
    kind: error_id
    assert: IDB_EXPORT_UNSUPPORTED
  expected: explicit capability gap
  priority: P2
  links: AC-017 · A03
  fails_first: empty success
  deferred: S5

- id: T-404
  family: soak
  behavior/op: profile survives a 24h rebuild on the same db_path
  input:
    class: valid
    concrete: FakeClock +24h, build App twice
  action: rebuild
  oracle:
    kind: db_row
    assert: profile still listed; no persisted active; derived created
  expected: durable profile, process state gone
  priority: P0
  links: AC-023 · A20
  fails_first: profile lost or active persisted

- id: T-601
  family: negative
  behavior/op: archived profile cannot be silently re-ensured
  input:
    class: invalid
    concrete: archived name
  action: ensure(name)
  oracle:
    kind: error_id
    assert: PROFILE_ARCHIVED; no second created row
  expected: no silent recreate
  priority: P0
  links: AC-024 · B06
  fails_first: archive flips back to created

- id: T-602
  family: negative
  behavior/op: delete live requires audited force
  input:
    class: invalid
    concrete: live session; force false then true
  action: delete()
  oracle:
    kind: error_id
    assert: PROFILE_BUSY without force; AUDIT row with force
  expected: audited destructive path
  priority: P0
  links: AC-023 · A63
  fails_first: force delete unaudited

- id: T-603
  family: integration
  behavior/op: restart derives created/suspended from lifecycle
  input:
    class: valid
    concrete: rebuild App on same db
  action: list() after restart
  oracle:
    kind: json_body
    assert: created profile -> created; archived -> suspended; no active
  expected: derived status after restart
  priority: P0
  links: AC-023 · A20
  fails_first: active persisted in db

- id: T-604
  family: idempotency
  behavior/op: attach=true twice returns the same lease
  input:
    class: valid
    concrete: live session
  action: open(attach=true) twice
  oracle:
    kind: json_body
    assert: same session_id both times
  expected: idempotent attach
  priority: P1
  links: AC-021 · A14
  fails_first: second attach creates a session

- id: T-605
  family: contract
  behavior/op: click ready=load parity between docs and parser
  input:
    class: valid
    concrete: click wait_for="ready=load"
  action: parse_action
  oracle:
    kind: state
    assert: accepted; wait service receives ready=load
  expected: doc/parser parity
  priority: P2
  links: A21 · A34
  fails_first: documented value rejected

- id: T-606
  family: unit
  behavior/op: rotation changes key_id and preserves the DEK
  input:
    class: valid
    concrete: one wrapped DEK
  action: rotate()
  oracle:
    kind: state
    assert: key_id differs; unwrapped DEK identical
  expected: rewrap only
  priority: P1
  links: AC-025 · A19
  fails_first: data key regenerated

- id: T-607
  family: negative
  behavior/op: migration checksum drift fails closed
  input:
    class: invalid
    concrete: tamper schema_migrations checksum
  action: migrate()
  oracle:
    kind: error_id
    assert: DB_SCHEMA_UNSUPPORTED
  expected: drift detected
  priority: P0
  links: A20
  fails_first: drift ignored

- id: T-608
  family: negative
  behavior/op: wrapped DEK tamper is KEY_MISMATCH
  input:
    class: invalid
    concrete: flip wrapped byte
  action: unwrap_dek()
  oracle:
    kind: error_id
    assert: KEY_MISMATCH
  expected: tamper detected
  priority: P0
  links: AC-025 · A19
  fails_first: garbage DEK returned

- id: T-609
  family: unit
  behavior/op: AAD excludes key_id so rotation needs no payload rewrite
  input:
    class: valid
    concrete: aad(profile) with key_id k1/k2
  action: dek_aad
  oracle:
    kind: state
    assert: aad identical for both key_ids; contains profile_id
  expected: stable AAD
  priority: P1
  links: AC-025 · A19
  fails_first: AAD includes key_id

- id: T-610
  family: negative
  behavior/op: dialog value allowlist accept|dismiss pre-claim
  input:
    class: invalid
    concrete: dialog value="maybe"
  action: parse_action
  oracle:
    kind: error_id
    assert: TOOL_ACTION_INVALID before claim
  expected: allowlist
  priority: P0
  links: A41 · A34
  fails_first: adapter dismisses arbitrary mode

- id: T-611
  family: boundary
  behavior/op: dialog accepts exactly accept and dismiss
  input:
    class: valid
    concrete: value accept, dismiss
  action: parse_action
  oracle:
    kind: state
    assert: both accepted; no adapter claim yet
  expected: complete allowlist
  priority: P1
  links: A34
  fails_first: dismiss rejected

- id: T-612
  family: security
  behavior/op: collect re-checks auth before each next page
  input:
    class: invalid
    concrete: challenge raised after page 1
  action: page_collect
  oracle:
    kind: error_id
    assert: stop_reason auth_required; no page-2 extract
  expected: per-page gate
  priority: P0
  links: AC-027 · A41
  fails_first: page 2 extracted after challenge

- id: T-613
  family: unit
  behavior/op: err-variant requires a producer/return-site call
  input:
    class: invalid
    concrete: variant token without producer call
  action: err-variant-gate
  oracle:
    kind: state
    assert: FAIL when only ErrorCode.X is named; PASS with producer call
  expected: producer evidence
  priority: P1
  links: A10 · A22
  fails_first: token-only green

- id: T-614
  family: unit
  behavior/op: intent-lock checks oracle tokens in the test body
  input:
    class: invalid
    concrete: AC oracle token absent from body
  action: intent-lock-gate
  oracle:
    kind: state
    assert: FAIL on name-only oracle; PASS when the body asserts the token
  expected: oracle-token lock
  priority: P1
  links: A34 · A22
  fails_first: M3 test mapped by name only

- id: T-615
  family: unit
  behavior/op: coverage ratchet uses JSON precision
  input:
    class: boundary
    concrete: actual 95.29 vs baseline 95.30
  action: coverage-ratchet
  oracle:
    kind: state
    assert: FAIL at 95.29; PASS at 95.37 with same integer total rounding
  expected: no integer rounding
  priority: P2
  links: A25 · A22
  fails_first: rounded total hides a drop

- id: T-616
  family: unit
  behavior/op: reports freshness compares live counters
  input:
    class: invalid
    concrete: evidence says 99/40, live says 101/38
  action: reports-freshness
  oracle:
    kind: state
    assert: FAIL stale; PASS after regeneration
  expected: reports match live
  priority: P2
  links: A22 · A26
  fails_first: stale reports accepted

- id: T-617
  family: unit
  behavior/op: M3 lock is frozen and hash-recorded
  input:
    class: invalid
    concrete: M3 lock edited after freeze
  action: tdd-lock-gate
  oracle:
    kind: state
    assert: FAIL on hash mismatch; PASS with 77 entries
  expected: frozen M3 lock
  priority: P0
  links: A24 · A34
  fails_first: lock changed without ADR

- id: T-618
  family: contract
  behavior/op: toolset split keeps core=16 and exposes state=19 without a 20th tool
  input:
    class: valid
    concrete: PAGEHAND_TOOLSET=core then state
  action: page_capabilities / dispatch page_profile
  oracle:
    kind: json_body
    assert: core tools==16; state tools==19; disabled -> TOOL_DISABLED{group:state,hint}
  expected: one registry, two exposure profiles
  priority: P0
  links: AC-043 · A21 · A41
  fails_first: state tool executes under core or core count drifts

- id: T-619
  family: boundary
  behavior/op: profile list is paginated and bounded
  input:
    class: boundary
    concrete: limit=0, limit=201, limit=2 offset=2
  action: page_profile(list)
  oracle:
    kind: json_body
    assert: 0/201 -> TOOL_ACTION_INVALID; page has <=limit; total/has_more honest
  expected: bounded listing
  priority: P1
  links: A48 · A50 · A42
  fails_first: unbounded list or silent clamp

- id: T-620
  family: unit
  behavior/op: encrypted bundle round trip without master key or plaintext values
  input:
    class: valid
    concrete: profile state with cookie/localStorage values
  action: export_profile then import
  oracle:
    kind: fs
    assert: file 0600; blob lacks values/master; imported state equals source
  expected: portable encrypted bundle
  priority: P0
  links: AC-025 · A19 · A63
  fails_first: plaintext or master key in the bundle

- id: T-621
  family: negative
  behavior/op: bundle wrong pass, tamper, version and path escape are named with no write
  input:
    class: invalid
    concrete: wrong passphrase, magic/count/version tamper, ../escape.bin
  action: import/export
  oracle:
    kind: error_id
    assert: KEY_MISMATCH/STATE_CORRUPT/STATE_VERSION_UNSUPPORTED/POLICY_BLOCKED; target state unchanged
  expected: fail closed, no partial write
  priority: P0
  links: A10 · A19 · A41
  fails_first: wrong pass decrypts or partial state is written

- id: T-622
  family: unit
  behavior/op: bundle merge unions keys and replace is authoritative
  input:
    class: valid
    concrete: target cookie keep + bundle cookie sid
  action: import mode=merge|replace
  oracle:
    kind: db_row
    assert: merge -> {sid,keep}; replace -> {sid}
  expected: explicit merge semantics
  priority: P1
  links: A14 · A20
  fails_first: merge deletes target-only keys

- id: T-623
  family: security
  behavior/op: secret values never reach args/audit/trace/snapshot/disk and are zeroized
  input:
    class: invalid
    concrete: value never-persist-me; fill then expire/revoke
  action: page_secret add/fill/status/revoke
  oracle:
    kind: state
    assert: value absent from audit/trace/DB/results; handle map empty after use
  expected: memory-only single-use handles
  priority: P0
  links: AC-010 · A19 · A41
  fails_first: secret value appears in a sink or a handle is reusable

- id: T-624
  family: integration
  behavior/op: state tools honour live/persisted direction, carrier truth and budget
  input:
    class: invalid
    concrete: ephemeral IDB, persisted cookie/storage, tiny budget
  action: page_storage cookie_* / storage_* / idb_* / cache_* / state_prune
  oracle:
    kind: error_id
    assert: ephemeral -> IDB_EXPORT_UNSUPPORTED; sessionStorage persisted -> TOOL_ACTION_INVALID; budget -> STORAGE_TOO_LARGE{breakdown}
  expected: honest carrier and budget failures
  priority: P0
  links: AC-017 · A42 · A48
  fails_first: empty success for unsupported carriers or silent drop over budget

- id: T-625
  family: state_transition
  behavior/op: handoff request blocks and returns only a terminal completed|timeout|aborted|cancelled|failed
  input:
    class: valid
    concrete: captcha reason, wait=true
  action: page_handoff request
  oracle:
    kind: json_body
    assert: no waiting_human payload; act/read/extract -> SESSION_PAUSED; status/cancel allowed
  expected: one blocked call, terminal only
  priority: P0
  links: T-312 · HANDOFF-4/5 · A41
  fails_first: returns pending or the agent can act while paused

- id: T-626
  family: integration
  behavior/op: return verifies token, checkpoints atomically, snapshots/diffs/notes, resumes, resolves once
  input:
    class: valid
    concrete: human return while one request waits
  action: console return_control
  oracle:
    kind: json_body
    assert: completed; checkpoint_seq>=1; snapshot/diff/note; session active; exactly one future resolution
  expected: completed and resumed
  priority: P0
  links: T-313 · T-338 · HANDOFF-6.2 · A14
  fails_first: second resolution or pre-checkpoint snapshot

- id: T-627
  family: boundary
  behavior/op: timeout, abort and cancel resolve once and leave the session paused
  input:
    class: boundary
    concrete: fake clock beyond timeout; human abort; agent cancel
  action: page_handoff attach/cancel
  oracle:
    kind: error_id
    assert: HANDOFF_TIMEOUT/HANDOFF_ABORTED/HANDOFF_CANCELLED; state paused; late return rejected
  expected: no fake success, no auto-resume
  priority: P0
  links: T-314 · T-315 · HANDOFF-6.3 · A10
  fails_first: timeout resumes or a late return wins

- id: T-628
  family: state_transition
  behavior/op: client disconnect detaches; attach returns the stored result within result_ttl
  input:
    class: boundary
    concrete: cancelled waiter, then return; attach after TTL
  action: page_handoff attach
  oracle:
    kind: json_body
    assert: detached while console continues; completed on attach; HANDOFF_RESULT_EXPIRED after TTL; paused
  expected: result survives a client timeout
  priority: P0
  links: T-335 · T-336 · T-337 · HANDOFF-5.1 · A14
  fails_first: disconnect cancels the human or the result is lost

- id: T-629
  family: concurrency
  behavior/op: duplicate is busy/attaches; handoff pins the write lease; terminal state is recoverable
  input:
    class: concurrency
    concrete: second request; 20 min handoff + second writer; timeout then resume
  action: page_handoff request/attach; page_session resume
  oracle:
    kind: error_id
    assert: HANDOFF_BUSY{handoff_id,attachable}; attach joins; SESSION_LEASED{owner,expires_at}; force SESSION_BUSY; no stale BUSY
  expected: one console, one writer, recoverable pause
  priority: P0
  links: T-339 · T-387 · T-388 · HANDOFF-5.2/6.3 · A14
  fails_first: two consoles or a wedged session

- id: T-630
  family: access_control
  behavior/op: handoff/resume tokens are 256-bit, fragment-only, single-use and transport-scoped
  input:
    class: malicious
    concrete: wrong token, token reuse, page fake button, remote without TLS
  action: page_handoff request/attach; console authorize
  oracle:
    kind: error_id
    assert: HANDOFF_TOKEN_INVALID; HANDOFF_DENIED; token in URL fragment; resume token console-only; no public bind
  expected: page DOM cannot resolve; token required (pixels -> M7)
  priority: P0
  links: T-316 · T-317 · T-318 · HANDOFF-8 · A19/A40
  fails_first: reusable token, query token or a page overlay resolves

- id: T-631
  family: security
  behavior/op: egress allows http/https only and denies loopback/private/link-local/ULA/metadata
  input:
    class: malicious
    concrete: file/x, localhost, 10/8, 169.254.169.254, fd00:ec2::254, userinfo, rebinding
  action: page_nav goto; page_act navigate; page_extract action; page_invoke link
  oracle:
    kind: error_id
    assert: POLICY_BLOCKED; no dispatch; all resolved addresses checked; explicit audited allow_private only
  expected: SSRF-safe outbound boundary
  priority: P0
  links: T-393 · T-388 · THREAT-4.18 · A18
  fails_first: metadata or a private target is reached

- id: T-632
  family: security
  behavior/op: OAuth/SAML URL values are redacted; idempotency stores hash/status; auth epoch rejects stale/reused blobs
  input:
    class: malicious
    concrete: code/state/SAMLResponse/access_token; password payload; pre-rotation checkpoint and reuse
  action: observe/trace/events/errors; invoke; recover/clone
  oracle:
    kind: error_id
    assert: no secret in sinks; AUTH_STALE then AUTH_CONFLICT; dispatch row has key/digest/status only
  expected: no leak and no silent credential reuse
  priority: P0
  links: T-394 · T-395 · T-132 · T-390 · A19/A41
  fails_first: a code in logs or a stale refresh token reused

```

## Error ownership (no enum-only)

Every new `ErrorCode` is either produced by a symbol in this slice (and asserted by a
test above) or explicitly mapped to a later slice in `design/M3-ERROR-OWNERSHIP.yaml`.
`err-variant-gate` fails a variant that has neither a producer test nor a mapping.

## Test mapping (machine-readable)

Only implemented M3-S1 tests are mapped here. Entries absent from this block MUST carry
`deferred:` in the lock above; `test-matrix-gate` enforces both directions.

```yaml
test_map:
  tests/unit/test_m3_profiles.py:
    test_t123_profile_ensure_is_idempotent_by_name:
    - T-123
    test_t124_archive_twice_is_profile_archived:
    - T-124
    test_t125_delete_live_requires_force_and_is_audited:
    - T-125
    test_t126_status_is_derived_from_live_session:
    - T-126
    test_t210_open_by_profile_name:
    - T-210
    test_t211_open_by_profile_id:
    - T-211
    test_t212_unknown_profile_is_profile_not_found:
    - T-212
    test_t213_profile_busy_carries_session_and_attachable:
    - T-213
    test_t214_attach_true_returns_the_live_session:
    - T-214
    test_t215_refused_attach_opens_no_page:
    - T-215
    test_t216_two_profiles_are_isolated:
    - T-216
    test_t217_close_releases_the_profile:
    - T-217
    test_t218_session_tool_envelope_stays_sixteen:
    - T-218
    test_t334_archive_reentry_is_blocked:
    - T-334
    test_t335_deleted_profile_cannot_open:
    - T-335
    test_t336_delete_archived_is_allowed:
    - T-336
    test_t386_to_t395_new_errors_have_producers_or_slice_mapping:
    - T-386
    - T-387
    - T-388
    - T-389
    - T-390
    - T-391
    - T-392
    - T-393
    - T-394
    - T-395
    test_t601_archived_name_cannot_be_reensured:
    - T-601
    test_t602_force_delete_is_audited:
    - T-602
    test_t604_attach_is_idempotent:
    - T-604
    test_t605_click_ready_target_is_accepted:
    - T-605
    test_t610_dialog_rejects_unknown_value_preclaim:
    - T-610
    test_t611_dialog_accepts_exactly_two_values:
    - T-611
    test_t612_collect_rechecks_auth_per_page:
    - T-612
    test_profile_key_is_wrapped_when_keys_are_wired:
    - T-339
  tests/unit/test_m3_keys.py:
    test_t300_aes_gcm_round_trip:
    - T-300
    test_t301_tampered_ciphertext_is_key_mismatch:
    - T-301
    test_t302_nonce_is_unique_per_seal:
    - T-302
    test_t303_scrypt_master_is_salted_and_deterministic:
    - T-303
    test_t304_hkdf_domain_separation:
    - T-304
    test_t305_no_backend_fails_closed:
    - T-305
    test_t306_env_backend_requires_dev_flag_and_panics_in_prod:
    - T-306
    test_t307_keyring_request_without_backend_is_named:
    - T-307
    test_t308_dek_aad_binds_profile:
    - T-308
    test_t309_rotate_rewraps_only_the_dek:
    - T-309
    test_t339_ensure_dek_is_one_row_per_profile:
    - T-339
    test_t606_rotation_changes_key_id_not_dek:
    - T-606
    test_t608_wrapped_dek_tamper_is_key_mismatch:
    - T-608
    test_t609_aad_excludes_key_id:
    - T-609
    test_encrypted_file_backend_creates_private_key_and_survives_restart:
    - T-305
    - T-306
    test_encrypted_file_without_env_is_unavailable:
    - T-305
    test_keyring_backend_available_and_wraps:
    - T-307
    test_auto_chain_uses_file_before_dev_env:
    - T-305
  tests/unit/test_m3_checkpoint_lock.py:
    test_t393_stale_checkpoint_is_rejected:
    - T-393
    test_t394_checkpoint_failure_is_honest:
    - T-394
  tests/integration/test_m3_profile_sqlite.py:
    test_t312_pragmas_are_durable:
    - T-312
    test_t313_migration_creates_five_tables:
    - T-313
    test_t314_db_modes_are_private:
    - T-314
    test_t315_migrate_is_idempotent:
    - T-315
    test_t316_newer_user_version_is_unsupported:
    - T-316
    test_t317_orphan_profile_key_is_rejected:
    - T-317
    test_t318_concurrent_ensure_has_one_winner:
    - T-318
    - T-331
    test_t319_no_ddl_in_app:
    - T-319
    test_t329_ensure_creates_created_lifecycle:
    - T-329
    test_t330_sqlite_ensure_is_idempotent:
    - T-330
    test_t332_list_hides_deleted_keeps_archived:
    - T-332
    test_t333_unknown_profile_is_named:
    - T-333
    test_t337_profile_state_is_ciphertext_only:
    - T-337
    test_t338_session_manifest_is_profile_owned:
    - T-338
    test_t404_profile_survives_24h_rebuild:
    - T-404
    test_t603_restart_derives_status_from_lifecycle:
    - T-603
    test_t607_migration_checksum_drift_fails_closed:
    - T-607
  tests/unit/test_m3_checker.py:
    test_t613_err_variant_requires_a_producer_call:
    - T-613
    test_t614_intent_lock_requires_oracle_tokens:
    - T-614
    test_t615_ratchet_uses_json_precision:
    - T-615
    test_t616_reports_freshness_compares_live_counters:
    - T-616
    test_t617_m3_lock_hash_is_frozen:
    - T-617
  tests/unit/test_m3_tools.py:
    test_toolset_split_counts_and_group_partition:
    - T-618
    test_core_disables_state_tools_with_group_and_hint:
    - T-218
    - T-618
    test_state_toolset_exposes_exactly_three_extra_tools:
    - T-618
    test_profile_ensure_is_idempotent_and_status_derived:
    - T-123
    - T-126
    - T-329
    test_profile_list_is_bounded_and_paginated:
    - T-332
    - T-619
    test_profile_get_unknown_is_named:
    - T-333
    test_profile_archive_and_live_delete_rules:
    - T-124
    - T-125
    - T-334
    - T-602
    test_profile_list_hides_deleted_keeps_archived:
    - T-332
    test_profile_rotate_key_rewraps_without_plaintext:
    - T-309
    - T-606
  tests/unit/test_m3_secrets.py:
    test_fill_is_origin_bound_and_single_use:
    - T-392
    test_origin_mismatch_never_fills_and_is_audited_without_value:
    - T-391
    test_ttl_cap_expiry_and_zeroize:
    - T-392
    - T-623
    test_field_binding_and_unknown_handle:
    - T-392
    test_revoke_zeroizes_and_removes:
    - T-392
    test_value_never_in_state_trace_audit_or_disk:
    - T-623
    test_add_rejects_missing_origins_and_bad_source:
    - T-392
  tests/unit/test_m3_export.py:
    test_profile_bundle_round_trip_without_master_or_plaintext:
    - T-620
    test_manifest_is_value_free_and_readable_without_passphrase:
    - T-620
    test_bundle_errors_are_named_and_no_partial_write:
    - T-621
    test_merge_keeps_target_keys_and_replace_drops_them:
    - T-622
    test_explicit_idb_export_on_ephemeral_is_named:
    - T-624
    test_bundle_path_escape_is_policy_blocked:
    - T-621
    test_import_mode_and_cleanup_on_failure:
    - T-621
    test_export_include_subset_and_checkpoint_payload_variants:
    - T-620
  tests/integration/test_m3_state_tools.py:
    test_cookie_round_trip_live:
    - T-624
    test_local_and_session_storage_live:
    - T-624
    test_persisted_storage_requires_origin_when_multiple:
    - T-624
    test_ephemeral_idb_and_cache_are_named_unsupported:
    - T-624
    test_persistent_idb_and_cache_round_trip:
    - T-624
    test_state_export_import_and_prune_through_storage:
    - T-620
    - T-624
    test_budget_breach_carries_breakdown:
    - T-624
    test_t389_stale_auth_stops_before_the_next_click:
    - T-389
    - T-612
  tests/integration/test_m3_profile_tools.py:
    test_t123_clone_copies_state_into_an_independent_profile:
    - T-123
    - T-331
    test_clone_conflict_and_live_checkpoint_gate:
    - T-123
    - T-126
    test_archived_profile_is_not_cloneable:
    - T-124
    test_profile_import_rejects_a_state_bundle:
    - T-620
  tests/contract/test_m3_toolset.py:
    test_core_is_sixteen_and_state_adds_exactly_three:
    - T-618
    test_openapi_and_docs_agree_with_the_registry:
    - T-218
    - T-618
    test_toolset_filter_is_closed_and_hinted:
    - T-618
    test_server_registers_only_the_enabled_profile:
    - T-218
    test_every_registered_state_tool_invokes_through_the_server:
    - T-218
    - T-618
    test_spec_parity_gate_passes_on_the_live_contract:
    - T-218
  tests/unit/test_m3_handoff.py:
    test_t312_request_blocks_and_returns_only_a_terminal_result:
    - T-625
    - T-626
    test_t314_timeout_resolves_once_and_stays_paused:
    - T-627
    test_t315_abort_and_cancel_are_terminal_and_paused:
    - T-627
    test_t335_disconnect_detaches_and_attach_returns_stored_result:
    - T-628
    test_t337_attach_after_result_ttl_is_expired_and_paused:
    - T-628
    test_t338_return_and_timeout_race_resolves_exactly_once:
    - T-626
    - T-627
    test_t339_duplicate_is_busy_or_attaches_to_the_same_id:
    - T-629
    test_t387_handoff_pins_the_write_lease:
    - T-629
    test_t388_terminal_handoff_is_recoverable:
    - T-629
    test_t317_tokens_are_single_use_fragment_bound_and_console_only:
    - T-630
    test_t316_page_dom_cannot_resolve_a_handoff:
    - T-630
    test_t318_remote_transport_requires_tls_and_allowlist:
    - T-630
    test_t319_note_content_is_not_audited:
    - T-630
    test_handoff_checkpoint_failure_is_handoff_failed_and_paused:
    - T-626
    test_full_autonomy_refuses_handoff_without_blocking:
    - T-625
  tests/unit/test_m3_egress.py:
    test_t393_scheme_userinfo_private_and_metadata_are_blocked:
    - T-631
    test_t393_all_resolved_addresses_are_checked_for_rebinding:
    - T-631
    test_t393_public_host_and_literal_are_allowed:
    - T-631
    test_t393_unresolved_host_fails_closed:
    - T-631
    test_t393_allow_private_is_explicit_and_audited:
    - T-631
    test_t393_private_opt_in_is_not_a_tool_argument:
    - T-631
    test_t388_nav_action_and_extract_action_use_the_same_guard:
    - T-631
    test_t388_link_invoke_checks_the_target_before_click:
    - T-631
  tests/unit/test_m3_redaction.py:
    test_t394_url_redaction_masks_oauth_and_saml_values:
    - T-632
    test_t394_fragment_tokens_are_redacted_too:
    - T-632
    test_t394_userinfo_is_removed:
    - T-632
    test_t394_trace_and_navigation_payload_are_clean:
    - T-632
    test_t394_event_navigation_is_redacted:
    - T-632
    test_t395_idempotency_store_keeps_a_keyed_hash_and_status_only:
    - T-632
    test_t132_secret_fill_never_reaches_audit_trace_or_disk:
    - T-632
    test_t394_observe_and_session_urls_are_redacted:
    - T-632
  tests/unit/test_m3_auth_rotation.py:
    test_t390_pre_rotation_checkpoint_is_auth_stale_then_conflict:
    - T-632
    test_t390_clone_pre_rotation_is_stale_and_rotated_clone_conflicts:
    - T-632
    test_t390_rotated_checkpoint_carries_the_new_epoch:
    - T-632
    test_t390_rotate_auth_is_refused_on_archived_profile:
    - T-632
    test_rotate_auth_is_refused_while_a_session_is_live:
    - T-632
    test_rotation_across_restart_never_reinstates_a_revoked_cookie:
    - T-632
  tests/unit/test_m3_fix3_redaction.py:
    test_redact_owner_covers_href_action_and_shared_tokens:
    - T-632
    test_read_modes_never_expose_a_token:
    - T-632
    test_act_invoke_nav_envelopes_never_expose_a_token:
    - T-632
  tests/unit/test_m3_fix3_state.py:
    test_profile_scoped_write_is_refused_while_live_unless_allowed:
    - T-632
    test_one_seq_allocator_is_monotonic_and_never_loses_a_cookie:
    - T-632
    test_expire_due_skips_a_busy_session:
    - T-632
    test_unknown_arguments_are_rejected:
    - T-632
    test_config_guard_central_owner_panics_in_protected_envs:
    - T-632
    test_otp_extract_is_masked_and_the_artifact_never_contains_it:
    - T-632
    test_ephemeral_localstorage_is_restored_on_the_first_goto:
    - T-632
    test_reload_state_applies_a_newer_disk_checkpoint_once:
    - T-632
    test_reload_state_refuses_missing_and_pre_rotation_blobs:
    - T-632
    test_reload_state_without_a_state_backend_is_named:
    - T-632
    test_storage_scope_branches_are_explicit:
    - T-632
    test_checkpoint_refuses_a_session_whose_epoch_lags_the_profile:
    - T-632
    test_expire_due_rechecks_busy_after_the_checkpoint:
    - T-632
  tests/integration/test_m3_handoff_flow.py:
    test_t312_to_t313_pause_blocks_then_return_resumes:
    - T-625
    - T-626
    test_t314_timeout_is_recoverable_without_stale_busy:
    - T-627
    - T-629
    test_t335_to_t337_detach_attach_and_result_expiry:
    - T-628
    test_t388_pause_alias_and_close_are_allowed_while_paused:
    - T-629
    test_t319_note_never_reaches_audit_or_sqlite:
    - T-630
  tests/integration/test_m3_dispatch_sqlite.py:
    test_committed_claim_survives_restart_and_replays_without_second_post:
    - T-632
    test_released_tombstone_survives_restart_and_reconciles_not_applied:
    - T-632
    test_t395_dispatch_table_stores_no_payload_values:
    - T-632
    test_claimed_rows_expire_but_committed_rows_stay:
    - T-632
```


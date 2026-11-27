# ADR 0056 — Live profiles cannot rotate auth; one checkpoint seq allocator

## CONTEXT

A Verifier found two profile-state defects. (1) `rotate_auth` advanced the epoch
while a live session still held pre-rotation cookies, so the next checkpoint
stamped revoked credentials with the new epoch and a restart could reinstate
them. (2) Profile-scoped `page_storage` writes and live session checkpoints
allocated `seq` independently: a profile write could move the sequence backwards
(`3 → 1`) and a later live-authoritative merge could drop the persisted cookie.

## OPTIONS

1. Refuse rotation while a session is registered, require `allow_persisted` for
   profile-scoped writes while live, and allocate `max(stored, session) + 1`
   (chosen).
2. Allow rotation and force-close the session implicitly, keeping the old
   sequence writers — rejected: an irreversible close hidden inside a credential
   operation and the writers still race.
3. Add a third process-wide sequence service and let both writers reserve gaps —
   rejected: YAGNI and harder to prove; the stored checkpoint is already the
   profile-scoped source of truth.

## CHOICE

`rotate_auth` refuses with `PROFILE_BUSY{recoverable, hint}` while a session is
registered; a live session also refuses a newer epoch at checkpoint time.
Persisted profile access while live requires `allow_persisted=true`, and every
writer allocates one profile seq `max(stored_seq, session_seq) + 1`.

## REASON

Revoked credentials must never look current after a restart. Making the refusal
explicit preserves the operator's control over the irreversible part (closing
the browser context) and keeps one owner for sequence monotonicity.

## TRADE-OFF

An operator must close or pause a session before rotating credentials; a
profile-scoped storage call while live needs an explicit flag or a session id.
Both are visible contract changes documented in STATE/OpenAPI.

## REVISIT-IF

The provider gains a reauthentication callback that can atomically refresh the
live context before the epoch advance, or sessions become multi-writer by
design (then the allocator must move into the durable store transaction).

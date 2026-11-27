# ADR 0052 — Process-keyed dispatch digest and opaque secret-fill handles

**Status:** accepted · **Date:** 2026-11-09 · **Scope:** `DispatchLedger`,
`page_act`/`page_invoke` claims, `page_secret` fill.

## CONTEXT

The dispatch row persisted a bare `sha256(json(payload))`. For a six-digit OTP a
reader of `pagehand.db` can enumerate one million candidates offline and match
the stored digest. `page_secret` fed the resolved clear-text value into the same
payload, so the digest was a durable brute-force oracle even though the value
itself was never stored.

## OPTIONS

1. **Keep SHA-256 and add a short salt per profile.** Rejected: the salt must be
   stored beside the digest, so it does not raise the attacker's cost.
2. **Persist the HMAC key in SQLite next to the digest.** Rejected: one database
   read recovers both the key and the oracle.
3. **Hash a random nonce per claim and store it.** Rejected: equality is needed
   to detect an identical in-flight batch and to replay a committed key.
4. **Keyed HMAC-SHA256 with a process-only key, a key id in the digest, and an
   opaque handle for secret fills.** Chosen: short values are not enumerable
   without the process key, while in-process replay conflict detection stays
   exact. A secret fill digests only its opaque single-use handle, so the OTP
   never enters the digest input at all.

## CHOICE

- `domain.dispatch.keyed_digest` owns canonical JSON + HMAC; the 64-char digest
  is `key_id(16 hex) + mac(48 hex)`.
- `application.dispatch` generates the 32-byte key and 8-byte key id once per
  process with `secrets`; neither is persisted.
- `DispatchLedger._replay` compares a stored digest only when its key id matches
  the current process. A keyed digest from a previous process is unverifiable:
  a committed row replays as `EXISTING`, an active row as `IN_FLIGHT`; it never
  raises a false `IDEMPOTENCY_CONFLICT`.
- Raw non-keyed digests (operator/test claims) keep exact comparison.
- `claim_batch(opaque=handle)` hashes `{"opaque": handle}` for secret fills;
  `SecretService.fill` passes the handle and never the value.

## REASON

One owner for the digest, one process-only key, and no persisted material that
lets an offline attacker map a six-digit OTP to a row. Cross-restart replay
still cannot duplicate a POST because the row state is authoritative.

## TRADE-OFF

After a restart the service can no longer prove that the same idempotency key
carried identical values; it conservatively returns the stored outcome for a
committed row and treats an active row as in flight. A deliberately reused key
with different values across a restart is not reported as a conflict. This is
the price of never persisting a key that would restore the oracle.

## REVISIT-IF

A durable idempotency guarantee across restarts becomes a hard requirement; then
store an opaque per-claim handle with the row (not a hash of the values) and
compare handles instead of digests.

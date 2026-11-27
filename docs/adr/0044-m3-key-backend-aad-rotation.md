# ADR 0044 — Key backend chain, AAD and rewrap-only rotation

**Status:** accepted · **Date:** 2026-11-08 · **Scope:** M3-S1 key backend + AEAD.

## CONTEXT

Profiles need at-rest encryption without forcing an OS keyring on headless machines. The
backend must fail closed when no key material exists, and rotation must not require
re-encrypting every profile payload. The AAD binds a ciphertext to a profile; if it includes
the wrapping key id, rotation invalidates old payloads unless they are rewritten.

## OPTIONS

1. **Plaintext env key everywhere.** Rejected: production would depend on a readable secret
   and there is no fallback distinction between dev and prod; it violates A19/A46.
2. **Keyring only.** Rejected: headless/CI machines have no backend; profile creation would
   fail even though a sealed local key file is acceptable. It also makes tests depend on the
   host keyring.
3. **Ordered chain keyring → encrypted file (env-wrapped master) → dev env, with AES-GCM
   wrapping and profile-bound AAD excluding key_id.** Chosen: works with or without an OS
   keyring, never falls back to plaintext, and rotation is a DEK rewrap.

## CHOICE

- `KeyringBackend` probes `keyring.get_password("pagehand","master")`; a missing/erroring
  backend is a normal chain outcome, and an explicit keyring request returns
  `KEYRING_UNAVAILABLE`.
- `EncryptedFileBackend` seals a random 32-byte master under an HKDF key from
  `PAGEHAND_MASTER_KEY`; the key file is `0600` in a `0700` directory.
- `EnvBackend` is development-only: it requires `PAGEHAND_DEV_KEYS` and raises
  `CONFIG_INVALID` in `production`/`staging`.
- Exhausting the chain raises `KEY_BACKEND_UNAVAILABLE` with per-backend reasons. There is no
  plaintext fallback.
- `KeyService.ensure_dek` persists one wrapped DEK per profile; `rotate` unwraps and rewraps
  the same DEK. `dek_aad(profile_id)` excludes `key_id`.

## REASON

The chain keeps the secure option first and makes every degradation observable. Rewrap-only
rotation keeps payload encryption stable and avoids a migration-sized rewrite on key change.

## TRADE-OFF

Scrypt/HKDF setup costs a few milliseconds per backend open; keyring behavior varies by OS
and is therefore probed rather than assumed. A compromised `PAGEHAND_MASTER_KEY` still
compromises the sealed file; that is why the dev env path is forbidden in production.

## REVISIT-IF

Revisit if a KMS/HSM is available, if multiple wrapping keys must be active simultaneously
(dual-read), or if profile state grows large enough that rotation must re-encrypt in batches.

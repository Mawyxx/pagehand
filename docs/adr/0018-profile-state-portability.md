# ADR 0018 — Profile state portability: key backends, persistent context, export

## CONTEXT
Keyring-only fails on headless/CI/Docker. `storage_state` lacks IndexedDB/CacheStorage, so
modern SPAs lose auth. Profiles need backup/migration between machines.

## OPTIONS
1. **Keyring + storage_state only.** Rejected: headless broken, IDB lost, no portability.
2. **Plaintext `user_data_dir` by default.** Rejected: secrets on disk unencrypted.
3. **Pluggable key backend + optional persistent context + encrypted portable bundle
   (chosen).**

## CHOICE
- Backends: `keyring` (desktop), `encrypted_file` (master key env/0600), `kms` future,
  `env` dev only; no plaintext fallback.
- `context_mode=ephemeral` (storage_state) or `persistent` (`user_data_dir`, `0700`,
  explicit warning); one mode per profile.
- `profile_export/import` encrypted bundle with passphrase; never includes the master key.
- `profile_archive` + TTL; `profile_rotate_key`.
- State budget with compression and per-origin breakdown; `state_prune`.

## REASON
Encrypted file backend makes CI viable; persistent context makes IDB/service-worker apps
work; portable bundles make profiles first-class artifacts instead of machine-local traps.

## TRADE-OFF
Persistent context is plaintext on disk (documented); encrypted file needs key management;
portable bundles require a passphrase and re-encryption on import.

## REVISIT-IF
A KMS-backed envelope is available; add the adapter without changing profile contracts.

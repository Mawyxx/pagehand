# ADR 0054 — Rotation-quarantined state and element-scoped secret fields

**Status:** accepted · **Date:** 2026-11-09 · **Scope:** `StateService`,
`StorageService`, `SecretService`.

## CONTEXT

`rotate_auth` increments the profile epoch, but a subsequent open and checkpoint
loaded the old blob (epoch `n-1`), merged it with live state and wrote it under
epoch `n`. Recovery then accepted revoked cookies/credentials as fresh. Secret
field binding compared the caller's `field` string with the allowlist, so a
caller could claim a permitted field name while filling a different element.

## OPTIONS

1. **Delete the vault row on rotation.** Rejected: the existing recover contract
   must still say `AUTH_STALE`/`AUTH_CONFLICT` for the pre-rotation blob, and
   open must keep the old checkpoint sequence.
2. **Refuse every recover until an explicit reauth action.** Rejected: the
   existing rotated-checkpoint contract expects a post-rotation checkpoint to be
   recoverable, and no reauth action exists.
3. **Trust the caller's field name when it matches the allowlist.** Rejected:
   the page owns element identity; a caller assertion is not proof.
4. **Quarantine stale blobs at every disk→live merge and resolve the element
   before checking the field binding.** Chosen.

## CHOICE

- `StateService.load_trusted_checkpoint` returns a blob only when its
  `auth_epoch` equals the profile epoch.
- `StateService.checkpoint` merges disk state only through that trusted load; a
  stale blob contributes no cookies/origins/IDB/cache to the new checkpoint.
  The sequence still comes from the live session (seeded from the old blob).
- `StateService.prune` refuses a stale blob with `AUTH_STALE{reauth_required}`.
- `StorageService._loaded` uses the trusted load, so profile-scoped cookie
  writes after rotation start from empty state instead of copying revoked
  cookies forward.
- `ProfilesService.rotate_auth` asks the state owner whether a checkpoint exists
  before rotating. If it does, `AuthEpochGuard.untrust` marks the profile:
  `CheckpointService.recover` then raises `AUTH_STALE{reauth_required}` (and
  `AUTH_CONFLICT` on a repeated request) even after an open+checkpoint writes a
  new-epoch blob. A rotation over no existing vault state stays recoverable.
- `SecretService.fill` resolves the target element, uses
  `bindings.field_name or attributes.name` as the identity, rejects a caller
  `field` that differs, and checks the allowlist against the resolved identity.

## REASON

The epoch boundary is applied where the disk→live decision is made, not at the
writer that re-stamps it. One element identity owner closes name spoofing.

## TRADE-OFF

`state_prune` and profile-scoped reads are unavailable until a post-rotation
checkpoint exists; a profile that had a checkpoint before rotation stays
refused for recovery until an explicit reauth path exists. A pre-rotation blob
remains on disk (quarantined) until the next write, so disk retention of old
ciphertext is unchanged.

## REVISIT-IF

A first-class `reauth` event is added; it can clear quarantine explicitly and
allow in-place prune.

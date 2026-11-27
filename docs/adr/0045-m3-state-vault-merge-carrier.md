# ADR 0045 — Encrypted state vault, live-wins merge and carrier truth

**Status:** accepted · **Date:** 2026-11-08 · **Scope:** M3-S2 state capture/restore.

## CONTEXT

A profile must survive a process restart with its auth state intact. Playwright
`storage_state` carries cookies and localStorage, but not sessionStorage, IndexedDB or
CacheStorage. Storing any of it as readable JSON in SQLite would make encryption an easy
step to skip, and an implicit disk-to-live restore would silently overwrite fresher live
state. The merge rule and the carrier claim therefore need one owner each.

## OPTIONS

1. **Store state as plaintext JSON in `profile_state`.** Rejected: a readable auth token in
   the database violates the no-plaintext invariant and cannot be repaired by a later
   migration without rotating every credential.
2. **Persist the whole `storage_state` and claim IDB/cache portability.** Rejected:
   `storage_state` does not contain IndexedDB or CacheStorage; claiming it would be a false
   capability and would drop SPA state without a named error.
3. **Compress and seal a versioned envelope, keep ciphertext-only columns, and report the
   carrier honestly (`persistent|unsupported`).** Chosen: reuses the S1 AES-256-GCM
   `KeyService`/AAD, keeps sessionStorage live-only, and lets the merge owner stay pure.

## CHOICE

- `domain/state.py` is the single owner of bounds, payload shape and merge. It is pure: no
  clock, I/O or environment.
- `PlaywrightStateCapture` reads `storage_state`, adds sessionStorage for the current origin
  (live-only), and reads IDB/cache names only when the carrier is `persistent`.
- The checkpoint envelope `{checkpoint:{seq,at_ms,last_url,tabs,consistent,version},
  state:{cookies,origins,idb,caches,...}}` is JSON → zlib (`PHZ1`) → AES-256-GCM with
  `state_aad(profile_id)` → `profile_state`. SessionStorage is never encoded.
- Merge is live-authoritative: cookies are keyed by `(name, domain, path)`, live wins and a
  live-absent cookie is a deletion; a positive expiry is the later of the two. A localStorage
  origin captured live is authoritative for that origin, so live-absent keys are deletions;
  disk-only origins are kept. Disk → live happens only through explicit recover/reload.
- Budget is measured on the compressed bytes. A breach is `STORAGE_TOO_LARGE` with a
  breakdown; pruning is an explicit call, never an implicit drop.
- A vault tamper, AAD mismatch or unsupported payload version fails closed with
  `STATE_CORRUPT`/`STATE_VERSION_UNSUPPORTED`; the previous row is kept.

## REASON

One owner for merge prevents the SQLite and Playwright paths from disagreeing, and
ciphertext-only columns make plaintext storage structurally impossible rather than a
review item. Honest carrier reporting is the only claim Playwright can support.

## TRADE-OFF

zlib+AEAD adds a few milliseconds and stores a versioned envelope instead of queryable
columns; URL/tab metadata is therefore not queryable without decrypting. A live snapshot is
treated as complete, so a partially captured origin would be a deletion — acceptable because
`storage_state` is read from the whole context, not a page slice.

## REVISIT-IF

Revisit if Playwright exposes a context-level IndexedDB export, if state grows beyond the
64 MB cap, if multi-process writers appear (a DB-level seq column would then be required),
or if S3 adds an encrypted export/import bundle format.

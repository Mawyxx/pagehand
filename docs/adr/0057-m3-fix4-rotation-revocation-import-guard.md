# ADR 0057 — Rotation revokes the persistent home, imports honour the live guard

## CONTEXT

A Verifier found three boundary defects left by M3-FIX3.

1. `rotate_auth` advanced `auth_epoch` but left the profile's persistent
   `user_data_dir` (`ProfileHome`) untouched. A Playwright persistent context stores
   cookies on disk, so a restart reopened the same directory, the cookie survived, and
   the next checkpoint stamped it with the new epoch — the rotation was cosmetic.
2. Both bundle import routes persisted state without checking whether the target profile
   was live: `page_storage(state_import)` returned before `storage.target()` and
   `page_profile(import)` never consulted the session registry. A live-authoritative
   merge could then drop or race the import. Import also allocated `stored + 1`
   instead of the profile's single `max(stored, session) + 1` allocator.
3. A fresh real browser starts at `about:blank`, whose origin is opaque. Reading
   `sessionStorage` (and IDB/caches) throws `SecurityError`, which the adapter mapped to
   `INTERNAL_ERROR`; `App.close()` re-raised it after cleanup.

## OPTIONS

1. **Refuse a live rotate; wipe the home before the epoch moves; guard imports inside the
   bundle owner; treat opaque origins as a named no-op storage result** (chosen).
2. Require `delete` + `reauthenticate` instead of an in-place wipe — rejected: it loses
   the profile id, keys and history and makes rotation a multi-step operator ritual.
3. Let `rotate_auth` close the browser context implicitly — rejected: hides an
   irreversible side effect inside a credential call and still races a resumed session.
4. Guard only the two route handlers — rejected: a third import entry point would repeat
   the omission; the bundle service is the single target owner.
5. Catch `SecurityError` generically and mark the checkpoint inconsistent — rejected:
   it would hide genuine adapter faults and make every blank-page close noisy.

## CHOICE

`rotate_auth` keeps the live-session refusal, then deletes `ProfileHome` (when present)
**before** saving the new epoch; a failed wipe aborts with `STATE_WRITE_FAILED` and the
epoch is unchanged. `BundleService.import_bundle` enforces `PROFILE_BUSY` for a live
target unless `allow_persisted=true`, and allocates `max(stored, session) + 1`.
`PlaywrightStateCapture` detects opaque origins from `page.url` and reports empty session
storage plus `carrier=unsupported` instead of touching storage. The T-215/T-226 fixtures now
use a non-opaque URL: an `about:blank` page cannot carry IDB or sessionStorage, so the old
fixture asserted an impossible browser state (no assertion was weakened).

## REASON

Revocation must be observable after a restart, not just in the epoch column. Putting the
import guard in the bundle service keeps one application point for every route. An opaque
page genuinely has no storage area, so a named no-op is the honest state; it also keeps
`App.close()` from converting a normal blank page into a shutdown failure.

## TRADE-OFF

Rotation becomes destructive for persisted IndexedDB/cache state (the operator loses
persistent context data and must log in again). The wipe is not atomic: a partial delete
followed by an error leaves a partially cleared directory, but the epoch is not advanced
and the checkpoint can rebuild cookies/localStorage. Imports against a live profile now
need an explicit flag. A blank page reports `carrier=unsupported` even in persistent mode
until it navigates.

## REVISIT-IF

The provider offers an atomic reauthentication callback that refreshes a live context
before the epoch advance, or persistent context data becomes independently revocable
(e.g. a browser API to delete only credentials), then the whole-home wipe can narrow to
credential stores.

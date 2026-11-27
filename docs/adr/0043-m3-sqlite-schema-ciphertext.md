# ADR 0043 — SQLite schema is versioned and ciphertext-only

**Status:** accepted · **Date:** 2026-11-08 · **Scope:** M3-S1 profiles/keys/store.

## CONTEXT

M2 kept every store in process memory. M3 needs durable profiles, wrapped keys and later
profile state/session manifests. The choices that matter are the schema shape, where DDL
lives, and whether profile state can be stored as readable text.

A second question is what a profile row is allowed to persist. Persisting `active` would
survive a crash and claim a session that no longer exists; storing state as plaintext JSON
would make encryption a later, easy-to-skip step.

## OPTIONS

1. **One JSON document per profile in a file.** Rejected: no unique-name race protection, no
   FK integrity, and deletion/rotation would require a second hand-written transaction owner.
2. **ORM with `metadata.create_all()` at startup.** Rejected: DDL in application code is the
   exact failure A20 blocks; it also makes schema drift and downgrade detection invisible.
3. **stdlib `sqlite3` with numbered SQL migrations and ciphertext-only state columns.**
   Chosen: the schema is inspectable, DDL has one path, `schema_migrations` records
   checksums, and `user_version` refuses a newer database.

## CHOICE

- Migration `001_profiles.sql` creates `schema_migrations`, `profiles`, `profile_keys`,
  `profile_state`, `session_manifests` and FK indexes.
- `profiles` stores `lifecycle` only (`created|archived|deleted`); `status` is derived from
  the session registry and is never a column.
- `profile_state` has `version`, `nonce`, `ciphertext`, `aad`, `updated_ms` — no plaintext
  column exists. `session_manifests.manifest` is an opaque blob.
- Connection pragmas: `journal_mode=WAL`, `synchronous=FULL`, `foreign_keys=ON`,
  `busy_timeout`, file `0600`, directory `0700`.
- Names are unique; `ensure` is `INSERT OR IGNORE` + read, so a race yields one row.

## REASON

The schema is the contract that later slices build on. A versioned SQL path plus a derived
status prevents both silent drift and a persisted lie about a live session.

## TRADE-OFF

SQLite is local-only and single-host; WAL/FULL costs write throughput compared with NORMAL.
That is acceptable for profile metadata and state, and it keeps the M3 store dependency-free.

## REVISIT-IF

Revisit if profiles become multi-host, if state writes exceed a few hundred per minute, or if
a server database/RLS model is required for multi-tenant isolation.

# ADR 0051 — M3-FIX1 runtime, delete and dispatch semantics

**Status:** accepted · **Date:** 2026-11-09 · **Scope:** M3-FIX1 checkpoint seed,
delete retention, dispatch expiry and profile status.

## CONTEXT

M3-FIX1 closes Guardian P0/P1 findings: a masked input value leaked into the page
model, MCP server signatures dropped documented arguments, runtime aspects
(checkpoint/lease/note_action) were only exercised by unit tests, checkpoint seq
was not seeded on open, delete left credential rows, persistent context and
IndexedDB/localStorage were faked, and an expired dispatch claim could be
replayed after a crash.

## OPTIONS

1. Keep soft-delete rows and only hide them in reads; rejected because
   `profile_state` and `profile_keys` remained recoverable after `delete`, which
   fails the A63 retention/deletion oracle.
2. Hard-delete the profile row entirely; rejected because the name tombstone is
   the only durable guard that stops a deleted profile name from being silently
   rebound by `ensure`.
3. Keep a `deleted` lifecycle tombstone but purge `profile_state`,
   `profile_keys`, `session_manifests` and the profile home, and reject every
   `resolve_existing` read of a non-created lifecycle. Chosen: no credential row
   survives, the tombstone keeps name re-binding honest, and reads fail closed.
4. Let an expired dispatch claim disappear so the TTL janitor frees the key;
   rejected because a crash after the page side effect but before commit would
   then re-dispatch the same POST (A14 double-submit).
5. Convert an expired claim into a committed `unknown` tombstone with a bounded
   retention (`ttl × 10`); chosen: replay returns `existing`, never `new`, and
   the row is eventually removed.

## CHOICE

Tombstone profile row + purge credential state/home; completed dispatch rows
carry `outcome=unknown` after claim TTL and are retained for `ttl × 10`.

## REASON

Credential data must be unrecoverable immediately, while identity/name guards
and crash-after-claim evidence must survive the process. Both are safety
properties that a read-time filter cannot provide.

## TRADE-OFF

Deleted profile names cannot be reused (a new name is required) and a stuck
`unknown` dispatch blocks that exact key until the retention window expires.
That is the deliberate safe side of both trade-offs.

## REVISIT-IF

A durable rename/reclaim flow for deleted profile names ships, or a dispatch
ledger with side-effect reconciliation replaces the TTL tombstone.

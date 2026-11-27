# ADR 0050 — Egress policy, URL redaction, auth epoch and durable dispatch

**Status:** accepted · **Date:** 2026-11-09 · **Scope:** M3-S4 egress guard,
redaction sinks, `AUTH_STALE`/`AUTH_CONFLICT`, `DispatchStore`.

## CONTEXT

The browser is an SSRF primitive: a navigation can reach loopback, private ranges,
link-local space or a cloud metadata endpoint, and a hostname can resolve to a public
address first and a private address later (rebinding). OAuth/SAML callbacks carry
`code`, `state`, `SAMLResponse` and tokens in URLs that appear in trace, events, errors
and tool output. Rotating refresh tokens revoke the whole family when an old snapshot is
reused. A crash after a dispatch claim must not allow a second POST after restart.

## OPTIONS

1. **Keep the existing scheme allowlist only, redact only the query, keep dispatch in
   memory, and treat restored auth as valid.** Rejected: scheme checks do not stop
   metadata/private targets; fragments and tool URLs still leak; a restart forgets a
   committed claim.
2. **Deny by hostname/regex and mask only known parameter spellings.** Rejected: a
   hostname denylist loses to DNS rebinding, and case/format variants bypass a narrow
   spelling list.
3. **Resolve every A/AAAA address and classify it with `ipaddress` (loopback, private,
   link-local, ULA, metadata, reserved), reject userinfo, and allow private targets only
   through an explicit audited config opt-in; redact query **and** fragment at every
   sink; carry a profile `auth_epoch` in the checkpoint and reject older blobs
   (`AUTH_STALE`) then revoked reuse (`AUTH_CONFLICT`); persist dispatch rows in SQLite
   with a partial unique index on active keys.** Chosen: one policy per concern, no
   silent bypass, and restart-safe no-double-POST.

## CHOICE

- `EgressGuard` parses the URL (http/https only, no userinfo, bounded length), resolves
  the host, and checks **all** returned addresses; any denied address is `POLICY_BLOCKED`.
  DNS failure and timeout fail closed. `allow_private` is config-only (`PAGEHAND_EGRESS_
  ALLOW_PRIVATE`), audited, and never a tool argument. It is called by `page_nav`,
  action navigate, link invoke and extract actions through `NavigationSupervisor`.
- `redact_url` masks `code/state/SAMLResponse/access_token/id_token/refresh_token/
  assertion/ticket` in query and fragment, strips userinfo, and is applied in the trace
  journal, event navigation, nav/observe payloads, session info, wait/tab/checkpoint
  output and handoff snapshots. Error contexts use the same owner.
- `Profile.auth_epoch` is persisted (migration 003); every checkpoint carries the epoch it
  was written under. `AuthEpochGuard` returns `AUTH_STALE` for an older blob and
  `AUTH_CONFLICT` when that rejected epoch is presented again; a rotating profile refuses
  clone. Import uses the same guard.
- `DispatchStore` is a port; `SqliteDispatchStore` stores key, digest, status and
  revisions only (never payload values). A released row is a tombstone (`not_applied`)
  and a partial unique index permits key reuse. The ledger restores committed/released
  rows at startup, so a restart replays `EXISTING` instead of posting again.
- M3 lock is extended additively with T-625…T-632; the recorded hash and the checker
  count (77→85) move together. No existing locked entry is weakened.

## REASON

Resolve-then-check is the only way to close DNS rebinding at the navigation boundary.
Redacting at the sink owners prevents a future payload builder from forgetting the rule.
A persisted epoch turns “an old snapshot is stale” into a named, testable refusal instead of
a silent credential reuse. A durable dispatch row plus the existing claim-before-side-effect
order preserves ADR 0041 across a restart.

## TRADE-OFF

DNS resolution adds latency and a resolution timeout to navigation; navigation is not on a
sub-millisecond hot path. The egress guard is wired when a resolver is available (real I/O
or an injected test resolver); non-I/O builds keep the old scheme check, and production
uses `SystemResolver`. The reuse detector is process-local; after a restart a revoked epoch
still fails as `AUTH_STALE` (safe, but not `AUTH_CONFLICT` until the first reuse in the new
process). The dispatch store shares the profile SQLite connection, so durable dispatch is
enabled only with durable profiles; an in-memory build keeps the old ledger.

## REVISIT-IF

Revisit when M4 adds a proxy/TLS inspection layer with pinned DNS, when dispatch becomes a
separate service or needs cross-process fan-out, when OAuth providers expose a token-family
id we can persist, or when non-I/O builds must enforce the same egress policy without a
resolver.

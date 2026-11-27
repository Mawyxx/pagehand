# ADR 0048 — Ephemeral secret handles with origin and field binding

**Status:** accepted · **Date:** 2026-11-08 · **Scope:** M3-S3 `page_secret`, secret fill.

## CONTEXT

An agent needs to type a password or token into a login form without putting the value in
tool arguments (which are transcript-visible), logs, audit, trace or snapshots. A stored
credential is worse: it survives the process and can be replayed on a lookalike origin.
The handle therefore needs a source reference, a short life, single use and a hard origin
check before any page side effect.

## OPTIONS

1. **Accept the password as a normal `value` argument.** Rejected: tool arguments and
   results are transcript data; the value would leak by design and no origin check would
   exist.
2. **Store credentials in the profile vault and fill by name.** Rejected: it turns a
   one-shot login into durable credential storage, expands the PII/at-rest surface, and
   makes revocation a vault migration.
3. **Memory-only handles: value resolved from env/file, TTL ≤1 h, single use,
   `allowed_origins` + `allowed_fields`, zeroized on use/expiry, origin checked before
   dispatch.** Chosen: no value in arguments or disk, and a lookalike host is refused
   before the fill side effect.

## CHOICE

- `page_secret(action=add)` takes `source=env|file`, a reference name (never the value),
  non-empty exact `allowed_origins`, optional `allowed_fields`, and `ttl_ms` (default 5 min,
  cap 1 h). `prompt` is refused until the native handoff lands.
- Values live in a zeroizable `bytearray`, are returned to no caller, and are destroyed on
  successful fill, revoke or expiry. The handle is removed after use (single-use).
- `fill` normalises the live page origin and compares exactly; a mismatch raises
  `SECRET_ORIGIN_MISMATCH` and audits only the mismatch, never the value. A field outside
  `allowed_fields` is `SECRET_HANDLE_INVALID`.
- Unknown/expired/used handles are `SECRET_HANDLE_INVALID`. Audit and trace record handle
  ids and outcome only.
- `page_secret` write actions are part of the trust aspect; a full-autonomy auth challenge
  blocks the fill before any dispatch.

## REASON

Memory-only plus origin binding makes the common login flow possible without creating a
credential store or trusting page content. Single use bounds replay; zeroization bounds
exposure in a crash dump after the handle is spent. The origin check is the one control
that defeats a lookalike host even when the model is tricked.

## TRADE-OFF

A failed fill consumes the handle, so the operator must re-add it; that is intentional
single-use strictness. `prompt` and native handoff are deferred, so headless operators must
use env/file. Origin comparison is exact (no wildcard/eTLD matching), which is safer but
requires listing every login origin.

## REVISIT-IF

Revisit if multi-step MFA needs a reusable handle scoped to a challenge, if native prompt
handoff lands (S4/M7), if wildcard origins are required by a real provider, or if a
hardware-backed secret store makes memory-only handles unnecessary.

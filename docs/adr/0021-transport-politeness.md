# ADR 0021 — Transport: proxy, client certs, HTTP auth, politeness

**Status:** accepted. Agent-visible transport values are extended by ADR 0060: `status`
returns proxy/Basic-auth values; private key material stays a reference. Per-profile
isolation, loopback bypass and TLS verification still hold.

## CONTEXT
Long agents run behind corporate proxies, with mTLS or Basic/NTLM, and can accidentally
hammer a site. bb-stack had no transport layer.

## OPTIONS
1. **No transport controls.** Rejected: corporate/geо scenarios fail; accidental DoS.
2. **Global proxy/auth/TLS flags.** Rejected: cross-profile leakage, insecure defaults.
3. **Per-profile transport + per-origin politeness (chosen).**

## CHOICE
- Per-profile proxy (HTTP/SOCKS), credentials from the secret store, loopback bypass,
  explicit fallback only.
- TLS client certs (mTLS), `0600`, key from the store; verification always on.
- Basic/NTLM per origin; no cross-origin credential reuse.
- Politeness: per-origin concurrency 1, min delay + jitter, `429`/`Retry-After` backoff for
  idempotent reads only; writes never auto-retried.
- `respect_robots` is an explicit per-profile policy, default `false` (interactive client,
  not a crawler); reported in capabilities/health; `true` denies, never bypasses; changing
  it is audited.
- Network condition emulation for tests.

## REASON
Transport is a profile property, not a page property. Per-origin pacing prevents accidental
DoS while keeping user-driven actions fast.

## TRADE-OFF
More config and secret references; proxy/auth failures fail closed. Politeness adds latency
to automated navigation.

## REVISIT-IF
A corporate gateway standardizes proxy/auth; add an adapter, keep per-profile isolation.

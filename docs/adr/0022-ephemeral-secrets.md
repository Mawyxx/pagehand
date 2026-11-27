# ADR 0022 — Ephemeral secret handles

## CONTEXT
`secret_ref` resolves from the keyring, but a one-shot password/OTP from a human or another
tool should not be persisted or pasted into config. It must still be usable in
`fill`/`select` without appearing in logs.

## OPTIONS
1. **Require keyring for every secret.** Rejected: one-shot values cannot be used.
2. **Accept plaintext in tool args.** Rejected: it lands in logs/transcripts.
3. **Ephemeral in-memory handles with TTL (chosen).**

## CHOICE
- `secret_create(value, ttl_s=300, label?)` → `secret_handle`; never returns the value.
- `secret_list` metadata only; `secret_delete` zeroizes.
- `fill`/`select` accept `secret_handle`.
- Memory-only, TTL ≤1 h, single-use by default; never written to disk/log/trace/snapshot.
- Not exportable, not a profile secret.

## REASON
It gives the agent a safe way to use a one-shot value without persisting it or leaking it
into transcripts, while keeping the existing `secret_ref` contract.

## TRADE-OFF
Handles live in process memory; a memory dump can expose them. TTL and single-use limit
exposure. Restart invalidates handles by design.

## REVISIT-IF
A hardware-backed one-shot store is available; add an adapter with the same handle contract.

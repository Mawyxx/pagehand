# ADR 0047 — State toolset, portable bundles and toolset filtering

**Status:** accepted · **Date:** 2026-11-08 · **Scope:** M3-S3 `page_profile`/`page_storage`/`page_secret`, export/import.

## CONTEXT

M3-S1/S2 built durable profiles, keys, encrypted state and checkpoints, but the only
transport entry was `page_session`. Operators need listing/archival/clone/rotate and state
export/import, and agents need cookie/web-storage/IDB/cache tools. Adding these to `core`
would break the 16-tool contract and tax every turn; adding a 27-tool surface at once would
be an unimplemented claim.

## OPTIONS

1. **Add the three tools to `core` (19 everywhere).** Rejected: it breaks the accepted
   16-tool core contract (AC-043), expands every agent's context, and makes the state
   surface unavoidable even for read-only work.
2. **One mega-tool with a nested `resource` parameter.** Rejected: action/schema validation
   becomes ambiguous, tool choice degrades, and the existing group-tool convention
   (`page_session`/`page_storage`) would be inconsistent.
3. **A filtered `Toolset.STATE` profile that adds exactly three tools, with a closed
   registry and `TOOL_DISABLED{group,hint}` outside it.** Chosen: core stays 16, state is
   opt-in 19, and the MCP server registers only the enabled names.

## CHOICE

- `contract.TOOLSET_TOOLS` maps `core` (16) and `state` (19); `TOOLS` holds the 19
  implemented tools. `ToolRouter` checks the configured toolset before the auth aspect and
  returns `TOOL_DISABLED` with `group`/`hint`; the MCP server registers only enabled names.
- `page_profile` owns ensure/get/list/archive/delete/clone/export/import/rotate_key.
  `page_storage` owns cookies, localStorage/sessionStorage, IDB/cache, state
  export/import/prune. `page_secret` owns one-shot handles (ADR 0048).
- Bundles are `PHB1 | version | salt | manifest | nonce | AES-256-GCM ciphertext`; the key
  is scrypt-derived from an operator passphrase (`passphrase_ref`), never the master key.
  The value-free manifest is the AAD, files are atomic `0600` leaves under a jailed root,
  and import validates everything before one checkpoint write.
- `merge` for bundles is a union (bundle wins per key); `replace` is authoritative. This is
  different from the live-wins checkpoint merge and is a separate owner.
- Profile clone copies persisted state into a new profile/key; live sources require an
  explicit checkpoint; persistent IDB/cache is copied only while closed, otherwise
  `IDB_EXPORT_UNSUPPORTED`.
- Key rotation rewraps the DEK only, serialized by a profile lock, and audits metadata.

## REASON

A closed registry plus a filtered router is the smallest change that keeps the core
contract and makes every hidden tool explain itself. A passphrase-derived bundle is
portable across machines without exporting the master key, and AAD-binding the manifest
makes tampering fail closed.

## TRADE-OFF

Two exposure profiles mean two spec counts to keep in sync (derived and gated). Bundle
import cannot be both portable and master-key-encrypted; the passphrase becomes an
operator secret and wrong-passphrase/tamper are indistinguishable cryptographically
(`KEY_MISMATCH`). Persistent IDB fidelity is still a directory copy, not a portable format.

## REVISIT-IF

Revisit if `state` becomes the default for most agents, if a KMS/HSM can wrap bundle keys,
if Playwright exposes a context-level IndexedDB export, or if the toolset grows beyond the
27-tool budget (then split profiles by workflow rather than by implementation layer).

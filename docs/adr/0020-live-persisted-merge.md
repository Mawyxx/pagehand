# ADR 0020 — Live vs persisted state merge

## CONTEXT
State tools can read/write the live context or persisted `storage_state`. Without a defined
owner, live cookies and disk state diverge; a checkpoint can overwrite newer state or
resurrect deleted cookies.

## OPTIONS
1. **Disk authoritative.** Rejected: live login changes are lost.
2. **Live authoritative but no merge.** Rejected: disk keeps stale/deleted entries.
3. **Live authoritative + deterministic atomic merge (chosen).**

## CHOICE
- While a session is open, live is authoritative.
- `live=true|false` explicit on state tools; persisted access while open requires
  `allow_persisted`.
- On checkpoint/close: cookies live-wins by `(name,domain,path)`, later expiry wins,
  deletions propagate; storage live-wins per key; IDB/caches owned by persistent context.
- Disk → live only via explicit `page_session_reload_state`.
- Merge is atomic and idempotent by `checkpoint_seq`; stale checkpoint → `STALE_CHECKPOINT`.

## REASON
Live is the only place where the current session knows the truth; merging deletions and
values prevents both stale resurrection and lost logins.

## TRADE-OFF
Merge complexity and a small window of ambiguity; resolved by checkpoint sequence and
explicit reload.

## REVISIT-IF
Browser engines expose a transactional storage merge; delegate the merge and keep the
policy.

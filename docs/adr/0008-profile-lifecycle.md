# ADR 0008 — Profile identity and lifecycle: ensure, name, attach, derived status

## CONTEXT
Field report: `profile_create` failed on repeat, there was no open-by-name, `PROFILE_BUSY`
did not return the live session, and profile status disagreed with the session list.

## OPTIONS
1. **Keep create/list/delete with UUID-only access.** Rejected: non-idempotent, forces
   manual UUID lookup, invites status drift.
2. **Store `active` status in the profile row.** Rejected: two sources of truth for the
   same fact; race conditions.
3. **`profile_ensure` upsert + name lookup + attach + derived status (chosen).** The
   session registry is the single source of truth for liveness.

## CHOICE
- `profile_ensure(name, origin, …)` upserts by `name`; `profile_get(name)`.
- `page_session_open(profile_name | profile_id, attach=false, force=false)`.
- `PROFILE_BUSY` details: `{profile_id, session_id, attachable:true}`; `attach=true`
  returns the existing session + snapshot; `force=true` closes it explicitly (audited).
- `profile.status` is derived from the live session registry; DB stores only
  `created|deleted`. Startup reconciliation marks orphaned sessions `interrupted`.
- `page_session_list` and profile views read the same registry.

## REASON
Idempotent setup and name-based access match how agents and scripts actually call tools.
Deriving liveness removes split-brain status and the race that produced "no sessions" while
a profile was "active".

## TRADE-OFF
`force=true` can close someone's session; it is explicit, audited, and never implicit.
Name uniqueness must be enforced per server instance.

## REVISIT-IF
Multi-tenant profiles arrive; then `name` becomes `(tenant, name)` and the registry gains
tenant scoping.

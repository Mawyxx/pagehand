# ADR 0017 — Session checkpoint, keepalive, lifetime

## CONTEXT
Long model reasoning and long tasks exceed a 10/60-minute session. State is saved only on
close/idle, so a crash loses fresh cookies; recovery only marks `interrupted`.

## OPTIONS
1. **Keep short fixed limits.** Rejected: breaks long flows and thinking gaps.
2. **Never expire.** Rejected: leaks resources, stale profiles.
3. **Configurable lifetime + keepalive + periodic encrypted checkpoints (chosen).**

## CHOICE
- `idle_timeout_s` / `max_lifetime_s` per session, caps 24 h / 7 days.
- `page_session_touch/keepalive` extends idle; `page_session_pin` bounded 24 h, audited.
- Autosave every 10 actions / 60 s (config) via atomic encrypted checkpoint
  (`storage_state` + optional IDB/caches + last URL/tabs + `checkpoint_seq`).
- Recovery restores the last checkpoint and warns about lag; no form-state claim.
- Paused handoff sessions are not idle-swept while the handoff lease is alive.

## REASON
Checkpoints bound loss to one interval and make crash recovery useful. Keepalive separates
"human/model thinking" from abandonment.

## TRADE-OFF
Periodic encryption costs CPU/IO; state may lag by one interval. Mitigated by
non-blocking writes, `checkpoint_seq`, and caps.

## REVISIT-IF
The host provides durable browser state; keep the interface and delegate storage.

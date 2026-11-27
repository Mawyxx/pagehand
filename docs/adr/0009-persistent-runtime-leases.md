# ADR 0009 — Persistent browser runtime, warm pool, leases

## CONTEXT
A browser that launches or dies with a tool call is slow and fragile. Multiple agents or
long flows need continuity, recovery and a single writer per session.

## OPTIONS
1. **Per-call browser.** Rejected: cold start, lost state, no leases.
2. **One global browser shared by everyone.** Rejected: no isolation, cross-session leaks.
3. **BrowserSupervisor + SessionRegistry + leases + warm pool (chosen).** One process serves
   isolated contexts; sessions/tabs are first-class; leases serialize writes.

## CHOICE
- Supervisor owns process/engine/version/warm pool/watchdog.
- SessionRegistry owns sessions, tabs, leases, recovery, derived status.
- Read leases coexist; one write lease; `SESSION_LEASED` on conflict; `force` audited.
- Encrypted session manifest; restart marks `interrupted`; `page_session_recover` reopens
  tabs/cookies, not form state.
- Cancellation leaves the browser consistent and reports dispatched actions.

## REASON
Continuity and ownership are runtime concerns, not page concerns. Leases make multi-agent
use safe without a central orchestrator.

## TRADE-OFF
More state to persist and reconcile; recovery is best-effort. Warm pool consumes memory.
Mitigated by caps, TTLs and `page_health`.

## REVISIT-IF
The MCP host provides a durable browser service with leases; then keep the contract and
delegate the process layer.

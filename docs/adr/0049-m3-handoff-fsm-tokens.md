# ADR 0049 — Handoff FSM, one-shot tokens and loopback url_fallback

**Status:** accepted · **Date:** 2026-11-09 · **Scope:** M3-S4 `page_handoff`,
`page_session(pause|resume)`, lease pinning.

## CONTEXT

An agent must be able to ask a human for MFA/CAPTCHA/SSO help without exposing
credentials. The call has to block (no polling), the session must stay paused,
and the result must resolve exactly once even when the client disconnects, the
timer fires or a return arrives at the boundary. M3 ships before the native
console (M7), so a loopback `url_fallback` transport is required. The return
button must not be page DOM: a malicious page could forge it.

## OPTIONS

1. **Return `waiting_human` and let the agent poll `status`.** Rejected: HANDOFF
   H8 forbids a progress channel; polling races the timeout and lets the agent
   act while paused.
2. **Inject the return button into the page (or a browser extension).** Rejected:
   page DOM is attacker-controlled; a page could render a fake button (T-316).
   Native pixels are M7, so M3 must rely on a token that a page cannot read.
3. **One `asyncio.Future` per handoff inside `HandoffCoordinator`; 256-bit
   handoff token in the URL fragment; separate console-only single-use
   `resume_token`; explicit `Timer`; checkpoint-before-snapshot-before-resume;
   terminal result stored for `result_ttl`; session paused on every non-completed
   terminal state.** Chosen: exactly-once by a synchronous claim before any
   await, no page-controlled resolution path, deterministic tests through
   FakeClock/FakeTimer and a fake console adapter.

## CHOICE

- `HandoffState`: `waiting_human → detached → completed|timeout|aborted|cancelled|failed`.
  A synchronous `_claim` (no await) is the only gate; `_finish` is the only writer of a
  terminal state and resolves the future once.
- `request(wait=true)` blocks on the future and returns only a terminal payload; it never
  returns `waiting_human`. `wait=false` returns `{handoff_id, console_url, state}` and
  `attach` re-enters the blocking wait.
- Return order is fixed: verify `resume_token` → atomic checkpoint → snapshot/diff/note →
  `unpause` → store terminal result. A checkpoint failure is `HANDOFF_FAILED` and leaves
  the session paused. A late return after timeout is `HANDOFF_TIMEOUT`.
- `handoff_token` is 256-bit and only in the URL fragment; `resume_token` is console-only,
  single-use and bound to handoff/session/TTL. Reuse or a wrong token is
  `HANDOFF_TOKEN_INVALID`.
- Duplicate request is `HANDOFF_BUSY{handoff_id, attachable:true}`; `attach=true` joins the
  same handoff. The write lease is pinned for the whole handoff; `force` is audited and
  returns `SESSION_BUSY` while pinned. A terminal handoff unpins, and
  `page_session(resume|close)` plus a new handoff are allowed (no stale busy).
- `url_fallback` is loopback-only. `remote_display` requires an explicit TLS base URL in
  the operator allowlist; otherwise `HANDOFF_DENIED`. There is no public bind.

## REASON

A future plus a synchronous claim is the smallest construct that gives exactly-once
semantics in one event loop without a background thread. Token separation means a page
that reads the URL fragment still cannot call return (the resume token never reaches the
agent or the page). Checkpoint-before-resume means auth cookies survive an immediate crash.
Pinning the lease closes the second-writer window that a long human pause would otherwise
open.

## TRADE-OFF

The coordinator is process-local in M3, so a server restart loses an in-flight handoff
(`close()` marks it failed; the checkpoint remains). The fake-clock timer requires the
server request loop or transport to call `expire`/fire the timer; M7's native console and a
real loopback HTTP listener replace the fake transport. `result_ttl` keeps a terminal result
in memory only; it is not persisted. Remote display is policy-gated but not implemented as a
streaming transport yet.

## REVISIT-IF

Revisit when the native Tauri console lands (M7 pixels/T-316), when the server becomes
multi-process or must survive a restart with an active handoff, when a real remote VNC
transport is required, or when MCP clients negotiate their own cancellation semantics.

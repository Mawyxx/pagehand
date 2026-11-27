# ADR 0019 — Native human handoff console

## CONTEXT
CAPTCHA, MFA, SSO consent and payment confirmation are normal for long agent work. bb-stack
declared them out of scope, leaving the agent stuck. Asking for a password in chat is
unacceptable, and a page-injected "return" button can be spoofed.

## OPTIONS
1. **Automate MFA/CAPTCHA or paste secrets into chat.** Rejected: insecure, bypasses
   provider controls, logs secrets.
2. **Give up on those flows.** Rejected: breaks real usage.
3. **Native companion console + live browser + one-time tokens (chosen).**

## CHOICE
- `page_handoff_request` is a **blocking** call: it freezes the session and returns **only**
  at a terminal state (`completed|timeout|aborted|cancelled|failed`). No pending payload,
  no polling.
- It opens the headed browser and **PageHand Console** (native window, always-on-top).
- Console shows reason, agent instructions, checklist, countdown, big **Return control**
  button, "Abort".
- Human interacts directly with the browser; the server never sees credentials.
- Return requires a single-use `resume_token`; server captures snapshot/diff/console/errors
  and resolves the blocked call.
- Tokens are loopback by default; remote display requires explicit transport + TLS.
- Timeout/abort resolves the blocked call and leaves the session paused/recoverable.
- Client disconnect does not cancel: state `detached`; `page_handoff_attach` returns the
  terminal result (within `result_ttl_ms`).
- No DOM overlay/extension; page cannot spoof the button.
- Return vs timeout is a single deterministic transition; late return rejected.

## REASON
A blocking call is the simplest correct contract for the agent: it cannot accidentally
continue, poll, or act while a human owns the browser. Detach/attach covers MCP client
timeouts without weakening the freeze.

## TRADE-OFF
The MCP call can be long; clients with hard call timeouts need attach; remote needs
VNC/tunnel; console is a second process to ship.

## REVISIT-IF
A program provides sanctioned device-code/service-account auth; add a provider adapter,
keep the handoff contract.

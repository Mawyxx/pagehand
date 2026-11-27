# ADR 0013 — Auth handoff, never bypass

## CONTEXT
Real apps use OAuth/SSO, MFA and CAPTCHA. bb-stack declared interactive provider login out
of scope, leaving the agent stuck. The server must support the handoff without becoming a
credential store or a bypass tool.

## OPTIONS
1. **Automate credentials and MFA.** Rejected: insecure, violates provider controls,
   stores secrets.
2. **Declare auth out of scope.** Rejected: many real flows become impossible.
3. **Pause + human/agent handoff + resume (chosen).** The browser stays live; the server
   never handles credentials or solves challenges.

## CHOICE
- Detect auth wall -> session `paused` with `reason`, `url`, screenshot, `resume_token`,
  expiry.
- Actions other than resume -> `SESSION_PAUSED`.
- `resume_token` is single-use, session-bound, expires.
- Provider allowlist per profile; unknown provider -> `AUTH_REQUIRED`.
- No credential storage; `secret_ref` may fill an allowlisted login form, never MFA.
- Timeout -> `AUTH_TIMEOUT`; session remains recoverable.

## REASON
This preserves the security boundary and still lets the agent complete real flows with a
human or headed session. It is a handoff, not automation of protected steps.

## TRADE-OFF
Requires a display/human for some flows; the agent cannot be fully unattended. The pause
state must be managed carefully to avoid deadlocks.

## REVISIT-IF
A program provides a sanctioned device-code or service-account flow; add it as an explicit
provider adapter with an ADR.

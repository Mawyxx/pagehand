# ADR 0012 — Network control: routes, fulfill, HAR, WebSocket

**Status:** accepted. Tool ownership and naming are superseded by ADR 0059 (M4): records,
rules, streams and transport are `page_net`, `page_route`, `page_ws`, `page_transport`. The
rule semantics, bounds and audit constraints below still hold. Network redaction is
superseded by ADR 0060: agent-visible data is complete; logs/audit/evidence stay value-free.

## CONTEXT
The agent needs to inspect AJAX, block noise, mock endpoints for deterministic tests, and
understand real-time traffic. bb-stack exposed only `{url,status}` and no control.

## OPTIONS
1. **Read-only network log.** Rejected: cannot isolate noise or reproduce edge cases.
2. **Raw proxy/CDP interception.** Rejected: unbounded, bypasses policy, hard to audit.
3. **Bounded route rules + full records + HAR/WS (chosen).** Explicit rules with precedence,
   audit and caps; bodies off by default.

## CHOICE
- Records: full request/response metadata (STABILITY §11), filters, cursor, bodies optional.
- Routes: `allow`, `block`, `fulfill`, `redirect`, `header`, `delay`; first matching rule by
  priority; bounded and audited; no JS/shell.
- HAR start/stop/export; complete values by default (ADR 0060); local-only.
- WebSocket/SSE records; frames with payloads by default (ADR 0060), bounded.
- `page_network_clear` scoped to tab/session.

## REASON
Explicit rules make tests repeatable without a proxy, and full records answer "did the XHR
succeed?" without DOM scraping. Bounds/audit prevent it from becoming a hidden MITM.

## TRADE-OFF
Rules can change app behavior; they are explicit and recorded. HAR/bodies are sensitive;
local-only `0600` and retention are mandatory (ADR 0060).

## REVISIT-IF
Programs need a shared proxy layer (ZAP/mitmproxy); integrate via a separate ADR, not by
expanding browser routes.

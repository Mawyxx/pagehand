# ADR 0010 — Tabs and multi-origin profiles

## CONTEXT
Real agent work opens multiple pages (app, IdP, docs, popups) and crosses origins. A
single-page, single-origin model blocks OAuth, CDNs and multi-step flows.

## OPTIONS
1. **One page per session, one origin per profile.** Rejected: OAuth/SSO and popups fail.
2. **Unrestricted tabs/origins.** Rejected: no isolation, cookie leakage, hostile popups.
3. **Explicit tabs + per-profile origin allowlist (chosen).** Tabs are first-class; origins
   are explicit, cross-origin auth headers are absent, popups are listed not adopted.

## CHOICE
- `page_tabs`, `page_tab_open/switch/close`; each tab has its own navigation/revision.
- Popups become tabs with `kind=popup` and an opener id.
- Profile has `origins[]` and `cookie_domains[]`; outside → `ORIGIN_NOT_ALLOWED` unless
  `profile.open=true` (explicit).
- Cross-origin subresources get no profile auth header.
- Multi-origin is per profile, not per session.

## REASON
Tabs match the browser's real model and let the agent keep context. An explicit origin
allowlist preserves the trust boundary without blocking legitimate auth flows.

## TRADE-OFF
More state and a wider cookie scope; allowlists must be maintained. Popups need explicit
adoption, which is safer but less automatic.

## REVISIT-IF
Programs need fully open browsing; then add an `open` profile mode with a clear warning and
audit, not a silent default.

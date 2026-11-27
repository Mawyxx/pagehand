# ADR 0015 — Engine/device fidelity and accessibility tree

## CONTEXT
Chromium-only, desktop-only, default locale is not enough for real sites. Some controls are
invisible to the DOM extractor but present in the accessibility tree; some apps behave
differently by engine/device/locale/timezone.

## OPTIONS
1. **Chromium only, no emulation.** Rejected: compatibility gaps, flaky locale/time bugs.
2. **Full device farm / all engines by default.** Rejected: cost and unpredictability.
3. **Per-session engine/device/locale + AX fallback (chosen).** Explicit options, deterministic
   defaults, AX merged into the model.

## CHOICE
- Engines: Chromium (default), Firefox, WebKit; pinned version; per-session choice.
- Device descriptors: viewport, UA, touch, scale, mobile flag.
- Deterministic: locale, timezone, color scheme, reduced motion; geolocation opt-in.
- AX tree via CDP/Playwright merged for names/roles/states; `page_ax` tool for full tree.
- `page_outline` for cheap orientation.
- Service workers configurable (default allow for real apps, block for isolation profiles).

## REASON
Engine/device options are cheap per context and remove a class of "works on my machine"
failures. AX is the fallback for controls without stable DOM semantics.

## TRADE-OFF
More context options to validate; engine differences may require per-engine tests. AX adds
extraction cost; it is bounded and optional.

## REVISIT-IF
A target program requires a specific hardened browser build; add a validated adapter with
its own profile.

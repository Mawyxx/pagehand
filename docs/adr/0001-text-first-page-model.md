# ADR 0001 — Text-first page model (not HTML, not screenshot-only)

## CONTEXT
The agent needs to understand a page and act on it. bb-stack proved a compact text
snapshot with numbered refs, but kept text and controls as separate layers. A raw
`outerHTML` dump is huge and noisy; a PNG-only model cannot be searched or paginated.

## OPTIONS
1. **Raw HTML/DOM dump as primary.** Rejected: megabytes, unstable, hard for the model to
   address elements, no typed forms.
2. **PNG-only (visual browser).** Rejected: no full text, no stable refs for off-screen
   elements, expensive per page, weak for tables/forms.
3. **Typed text model + optional PNG (chosen).** `PageModel` JSON with addressable text
   blocks, elements, forms; compact text rendering; PNG as secondary/evidence.

## CHOICE
`page_snapshot` returns a `PageModel`: `text.blocks[]` (`tx_…`), `elements[]` (`el_…`),
`forms[]` (`f_…`), metadata. `page_text` renders a compact agent-facing view. PNG stays
available via `page_screenshot` / visual mode but is not the primary interface.

## REASON
Text is the cheapest context that still supports precise action. Typed structure makes
forms and constraints first-class, and addressable blocks make large pages paginable
without losing the ability to act.

## TRADE-OFF
Loses visual layout, occlusion and pure-visual cues; those require the PNG path. Text
extraction needs careful normalization and dedupe. Very large pages must be paginated.

## REVISIT-IF
Agents need pixel-level visual reasoning as the primary mode (e.g. canvas-only apps), or
accessibility-tree semantics become a better contract than the DOM model. Then add an
explicit ARIA-primary mode, not a hidden second mode.

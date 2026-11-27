# ADR 0028 — Frames, shadow DOM and CDP fallback

## CONTEXT

M1 promised two properties that the first implementation left as debt:

- **No blind zones.** Open shadow roots, same-origin iframes and cross-origin iframes were
  skipped silently. An agent could see a page and still miss every control inside a component
  library or an embedded checkout.
- **Native-first with a fallback.** Actions used Playwright locators only. When a locator path
  failed (closed shadow root, engine quirk, overlay), the action dead-ended; T-122 requires that
  native actions keep working without depending on `page.evaluate`.

Closed shadow roots cannot be inspected from page JavaScript by construction. Silently omitting
them would violate the honest-gap rule (T-035); pretending they were extracted would be worse.

## OPTIONS

1. **Recurse only in page JavaScript.** Rejected: works for open shadow roots and
   same-origin frames, but cannot cross origins, cannot see closed roots, and fails when
   evaluation is blocked.
2. **Use only Playwright locators and frames.** Rejected: native actions and frames work,
   but closed shadow roots remain invisible and there is no fallback when a locator fails.
3. **Layer the two (chosen).** JavaScript bundle for open shadow DOM, Playwright frame-by-frame
   evaluation for every origin, and a narrow CDP fallback for actions plus a closed-root census.

## CHOICE

- **Frame identity:** every frame gets a stable path `f0`, `f0.1`, `f0.1.2`, derived from the
  Playwright parent/child tree. `frame_path` is part of `element_id`; form keys are namespaced by
  frame; refs are global across frames.
- **Open shadow DOM:** the v0.2.0 bundle traverses open roots, records `shadow_path`, and emits
  Playwright-compatible `host >> inner` selectors. `mark_ids` and table extraction resolve the
  same `>>` chains inside shadow roots.
- **Closed shadow DOM:** never guessed. CDP `DOM.getDocument(pierce=true)` counts closed roots per
  frame; the count lands in `PageModel.counts.shadow_closed` and a `SHADOW_CLOSED` warning.
  If the census fails, `SHADOW_CENSUS_UNAVAILABLE` marks the count as partial.
- **Unavailable frames:** contributed to `PageModel.frames` with `status=unavailable` and a
  `FRAME_UNAVAILABLE` warning; extraction continues for the rest.
- **CDP fallback:** native Playwright is always tried first. On failure the action is retried
  through a per-frame CDP session using fixed protocol commands (`DOM.querySelector`,
  `DOM.getBoxModel`, `Input.dispatchMouseEvent`, `DOM.focus`, `Input.insertText`,
  `DOM.setFileInputFiles`, `Runtime.callFunctionOn` with a constant function). No user text is
  interpolated into scripts. The original native error is raised if the fallback also fails.
- **Configuration:** `PAGEHAND_CDP_FALLBACK` (default `true`); engines without CDP degrade to
  native-only, not to an error.

## REASON

This keeps one owner per concern: the domain owns identity and gaps, the adapter owns frame
paths, shadow traversal and the two execution paths. The agent gets a complete, honest model,
and actions succeed in the environments where a single path would fail.

## TRADE-OFF

- Three extraction paths mean three code paths to keep in sync; the bundle and the
  frame-by-frame evaluator can disagree on how a shadow chain renders.
- A CDP census per snapshot costs protocol round-trips; it is bounded by the frame count and
  runs only when CDP is available.
- Closed roots stay uncounted when the census fails, so the model can be incomplete as long
  as `SHADOW_CENSUS_UNAVAILABLE` marks it.

## REVISIT-IF

- Playwright exposes a stable public API for closed shadow roots, or
- the CDP fallback becomes unnecessary because every target engine ships the same locator
  semantics, or
- the per-snapshot census cost exceeds the perf budget measured under A62.

## CONSEQUENCES

- `PageModel` gains `counts` and frame `parent_id/reason`; `RawPage` gains `counts/warnings`.
- `PageHandle` gains `evaluate_frames`, `shadow_counts`, and `frame_id` on element actions.
- Extraction bundle moves to `extractor@0.2.0.js` with a new manifest hash.
- Real-browser smoke proves an iframe element and a CDP click inside a closed shadow root.
- Cost: one bundle evaluation per frame and one CDP census per snapshot; bounded by
  `max_elements` and the existing snapshot budgets.

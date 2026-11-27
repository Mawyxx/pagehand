# ADR 0033 — M2-FIX1 view-independent revision and canonical raw cache

## CONTEXT

`RevisionService` minted `page_revision` from `dom_signature(model)`, where `model` was the
already-truncated read (`elements[:max_elements]`, `clip_text(max_chars)`). The same unchanged
page therefore produced a different revision when a client changed only a view budget, and the
cache key also included those budgets. A revision is supposed to be the page's truth, not the
client's slice of it.

## OPTIONS

1. **Keep the model signature and only remove the budgets from the cache key.** Rejected: the
   truncated model still changes `dom_signature`, so the revision keeps moving; the cache
   would then serve a truncated `RawPage` as if it were the full page.
2. **Add a browser mutation counter and wait for it.** Rejected for M2: the adapter exposes no
   mutation counter, and blocking reads on one would be speculation (ADR 0032 owns the network
   signal gap).
3. **Adapter-owned cheap `PageHandle.page_signature()` over the whole page + canonical raw
   extraction (chosen).** The signature reports url, ready state, element count, text length,
   console/page-error counters, navigation epoch and a cheap content digest. The raw extractor
   runs at the configured maximum bounds and each read clips to the requested view afterwards.

## CHOICE

- `domain.signature.PageSignature` is the full-page identity; `digest()` is what the revision
  stores in `dom_signature`.
- `RevisionService` consumes the signature and event counters; it never reads a truncated model.
- `SnapshotCache` keys on `(session, tab, revision, viewport, scroll, include_hidden,
  text_policy_hash)`. `max_elements`/`max_chars` are applied when building the response, not
  when deciding whether the page changed.
- `FakePage.page_signature()` is configurable through its existing fields, so tests can change
  count/text/console/error truth explicitly.

## REASON

A revision is the anchor for cache, delta and cursor identity (A39/K3). Deriving it from the
full page makes it stable across view budgets while still moving on any real page change. One
extraction at the canonical bound is cheaper than re-extracting for every narrow view and keeps
a single cache truth.

## TRADE-OFF

- A very narrow read still extracts the configured maximum page (bounded at 2000 elements /
  100k chars), then clips. Response cost stays bounded by the existing `Bounds`.
- The signature is an approximation: a page whose values change but whose cheap digest, counts,
  text length and event counters all stay identical will not move the revision until the cache
  TTL expires. This is the same freshness gap ADR 0029 already accepted.
- `PageSignature` adds one cheap evaluate per read; the work is bounded by page size and does
  not replace the extraction pass on a hit.

## REVISIT-IF

- The adapter gains a real DOM mutation counter: fold it into the signature and drop the TTL
  freshness gap.
- A narrow read becomes a measured hot path: probe the requested bound first and only fall back
  to the canonical extraction when the page exceeds it (keeping one cache entry per revision).

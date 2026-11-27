# ADR 0029 — M2 revision, snapshot cache and delta window

## CONTEXT

M1 reads a page on every observation. The same page therefore costs a full extract per read, and
there is no stable identity that a client can use to ask "what changed since the last read".
Cursors already carry a `page_revision` string, but M1 derives it from navigation state only, so a
fill/click/console change can land under the same identity and mix two different pages.

M2 must make repeated observation cheap (A48), make a delta exact (A34), and make an expired
baseline an explicit error instead of a silent wrong diff (A10). The process is single-agent, but
multiple sessions and tabs can be live at once, so nothing may be app-global state.

## OPTIONS

1. **Keep re-extracting and patch cursors with `trace.seq + url`.** Rejected: it cannot see
   DOM-visible changes from fill/click/console, and a client cannot tell which page a cursor
   belongs to.
2. **Cache the rendered response by URL only.** Rejected: the same URL has many distinct truths;
   a hit would serve stale element values and mask a console error.
3. **One revision owner per session + immutable raw-page cache keyed by the full revision +
   bounded model window for deltas (chosen).** The revision folds navigation, URL, DOM signature,
   network/console counters and trace sequence into one monotonic identity. The cache key adds the
   view inputs; the delta service keeps the last 20 distinct models and refuses anything older or
   from another navigation.

## CHOICE

- `domain.revision` owns `RevisionComponents`, the canonical SHA-256 key and the model-visible DOM
  signature. It has no clock, ids, I/O or randomness.
- `RevisionService` is the only minter: one state per `session_id`, ordinal increases on every new
  truth and is never reused; identical components return the existing revision so a cache hit
  keeps the same `page_revision`.
- `SnapshotCache` stores immutable `RawPage` objects, keyed by
  `(session, tab, revision.key, viewport, scroll, include_hidden, max_elements, max_chars,
  text_policy_hash)`, with a 30 s TTL from the injected `Clock` and a 32-entry LRU.
- `DeltaService` keeps at most 20 distinct revisions per session and returns
  `REVISION_EXPIRED` when the baseline is outside that window, is not known, or belongs to another
  navigation.
- `SnapshotService.observe` owns the sequence preview → cache → extract → commit → cache put, and
  reports `page_revision`, `cached` and `cache_reason`. `last_model_for(session)` is the only
  last-model access; there is no app-global last model.
- All limits live in `domain.bounds.Bounds`; `composition.py` is the only wiring point.

## REASON

The revision is the truth anchor for the cache, the delta and the text cursor. One owner prevents
the drift that appears when a cache and a cursor each compute identity differently (A39/K3). A
full key prevents a hit from crossing view inputs. A bounded window makes expiry a named event,
so the client can re-read instead of acting on a wrong diff (K6).

## TRADE-OFF

- A cache hit cannot see a DOM change that produced no navigation, network, console or trace
  signal; freshness is bounded by the 30 s TTL. Actions and navigation always force a re-extract,
  so agent-driven work never reads a stale page.
- Keys include `max_elements`/`max_chars`, so changing a view budget costs one extraction.
  *(Superseded by ADR 0033 for M2-FIX1: the revision is now view-independent and the raw cache
  stores one canonical page per revision; view budgets are applied when building the response.)*
- The delta window is memory-only and process-only (`durability=process`); M3 storage is out of
  scope and a restart legitimately expires every baseline.
- Concurrent identical reads are collapsed by the cache's `SingleFlight`: the first caller
  extracts while identical waiters reuse the same raw page (one extraction, same revision).
  `cache-policy-gate` is enabled on the real implementation and its stampede oracle.
- S2 event rings omit `request`/`response` and report them as unavailable until the browser
  adapter exposes a network signal (`docs/adr/0032-m2-event-adapter-signal.md`).

## REVISIT-IF

- A browser-side mutation counter becomes available and can cheaply extend the revision preview
  without extracting (then the TTL freshness gap closes).
- Concurrent identical reads become a measured hot path (then add per-key single-flight and
  enable `cache-policy-gate`).
- M3 introduces durable task/delta storage (then the model window and expiry rules move to the
  store owner, not this process cache).

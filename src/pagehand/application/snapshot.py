"""Read model service — observe, snapshot, text with bounds, revision and cache."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from pagehand.application.cache import TEXT_POLICY_HASH, CacheKey, SingleFlight, SnapshotCache
from pagehand.application.delta import DeltaService
from pagehand.application.events import EventService, record_model_delta
from pagehand.application.retry import RetryBudget
from pagehand.application.revision import RevisionService
from pagehand.application.session import Session
from pagehand.domain.bounds import Bounds, Cursor
from pagehand.domain.context_budget import clip_text
from pagehand.domain.errors import ErrorCode, PageHandError, map_exception
from pagehand.domain.model import (
    ConsoleSummary,
    PageModel,
    Scroll,
    Viewport,
)
from pagehand.domain.redact import redact_url as _redact_url
from pagehand.domain.revision import Revision
from pagehand.domain.signature import PageSignature
from pagehand.ports.clock import Clock, Sleeper
from pagehand.ports.extractor import ExtractOptions, PageExtractor, RawPage
from pagehand.ports.ids import IdGenerator


class SnapshotService:
    def __init__(
        self,
        extractor: PageExtractor,
        clock: Clock,
        ids: IdGenerator,
        bounds: Bounds | None = None,
        sleeper: Sleeper | None = None,
        revisions: RevisionService | None = None,
        cache: SnapshotCache | None = None,
        deltas: DeltaService | None = None,
        events: EventService | None = None,
        single_flight: SingleFlight | None = None,
    ) -> None:
        self._extractor = extractor
        self._clock = clock
        self._ids = ids
        self._bounds = bounds or Bounds()
        self._sleeper = sleeper
        self._revisions = revisions or RevisionService()
        self._cache = cache or SnapshotCache(
            clock,
            ttl_ms=self._bounds.cache_ttl_ms,
            max_entries=self._bounds.cache_entries,
        )
        self._deltas = deltas or DeltaService(
            self._bounds.delta_window,
            max_revision_chars=self._bounds.max_revision_chars,
        )
        self._events = events
        self._single_flight = single_flight or SingleFlight()
        self._models: dict[str, PageModel] = {}

    def last_model_for(self, session: Session) -> PageModel | None:
        """Session-scoped last model — no cross-session contamination."""
        return self._models.get(session.session_id)

    def current_revision(self, session: Session) -> str:
        """Committed revision when still current, otherwise the cheap preview."""
        revision = self._revisions.last(session)
        preview = self._revisions.preview(session)
        if revision is None or revision.key != preview.key:
            return preview.key
        return revision.key

    async def signature_revision(self, session: Session) -> str:
        """Fresh-signature revision — cache/index truth for read paths.

        `current_revision` may be a cheap preview built from the last committed
        state; a direct page mutation without a fresh signature would keep an
        old revision and serve stale rows. Read paths that address a cache or an
        index must therefore pay for one signature read first (same rule observe
        uses).
        """
        signature = await session.page.page_signature()
        return self._revisions.preview(session, signature).key

    async def observe(
        self,
        session: Session,
        *,
        max_elements: int = 2_000,
        max_chars: int = 100_000,
        include_hidden: bool = False,
        refresh: bool = False,
    ) -> PageModel:
        self._bounds.check_observe(max_elements, max_chars)
        signature = await session.page.page_signature()
        options = ExtractOptions(
            include_hidden=include_hidden,
            max_elements=self._bounds.max_elements,
            max_chars=self._bounds.max_text_chars,
        )
        key = self._cache_key(session, signature, include_hidden)
        revision = self._revisions.last(session)
        raw: RawPage | None = None
        reason = "refresh" if refresh else "miss"
        if not refresh:
            raw, reason = self._cache.get(key)
            if raw is not None and revision is None:
                raw, reason = None, "miss"
        if raw is not None and revision is not None:
            model = self._build_model(session, raw, max_elements, max_chars, True, reason)
            model = self._stamp(model, revision)
        else:
            raw, leader = await self._single_flight.run(
                key, lambda: self._extract_with_retry(session, options)
            )
            if not leader:
                reason = "shared"
            model = self._build_model(session, raw, max_elements, max_chars, False, reason)
            revision = self._revisions.commit(session, signature)
            model = self._stamp(model, revision)
            self._cache.put(replace(key, revision_key=revision.key), raw)
        previous = self._models.get(session.session_id)
        if previous is not None:
            record_model_delta(self._events, session, previous, model)
        self._remember(session, model)
        self._deltas.record(session, model)
        return model

    async def text(
        self,
        session: Session,
        *,
        max_chars: int = 100_000,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        self._bounds.check_range("max_chars", max_chars, low=1, high=self._bounds.max_text_chars)
        model = await self.observe(session)
        if model.text.unavailable_reason:
            raise PageHandError(
                ErrorCode.TEXT_UNAVAILABLE,
                "page text is not available",
                details={"reason": model.text.unavailable_reason},
            )
        revision = model.page_revision
        start_block = 0
        start_offset = 0
        full_text = "\n".join(block.text for block in model.text.blocks)
        if cursor:
            parsed = Cursor.decode(cursor)
            parsed.check_revision(revision)
            parsed.check_position(
                max_block=max(len(model.elements), len(model.text.blocks)),
                text_length=len(full_text),
            )
            start_block = parsed.block_index
            start_offset = parsed.char_offset
        start = start_offset
        chunk = full_text[start : start + max_chars]
        next_cursor: str | None = None
        if start + len(chunk) < len(full_text):
            next_cursor = Cursor(
                page_revision=revision,
                block_index=start_block,
                char_offset=start + len(chunk),
            ).encode()
        return {
            "text": chunk,
            "total_chars": len(full_text),
            "truncated": next_cursor is not None,
            "cursor": next_cursor,
            "unavailable_reason": None,
            "empty": len(full_text) == 0,
            "snapshot_id": model.snapshot_id,
            "page_revision": revision,
            "revision": model.revision,
            "cached": model.cached,
        }

    def _cache_key(
        self,
        session: Session,
        signature: PageSignature,
        include_hidden: bool,
    ) -> CacheKey:
        preview = self._revisions.preview(session, signature)
        return CacheKey(
            session_id=session.session_id,
            tab_id=session.tab_id,
            revision_key=preview.key,
            viewport=Viewport(),
            scroll=Scroll(),
            include_hidden=include_hidden,
            text_policy_hash=TEXT_POLICY_HASH,
        )

    def _build_model(
        self,
        session: Session,
        raw: RawPage,
        max_elements: int,
        max_chars: int,
        cached: bool,
        cache_reason: str,
    ) -> PageModel:
        text = clip_text(raw.text, max_chars)
        return PageModel(
            session_id=session.session_id,
            snapshot_id=self._ids.snapshot(),
            url=raw.url,
            final_url=raw.url,
            title=raw.title,
            http_status=raw.http_status,
            ready_state=raw.ready_state,
            stable=True,
            viewport=Viewport(),
            frames=raw.frames,
            elements=raw.elements[:max_elements],
            forms=raw.forms,
            text=text,
            console=raw.console or ConsoleSummary(),
            page_errors=raw.page_errors,
            counts=raw.counts,
            warnings=raw.warnings,
            trace_seq=session.trace.seq,
            created_at=str(self._clock.now_ms()),
            cached=cached,
            cache_reason=cache_reason,
        )

    def _stamp(self, model: PageModel, revision: Revision) -> PageModel:
        return replace(
            model,
            page_revision=revision.key,
            revision=revision.to_dict(),
        )

    def _remember(self, session: Session, model: PageModel) -> None:
        self._models[session.session_id] = model

    async def _extract_with_retry(self, session: Session, options: ExtractOptions) -> RawPage:
        retryable = {
            ErrorCode.EXECUTION_CONTEXT_DESTROYED,
            ErrorCode.NAVIGATION_IN_PROGRESS,
        }
        budget = RetryBudget(self._clock, max_attempts=4, deadline_ms=8_000)
        while True:
            budget.start_attempt("extract")
            try:
                return await self._extractor.extract(session.page, options)
            except PageHandError as exc:
                if exc.code not in retryable:
                    raise
                if budget.exhausted():
                    raise PageHandError(
                        ErrorCode.RETRY_BUDGET_EXCEEDED,
                        "read retry budget exhausted",
                        details={"attempts": budget.attempts, "history": budget.history},
                    ) from exc
                if self._sleeper is not None:
                    await budget.sleep(self._sleeper)
            except Exception as exc:
                mapped = map_exception(exc, context={"url": _redact_url(session.page.url)})
                if mapped.code not in retryable:
                    raise mapped from exc
                if budget.exhausted():
                    raise PageHandError(
                        ErrorCode.RETRY_BUDGET_EXCEEDED,
                        "read retry budget exhausted",
                        details={"attempts": budget.attempts, "history": budget.history},
                    ) from exc
                if self._sleeper is not None:
                    await budget.sleep(self._sleeper)

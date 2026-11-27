"""Delta owner — bounded model window with explicit expiry semantics."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from pagehand.application.session import Session
from pagehand.domain.diff import PageDiff, diff_models
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import PageModel


@dataclass(frozen=True, slots=True)
class _Sample:
    revision_key: str
    navigation_id: str
    model: PageModel


class DeltaService:
    """Keeps the last N distinct revisions and diff them honestly."""

    def __init__(self, window: int = 20, *, max_revision_chars: int = 128) -> None:
        if window < 1 or max_revision_chars < 1:
            raise ValueError("window and max_revision_chars must be positive")
        self._window = window
        self._max_revision_chars = max_revision_chars
        self._samples: dict[str, deque[_Sample]] = {}

    def record(self, session: Session, model: PageModel) -> None:
        samples = self._samples.setdefault(session.session_id, deque(maxlen=self._window))
        sample = _Sample(
            revision_key=model.page_revision,
            navigation_id=session.navigation_id,
            model=model,
        )
        if samples and samples[-1].revision_key == model.page_revision:
            samples[-1] = sample
            return
        samples.append(sample)

    def delta(self, session: Session, since_revision: str, current: PageModel) -> PageDiff:
        if len(since_revision) > self._max_revision_chars:
            raise PageHandError(
                ErrorCode.REVISION_EXPIRED,
                "revision key is not valid",
                details={"max_chars": self._max_revision_chars, "length": len(since_revision)},
            )
        samples = self._samples.get(session.session_id, deque())
        baseline = next(
            (sample for sample in samples if sample.revision_key == since_revision),
            None,
        )
        if baseline is None:
            raise PageHandError(
                ErrorCode.REVISION_EXPIRED,
                "revision is outside the delta window",
                details={
                    "since_revision": since_revision,
                    "window": self._window,
                    "retained": len(samples),
                },
            )
        if baseline.navigation_id != session.navigation_id:
            raise PageHandError(
                ErrorCode.REVISION_EXPIRED,
                "revision belongs to another navigation",
                details={
                    "since_revision": since_revision,
                    "baseline_navigation": baseline.navigation_id,
                    "current_navigation": session.navigation_id,
                },
            )
        return diff_models(baseline.model, current)

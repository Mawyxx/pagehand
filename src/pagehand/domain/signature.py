"""Cheap full-page signature — adapter-owned identity for a revision (A39)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PageSignature:
    """Full-page identity, independent of the client's truncated view.

    Why: a revision must describe the page, not `max_elements`/`max_chars`.
    The adapter reports one cheap digest over the whole page plus the event
    counters, so changing a view budget cannot mint a different revision.
    """

    url: str
    ready_state: str = "complete"
    element_count: int = 0
    text_length: int = 0
    console_errors: int = 0
    console_warnings: int = 0
    page_errors: int = 0
    navigation_epoch: int = 0
    content_digest: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "ready_state": self.ready_state,
            "element_count": self.element_count,
            "text_length": self.text_length,
            "console_errors": self.console_errors,
            "console_warnings": self.console_warnings,
            "page_errors": self.page_errors,
            "navigation_epoch": self.navigation_epoch,
            "content_digest": self.content_digest,
        }

    def console_tuple(self) -> tuple[int, int, int]:
        return (self.console_errors, self.console_warnings, self.page_errors)

    def digest(self) -> str:
        blob = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

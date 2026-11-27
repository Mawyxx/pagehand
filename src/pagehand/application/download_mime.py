"""MIME lookup for a completed download — metadata from the network journal only.

Why: the extension is attacker-chosen and a browser download carries no response
headers in the ``Download`` object. The only honest source is an existing
``response`` record whose URL is exactly the download URL; zero or several distinct
values mean "unknown". MIME never blocks, renames or gates a download (T-1050),
so a lookup that cannot answer returns ``unknown`` instead of failing the lifecycle.
The query is bounded by a literal anchored regex and a fixed row limit; the journal
has no timestamp, so there is no time window to guess.
"""

from __future__ import annotations

import re

from pagehand.application.session import Session
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.download import MIME_SOURCE_RECORD, MIME_SOURCE_UNKNOWN
from pagehand.domain.errors import PageHandError
from pagehand.domain.network_filter import compile_filter
from pagehand.ports.network import NetworkRecorder

MIME_SCAN_LIMIT = 32


class DownloadMime:
    """Resolve one download URL to a unique non-empty ``mime_type``, or unknown."""

    def __init__(
        self,
        recorder: NetworkRecorder | None = None,
        *,
        bounds: NetworkBounds | None = None,
    ) -> None:
        self._recorder = recorder
        self._bounds = bounds or NetworkBounds()

    def mime_for(self, session: Session, url: str) -> tuple[str | None, str]:
        """``(mime, "network_record")`` for one distinct value, else ``(None, "unknown")``."""
        recorder = self._recorder
        if recorder is None or not url:
            return (None, MIME_SOURCE_UNKNOWN)
        pattern = "^" + re.escape(url) + "$"
        if len(pattern) > self._bounds.regex_max:
            # A URL that cannot be expressed inside the bounded regex is not a
            # reason to fail a download; the answer is an honest "unknown".
            return (None, MIME_SOURCE_UNKNOWN)
        try:
            compiled = compile_filter(
                {"url_regex": pattern, "kind": "http"},
                bounds=self._bounds,
            )
            page = recorder.query(
                session.session_id,
                compiled,
                limit=MIME_SCAN_LIMIT,
                after_seq=0,
                network_seq=session.network_seq,
            )
        except PageHandError:
            return (None, MIME_SOURCE_UNKNOWN)
        found = {record.mime_type.strip() for record in page.records if record.mime_type.strip()}
        if len(found) == 1 and not page.truncated:
            return (found.pop(), MIME_SOURCE_RECORD)
        return (None, MIME_SOURCE_UNKNOWN)


__all__ = ["MIME_SCAN_LIMIT", "DownloadMime"]

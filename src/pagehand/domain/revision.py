"""Page revision — one pure identity for what the page currently is."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RevisionComponents:
    """Everything that makes two observations different truths."""

    session_id: str
    tab_id: str
    navigation_id: str
    url: str
    dom_signature: str
    network_seq: int
    console_seq: int
    trace_seq: int

    def to_dict(self) -> dict[str, object]:
        return {
            "session_id": self.session_id,
            "tab_id": self.tab_id,
            "navigation_id": self.navigation_id,
            "url": self.url,
            "dom_signature": self.dom_signature,
            "network_seq": self.network_seq,
            "console_seq": self.console_seq,
            "trace_seq": self.trace_seq,
        }


@dataclass(frozen=True, slots=True)
class Revision:
    """A monotonic, never-reused observation identity per session."""

    session_id: str
    ordinal: int
    key: str
    components: RevisionComponents

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "ordinal": self.ordinal,
            "session_id": self.session_id,
            "components": self.components.to_dict(),
        }


def revision_key(components: RevisionComponents) -> str:
    """Derive a stable key from the components only (same truth, same key)."""
    blob = json.dumps(components.to_dict(), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    return f"rev_{digest[:24]}"

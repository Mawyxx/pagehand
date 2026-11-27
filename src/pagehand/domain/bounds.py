"""Bounds and cursors — the single owner of limits and pagination validation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from pagehand.domain.cursor_token import decode_token, encode_token
from pagehand.domain.errors import ErrorCode, PageHandError


@dataclass(frozen=True, slots=True)
class Bounds:
    max_elements: int = 2_000
    max_text_chars: int = 100_000
    max_json_bytes: int = 2_000_000
    max_actions: int = 100
    max_timeout_ms: int = 120_000
    max_scroll_delta: int = 1_000_000
    settle_ms: int = 400
    quiet_ms: int = 500
    max_retries: int = 3
    max_text_block_chars: int = 4_000
    cache_ttl_ms: int = 30_000
    cache_entries: int = 32
    delta_window: int = 20
    max_revision_chars: int = 128
    event_ring: int = 2_000
    event_settle_ms: int = 400
    event_pull_max: int = 200
    observe_text_chars: int = 4_096
    observe_elements: int = 50
    snapshot_text_chars: int = 16_384
    snapshot_elements: int = 300
    find_limit: int = 20
    find_limit_max: int = 200
    outline_depth: int = 3
    outline_nodes: int = 200
    ax_nodes: int = 500
    ax_nodes_max: int = 2_000
    collect_pages: int = 20
    collect_pages_max: int = 100
    collect_items: int = 1_000
    collect_items_max: int = 10_000
    foreach_items_max: int = 10_000
    artifact_inline_rows: int = 100
    artifact_max_bytes: int = 8_000_000
    dispatch_ttl_ms: int = 60_000
    note_max_chars: int = 2_000
    note_max_count: int = 100

    def check_collect(self, max_pages: int, max_items: int) -> tuple[int, int]:
        self.check_range("max_pages", max_pages, low=1, high=self.collect_pages_max)
        self.check_range("max_items", max_items, low=1, high=self.collect_items_max)
        return max_pages, max_items

    def check_foreach(self, count: int) -> int:
        return self.check_range("items", count, low=0, high=self.foreach_items_max)

    def check_range(self, name: str, value: int, *, low: int, high: int) -> int:
        if value < low or value > high:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                f"{name} out of range",
                details={"param": name, "value": value, "min": low, "max": high},
            )
        return value

    def check_timeout(self, timeout_ms: int) -> int:
        return self.check_range("timeout_ms", timeout_ms, low=1, high=self.max_timeout_ms)

    def check_observe(self, max_elements: int, max_chars: int) -> tuple[int, int]:
        self.check_range("max_elements", max_elements, low=1, high=self.max_elements)
        self.check_range("max_chars", max_chars, low=1, high=self.max_text_chars)
        return max_elements, max_chars

    def clamp_text(self, text: str, limit: int | None = None) -> tuple[str, bool]:
        cap = self.max_text_chars if limit is None else min(limit, self.max_text_chars)
        if len(text) <= cap:
            return text, False
        return text[:cap], True


@dataclass(frozen=True, slots=True)
class NetworkBounds:
    """M4 network limits — data only; checks live at the service boundary (A42)."""

    ring_size: int = 2_000
    ring_cap: int = 10_000
    page_default: int = 100
    page_max: int = 1_000
    body_default: int = 262_144
    body_cap: int = 2_097_152
    body_capture_max: int = 2_097_152
    body_artifact_max: int = 67_108_864
    # A56: one WebSocket frame is metadata-sized; a larger callback is rejected
    # at the ingest edge instead of being admitted. The configured
    # ``frame_payload_max`` is the active limit and may not exceed the absolute
    # design ceiling (512 KiB).
    frame_payload_max: int = 65_536
    frame_payload_cap: int = 524_288
    regex_max: int = 512
    glob_max: int = 512
    filter_values_max: int = 100
    record_url_max: int = 8_000
    header_name_max: int = 256
    header_value_max: int = 8_192
    header_count_max: int = 100
    redirect_count_max: int = 20
    timing_keys_max: int = 64
    retention_days: int = 7
    # A63/ADR 0065: retention is capped by design, never silently clamped.
    retention_days_cap: int = 30
    # P1 journal byte budget: bodies kept inline in the ring are bounded per
    # session; overflow spills to the body store (or is marked truncated).
    body_bytes_max: int = 67_108_864
    body_bytes_cap: int = 536_870_912
    # Durable NDJSON segment bound; overflow stops writing with an honest flag.
    disk_bytes_max: int = 67_108_864
    disk_bytes_cap: int = 536_870_912
    # Retention sweeps also bound the artifact directories by total bytes.
    export_total_bytes_max: int = 268_435_456
    body_total_bytes_max: int = 536_870_912


MAX_CURSOR_OFFSET = 10_000_000
MAX_REVISION_CHARS = 256


def _cursor_invalid(value: object) -> PageHandError:
    return PageHandError(
        ErrorCode.CURSOR_INVALID,
        "cursor is invalid",
        details={"cursor": str(value)[:120]},
    )


def _is_offset(value: object) -> bool:
    return (
        isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_CURSOR_OFFSET
    )


@dataclass(frozen=True, slots=True)
class Cursor:
    page_revision: str
    block_index: int = 0
    char_offset: int = 0

    def encode(self) -> str:
        return encode_token(
            {
                "r": self.page_revision,
                "b": self.block_index,
                "c": self.char_offset,
            }
        )

    @classmethod
    def decode(cls, value: str) -> Cursor:
        data = decode_token(value)
        if data is None:
            raise _cursor_invalid(value)
        revision = data.get("r")
        block_index = data.get("b")
        char_offset = data.get("c")
        if not isinstance(revision, str) or len(revision) > MAX_REVISION_CHARS:
            raise _cursor_invalid(value)
        if not _is_offset(block_index) or not _is_offset(char_offset):
            raise _cursor_invalid(value)
        return cls(
            page_revision=revision,
            block_index=cast(int, block_index),
            char_offset=cast(int, char_offset),
        )

    def check_revision(self, current: str) -> None:
        if self.page_revision != current:
            raise PageHandError(
                ErrorCode.CURSOR_INVALID,
                "cursor belongs to an older page revision",
                details={"cursor_revision": self.page_revision, "current": current},
            )

    def check_position(self, *, max_block: int, text_length: int) -> None:
        """A cursor must address an existing block and an existing character (A42)."""
        if self.block_index < 0 or self.block_index > max_block:
            raise PageHandError(
                ErrorCode.CURSOR_INVALID,
                "cursor block offset is out of range",
                details={"block": self.block_index, "max_block": max_block},
            )
        if self.char_offset < 0 or self.char_offset > text_length:
            raise PageHandError(
                ErrorCode.CURSOR_INVALID,
                "cursor character offset is out of range",
                details={"char_offset": self.char_offset, "text_length": text_length},
            )

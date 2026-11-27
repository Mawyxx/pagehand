"""Streaming HAR/NDJSON writer — complete records, honest byte bounds.

Separated from ``network_export.py`` so the service stays a thin journal/bounds
owner and this module owns only line and entry framing. One rule: a record is
written whole or not at all. A body larger than the remaining budget is omitted
with an explicit marker only for the first record (so an oversized single body
still yields an honest file); otherwise the export stops at the previous
complete boundary. A half line or half entry is never written.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

from pagehand.application.network_har import HAR_SUFFIX, har_entry
from pagehand.application.network_views import read_range
from pagehand.domain.network import NetworkRecord
from pagehand.domain.network_body import RecordBody, encode_body
from pagehand.ports.network import BodyStore

_EXPORT_COMMENT = "body omitted at the export max_bytes bound"


@dataclass(slots=True)
class ExportProgress:
    records: int = 0
    truncated: bool = False


class NetworkExportWriter:
    """Frames records into complete NDJSON lines or HAR entries."""

    def __init__(
        self,
        *,
        bodies: BodyStore | None,
        include_bodies: bool,
        limit: int,
        progress: ExportProgress,
    ) -> None:
        self._bodies = bodies
        self._include_bodies = include_bodies
        self._limit = limit
        self._progress = progress

    # -- NDJSON -------------------------------------------------------------

    def ndjson(self, records: Iterator[NetworkRecord]) -> Iterator[bytes]:
        used = 0
        for record in records:
            remaining = self._limit - used
            if remaining <= 0:
                self._progress.truncated = True
                break
            line, omitted = self._line(record, remaining, self._include_bodies)
            if omitted and self._progress.records > 0:
                # Do not start a record whose body cannot be represented: stop
                # at the previous complete line instead.
                self._progress.truncated = True
                break
            if len(line) > remaining:
                sparse = self._sparse_line(record, remaining)
                if sparse is None:
                    self._progress.truncated = True
                    break
                line = sparse
                omitted = True
            self._progress.records += 1
            used += len(line)
            yield line
            if omitted:
                self._progress.truncated = True
                break

    def _line(self, record: NetworkRecord, budget: int, include_bodies: bool) -> tuple[bytes, bool]:
        payload = record.to_dict()
        if not include_bodies:
            payload.pop("body_ref", None)
            return _dump(payload) + b"\n", False
        payload["body_encoding"] = "base64"
        omitted = False
        body_text, body_reason = _body_text(self._bodies, record.response_body, budget)
        request_text, request_reason = _body_text(self._bodies, record.request_body, budget)
        if body_text is not None:
            payload["body_b64"] = body_text
        elif body_reason == "export_cap":
            payload["body_omitted"] = "export_cap"
            omitted = True
        if request_text is not None:
            payload["request_body_b64"] = request_text
        elif request_reason == "export_cap":
            payload["request_body_omitted"] = "export_cap"
            omitted = True
        return _dump(payload) + b"\n", omitted

    def _sparse_line(self, record: NetworkRecord, budget: int) -> bytes | None:
        if not self._include_bodies:
            return None
        payload = record.to_dict()
        payload.pop("body_ref", None)
        if record.response_body.available:
            payload["body_omitted"] = "export_cap"
        if record.request_body.available:
            payload["request_body_omitted"] = "export_cap"
        line = _dump(payload) + b"\n"
        return line if len(line) <= budget else None

    # -- HAR ----------------------------------------------------------------

    def har(
        self, records: Iterator[NetworkRecord], *, started: str, prefix: bytes
    ) -> Iterator[bytes]:
        used = len(prefix)
        yield prefix
        first = True
        for record in records:
            remaining = self._limit - used - len(HAR_SUFFIX)
            if remaining <= 0:
                self._progress.truncated = True
                break
            entry, omitted = self._entry(record, started, remaining, self._include_bodies)
            if omitted and self._progress.records > 0:
                self._progress.truncated = True
                break
            chunk = _dump(entry)
            if not first:
                chunk = b"," + chunk
            if len(chunk) > remaining:
                sparse_entry = self._sparse_entry(record, started)
                if sparse_entry is None:
                    self._progress.truncated = True
                    break
                chunk = _dump(sparse_entry)
                if len(chunk) + (0 if first else 1) > remaining:
                    self._progress.truncated = True
                    break
                chunk = chunk if first else b"," + chunk
                omitted = True
            self._progress.records += 1
            used += len(chunk)
            yield chunk
            first = False
            if omitted:
                self._progress.truncated = True
                break
        yield HAR_SUFFIX

    def _entry(
        self,
        record: NetworkRecord,
        started: str,
        budget: int,
        include_bodies: bool,
    ) -> tuple[dict[str, object], bool]:
        if not include_bodies:
            return har_entry(record, started=started), False
        body_text, body_reason = _body_text(self._bodies, record.response_body, budget)
        request_text, request_reason = _body_text(self._bodies, record.request_body, budget)
        omitted = body_reason == "export_cap" or request_reason == "export_cap"
        entry = har_entry(
            record,
            started=started,
            response_text=body_text,
            request_text=request_text,
            response_comment=_comment(record.response_body, body_reason),
            request_comment=_comment(record.request_body, request_reason),
        )
        return entry, omitted

    def _sparse_entry(self, record: NetworkRecord, started: str) -> dict[str, object] | None:
        if not self._include_bodies:
            return None
        return har_entry(
            record,
            started=started,
            response_comment=_EXPORT_COMMENT if record.response_body.available else None,
            request_comment=_EXPORT_COMMENT if record.request_body.available else None,
        )


def _body_text(
    bodies: BodyStore | None, body: RecordBody, budget: int
) -> tuple[str | None, str | None]:
    if not body.available:
        return None, "not_captured"
    if body.size == 0:
        return "", None
    if b64_bytes(body.size) > budget:
        return None, "export_cap"
    if body.data is not None:
        return encode_body(body.data), None
    if body.ref is None:
        return None, "unavailable"
    return encode_body(read_range(bodies, body.ref, 0, body.size)), None


def _comment(body: RecordBody, reason: str | None) -> str | None:
    if body.truncated:
        return f"body truncated at the capture cap (captured {body.size} bytes)"
    if reason == "export_cap":
        return _EXPORT_COMMENT
    return None


def _dump(payload: dict[str, object]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def b64_bytes(size: int) -> int:
    """Exact base64 length for ``size`` decoded bytes."""
    return 4 * ((size + 2) // 3)


def started_at() -> str:
    """One honest export instant; the journal stores durations, not timestamps."""
    now = datetime.now(UTC)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


__all__ = ["ExportProgress", "NetworkExportWriter", "b64_bytes", "started_at"]

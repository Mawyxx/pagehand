"""Download projections — the agent-visible record, list, policy and security views.

Why a separate owner: every ``page_capture`` result is assembled here, so field
names, truncation flags and the ``data:`` omission are decided once (A21/T-1006).
The projection is pure: no store, no clock, no filesystem. Records are bounded as
ARCH-DOWNLOADS §7 requires — ``suggested_filename`` ≤ 1024, ``url``/``page_url``
≤ 4096, both with an explicit truncation flag, and a ``data:`` URL is replaced by
``data:[omitted]`` because its bytes are the file (ADR 0060).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from pagehand.domain.cursor_token import decode_token, encode_token
from pagehand.domain.download import (
    DownloadDiagnostics,
    DownloadLedger,
    DownloadPolicy,
    DownloadRecord,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.downloads import DeletedDownload, DownloadUsage, SavedDownload
from pagehand.ports.secure_file import FileSecurity

MAX_SUGGESTED_CHARS = 1_024
MAX_URL_CHARS = 4_096
_URL_KINDS = frozenset({"http", "https", "blob", "data"})
# Constant quarantine facts: the slice never opens, executes or uploads a file.
QUARANTINE = True
AUTO_OPEN = False
UPLOAD = False
EXECUTE = False
EXTENSIONS = "any"


def url_kind(url: str) -> str:
    """One bounded classifier: http/https/blob/data, everything else ``other``."""
    try:
        scheme = urlsplit(url).scheme.lower()
    except ValueError:
        return "other"
    return scheme if scheme in _URL_KINDS else "other"


def _bounded(value: str, cap: int) -> tuple[str, bool]:
    if len(value) <= cap:
        return value, False
    return value[:cap], True


def _url_value(url: str) -> str:
    """A ``data:`` URL is its own bytes; the record keeps the fact, not the payload."""
    return "data:[omitted]" if url_kind(url) == "data" else url


@dataclass(frozen=True, slots=True)
class DownloadCursor:
    """Opaque position: the ``seq`` of the last row the caller has seen."""

    seq: int

    def encode(self) -> str:
        return encode_token({"q": self.seq})

    @classmethod
    def decode(cls, value: str) -> DownloadCursor:
        data = decode_token(value)
        seq = data.get("q") if data is not None else None
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise PageHandError(
                ErrorCode.CURSOR_INVALID,
                "download cursor is invalid",
                details={"cursor": str(value)[:120]},
            )
        return cls(seq=seq)


@dataclass(frozen=True, slots=True)
class SavedDownloadResult:
    """The typed save outcome the application returns to the transport."""

    download_id: str
    saved: SavedDownload
    mime: str | None
    mime_source: str
    already_saved: bool


def record_view(record: DownloadRecord) -> dict[str, object]:
    """One bounded record; no value is silently dropped or silently rewritten."""
    suggested, suggested_truncated = _bounded(record.suggested_filename, MAX_SUGGESTED_CHARS)
    url, url_truncated = _bounded(_url_value(record.url), MAX_URL_CHARS)
    page_url, page_truncated = _bounded(_url_value(record.page_url), MAX_URL_CHARS)
    return {
        "download_id": record.download_id,
        "seq": record.seq,
        "state": record.state.value,
        "suggested_filename": suggested,
        "suggested_truncated": suggested_truncated,
        "filename": record.filename,
        "url": url,
        "url_kind": url_kind(record.url),
        "url_truncated": url_truncated or page_truncated,
        "page_url": page_url,
        "at_ms": record.at_ms,
        "completed_ms": record.completed_ms,
        "bytes": record.bytes,
        "sha256": record.sha256,
        "mime": record.mime,
        "mime_source": record.mime_source,
        "path": record.path,
        "reason": record.reason,
    }


def list_view(
    records: list[DownloadRecord],
    *,
    next_cursor: str | None,
    has_more: bool,
    policy: dict[str, object],
) -> dict[str, object]:
    """One page; ``has_more``/``next_cursor`` never disagree with the rows."""
    return {
        "downloads": [record_view(record) for record in records],
        "count": len(records),
        "next_cursor": next_cursor,
        "has_more": has_more,
        "policy": policy,
    }


def policy_short(
    policy: DownloadPolicy,
    *,
    ledger: DownloadLedger,
    usage: DownloadUsage,
) -> dict[str, object]:
    """The short list form (docs/API-DOWNLOADS.md §1.1): caps + used bytes/files."""
    return {
        "enabled": policy.enabled,
        "max_bytes": policy.max_bytes,
        "max_files": policy.max_files,
        "quota_bytes": policy.quota_bytes,
        "retention_ms": policy.retention_ms,
        "used_files": usage.published_files + ledger.byte_owning(),
        "used_bytes": usage.published_bytes,
    }


def _staging_bytes(ledger: DownloadLedger, usage: DownloadUsage, context_mode: str) -> int:
    """Persistent staging is on disk; an ephemeral engine temp is outside the jail."""
    return usage.staging_bytes if context_mode == "persistent" else ledger.unsaved_bytes()


def policy_view(
    policy: DownloadPolicy,
    *,
    ledger: DownloadLedger,
    usage: DownloadUsage,
    diagnostics: DownloadDiagnostics,
    context_mode: str,
) -> dict[str, object]:
    """The full read-only policy: caps, disk truth and bounded diagnostics."""
    payload = policy_short(policy, ledger=ledger, usage=usage)
    persistent = context_mode == "persistent"
    payload.update(
        {
            "root": policy.root,
            "staging_ttl_ms": policy.staging_ttl_ms,
            "staging_mode": "persistent" if persistent else "engine_temp",
            "engine_temp_outside_jail": not persistent,
            "extensions": EXTENSIONS,
            "quarantine": QUARANTINE,
            "auto_open": AUTO_OPEN,
            "upload": UPLOAD,
            "execute": EXECUTE,
            "staging_bytes": _staging_bytes(ledger, usage, context_mode),
            "diagnostics": {
                "early_dropped": diagnostics.early_dropped,
                "popup_rejected": diagnostics.popup_rejected,
                "late_callbacks": diagnostics.late_callbacks,
                "records_evicted": ledger.records_evicted,
                "sweep_truncated": diagnostics.sweep_truncated,
                "last_sweep_ms": diagnostics.last_sweep_ms,
            },
        }
    )
    return payload


def security_view(security: FileSecurity) -> dict[str, object]:
    """The read-back protection fact, never the requested mode."""
    return {
        "mechanism": security.mechanism,
        "verified": security.verified,
        "mode": security.mode,
        "aces": list(security.aces),
    }


def save_view(result: SavedDownloadResult) -> dict[str, object]:
    """The ``download_save`` result: complete values plus the verified security fact."""
    return {
        "download_id": result.download_id,
        "state": "saved",
        "filename": result.saved.filename,
        "path": result.saved.path,
        "bytes": result.saved.bytes,
        "sha256": result.saved.sha256,
        "mime": result.mime,
        "already_saved": result.already_saved,
        "quarantine": QUARANTINE,
        "auto_open": AUTO_OPEN,
        "upload": UPLOAD,
        "security": security_view(result.saved.security),
    }


def delete_view(download_id: str | None, deleted: DeletedDownload) -> dict[str, object]:
    """The ``download_delete`` result; a missing leaf never claims freed bytes."""
    payload: dict[str, object] = {
        "download_id": download_id,
        "deleted": deleted.deleted > 0,
        "files_deleted": deleted.deleted,
        "bytes_freed": deleted.bytes_freed,
        "truncated": deleted.truncated,
        "remaining": deleted.remaining,
    }
    if deleted.already_deleted:
        payload["already_deleted"] = True
    return payload


__all__ = [
    "AUTO_OPEN",
    "EXECUTE",
    "EXTENSIONS",
    "MAX_SUGGESTED_CHARS",
    "MAX_URL_CHARS",
    "QUARANTINE",
    "UPLOAD",
    "DownloadCursor",
    "SavedDownloadResult",
    "delete_view",
    "list_view",
    "policy_short",
    "policy_view",
    "record_view",
    "save_view",
    "security_view",
    "url_kind",
]

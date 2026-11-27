"""Boundary safety policy — navigation schemes and upload paths (A18/A41/A61).

Why: `page_nav` must not turn the browser into a local-file reader, and
`upload` must not read an arbitrary host file. Both checks live here so the
application layer has one owner per policy; adapters only execute the result.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError

_MAX_URL = 2_048
_NAV_SCHEMES = frozenset({"http", "https", "data", "about"})
_UPLOAD_EXTENSIONS = frozenset(
    {".csv", ".gif", ".jpeg", ".jpg", ".json", ".pdf", ".png", ".txt", ".webp", ".xml"}
)


def check_navigation_url(url: str) -> str:
    """Allowlist navigation schemes; `file:`/`javascript:` are rejected (A18)."""
    candidate = url.strip()
    if not candidate or len(candidate) > _MAX_URL:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "navigation url is missing or too long",
            details={"max_chars": _MAX_URL},
        )
    parts = urlsplit(candidate)
    scheme = parts.scheme.lower()
    if scheme not in _NAV_SCHEMES:
        raise PageHandError(
            ErrorCode.POLICY_BLOCKED,
            "navigation scheme is not allowed",
            details={"scheme": scheme, "allowed": sorted(_NAV_SCHEMES)},
        )
    if scheme in {"http", "https"} and not parts.netloc:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "navigation url has no host",
            details={"scheme": scheme},
        )
    if scheme == "data" and not candidate.lower().startswith("data:text/html"):
        raise PageHandError(
            ErrorCode.POLICY_BLOCKED,
            "only data:text/html navigation is allowed",
            details={"scheme": scheme},
        )
    if scheme == "about" and candidate.lower() != "about:blank":
        raise PageHandError(
            ErrorCode.POLICY_BLOCKED,
            "only about:blank navigation is allowed",
            details={"scheme": scheme},
        )
    return candidate


def check_upload_path(
    file_ref: str,
    *,
    root: Path,
    extensions: frozenset[str] = _UPLOAD_EXTENSIONS,
    max_bytes: int = 25_000_000,
) -> str:
    """Resolve an upload inside the configured root, with size/ext allowlists."""
    if not file_ref or not file_ref.strip():
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "upload file_ref is required")
    if max_bytes < 1:
        raise PageHandError(ErrorCode.CONFIG_INVALID, "upload max_bytes must be positive")
    base = root.resolve()
    raw = Path(file_ref.strip())
    candidate = raw if raw.is_absolute() else base / raw
    try:
        target = candidate.resolve()
    except (OSError, RuntimeError) as exc:
        raise PageHandError(
            ErrorCode.POLICY_BLOCKED,
            "upload path cannot be resolved",
            details={"file_ref": file_ref},
        ) from exc
    if not target.is_relative_to(base):
        raise PageHandError(
            ErrorCode.POLICY_BLOCKED,
            "upload path escapes the configured root",
            details={"file_ref": file_ref, "root": str(base)},
        )
    if not target.is_file():
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "upload file does not exist",
            details={"file_ref": file_ref},
        )
    if target.suffix.lower() not in extensions:
        raise PageHandError(
            ErrorCode.POLICY_BLOCKED,
            "upload extension is not allowed",
            details={"suffix": target.suffix.lower(), "allowed": sorted(extensions)},
        )
    size = target.stat().st_size
    if size < 1 or size > max_bytes:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "upload size is out of range",
            details={"bytes": size, "max_bytes": max_bytes},
        )
    return str(target)


def upload_extensions() -> frozenset[str]:
    return _UPLOAD_EXTENSIONS

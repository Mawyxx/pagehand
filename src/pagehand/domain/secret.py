"""Secret handle rules — TTL, origin normalisation and field binding (pure).

Why: a one-shot credential must never leak through a lookalike origin or an
unrelated form field. Normalisation and matching live here so the application
cannot grow a second, weaker copy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.redact import is_sensitive

DEFAULT_SECRET_TTL_MS = 5 * 60 * 1_000
MAX_SECRET_TTL_MS = 60 * 60 * 1_000
MAX_SECRET_VALUE_BYTES = 64 * 1024
MAX_SECRET_ORIGINS = 10
MAX_SECRET_FIELDS = 20
_REF = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_ORIGIN = re.compile(r"^https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?$")
_FIELD = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_SECRET_AUTOCOMPLETE = re.compile(r"(password|one-time-code|cc-(number|csc|exp))", re.IGNORECASE)


def secret_bound(
    *,
    type_attr: str = "",
    name: str = "",
    ident: str = "",
    placeholder: str = "",
    autocomplete: str = "",
    testid: str = "",
) -> bool:
    """Python owner for "mask this field" (mirrors the extractor's runtime rule).

    Attribute-only: the value is never read. Password type, credential
    autocomplete tokens and token/otp/api-key names are all secret-bound.
    """
    if type_attr.strip().lower() == "password":
        return True
    if _SECRET_AUTOCOMPLETE.search(autocomplete or ""):
        return True
    marker = " ".join((name, ident, placeholder, testid))
    return is_sensitive(marker)


@dataclass(frozen=True, slots=True)
class SecretRecord:
    handle: str
    label: str
    origins: tuple[str, ...]
    fields: tuple[str, ...]
    created_ms: int
    expires_ms: int
    value: bytearray = field(repr=False, compare=False)
    used: bool = False

    def expired(self, now_ms: int) -> bool:
        return now_ms >= self.expires_ms

    def metadata(self) -> dict[str, object]:
        return {
            "handle": self.handle,
            "label": self.label,
            "allowed_origins": list(self.origins),
            "allowed_fields": list(self.fields),
            "created_ms": self.created_ms,
            "expires_ms": self.expires_ms,
            "single_use": True,
        }


def secret_ttl(ttl_ms: int | None) -> int:
    chosen = DEFAULT_SECRET_TTL_MS if ttl_ms is None else ttl_ms
    if isinstance(chosen, bool) or not isinstance(chosen, int) or chosen <= 0:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "secret ttl must be a positive integer",
            details={"param": "ttl_ms", "max": MAX_SECRET_TTL_MS},
        )
    if chosen > MAX_SECRET_TTL_MS:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "secret ttl exceeds the one hour cap",
            details={"param": "ttl_ms", "max": MAX_SECRET_TTL_MS},
        )
    return chosen


def _text_field(item: dict[str, object], key: str) -> str:
    value = item.get(key)
    return "" if value is None else str(value)


def masked_item(item: dict[str, object]) -> bool:
    """Adapter-facing wrapper: decide masking from a raw element dict."""
    return bool(item.get("masked", False)) or secret_bound(
        type_attr=_text_field(item, "type"),
        name=_text_field(item, "name"),
        ident=_text_field(item, "id"),
        placeholder=_text_field(item, "placeholder"),
        autocomplete=_text_field(item, "autocomplete"),
        testid=_text_field(item, "testid") or _text_field(item, "data-testid"),
    )


def validate_origins(origins: object) -> tuple[str, ...]:
    if not isinstance(origins, list) or not origins:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "allowed_origins must be a non-empty list",
            details={"param": "allowed_origins"},
        )
    if len(origins) > MAX_SECRET_ORIGINS:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "too many allowed origins",
            details={"param": "allowed_origins", "max": MAX_SECRET_ORIGINS},
        )
    normalized: list[str] = []
    for item in origins:
        origin = normalize_origin(item)
        if origin not in normalized:
            normalized.append(origin)
    return tuple(normalized)


def validate_fields(fields: object) -> tuple[str, ...]:
    if fields is None:
        return ()
    if not isinstance(fields, list):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "allowed_fields must be a list",
            details={"param": "allowed_fields"},
        )
    if len(fields) > MAX_SECRET_FIELDS:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "too many allowed fields",
            details={"param": "allowed_fields", "max": MAX_SECRET_FIELDS},
        )
    normalized: list[str] = []
    for item in fields:
        if not isinstance(item, str) or _FIELD.fullmatch(item) is None:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "allowed field name is invalid",
                details={"param": "allowed_fields"},
            )
        normalized.append(item)
    return tuple(normalized)


def validate_ref(ref: object) -> str:
    if not isinstance(ref, str) or _REF.fullmatch(ref) is None:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "secret source reference is invalid",
            details={"param": "name"},
        )
    return ref


def normalize_origin(raw: object) -> str:
    if not isinstance(raw, str) or not raw:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "origin must be an absolute http(s) origin",
            details={"param": "origin"},
        )
    candidate = raw.strip().rstrip("/")
    candidate = re.sub(r"^([A-Za-z]+)://", lambda match: match.group(1).lower() + "://", candidate)
    if _ORIGIN.fullmatch(candidate) is None:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "origin must be scheme://host[:port] with no path",
            details={"param": "origin"},
        )
    parts = urlsplit(candidate)
    host = (parts.hostname or "").lower()
    if not host:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "origin host is missing",
            details={"param": "origin"},
        )
    port = parts.port
    scheme = parts.scheme.lower()
    default = 443 if scheme == "https" else 80
    return f"{scheme}://{host}" if port in (None, default) else f"{scheme}://{host}:{port}"


def origin_of_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return ""
    return normalize_origin(f"{parts.scheme}://{parts.netloc}")


def origin_allowed(record: SecretRecord, origin: str) -> bool:
    return bool(origin) and origin in record.origins


def field_allowed(record: SecretRecord, field_name: str | None) -> bool:
    if not record.fields:
        return True
    return field_name is not None and field_name in record.fields


def validate_value(value: bytes) -> bytearray:
    if not isinstance(value, bytes) or not value:
        raise PageHandError(ErrorCode.SECRET_HANDLE_INVALID, "secret source returned no value")
    if len(value) > MAX_SECRET_VALUE_BYTES:
        raise PageHandError(
            ErrorCode.STORAGE_TOO_LARGE,
            "secret value exceeds the handle cap",
            details={"bytes": len(value), "limit": MAX_SECRET_VALUE_BYTES},
        )
    return bytearray(value)


def zeroize(buffer: bytearray) -> None:
    for index in range(len(buffer)):
        buffer[index] = 0
    buffer.clear()

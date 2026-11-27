"""Typed value coercion — deterministic, bounded, never silently wrong (A34/A42)."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from pagehand.domain.extraction import FieldSpec
from pagehand.domain.redact import is_sensitive
from pagehand.domain.regex import SafeRegex

_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
_MONEY = re.compile(
    r"^(?P<sym>[$€£¥])?\s*(?P<num>-?\d{1,12}(?:[.,]\d{3})*(?:[.,]\d{1,2})?)\s*"
    r"(?P<code>[A-Za-z]{3})?$"
)
_CURRENCY_SYMBOL = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}
_TRUE = frozenset({"true", "yes", "1", "on"})
_FALSE = frozenset({"false", "no", "0", "off"})
_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d.%m.%Y", "%m/%d/%Y", "%d %b %Y", "%b %d, %Y")
_MAX_ABS_NUMBER = 1e15
_MAX_INTEGER = 2**53
_MAX_URL = 2_048


@dataclass(frozen=True, slots=True)
class Coerced:
    ok: bool
    value: object = None
    reason: str = ""
    message: str = ""


def _ok(value: object) -> Coerced:
    return Coerced(ok=True, value=value)


def _bad(reason: str, message: str) -> Coerced:
    return Coerced(ok=False, reason=reason, message=message)


def missing_policy(field: FieldSpec) -> str:
    return field.on_missing or ("error" if field.required else "null")


def invalid_policy(field: FieldSpec) -> str:
    return field.on_invalid or "error"


def is_auto_sensitive(name: str, selector: str = "") -> bool:
    """Sensitive by name/selector is never includable, only maskable (SECURITY-M2).

    The deny-list is owned once by `redact.is_sensitive`; extraction adds no
    second, weaker list (A39).
    """
    return is_sensitive(name) or is_sensitive(selector)


def _as_string(field: FieldSpec, text: str, base_url: str) -> Coerced:
    return _ok(text)


def _as_number(field: FieldSpec, text: str, base_url: str) -> Coerced:
    cleaned = text.replace(",", "").replace("\u00a0", "").strip()
    if not _NUMBER.match(cleaned):
        return _bad("invalid", "value is not a number")
    value = float(cleaned)
    if not math.isfinite(value) or abs(value) > _MAX_ABS_NUMBER:
        return _bad("invalid", "number is out of range")
    return _ok(value)


def _as_integer(field: FieldSpec, text: str, base_url: str) -> Coerced:
    cleaned = text.replace(",", "").replace("\u00a0", "").strip()
    if not re.match(r"^-?\d+$", cleaned):
        return _bad("invalid", "value is not an integer")
    value = int(cleaned)
    if abs(value) > _MAX_INTEGER:
        return _bad("invalid", "integer is out of range")
    return _ok(value)


def _money_amount(raw: str) -> str | None:
    text = raw.replace("\u00a0", " ").strip()
    if "," in text and "." in text:
        text = text.replace(",", "")
    elif "," in text:
        head, _, tail = text.rpartition(",")
        text = f"{head.replace(',', '')}.{tail}" if len(tail) == 2 else text.replace(",", "")
    if not _NUMBER.match(text):
        return None
    decimals = Decimal(text)
    if abs(decimals) > Decimal(10) ** 15:
        return None
    return text


def _as_money(field: FieldSpec, text: str, base_url: str) -> Coerced:
    match = _MONEY.match(text)
    if match is None:
        return _bad("invalid", "value is not money")
    amount = _money_amount(match.group("num"))
    if amount is None:
        return _bad("invalid", "money amount is out of range")
    symbol = match.group("sym") or ""
    code = (match.group("code") or "").upper()
    currency = field.currency or code or _CURRENCY_SYMBOL.get(symbol, "USD")
    return _ok({"amount": amount, "currency": currency})


def _as_date(field: FieldSpec, text: str, base_url: str) -> Coerced:
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        return _ok(parsed.isoformat())
    return _bad("invalid", "value is not a supported date")


def _as_boolean(field: FieldSpec, text: str, base_url: str) -> Coerced:
    lowered = text.casefold()
    if lowered in _TRUE:
        return _ok(True)
    if lowered in _FALSE:
        return _ok(False)
    return _bad("invalid", "value is not a boolean")


def _as_url(field: FieldSpec, text: str, base_url: str) -> Coerced:
    absolute = urljoin(base_url, text) if base_url else text
    if len(absolute) > _MAX_URL:
        return _bad("invalid", "url is too long")
    parts = urlsplit(absolute)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return _bad("invalid", "value is not an absolute http(s) url")
    return _ok(absolute)


def _as_enum(field: FieldSpec, text: str, base_url: str) -> Coerced:
    if text in field.values:
        return _ok(text)
    folded = text.casefold()
    for allowed in field.values:
        if allowed.casefold() == folded:
            return _ok(allowed)
    return _bad("invalid", "value is not in the enum")


def _as_array(field: FieldSpec, text: str, base_url: str) -> Coerced:
    separator = field.split
    if separator is None:
        separator = ";" if ";" in text else ","
    parts = [part.strip() for part in text.split(separator)]
    return _ok([part for part in parts if part])


_HANDLERS: dict[str, Callable[[FieldSpec, str, str], Coerced]] = {
    "string": _as_string,
    "number": _as_number,
    "integer": _as_integer,
    "money": _as_money,
    "date": _as_date,
    "boolean": _as_boolean,
    "url": _as_url,
    "enum": _as_enum,
    "string[]": _as_array,
}


def coerce(field: FieldSpec, raw: object, *, base_url: str = "") -> Coerced:
    if raw is None:
        return _bad("missing", "value is missing")
    text = raw if isinstance(raw, str) else str(raw)
    if field.trim:
        text = text.strip()
    if not text:
        return _bad("missing", "value is empty")
    if field.regex is not None:
        matched = SafeRegex(field.regex, group=field.regex_group).search(text)
        if matched is None:
            return _bad("invalid", "value does not match the regex")
        text = matched.strip() if field.trim else matched
        if not text:
            return _bad("missing", "regex produced an empty value")
    handler = _HANDLERS.get(field.type)
    if handler is None:
        return _bad("invalid", "unknown field type")
    return handler(field, text, base_url)


__all__ = [
    "Coerced",
    "coerce",
    "invalid_policy",
    "is_auto_sensitive",
    "missing_policy",
]

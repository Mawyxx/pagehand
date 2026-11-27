"""Find query grammar — pure filtering over the model, never page text.

Why: scanning a full snapshot to locate one control wastes context and invites
page text to act as instructions. The query grammar returns only matching ids
(A34/T-251, EVENTS §6 injection safety).
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass

from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Element

_FIELDS = ("role", "kind", "name", "id", "tag", "text", "stability", "form")
_TEXT_FIELDS = {"name", "text"}


@dataclass(frozen=True, slots=True)
class FindQuery:
    role: str | None = None
    kind: str | None = None
    name_contains: str | None = None
    element_id: str | None = None
    tag: str | None = None
    text_contains: str | None = None
    stability: str | None = None
    form: str | None = None
    limit: int = 20

    def matches(self, element: Element) -> bool:
        checks = (
            self._eq(self.role, element.role),
            self._eq(self.kind, element.kind),
            self._eq(self.tag, element.tag),
            self._eq(self.stability, element.stability),
            self._eq(self.form, element.bindings.form_id),
            self._id(element.id),
            self._contains(self.name_contains, element.name),
            self._contains(self.text_contains, element.text),
        )
        return all(checks)

    @staticmethod
    def _eq(expected: str | None, actual: str | None) -> bool:
        if expected is None:
            return True
        return actual is not None and actual.lower() == expected.lower()

    def _id(self, actual: str) -> bool:
        return self.element_id is None or self.element_id == actual

    @staticmethod
    def _contains(expected: str | None, actual: str | None) -> bool:
        if expected is None:
            return True
        return actual is not None and expected.lower() in actual.lower()


def parse_query(raw: str, bounds: Bounds) -> FindQuery:
    try:
        tokens = shlex.split(raw)
    except ValueError as exc:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "find query has unbalanced quotes",
            details={"query": raw, "allowed": list(_FIELDS) + ["limit"]},
        ) from exc
    values: dict[str, str] = {}
    limit = bounds.find_limit
    for token in tokens:
        key, operator, value = _split_token(token, raw)
        _store(values, key, operator, value, bounds)
        if key == "limit":
            limit = _parse_limit(value, bounds)
    return FindQuery(
        role=values.get("role"),
        kind=values.get("kind"),
        name_contains=values.get("name"),
        element_id=values.get("id"),
        tag=values.get("tag"),
        text_contains=values.get("text"),
        stability=values.get("stability"),
        form=values.get("form"),
        limit=limit,
    )


def find(elements: tuple[Element, ...], query: FindQuery) -> tuple[Element, ...]:
    matches = [element for element in elements if query.matches(element)]
    return tuple(matches[: query.limit])


def _split_token(token: str, raw: str) -> tuple[str, str, str]:
    for operator in ("~", "="):
        if operator in token:
            key, _, value = token.partition(operator)
            key = key.strip().lower()
            value = value.strip()
            if not key or not value:
                break
            return key, operator, value
    raise PageHandError(
        ErrorCode.TOOL_ACTION_INVALID,
        "find term must be key=value or key~value",
        details={"term": token, "query": raw, "allowed": list(_FIELDS) + ["limit"]},
    )


def _store(values: dict[str, str], key: str, operator: str, value: str, bounds: Bounds) -> None:
    if key == "limit":
        if operator != "=":
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "limit uses '='")
        return
    if key not in _FIELDS:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "unknown find field",
            details={"field": key, "allowed": list(_FIELDS) + ["limit"]},
        )
    if key in _TEXT_FIELDS and operator != "~":
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} uses '~' substring match",
            details={"field": key, "allowed": list(_FIELDS) + ["limit"]},
        )
    if len(value) > 256:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "find term is too long",
            details={"field": key, "max": 256, "length": len(value)},
        )
    values[key] = value


def _parse_limit(value: str, bounds: Bounds) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "limit must be an integer",
            details={"limit": value},
        ) from exc
    bounds.check_range("limit", limit, low=1, high=bounds.find_limit_max)
    return limit

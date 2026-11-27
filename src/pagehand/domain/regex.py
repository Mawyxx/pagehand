"""SafeRegex — bounded, ReDoS-resistant server-side transforms (A42).

Why: schemas are trusted input but a hostile regex or a huge cell must never hang
the process. Two independent guards apply:
  * deterministic validation rejects the provably exponential family before the
    engine can backtrack (nested quantifiers, ambiguous alternation under
    repetition), while allowing disjoint literal alternation such as `(a|b)+`;
  * the `regex` engine runs every match with a hard wall-clock timeout, so any
    residual ambiguous pattern is a named timeout, never a hang.
"""

from __future__ import annotations

import re

import regex

from pagehand.domain.errors import ErrorCode, PageHandError

MAX_PATTERN = 512
MAX_INPUT = 8_000
MAX_MATCHES = 1_000
MATCH_BUDGET = 4_000_000
MATCH_TIMEOUT_S = 0.05

_BACKREF = re.compile(r"\\[1-9]|\\k<|\\g<|\(\?P=")
_UNBOUNDED = frozenset({"*", "+"})
_PLAIN_ATOM = frozenset({"*", "+", "?", "{", "(", "[", "|"})
_MAX_ALTERNATIVES = 64


def _schema_invalid(message: str, **details: object) -> PageHandError:
    return PageHandError(ErrorCode.SCHEMA_INVALID, message, details=details)


def _regex_timeout(message: str, **details: object) -> PageHandError:
    return PageHandError(
        ErrorCode.EXTRACT_REGEX_TIMEOUT,
        message,
        details=details,
        retryable=False,
    )


def _quantifier_end(pattern: str, start: int) -> int | None:
    if start >= len(pattern):
        return None
    char = pattern[start]
    if char == "{":
        end = pattern.find("}", start + 1)
        if end != -1 and pattern[start + 1 : end].replace(",", "").isdigit():
            return end + 1
        return None
    if char in "*+?":
        return start + 1
    return None


def _literal_first(branch: str) -> str | None:
    """First literal character of a plain branch, or None for a lone escape."""
    if not branch:
        return None
    char = branch[0]
    if char != "\\":
        return char
    if len(branch) < 2:
        return None
    return branch[1]


def _branch_is_plain(branch: str) -> bool:
    index = 0
    while index < len(branch):
        char = branch[index]
        if char == "\\":
            index += 2
            continue
        if char in _PLAIN_ATOM:
            return False
        index += 1
    return True


def _alternatives_are_disjoint(pattern: str, start: int, end: int) -> bool:
    """True only for plain literal branches with pairwise-disjoint first chars."""
    split = _top_level_branches(pattern, start, end)
    if split is None or len(split) > _MAX_ALTERNATIVES:
        return False
    if any(not _branch_is_plain(part) for part in split):
        return False
    firsts = [_literal_first(part) for part in split]
    if any(item is None for item in firsts):
        return False
    concrete = [item for item in firsts if item is not None]
    return len(set(concrete)) == len(concrete)


def _top_level_branches(pattern: str, start: int, end: int) -> list[str] | None:
    """Split a group body on depth-0 `|`; None when the body is malformed."""
    parts: list[str] = []
    depth = 0
    begin = start
    index = start
    while index < end:
        char = pattern[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            index = _class_end(pattern, index + 1)
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return None
            depth -= 1
        elif char == "|" and depth == 0:
            parts.append(pattern[begin:index])
            begin = index + 1
        index += 1
    if depth != 0:
        return None
    parts.append(pattern[begin:end])
    return parts


def _unsafe_reason(pattern: str) -> str | None:
    """Reject the classic ambiguous constructs before the engine can backtrack.

    A parse-aware scan (not a regex on the pattern) tracks each group: an
    unbounded quantifier nested inside a quantified group is exponential.
    Alternation under repetition is allowed only when every branch is a plain
    literal and the first characters are pairwise disjoint (`(a|b)+`,
    `(cat|dog)+`); anything else is ambiguous and rejected.
    """
    stack: list[dict[str, int | bool]] = []
    index = 0
    length = len(pattern)
    while index < length:
        char = pattern[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            index = _class_end(pattern, index + 1)
            continue
        if char == "(":
            stack.append({"alternation": False, "repeat": False, "start": index + 1})
            index += 1
            continue
        if char == ")":
            reason, index = _close_group(pattern, index, stack)
            if reason is not None:
                return reason
            continue
        index = _scan_atom(pattern, index, char, stack)
    return None


def _close_group(
    pattern: str, index: int, stack: list[dict[str, int | bool]]
) -> tuple[str | None, int]:
    frame: dict[str, int | bool] = (
        stack.pop() if stack else {"alternation": False, "repeat": False, "start": index}
    )
    if stack and (frame["alternation"] or frame["repeat"]):
        stack[-1]["repeat"] = True
    end = _quantifier_end(pattern, index + 1)
    if end is None:
        return None, index + 1
    if frame["alternation"]:
        start = int(frame["start"])
        if not _alternatives_are_disjoint(pattern, start, index):
            return "ambiguous alternation under repetition", end
    if frame["repeat"]:
        return "nested quantified group", end
    if stack:
        stack[-1]["repeat"] = True
    return None, end


def _scan_atom(pattern: str, index: int, char: str, stack: list[dict[str, int | bool]]) -> int:
    if char == "|":
        if stack:
            stack[-1]["alternation"] = True
        return index + 1
    if char in _UNBOUNDED:
        if stack:
            stack[-1]["repeat"] = True
        return index + 1
    if char == "{":
        end = _quantifier_end(pattern, index)
        if end is not None:
            if stack:
                stack[-1]["repeat"] = True
            return end
    return index + 1


def _class_end(pattern: str, start: int) -> int:
    index = start
    while index < len(pattern):
        if pattern[index] == "\\":
            index += 2
            continue
        if pattern[index] == "]":
            return index + 1
        index += 1
    return index


class SafeRegex:
    """One validated pattern with explicit input, work and wall-clock budgets."""

    def __init__(self, pattern: str, *, group: int = 0) -> None:
        self.validate(pattern)
        if group < 0 or group > 99:
            raise _schema_invalid("regex group is out of range", group=group)
        compiled = regex.compile(pattern)
        if group > compiled.groups:
            raise _schema_invalid("regex group does not exist", group=group)
        self._pattern = pattern
        self._group = group
        self._compiled = compiled

    @staticmethod
    def validate(pattern: str) -> None:
        if not isinstance(pattern, str) or not pattern:
            raise _schema_invalid("regex must be a non-empty string")
        if len(pattern) > MAX_PATTERN:
            raise _schema_invalid("regex is longer than 512", length=len(pattern))
        if _BACKREF.search(pattern):
            raise _schema_invalid("regex backreferences are not allowed", pattern=pattern)
        reason = _unsafe_reason(pattern)
        if reason is not None:
            raise _schema_invalid(reason, pattern=pattern)
        try:
            regex.compile(pattern)
        except regex.error as exc:
            raise _schema_invalid("regex does not compile", pattern=pattern) from exc

    def _guard(self, text: str) -> None:
        if not isinstance(text, str):
            raise PageHandError(ErrorCode.EXTRACT_TYPE_INVALID, "regex input must be a string")
        if len(text) > MAX_INPUT:
            raise _regex_timeout(
                "regex input exceeds 8000 characters",
                reason="input",
                length=len(text),
                max=MAX_INPUT,
            )
        if len(self._pattern) * max(len(text), 1) > MATCH_BUDGET:
            raise _regex_timeout(
                "regex work budget exceeded",
                reason="budget",
                pattern=len(self._pattern),
                input=len(text),
            )

    def search(self, text: str) -> str | None:
        self._guard(text)
        try:
            match = self._compiled.search(text, timeout=MATCH_TIMEOUT_S)
        except TimeoutError as exc:
            raise _regex_timeout(
                "regex match exceeded its wall-clock budget",
                reason="timeout",
                pattern=self._pattern,
                timeout_ms=int(MATCH_TIMEOUT_S * 1000),
            ) from exc
        if match is None:
            return None
        value = match.group(self._group)
        return value if isinstance(value, str) else None

    def find_all(self, text: str, *, limit: int = MAX_MATCHES) -> tuple[str, ...]:
        if limit < 1 or limit > MAX_MATCHES:
            raise PageHandError(
                ErrorCode.EXTRACT_LIMIT,
                "regex match limit is out of range",
                details={"limit": limit, "max": MAX_MATCHES},
            )
        self._guard(text)
        found: list[str] = []
        try:
            for match in self._compiled.finditer(text, timeout=MATCH_TIMEOUT_S):
                if len(found) >= limit:
                    break
                found.append(match.group(self._group))
        except TimeoutError as exc:
            raise _regex_timeout(
                "regex match exceeded its wall-clock budget",
                reason="timeout",
                pattern=self._pattern,
                timeout_ms=int(MATCH_TIMEOUT_S * 1000),
            ) from exc
        return tuple(found)

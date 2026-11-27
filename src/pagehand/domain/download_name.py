"""Download leaf-name policy — the single, pure owner of file naming (A39/A42/A61).

Two inputs, two rules (ARCH-DOWNLOADS §5.2):

- A **browser-suggested** name is hostile data: :func:`sanitize_download_name` is
  total (never raises), deterministic and idempotent, and repairs every hostile
  form into a publishable leaf.
- A **caller-supplied** name is an agent instruction: :func:`caller_name_problem`
  is strict and never rewrites; a non-``None`` answer is refused by the tool
  boundary (``DOWNLOAD_PATH_INVALID``). A caller name longer than
  :data:`MAX_LEAF_CHARS` is refused by the argument schema first (``SCHEMA_INVALID``,
  A42/A41 order); the same fact is still reported here as ``too_long``.

Sanitizer order (frozen; each step is idempotent so the whole function is):

1. bound the input to :data:`MAX_SUGGESTED_CHARS` code points and NFKC-normalize;
2. drop ``Cc`` (control/NUL), ``Cf`` (bidi/format) and ``Cs`` (lone surrogates —
   they cannot be encoded as UTF-8, so a total function must remove them);
3. replace ``/ \\ NUL : < > " | ? *`` with ``-``;
4. strip leading dots (no hidden or ``.``/``..`` leaf);
5. strip trailing dots and spaces (Windows cannot create them);
6. repair a Windows reserved device stem before the first dot (``CON`` →
   ``CON-file``, ``CON.txt`` → ``CON-file.txt``, ``CON .txt`` → ``CON-file.txt``);
7. truncate on a code-point boundary, preserving the extension (≤
   :data:`MAX_EXT_CHARS`), to ≤ :data:`MAX_LEAF_CHARS` code points **and**
   ≤ :data:`MAX_LEAF_BYTES` UTF-8 bytes **and** ≤ :data:`MAX_LEAF_BYTES` UTF-16
   code units (one helper enforces all three: POSIX counts bytes, Windows counts
   UTF-16 units, and a leaf must publish on either);
8. fall back to ``download-<8 hex of fallback_id>`` when nothing survives.

No ``os``, no ``Path.resolve``, no filesystem probe: purity keeps the policy
testable and lets the filesystem adapter own every I/O decision.
"""

from __future__ import annotations

import hashlib
import unicodedata

MAX_LEAF_CHARS = 180
MAX_EXT_CHARS = 16
MAX_SUGGESTED_CHARS = 1024
MAX_LEAF_BYTES = 255
MAX_COLLISION_ATTEMPTS = 100

# Characters Windows refuses inside a leaf (the separators are listed too so a
# single set answers "is this leaf publishable on both platforms?").
_INVALID_CHARS = frozenset('/\\\x00:<>"|?*')
# Unicode general categories removed before any path is built.
_DROPPED_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})
_RESERVED_STEMS = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)
_HEX_DIGITS = frozenset("0123456789abcdef")


def _utf16_units(value: str) -> int:
    """UTF-16 code units: a non-BMP code point is a surrogate pair (2 units)."""
    return sum(1 if ord(char) <= 0xFFFF else 2 for char in value)


def _utf8_len(value: str) -> int:
    return len(value.encode("utf-8"))


def _fits(value: str) -> bool:
    """The one gate for POSIX bytes, Windows units and the code-point cap."""
    return (
        len(value) <= MAX_LEAF_CHARS
        and _utf8_len(value) <= MAX_LEAF_BYTES
        and _utf16_units(value) <= MAX_LEAF_BYTES
    )


def split_leaf(name: str) -> tuple[str, str]:
    """Split ``stem``/``extension`` at the last dot; the dot stays in the suffix."""
    stem, dot, extension = name.rpartition(".")
    if not dot:
        return name, ""
    return stem, f".{extension}"


def profile_key(profile_id: str) -> str:
    """Stable 128-bit jail partition key; never a user-controlled directory."""
    return hashlib.sha256(profile_id.encode("utf-8")).hexdigest()[:32]


def candidate_name(name: str, attempt: int, *, suffix: str | None = None) -> str:
    """Collision candidate for a *base* name; attempt 0 is the name itself.

    Attempts 1..100 append `` (n)`` to the **original** stem, so a caller that
    keeps passing the base never produces ``stem (1) (2)``. Above 100 the caller
    passes a short id token as ``suffix`` (``stem-<token>.ext``); without one the
    numeric attempt is used so the function stays total and deterministic.
    """
    if attempt <= 0:
        return name
    stem, extension = split_leaf(name)
    if attempt <= MAX_COLLISION_ATTEMPTS:
        return f"{stem} ({attempt}){extension}"
    tail = suffix if suffix is not None else str(attempt)
    return f"{stem}-{tail}{extension}"


def _reserved_head(name: str) -> str | None:
    """The Windows device token (before the first dot, trailing spaces ignored)."""
    head = name.partition(".")[0].rstrip(" ")
    if head.upper() in _RESERVED_STEMS:
        return head
    return None


def _repair_reserved(name: str) -> str:
    head, dot, tail = name.partition(".")
    if head.rstrip(" ").upper() not in _RESERVED_STEMS:
        return name
    return f"{head.rstrip(' ')}-file{dot}{tail}"


def _fallback_name(fallback_id: str) -> str:
    token = fallback_id[:8].lower()
    if len(token) == 8 and set(token) <= _HEX_DIGITS:
        return f"download-{token}"
    digest = hashlib.sha256(fallback_id.encode("utf-8", "replace")).hexdigest()
    return f"download-{digest[:8]}"


def _truncate_leaf(name: str) -> str:
    stem, extension = split_leaf(name)
    if len(extension) > MAX_EXT_CHARS + 1:
        extension = extension[: MAX_EXT_CHARS + 1]
    budget = MAX_LEAF_CHARS - len(extension)
    stem = stem[: max(budget, 0)]
    while stem and not _fits(stem + extension):
        stem = stem[:-1]
    if not stem:
        return extension.lstrip(".")
    return stem + extension


def sanitize_download_name(value: str, *, fallback_id: str) -> str:
    """Total repair of a browser-suggested name; never raises, never empty."""
    text = unicodedata.normalize("NFKC", value[:MAX_SUGGESTED_CHARS])
    text = "".join(char for char in text if unicodedata.category(char) not in _DROPPED_CATEGORIES)
    text = "".join("-" if char in _INVALID_CHARS else char for char in text)
    text = text.lstrip(".")
    text = text.rstrip(". ")
    if not text:
        return _fallback_name(fallback_id)
    text = _truncate_leaf(_repair_reserved(text))
    text = text.rstrip(". ")
    return text or _fallback_name(fallback_id)


def _looks_absolute(name: str) -> bool:
    if name.startswith(("/", "\\")):
        return True
    return len(name) >= 2 and name[0].isascii() and name[0].isalpha() and name[1] == ":"


def _content_problem(name: str) -> str | None:
    """The character-class cut of the strict rule (control/bidi, Windows-invalid)."""
    for char in name:
        if unicodedata.category(char) in _DROPPED_CATEGORIES:
            return "control_char"
    if _INVALID_CHARS & set(name):
        return "invalid_char"
    return None


def caller_name_problem(name: str) -> str | None:
    """First strict violation of a caller-supplied leaf, or ``None``.

    The returned reason is a stable vocabulary: ``empty`` · ``too_long`` ·
    ``absolute`` · ``parent_traversal`` · ``dot_only`` · ``separator`` ·
    ``control_char`` · ``invalid_char`` · ``reserved_device`` · ``too_many_bytes``.
    Nothing is rewritten: a refused request is never masked by a repair. A
    leading dot is not in this list (so ``.hidden.txt`` is accepted); the
    publish path still runs the sanitizer, which strips leading dots, so the
    returned ``filename`` is always the leaf that was actually written.
    """
    if not name or not name.strip():
        return "empty"
    if len(name) > MAX_LEAF_CHARS:
        return "too_long"
    if _looks_absolute(name):
        return "absolute"
    if ".." in name.replace("\\", "/").split("/"):
        return "parent_traversal"
    if not name.strip(". "):
        return "dot_only"
    if "/" in name or "\\" in name:
        return "separator"
    problem = _content_problem(name)
    if problem is not None:
        return problem
    if _reserved_head(name) is not None:
        return "reserved_device"
    if _utf8_len(name) > MAX_LEAF_BYTES:
        return "too_many_bytes"
    return None

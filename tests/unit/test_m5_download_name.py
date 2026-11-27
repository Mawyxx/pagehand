"""M5-D0 — download name policy (T-1020, T-1026, T-1029, T-1030).

Frozen lock: design/TDD-LOCK-DOWNLOADS.md section D.
The sanitizer is the one owner of the browser-suggested name; the strict caller
check never rewrites. Every assertion is an observable fact about the returned
leaf, not about an internal helper.
"""

from __future__ import annotations

import hashlib
import unicodedata

import pytest

from pagehand.domain.download_name import (
    MAX_EXT_CHARS,
    MAX_LEAF_BYTES,
    MAX_LEAF_CHARS,
    caller_name_problem,
    candidate_name,
    profile_key,
    sanitize_download_name,
    split_leaf,
)

# Windows-invalid leaf characters (independent of the production constant).
INVALID_CHARS = frozenset('/\\\x00:<>"|?*')
DROPPED_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})
# Independent Windows reserved-device oracle: the token before the FIRST dot,
# trailing spaces ignored, case-insensitive.
RESERVED_DEVICES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)
ALPHABET = [
    "a",
    "Z",
    "0",
    "/",
    "\\",
    ":",
    "*",
    "?",
    '"',
    "<",
    ">",
    "|",
    ".",
    " ",
    "-",
    "\x00",
    "\x07",
    "\u202e",
    "\u200b",
    "😀",
    "é",
    "Ж",
    "(",
    ")",
    "C",
    "O",
    "N",
    "1",
]


def _reserved(name: str) -> bool:
    head = name.split(".", 1)[0].rstrip(" ")
    return head.upper() in RESERVED_DEVICES


def _utf16_units(value: str) -> int:
    return sum(1 if ord(char) <= 0xFFFF else 2 for char in value)


def assert_publishable(name: str) -> None:
    """Every fact a published leaf must satisfy (AC-DL-04)."""
    assert name, "sanitized name must never be empty"
    assert len(name) <= MAX_LEAF_CHARS, f"too many code points: {len(name)}"
    assert len(name.encode("utf-8")) <= MAX_LEAF_BYTES, f"too many UTF-8 bytes: {name!r}"
    assert _utf16_units(name) <= MAX_LEAF_BYTES, f"too many UTF-16 units: {name!r}"
    assert not (INVALID_CHARS & set(name)), f"invalid leaf char in {name!r}"
    assert name not in {".", ".."}, "dot names are refused"
    assert not _reserved(name), f"reserved device name: {name!r}"
    assert not name.endswith((".", " ")), f"trailing dot/space in {name!r}"
    for char in name:
        assert unicodedata.category(char) not in DROPPED_CATEGORIES, (
            f"control/format/surrogate {char!r} in {name!r}"
        )


def test_t_1020_sanitizer_is_total_over_hostile_names() -> None:
    hostile = [
        "../../etc/passwd",
        "C:\\Users\\agent\\secret.txt",
        "a\x00b.txt",
        "\x01\x02\x03control.txt",
        "\x85\x9f\x9bc1.txt",
        "evil\u202etxt.exe",
        "zero\u200bwidth.txt",
        "  ...  ",
        "x" * 10_000,
        "отчёт 2026.txt",
        "CON",
        "CON.txt",
        "CON .txt",
        "con.tar.gz",
        "NUL",
        "nul.log",
        "COM1",
        "COM9.csv",
        "LPT1.tar.gz",
        'a/b:c*d?e"f<g>h|i.txt',
        ".",
        "..",
        "...",
        "   ",
        "файл\ud800.txt",
        "😀" * 200,
        "a\r\nb.txt",
        "\ufeffbom.txt",
    ]
    for raw in hostile:
        # Total: never raises, exactly one string back.
        name = sanitize_download_name(raw, fallback_id="dl_1")
        assert isinstance(name, str)
        assert_publishable(name)
        # Idempotent on every hostile input.
        assert sanitize_download_name(name, fallback_id="dl_1") == name


def test_t_1026_caller_names_are_strict_and_browser_names_are_repaired() -> None:
    unsafe = [
        "../../escape.txt",
        "/abs/x",
        "..\\x",
        "C:\\x",
        "C:x",
        "..",
        ".",
        "...",
        "a/b.txt",
        "a\\b.txt",
        "a\x00b",
        "\x1b[31mred.txt",
        "evil\u202etxt.exe",
        "a:b.txt",
        "a*b.txt",
        "CON",
        "nul.txt",
        "  ",
        "",
    ]
    for value in unsafe:
        problem = caller_name_problem(value)
        assert problem is not None, f"caller name must be refused: {value!r}"

    safe = [
        "report.pdf",
        "q4 report.zip",
        "a.tar.gz",
        "файл.txt",
        "with space.txt",
        "e",
        "a (1).txt",
        "x" * MAX_LEAF_CHARS,
        # A leading dot is not in the caller-refusal list; publish still strips
        # it, and the tool returns the leaf that was written.
        ".hidden.txt",
    ]
    for value in safe:
        assert caller_name_problem(value) is None, f"caller name must be accepted: {value!r}"

    # Browser-suggested names are repaired, never an error.
    assert sanitize_download_name("CON", fallback_id="abcd1234") == "CON-file"
    assert sanitize_download_name("CON.txt", fallback_id="abcd1234") == "CON-file.txt"
    assert sanitize_download_name("CON .txt", fallback_id="abcd1234") == "CON-file.txt"
    assert sanitize_download_name(".", fallback_id="abcd1234") == "download-abcd1234"
    assert sanitize_download_name("..", fallback_id="abcd1234") == "download-abcd1234"
    assert sanitize_download_name("", fallback_id="abcd1234") == "download-abcd1234"
    # A non-hex fallback id is still reduced to 8 hex characters.
    fallback = sanitize_download_name("..", fallback_id="dl_7")
    token = fallback.removeprefix("download-")
    assert len(token) == 8
    assert all(char in "0123456789abcdef" for char in token)


@pytest.mark.parametrize("length", [179, 180])
def test_t_1029_suggested_length_at_the_boundary_is_kept(length: int) -> None:
    value = "a" * length
    name = sanitize_download_name(value, fallback_id="dl_1")
    assert name == value
    assert_publishable(name)


def test_t_1029_suggested_181_is_truncated_not_rejected() -> None:
    name = sanitize_download_name("a" * 181, fallback_id="dl_1")
    assert name == "a" * MAX_LEAF_CHARS
    assert_publishable(name)


def test_t_1029_unicode_cut_never_splits_and_stays_within_bytes() -> None:
    # 4-byte emoji: 63 × 4 = 252 UTF-8 bytes fit, 64 × 4 = 256 do not.
    emoji = sanitize_download_name("😀" * 100, fallback_id="dl_1")
    assert emoji == "😀" * 63
    assert_publishable(emoji)
    # 2-byte letters: 127 × 2 = 254 fit, 128 × 2 = 256 do not.
    accented = sanitize_download_name("é" * 200, fallback_id="dl_1")
    assert accented == "é" * 127
    assert_publishable(accented)
    # The 180-code-point / 255-byte / 255-UTF-16 ceiling is published, not theory.
    dense = sanitize_download_name("😀" * MAX_LEAF_CHARS, fallback_id="dl_1")
    assert len(dense.encode("utf-8")) <= MAX_LEAF_BYTES
    assert _utf16_units(dense) <= MAX_LEAF_BYTES
    assert_publishable(dense)


def test_t_1029_rtl_override_is_stripped_and_extension_survives() -> None:
    assert sanitize_download_name("abc\u202edef.txt", fallback_id="dl_1") == "abcdef.txt"
    long_name = "a" * 300 + ".zip"
    kept = sanitize_download_name(long_name, fallback_id="dl_1")
    assert kept.endswith(".zip")
    assert_publishable(kept)
    # The extension is the last dotted suffix (split_leaf contract); the stem,
    # including any earlier ".tar", is what truncation shortens.
    compound = sanitize_download_name("a" * 300 + ".tar.gz", fallback_id="dl_1")
    assert split_leaf(compound)[1] == ".gz"
    assert_publishable(compound)
    crowded_ext = sanitize_download_name("f." + "e" * 30, fallback_id="dl_1")
    _, extension = split_leaf(crowded_ext)
    assert len(extension) <= MAX_EXT_CHARS + 1
    assert_publishable(crowded_ext)


@pytest.mark.parametrize("length", [181, 201])
def test_t_1029_caller_name_over_the_cap_is_a_violation(length: int) -> None:
    assert caller_name_problem("x" * length) is not None


def test_t_1030_enumerated_property_sanitize_is_total_and_idempotent() -> None:
    alphabet = ALPHABET
    # Structured hostile prefixes guarantee the reserved/absolute/separator
    # classes appear; the generated body supplies the combinatorial variety.
    prefixes = ["CON", "CON .txt", "NUL.tar.gz", "COM1", "LPT9.log", "../../", "\\\\", "", ""]
    seen_separator = False
    seen_reserved = False
    for case in range(1000):
        size = (case % 7) + 1
        body = "".join(
            alphabet[(case * 31 + position * 17 + (case >> 3)) % len(alphabet)]
            for position in range(size)
        )
        value = prefixes[case % len(prefixes)] + body
        if "/" in value or "\\" in value:
            seen_separator = True
        if value.startswith(("CON", "NUL", "COM1", "LPT1")):
            seen_reserved = True
        name = sanitize_download_name(value, fallback_id=f"dl_{case}")
        assert_publishable(name)
        assert sanitize_download_name(name, fallback_id=f"dl_{case}") == name, (
            f"not idempotent for {value!r}: {name!r}"
        )
    assert seen_separator and seen_reserved, "property generator must cover the hostile classes"


def test_profile_key_is_128_bit_and_deterministic() -> None:
    first = profile_key("profile-1")
    assert first == "50135a426adc9d099a1a73d202e668af"
    assert first == hashlib.sha256(b"profile-1").hexdigest()[:32]
    assert profile_key("profile-1") == first
    assert len(first) == 32
    assert all(char in "0123456789abcdef" for char in first)
    assert profile_key("profile-2") == "5de8039bde5d4b5c041974a8fac634b7"
    assert profile_key("profile-2") != first
    assert profile_key("") != first


def test_candidate_name_uses_the_original_stem() -> None:
    base = "report.txt"
    assert candidate_name(base, 0) == "report.txt"
    assert candidate_name(base, 1) == "report (1).txt"
    assert candidate_name(base, 2) == "report (2).txt"
    names = {candidate_name(base, attempt) for attempt in range(0, 101)}
    assert len(names) == 101
    assert "report (1) (1).txt" not in names
    over = candidate_name(base, 101)
    assert over == "report-101.txt"
    assert candidate_name(base, 101, suffix="abcd1234") == "report-abcd1234.txt"
    assert split_leaf("archive.tar.gz") == ("archive.tar", ".gz")
    assert split_leaf("noext") == ("noext", "")

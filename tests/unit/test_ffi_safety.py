"""FFI safety gate mutation tests — the gate must fail on the real defects.

The gate is a deterministic AST scan (A22): a missing SAFETY block, a LocalFree
outside ``finally``, or a second ctypes composition point must be red.
"""

from __future__ import annotations

from scripts import prime_check as pc

SAFETY = "# SAFETY: pointer is LocalAlloc-owned and freed in finally\n"

VALID = f"""
import ctypes


def load() -> object:
    {SAFETY}    return ctypes.WinDLL("advapi32")


def release(api: object, descriptor: object) -> None:
    {SAFETY}    try:
        api.do_work()
    finally:
        api.kernel.LocalFree(descriptor)
"""


def _sources(text: str) -> dict[str, str]:
    return {pc.FFI_COMPOSITION_POINT: text}


def test_valid_composition_point_has_no_findings() -> None:
    assert pc.ffi_safety_problems(_sources(VALID)) == []


def test_module_without_ffi_is_not_a_violation() -> None:
    sources = {"src/pagehand/domain/x.py": "VALUE = 1\n"}
    assert pc.ffi_safety_problems(sources) == []


def test_missing_safety_block_fails_the_gate() -> None:
    text = VALID.replace(f"    {SAFETY}", "")
    problems = pc.ffi_safety_problems(_sources(text))
    assert any("without a SAFETY block" in problem for problem in problems)


def test_localfree_outside_finally_fails_the_gate() -> None:
    text = VALID.replace(
        "    try:\n        api.do_work()\n    finally:\n        api.kernel.LocalFree(descriptor)",
        "    api.kernel.LocalFree(descriptor)",
    )
    problems = pc.ffi_safety_problems(_sources(text))
    assert any("not inside a finally block" in problem for problem in problems)


def test_handle_close_outside_finally_fails_the_gate() -> None:
    text = VALID.replace("api.kernel.LocalFree(descriptor)", "api.kernel.CloseHandle(descriptor)")
    assert pc.ffi_safety_problems(_sources(text)) == []

    moved = text.replace(
        "    try:\n        api.do_work()\n    finally:\n        api.kernel.CloseHandle(descriptor)",
        "    api.kernel.CloseHandle(descriptor)",
    )
    problems = pc.ffi_safety_problems(_sources(moved))
    assert any("CloseHandle" in problem for problem in problems)


def test_second_ctypes_module_fails_the_gate() -> None:
    sources = _sources(VALID)
    sources["src/pagehand/adapters/fs/rogue.py"] = "import ctypes\n"
    problems = pc.ffi_safety_problems(sources)
    assert any("duplicate FFI composition point" in problem for problem in problems)


def test_missing_composition_point_but_other_ffi_importer_fails() -> None:
    sources = {"src/pagehand/adapters/fs/rogue.py": "import winreg\n"}
    problems = pc.ffi_safety_problems(sources)
    assert any("composition point missing" in problem for problem in problems)


def test_ffi_profile_must_be_true_when_an_importer_exists() -> None:
    sources = _sources(VALID)
    assert pc.ffi_profile_problems(True, sources) == []
    problems = pc.ffi_profile_problems(False, sources)
    assert problems and "must be true" in problems[0]


def test_ffi_profile_must_be_false_without_an_importer() -> None:
    sources = {"src/pagehand/domain/x.py": "VALUE = 1\n"}
    assert pc.ffi_profile_problems(False, sources) == []
    problems = pc.ffi_profile_problems(True, sources)
    assert problems and "must be false" in problems[0]


def test_repository_ffi_profile_matches_the_source_tree() -> None:
    assert pc.check_ffi_safety().status == "PASS"


def test_unparseable_source_is_reported() -> None:
    problems = pc.ffi_safety_problems({"src/pagehand/x.py": "def broken(:\n"})
    assert problems and "unparseable" in problems[0]

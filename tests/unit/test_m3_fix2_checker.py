"""M3-FIX2 — checker depth: clone fingerprint, live surface, adversarial refs."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts import prime_check as pc


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_behavior_ssot_flags_two_identical_clones(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "src" / "pagehand"
    body = "".join(f"    value += {index}\n" for index in range(8))
    _write(
        src / "one.py",
        "def first(value):\n" + body + "    return value\n",
    )
    _write(
        src / "two.py",
        "def second(value):\n" + body + "    return value\n",
    )
    monkeypatch.setattr(pc, "SRC", src)
    monkeypatch.setattr(pc, "_count_def", lambda _name: 1)
    result = pc.check_behavior_ssot()
    assert result.status == "FAIL"
    assert "clone clusters" in result.detail


def test_live_surface_requires_construction_and_a_call_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pc, "_port_call_sites", lambda _port: 0)
    dead = pc.check_live_surface()
    assert dead.status == "FAIL"
    assert "no application call site" in dead.detail

    monkeypatch.setattr(pc, "_port_call_sites", lambda _port: 1)
    monkeypatch.setattr(pc, "_constructed_names", lambda: set())
    unbuilt = pc.check_live_surface()
    assert unbuilt.status == "FAIL"
    assert "no implementation constructed" in unbuilt.detail


def test_adversarial_rejects_a_referenced_test_that_does_not_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs = tmp_path / "docs"
    review = _write(
        docs / "reviews" / "2026-01-01-T.md",
        "q1_input_1000x: test_does_not_exist_anywhere\n"
        "q2_double_call: test_does_not_exist_anywhere\n"
        "q3_parallel: test_does_not_exist_anywhere\n"
        "q4_dep_down: test_does_not_exist_anywhere\n"
        "q5_empty_data: test_does_not_exist_anywhere\n"
        "q6_hostile_user: test_does_not_exist_anywhere\n"
        "q7_prod: prod-guard-gate GREEN\n"
        "q8_wrong: test_does_not_exist_anywhere\n",
    )
    monkeypatch.setattr(pc, "DOCS", docs)
    broken = pc.check_adversarial()
    assert broken.status == "FAIL"
    assert "unknown test test_does_not_exist_anywhere" in broken.detail

    _write(
        review,
        "q1_input_1000x: test_t211_oversized_value_is_storage_too_large\n"
        "q2_double_call: test_t211_oversized_value_is_storage_too_large\n"
        "q3_parallel: test_t211_oversized_value_is_storage_too_large\n"
        "q4_dep_down: test_t211_oversized_value_is_storage_too_large\n"
        "q5_empty_data: test_t211_oversized_value_is_storage_too_large\n"
        "q6_hostile_user: test_t211_oversized_value_is_storage_too_large\n"
        "q7_prod: prod-guard-gate GREEN\n"
        "q8_wrong: test_t211_oversized_value_is_storage_too_large\n",
    )
    assert pc.check_adversarial().status == "PASS"


def test_critical_scope_pattern_that_matches_no_file_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pc, "_scope_patterns", lambda _key: "src/pagehand/definitely_absent_*.py")
    result = pc.check_coverage_critical()
    assert result.status == "FAIL"
    assert "match no file" in result.detail

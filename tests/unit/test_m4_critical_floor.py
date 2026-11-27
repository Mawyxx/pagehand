"""M4-6 — critical coverage floor: scope cannot shrink, a stub cannot be 100%.

The gate run (`--only coverage-critical-100`) is the integration proof; these tests
lock the pure decision and the real-tree/config invariants only.
"""

from __future__ import annotations

from typing import Any

from scripts import prime_check as pc


def test_floor_rejects_scope_shrinkage() -> None:
    problem = pc._critical_floor_problem(108, 108, 109)
    assert problem is not None
    assert "108" in problem and "109" in problem
    assert "critical_scope" in problem


def test_floor_rejects_report_shrinkage() -> None:
    problem = pc._critical_floor_problem(109, 108, 109)
    assert problem is not None
    assert "report" in problem
    assert "108" in problem and "109" in problem


def test_floor_is_a_two_sided_boundary() -> None:
    # Falsifiability: flipping either comparison makes this fail.
    assert pc._critical_floor_problem(109, 109, 109) is None
    assert pc._critical_floor_problem(108, 109, 109) is not None  # actual side
    assert pc._critical_floor_problem(109, 108, 109) is not None  # reported side
    assert pc._critical_floor_problem(110, 110, 109) is None  # growth is allowed


def test_floor_missing_or_invalid_is_a_problem() -> None:
    for floor in (None, 0, -1, True, "109", 109.0):
        problem = pc._critical_floor_problem(109, 109, floor)
        assert problem is not None, floor
        assert "critical_file_floor" in problem
        assert "positive integer" in problem


def test_real_tree_scope_equals_configured_floor() -> None:
    # Adding/removing a critical file must bump coverage.critical_file_floor in the
    # same change set; otherwise this invariant fails before the gate run does.
    floor = pc._coverage_section().get("critical_file_floor")
    assert isinstance(floor, int) and not isinstance(floor, bool)
    assert floor > 0
    assert len(pc._critical_files()) == floor


def test_check_config_fails_on_invalid_floor(monkeypatch: Any) -> None:
    current = pc._coverage_section().get("critical_file_floor")
    assert isinstance(current, int) and not isinstance(current, bool)

    monkeypatch.setattr(pc, "_coverage_section", lambda: {"critical_file_floor": 0})
    invalid = pc.check_config()
    assert invalid.status == "FAIL"
    assert "critical_file_floor" in invalid.detail

    monkeypatch.setattr(pc, "_coverage_section", lambda: {"critical_file_floor": current})
    valid = pc.check_config()
    assert valid.status == "PASS", valid.detail

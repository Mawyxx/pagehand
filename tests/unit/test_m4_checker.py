"""M4 checker depth — the frozen network TDD-LOCK gate is structural, not existence-only."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml
from scripts import prime_check as pc


def _entry(ident: str = "T-800", **overrides: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "id": ident,
        "family": "integration",
        "behavior/op": "page_net(list) returns the matching record",
        "input": {"class": "valid", "concrete": "one document record"},
        "action": "page_net(action=list)",
        "oracle": {"kind": "json_body", "assert": "records length 1 and url endswith /"},
        "expected": "exactly one record",
        "priority": "P1",
        "links": "AC-048 · A34",
        "fails_first": "list returns every record",
    }
    entry.update(overrides)
    return entry


def _write_lock(tmp_path: Path, entries: list[dict[str, object]]) -> Path:
    lock = tmp_path / "TDD-LOCK-M4.md"
    lock.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump(entries, sort_keys=False, allow_unicode=True)
    lock.write_text(f"# TDD-LOCK — M4\n\n```yaml\n{body}```\n", encoding="utf-8")
    return lock


def _write_hash(tmp_path: Path, lock: Path, digest: str | None = None) -> Path:
    recorded = digest if digest is not None else hashlib.sha256(lock.read_bytes()).hexdigest()
    path = tmp_path / "tdd-lock-m4.sha256"
    path.write_text(recorded + "\n", encoding="utf-8")
    return path


def test_valid_single_entry_lock_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry()])
    monkeypatch.setattr(pc, "M4_TDD", lock)
    monkeypatch.setattr(pc, "M4_LOCK_HASH", _write_hash(tmp_path, lock))
    assert pc._m4_lock_problems(expected=1) == []  # noqa: SLF001 - gate SSOT


def test_missing_field_fails_with_the_field_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _entry()
    del entry["links"]
    lock = _write_lock(tmp_path, [entry])
    monkeypatch.setattr(pc, "M4_TDD", lock)
    monkeypatch.setattr(pc, "M4_LOCK_HASH", _write_hash(tmp_path, lock))
    problems = pc._m4_lock_problems(expected=1)  # noqa: SLF001
    assert problems == ["T-800: missing links"]


def test_oracle_without_kind_or_assert_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = _write_lock(tmp_path, [_entry(oracle={"kind": "", "assert": ""})])
    monkeypatch.setattr(pc, "M4_TDD", lock)
    monkeypatch.setattr(pc, "M4_LOCK_HASH", _write_hash(tmp_path, lock))
    problems = pc._m4_lock_problems(expected=1)  # noqa: SLF001
    assert "T-800: oracle lacks kind/assert" in problems


def test_hash_mismatch_fails_without_adr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry()])
    monkeypatch.setattr(pc, "M4_TDD", lock)
    monkeypatch.setattr(pc, "M4_LOCK_HASH", _write_hash(tmp_path, lock, "0" * 64))
    problems = pc._m4_lock_problems(expected=1)  # noqa: SLF001
    assert "M4 TDD-LOCK changed without ADR (hash mismatch)" in problems


def test_wrong_entry_count_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry("T-800"), _entry("T-801")])
    monkeypatch.setattr(pc, "M4_TDD", lock)
    monkeypatch.setattr(pc, "M4_LOCK_HASH", _write_hash(tmp_path, lock))
    problems = pc._m4_lock_problems(expected=1)  # noqa: SLF001
    assert "expected 1 M4 locked tests, found 2" in problems


def test_duplicate_ids_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry("T-800"), _entry("T-800")])
    monkeypatch.setattr(pc, "M4_TDD", lock)
    monkeypatch.setattr(pc, "M4_LOCK_HASH", _write_hash(tmp_path, lock))
    problems = pc._m4_lock_problems(expected=2)  # noqa: SLF001
    assert "duplicate M4 ids: ['T-800']" in problems


def test_missing_lock_file_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pc, "M4_TDD", tmp_path / "absent.md")
    monkeypatch.setattr(pc, "M4_LOCK_HASH", tmp_path / "absent.sha256")
    assert pc._m4_lock_problems() == ["design/TDD-LOCK-M4.md missing"]  # noqa: SLF001


def test_check_tdd_enforces_the_default_m4_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = _write_lock(tmp_path, [_entry()])
    monkeypatch.setattr(pc, "M4_TDD", lock)
    monkeypatch.setattr(pc, "M4_LOCK_HASH", _write_hash(tmp_path, lock))
    result = pc.check_tdd()
    assert result.status == "FAIL"
    assert "expected 178 M4 locked tests, found 1" in result.detail


def _two_run_settings() -> pc.FlakySettings:
    """A 2-run detector: the gate logic under test, without 10 real processes."""
    return pc.FlakySettings(  # type: ignore[arg-type]
        runs=2,
        concurrency=1,
        per_run_timeout_s=1.0,
        total_budget_s=10.0,
        suite=("tests/unit/test_flaky_runner.py",),
        order="random",
        tz_pool=("UTC",),
        seed_source="fixed",
        seed_pool=(1, 2),
    )


def _flaky_record(
    run_index: int, seed: int, tz: str, outcome: str, duration_s: float = 0.1
) -> pc.FlakyRun:
    return {
        "run": run_index,
        "run_id": f"flaky-{run_index:02d}-{seed}",
        "seed": seed,
        "hashseed": pc._flaky_hashseed(seed),  # noqa: SLF001 - gate SSOT
        "tz": tz,
        "pid": 900 + run_index,
        "exit_code": None if outcome == "timeout" else (0 if outcome == "pass" else 1),
        "outcome": outcome,
        "failing_nodeids": [],
        "duration_s": duration_s,
        "detail": "",
    }


def _flaky_seams(
    tmp_path: Path,
    outcomes: dict[int, str],
    monkeypatch: pytest.MonkeyPatch,
    durations: dict[int, float] | None = None,
) -> None:
    """Bind every process-touching seam; nothing here may spawn or call `pc.run`."""
    measured = durations or {}
    # The real guard stays first in `check_flaky`; these seams never spawn a process,
    # so a parent detector run must not turn them into the nested-run refusal.
    monkeypatch.delenv("PAGEHAND_FLAKY_RUN_ID", raising=False)
    monkeypatch.setattr(pc, "FLAKY_MIN_RUNS", 2)
    monkeypatch.setattr(pc, "_flaky_settings", _two_run_settings)
    monkeypatch.setattr(
        pc,
        "_flaky_one",
        lambda **kwargs: _flaky_record(
            kwargs["run_index"],
            kwargs["seed"],
            kwargs["tz"],
            outcomes[kwargs["run_index"]],
            measured.get(kwargs["run_index"], 0.1),
        ),
    )
    monkeypatch.setattr(
        pc, "_flaky_report_path", lambda profile="pr": tmp_path / f"flaky-{profile}.json"
    )
    monkeypatch.setattr(
        pc,
        "_flaky_command",
        lambda settings: pytest.fail("the gate must not build a child command"),
    )


def test_flaky_timeout_is_a_failed_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A killed run is a red gate with its budget/timeout named, not a swallowed pass."""
    _flaky_seams(tmp_path, {1: "timeout", 2: "timeout"}, monkeypatch)
    result = pc.check_flaky()
    assert result.status == "FAIL"
    assert "budget exceeded" in result.detail
    assert "timeout" in result.detail
    assert (tmp_path / "flaky-pr.json").exists()  # the measured matrix is still published


def test_flaky_mixed_outcomes_fail_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One pass + one fail is a flake: supersedes the removed two-pass design."""
    _flaky_seams(tmp_path, {1: "pass", 2: "fail"}, monkeypatch)
    result = pc.check_flaky()
    assert result.status == "FAIL"
    assert "mixed outcomes" in result.detail
    assert "first failure:" in result.detail


def test_flaky_nested_run_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Defense in depth: a detector process must never start another detector."""
    monkeypatch.setenv("PAGEHAND_FLAKY_RUN_ID", "flaky-x")
    monkeypatch.setattr(
        pc, "_flaky_one", lambda **kwargs: pytest.fail("nested run spawned a process")
    )
    result = pc.check_flaky()
    assert result.status == "FAIL"
    assert "nested" in result.detail


def test_flaky_headroom_is_checked_after_a_clean_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """duration > max_run_utilization x per_run is a red gate naming run/seed/tz/pid."""
    _flaky_seams(
        tmp_path,
        {1: "pass", 2: "pass"},
        monkeypatch,
        durations={1: 0.1, 2: 2.0},  # per_run_timeout_s=1.0, limit=0.9
    )
    result = pc.check_flaky()
    assert result.status == "FAIL"
    assert "headroom exceeded" in result.detail
    for fact in ("run=2", "seed=2", "tz=UTC", "pid=902"):
        assert fact in result.detail


def test_flaky_headroom_never_masks_a_budget_kill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The timeout verdict owns the message; headroom runs only after it is clean."""
    _flaky_seams(
        tmp_path,
        {1: "timeout", 2: "timeout"},
        monkeypatch,
        durations={1: 5.0, 2: 5.0},
    )
    result = pc.check_flaky()
    assert result.status == "FAIL"
    assert "budget exceeded" in result.detail
    assert "headroom exceeded" not in result.detail


def test_workflow_triggers_accept_on_and_boolean_true() -> None:
    """PyYAML resolves a bare `on:` key to boolean True; both shapes must parse."""
    resolved = yaml.safe_load("on:\n  schedule:\n    - cron: '17 3 * * *'\n  workflow_dispatch:\n")
    assert any(key is True for key in resolved)
    triggers = pc._workflow_triggers(resolved)  # noqa: SLF001 - parser SSOT
    assert "schedule" in triggers
    assert "workflow_dispatch" in triggers
    literal = pc._workflow_triggers({"on": {"schedule": [{"cron": "0 0 * * *"}]}})  # noqa: SLF001
    assert "schedule" in literal
    assert pc._workflow_triggers({}) == {}  # noqa: SLF001
    nightly = pc._workflow(pc.ROOT / ".github" / "workflows" / "nightly.yml")  # noqa: SLF001
    assert "schedule" in pc._workflow_triggers(nightly)  # noqa: SLF001
    assert "--only flaky-detector" in pc._ci_commands(nightly)  # noqa: SLF001
    assert pc.check_ci().status == "PASS", pc.check_ci().detail


# ------------------------------------------------- standards observation is local (A22)
def test_standards_map_judges_a_gate_this_run_observed_green_or_red(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A FULL run fills RESULTS; the same mapping flips red only on an observed FAIL."""
    monkeypatch.setitem(pc.RESULTS, "dependency-audit", "FAIL")
    result = pc.check_standards_map()
    assert result.status == "FAIL"
    assert "dependency-audit=FAIL" in result.detail

    monkeypatch.setitem(pc.RESULTS, "dependency-audit", "PASS")
    green = pc.check_standards_map()
    assert green.status == "PASS", green.detail
    assert "not_run=" in green.detail
    monkeypatch.delitem(pc.RESULTS, "dependency-audit")  # restore before other tests


def test_standards_map_never_executes_an_unobserved_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--only standards-map-gate` is offline: absent statuses are NOT-RUN, not a launch."""
    monkeypatch.delitem(pc.RESULTS, "dependency-audit", raising=False)
    assert pc._observed_gate_status("dependency-audit") == "NOT-RUN"  # noqa: SLF001
    monkeypatch.setitem(
        pc.CHECKS,
        "dependency_audit",
        lambda: pytest.fail("the standards gate must never run another gate"),
    )
    result = pc.check_standards_map()
    assert result.status == "PASS"
    assert "not_run=" in result.detail
    assert "(run FULL for status)" in result.detail


def test_real_m4_lock_has_178_entries_across_all_sections() -> None:
    assert pc.M4_LOCK_ENTRIES == 178
    entries = pc._m4_entries()  # noqa: SLF001
    assert len(entries) == 178
    assert entries[0]["id"] == "T-800"
    assert "T-980" in {str(entry["id"]) for entry in entries}
    assert pc._m4_lock_problems() == []  # noqa: SLF001
    assert pc.check_tdd().status == "PASS", pc.check_tdd().detail


def test_coverage_run_is_not_killed_at_the_default_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def capture(cmd: list[str], timeout: int = 120) -> pc.Result:
        seen["cmd"] = cmd
        seen["timeout"] = timeout
        return pc.ok("measured")

    monkeypatch.setattr(pc, "run", capture)

    assert pc._coverage_run().status == "PASS"  # noqa: SLF001
    assert seen["cmd"] == ["coverage", "run", "--branch", "-m", "pytest", "-q"]
    assert int(str(seen["timeout"])) >= 300


def test_coverage_gates_refuse_a_failed_measurement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pc, "_coverage_run", lambda: pc.fail("killed: timeout"))
    for gate in (pc.check_coverage_critical, pc.check_coverage_rest, pc.check_coverage_ratchet):
        result = gate()
        assert result.status == "FAIL"
        assert "coverage measurement failed" in result.detail


# ---------------------------------------------------- M4-FIX2 evidence integrity
def test_collected_tests_reads_the_whole_log_not_the_tail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F-001: pytest-asyncio warnings push the collection line past the 600-char tail."""
    log = "1690 tests collected in 2.00s\n" + ("asyncio warning: filler line\n" * 200)

    def fake(cmd: list[str], timeout: int = 120) -> tuple[bool, str]:
        return True, log

    monkeypatch.setattr(pc, "run_log", fake)
    assert pc._collected_tests() == 1690  # noqa: SLF001 - gate SSOT


def test_stale_tests_line_fails_with_a_long_live_log(monkeypatch: pytest.MonkeyPatch) -> None:
    log = "1690 tests collected in 2.00s\n" + ("x" * 4_000)

    def fake(cmd: list[str], timeout: int = 120) -> tuple[bool, str]:
        return True, log

    monkeypatch.setattr(pc, "run_log", fake)
    text = (
        "tests: 1592 passed / 10 skipped / 1602 collected\n"
        "critical: 100% line+branch\n"
        "rest: 93.08% line+branch\n"
    )
    problems = pc._evidence_tests(text)  # noqa: SLF001 - gate SSOT
    assert any("stale" in problem and "1602" in problem for problem in problems)


def test_unavailable_collection_count_is_not_a_silent_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pc, "run_log", lambda cmd, timeout=120: (False, "killed: timeout"))
    text = (
        "tests: 1680 passed / 10 skipped / 1690 collected\n"
        "critical: 100% line+branch\n"
        "rest: 93.08% line+branch\n"
    )
    problems = pc._evidence_tests(text)  # noqa: SLF001
    assert any("unverified" in problem for problem in problems)


def test_stale_full_report_keeps_evidence_red_and_is_never_rewritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    reports = tmp_path / "reports"
    reports.mkdir()
    stale = reports / "prime-check-full.json"
    stale.write_text(json.dumps({"summary": {"pass": 1, "fail": 0, "skip": 1, "total": 2}}))
    before = stale.read_bytes()
    monkeypatch.setattr(pc, "REPORTS", reports)
    monkeypatch.setattr(sys, "argv", ["prime_check", "--only", "evidence-block"])

    assert pc.main() == 1

    assert "prime-check-full.json is stale" in pc.check_evidence().detail
    assert stale.read_bytes() == before  # a failing gate edits nothing


def test_full_run_publishes_its_own_counters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    monkeypatch.setattr(pc, "REPORTS", reports)
    report = [{"id": "a", "tier": "CORE", "status": "PASS", "detail": ""}] * 139

    pc._publish_full_summary(report=report, passes=103, skips=36, failed=[])  # noqa: SLF001

    payload = json.loads((reports / "prime-check-full.json").read_text(encoding="utf-8"))
    assert payload == {"summary": {"pass": 103, "fail": 0, "skip": 36, "total": 139}}


def test_a_red_gate_leaves_the_published_report_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    published = reports / "prime-check-full.json"
    published.write_text('{"summary": {"pass": 0, "fail": 0, "skip": 0, "total": 139}}')
    before = published.read_bytes()
    monkeypatch.setattr(pc, "REPORTS", reports)
    report = [{"id": "coverage-critical-100", "tier": "CORE", "status": "FAIL", "detail": "x"}]

    pc._publish_full_summary(  # noqa: SLF001
        report=report, passes=0, skips=0, failed=report
    )

    assert published.read_bytes() == before


def test_only_a_one_run_behind_evidence_artifact_publishes_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    monkeypatch.setattr(pc, "REPORTS", reports)
    failed = [
        {
            "id": "evidence-block",
            "tier": "CORE",
            "status": "FAIL",
            "detail": "reports/prime-check-full.json is stale: (1,) != (2,)",
        }
    ]
    report = failed + [{"id": "lint", "tier": "CORE", "status": "PASS", "detail": ""}]

    pc._publish_full_summary(  # noqa: SLF001
        report=report, passes=1, skips=0, failed=failed
    )

    payload = json.loads((reports / "prime-check-full.json").read_text(encoding="utf-8"))
    assert payload["summary"] == {"pass": 2, "fail": 0, "skip": 0, "total": 2}


# ------------------------------------------------ P2 evidence attestation paths
def _touch(root: Path, *names: str) -> None:
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")


def test_attestation_paths_that_exist_under_root_pass(tmp_path: Path) -> None:
    _touch(
        tmp_path,
        "docs/reasoning/r.md",
        "docs/reviews/a.md",
        "docs/adr/0001-a.md",
        "docs/adr/0002-b.md",
    )
    text = (
        "reasoning: docs/reasoning/r.md\n"
        "adversarial: docs/reviews/a.md\n"
        "decisions_logged: docs/adr/0001-a.md, docs/adr/0002-b.md\n"
    )
    assert pc._attestation_problems(text, tmp_path) == []  # noqa: SLF001


def test_a_missing_attestation_path_fails_and_names_it(tmp_path: Path) -> None:
    _touch(tmp_path, "docs/reasoning/r.md")
    text = "reasoning: docs/reasoning/r.md\nadversarial: docs/reviews/missing.md\n"
    assert pc._attestation_problems(text, tmp_path) == [  # noqa: SLF001
        "adversarial: missing path: docs/reviews/missing.md"
    ]


def test_empty_and_malformed_attestation_lines_fail(tmp_path: Path) -> None:
    _touch(tmp_path, "docs/adr/0001-a.md")
    text = (
        "reasoning:\n"
        "decisions_logged: docs/adr/0001-a.md,\n" + r"adversarial: C:\outside\review.md" + "\n"
        "decisions_logged: ../outside.md\n"
    )
    problems = pc._attestation_problems(text, tmp_path)  # noqa: SLF001
    assert "reasoning: empty path" in problems
    assert "decisions_logged: empty path in list" in problems
    assert r"adversarial: path escapes root: C:\outside\review.md" in problems
    assert "decisions_logged: path escapes root: ../outside.md" in problems

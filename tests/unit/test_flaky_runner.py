"""A27 flaky-detector runner — N separate processes, seeded order, budget, honest report.

The negative control is a real pytest process pair: `tests/support/flaky_probe.py` fails
only for the seeds pinned in `FLAKY_SEEDS`, and the detector must catch that as mixed
outcomes while still recording every run's seed/TZ/pid/nodeid.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from scripts import prime_check as pc

from tests.support.seeded import (
    CLOCK_EPOCH,
    CLOCK_SPAN_S,
    seeded_clock,
    seeded_payload,
    shuffled_order,
)

ROOT = Path(__file__).resolve().parents[2]
TZ_POOL = ("UTC", "Europe/Berlin", "Pacific/Kiritimati")


def _settings(**overrides: object) -> pc.FlakySettings:
    base: dict[str, object] = {
        "runs": 10,
        "concurrency": 4,
        # Honest budget: 3 waves x 30 s + 30 s slack = 120 s <= 180 s.
        "per_run_timeout_s": 30.0,
        "total_budget_s": 180.0,
        "suite": ("tests/unit/test_properties.py",),
        "order": "random",
        "tz_pool": TZ_POOL,
        "seed_source": "random",
        "seed_pool": (),
    }
    base.update(overrides)
    return pc.FlakySettings(**base)  # type: ignore[arg-type]


def _section(**overrides: object) -> dict[str, object]:
    """The `flaky_detector` block shape ADR 0071 ships (shared keys + two profiles)."""
    section: dict[str, object] = {
        "default_profile": "pr",
        "runs": 10,
        "concurrency": 4,
        "order": "random",
        "tz_pool": list(TZ_POOL),
        "seed_source": "random",
        "max_run_utilization": 0.9,
        "profiles": {
            "pr": {
                "suite": ["tests/unit"],
                "per_run_timeout_s": 180,
                "total_budget_s": 720,
            },
            "nightly": {
                "suite": [
                    "tests/unit",
                    "tests/integration",
                    "tests/contract",
                    "tests/security",
                ],
                "per_run_timeout_s": 600,
                "total_budget_s": 2400,
            },
        },
    }
    section.update(overrides)
    return section


def _use_section(monkeypatch: pytest.MonkeyPatch, section: dict[str, object]) -> None:
    monkeypatch.setattr(pc, "_flaky_config", lambda: (section, ""))
    monkeypatch.delenv("PAGEHAND_FLAKY_PROFILE", raising=False)


def _record(
    run: int,
    seed: int,
    outcome: str = "pass",
    *,
    pid: int | None = None,
    tz: str = "UTC",
    nodeids: tuple[str, ...] = (),
    duration_s: float = 0.1,
) -> pc.FlakyRun:
    return {
        "run": run,
        "run_id": f"flaky-{run:02d}-{seed}",
        "seed": seed,
        "hashseed": pc._flaky_hashseed(seed),  # noqa: SLF001 - gate SSOT
        "tz": tz,
        "pid": 1000 + run if pid is None else pid,
        "exit_code": 0 if outcome == "pass" else 1,
        "outcome": outcome,
        "failing_nodeids": list(nodeids),
        "duration_s": duration_s,
        "detail": "",
    }


def _probe_suite(tmp_path: Path) -> str:
    suite = tmp_path / "probe_suite"
    suite.mkdir()
    (suite / "test_seeded_flake.py").write_text(
        "import os\n"
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "from tests.support.flaky_probe import probe_message, probe_would_fail\n"
        "\n"
        "def test_seeded_probe_stays_stable():\n"
        '    seed = int(os.environ["PAGEHAND_FLAKY_SEED"])\n'
        "    assert not probe_would_fail(seed), probe_message(seed)\n",
        encoding="utf-8",
    )
    return str(suite)


def _run_detector(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, settings: pc.FlakySettings
) -> tuple[pc.Result, dict[str, object]]:
    monkeypatch.setattr(pc, "_flaky_settings", lambda: settings)
    monkeypatch.setattr(pc, "REPORTS", tmp_path / "reports")
    # The probe suite lives on the temp drive; run the child from there too so pytest
    # does not straddle drives (it scans the drive root when cwd and args differ).
    monkeypatch.setattr(pc, "ROOT", tmp_path)
    result = pc.check_flaky()
    report = tmp_path / "reports" / "flaky.json"
    payload = json.loads(report.read_text(encoding="utf-8"))
    return result, payload


def test_settings_require_ten_runs_and_positive_concurrency() -> None:
    problems = pc._flaky_settings_problems(_settings(runs=9))  # noqa: SLF001
    assert any("runs=9 < 10" in problem for problem in problems)
    more = pc._flaky_settings_problems(_settings(concurrency=0))  # noqa: SLF001
    assert any("concurrency=0" in problem for problem in more)
    assert pc._flaky_settings_problems(_settings()) == []  # noqa: SLF001


def test_settings_require_random_order_and_a_timezone_pool() -> None:
    problems = pc._flaky_settings_problems(_settings(order="file"))  # noqa: SLF001
    assert any("randomized order" in problem for problem in problems)
    empty = pc._flaky_settings_problems(_settings(tz_pool=()))  # noqa: SLF001
    assert any("tz_pool" in problem for problem in empty)


def test_fixed_seed_source_needs_runs_distinct_pool_values() -> None:
    short = pc._flaky_settings_problems(  # noqa: SLF001
        _settings(seed_source="fixed", seed_pool=(1, 2, 3))
    )
    assert any("distinct seed_pool" in problem for problem in short)
    dupes = pc._flaky_settings_problems(  # noqa: SLF001
        _settings(seed_source="fixed", seed_pool=tuple([7] * 10))
    )
    assert any("distinct seed_pool" in problem for problem in dupes)
    full = tuple(range(1, 11))
    assert (
        pc._flaky_settings_problems(  # noqa: SLF001
            _settings(seed_source="fixed", seed_pool=full)
        )
        == []
    )


def test_random_seed_generation_yields_ten_distinct_seeds() -> None:
    seeds = pc._flaky_seeds(_settings())  # noqa: SLF001
    assert len(seeds) == 10
    assert len(set(seeds)) == 10
    assert all(0 < seed < 2**31 for seed in seeds)


def test_profile_selection_reads_pr_and_nightly_from_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shared keys merge with `profiles.<name>`; the env selects the profile."""
    _use_section(monkeypatch, _section())
    pr = pc._flaky_settings()  # noqa: SLF001
    assert pr.profile == "pr"
    assert pr.suite == ("tests/unit",)
    assert pr.per_run_timeout_s == 180.0
    assert pr.total_budget_s == 720.0
    assert pr.runs == 10  # shared top-level key, not profile-scoped
    assert pr.max_run_utilization == 0.9
    assert pc._flaky_settings_problems(pr) == []  # noqa: SLF001

    monkeypatch.setenv("PAGEHAND_FLAKY_PROFILE", "nightly")
    nightly = pc._flaky_settings()  # noqa: SLF001
    assert nightly.profile == "nightly"
    assert nightly.suite == (
        "tests/unit",
        "tests/integration",
        "tests/contract",
        "tests/security",
    )
    assert nightly.per_run_timeout_s == 600.0
    assert nightly.total_budget_s == 2400.0
    assert pc._flaky_settings_problems(nightly) == []  # noqa: SLF001


def test_unknown_profile_fails_before_spawning(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_section(monkeypatch, _section())
    monkeypatch.delenv("PAGEHAND_FLAKY_RUN_ID", raising=False)
    monkeypatch.setenv("PAGEHAND_FLAKY_PROFILE", "quick")
    problems = pc._flaky_settings_problems(pc._flaky_settings())  # noqa: SLF001
    assert any("unknown flaky profile 'quick'" in problem for problem in problems)
    monkeypatch.setattr(
        pc, "_flaky_one", lambda **kwargs: pytest.fail("an unknown profile spawned a process")
    )
    result = pc.check_flaky()
    assert result.status == "FAIL"
    assert "unknown flaky profile 'quick'" in result.detail

    _use_section(monkeypatch, _section(default_profile="bogus"))
    monkeypatch.delenv("PAGEHAND_FLAKY_PROFILE", raising=False)
    assert any(
        "unknown flaky profile 'bogus'" in problem
        for problem in pc._flaky_settings_problems(pc._flaky_settings())  # noqa: SLF001
    )


def test_zero_slack_budget_is_rejected() -> None:
    """The old `900 == 3 x 300` config had no slack and hid budget kills."""
    problems = pc._flaky_settings_problems(  # noqa: SLF001
        _settings(per_run_timeout_s=300.0, total_budget_s=900.0)
    )
    assert any("zero-slack budget" in problem for problem in problems)
    assert any("min_total=960" in problem for problem in problems)


def test_waves_and_min_total_budget_math() -> None:
    settings = _settings(per_run_timeout_s=180.0, total_budget_s=720.0)
    assert pc._flaky_waves(settings) == 3  # noqa: SLF001 - ceil(10 / 4)
    assert pc._flaky_min_total_budget(settings) == 600.0  # noqa: SLF001 - 3*180 + 60
    single_wave = _settings(runs=10, concurrency=10, per_run_timeout_s=180.0, total_budget_s=240.0)
    assert pc._flaky_waves(single_wave) == 1  # noqa: SLF001
    assert pc._flaky_min_total_budget(single_wave) == 240.0  # noqa: SLF001 - 180 + 60


def test_report_path_is_per_profile(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pc, "REPORTS", tmp_path)
    assert pc._flaky_report_path("pr").name == "flaky.json"  # noqa: SLF001
    assert pc._flaky_report_path("nightly").name == "flaky-nightly.json"  # noqa: SLF001
    assert pc._flaky_report_path().parent == tmp_path  # noqa: SLF001 - pr default


def test_headroom_over_ninety_percent_is_a_failure() -> None:
    """A clean verdict still fails when a run eats the timeout headroom (A27)."""
    settings = _settings(per_run_timeout_s=30.0)
    results = [_record(index, 300 + index, duration_s=5.0) for index in range(1, 10)]
    results.append(_record(10, 999, duration_s=28.0, tz="Europe/Berlin"))
    problems = pc._flaky_headroom_problems(results, settings)  # noqa: SLF001
    assert any(
        "headroom exceeded" in problem
        and "run=10" in problem
        and "seed=999" in problem
        and "tz=Europe/Berlin" in problem
        and "pid=1010" in problem
        for problem in problems
    )
    # Exactly 0.9 x per_run is the boundary and is still allowed.
    assert (
        pc._flaky_headroom_problems(  # noqa: SLF001
            [_record(1, 1, duration_s=27.0)], settings
        )
        == []
    )


def test_legacy_flat_block_without_profiles_still_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flat: dict[str, object] = {
        "runs": 10,
        "concurrency": 4,
        "per_run_timeout_s": 30,
        "total_budget_s": 180,
        "suite": "tests/unit",
        "order": "random",
        "tz_pool": list(TZ_POOL),
        "seed_source": "random",
    }
    _use_section(monkeypatch, flat)
    settings = pc._flaky_settings()  # noqa: SLF001
    assert settings.profile == "pr"
    assert settings.suite == ("tests/unit",)
    assert settings.max_run_utilization == 0.9
    assert pc._flaky_settings_problems(settings) == []  # noqa: SLF001


def test_shipped_config_profiles_are_honest(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real prime_check.config.yaml must pass the budget/profile rules."""
    monkeypatch.delenv("PAGEHAND_FLAKY_PROFILE", raising=False)
    pr = pc._flaky_settings()  # noqa: SLF001
    assert pr.profile == "pr"
    assert pr.suite == ("tests/unit",)
    assert pr.total_budget_s >= pc._flaky_min_total_budget(pr)  # noqa: SLF001
    assert pc._flaky_settings_problems(pr) == []  # noqa: SLF001

    monkeypatch.setenv("PAGEHAND_FLAKY_PROFILE", "nightly")
    nightly = pc._flaky_settings()  # noqa: SLF001
    assert nightly.suite == (
        "tests/unit",
        "tests/integration",
        "tests/contract",
        "tests/security",
    )
    assert nightly.total_budget_s >= pc._flaky_min_total_budget(nightly)  # noqa: SLF001
    assert pc._flaky_settings_problems(nightly) == []  # noqa: SLF001


def test_verdict_names_the_first_failure_with_run_seed_tz_and_nodeid() -> None:
    results = [_record(index, 100 + index) for index in range(1, 10)]
    results.append(
        _record(
            10,
            13,
            "fail",
            tz="Europe/Berlin",
            nodeids=("tests/unit/test_seeded.py::test_seeded_probe",),
        )
    )
    problems = pc._flaky_verdict_problems(results, 10)  # noqa: SLF001
    assert problems
    first = problems[0]
    assert "first failure:" in first
    for fact in ("run=10", "seed=13", "tz=Europe/Berlin", "pid=1010", "test_seeded_probe"):
        assert fact in first


def test_mixed_outcomes_are_a_failure() -> None:
    results = [_record(index, 200 + index) for index in range(1, 10)]
    results.append(_record(10, 13, "timeout", nodeids=()))
    problems = pc._flaky_verdict_problems(results, 10)  # noqa: SLF001
    assert any("budget exceeded" in problem for problem in problems)
    assert any("mixed outcomes ['pass', 'timeout']" in problem for problem in problems)


def test_duplicate_pid_seed_records_are_a_failure() -> None:
    results = [_record(index, 200 + index) for index in range(1, 10)]
    results.append(_record(10, 201, "pass", pid=1001))
    problems = pc._flaky_verdict_problems(results, 10)  # noqa: SLF001
    assert any("distinct (pid, seed) records 9 != 10" in problem for problem in problems)


def test_report_validation_rejects_missing_and_short_reports() -> None:
    assert pc._flaky_report_problems(None, 10) == ["reports/flaky.json missing"]  # noqa: SLF001
    short = {
        "runs": 10,
        "distinct_pairs": 4,
        "results": [
            {
                "run": index,
                "run_id": f"r{index}",
                "seed": index,
                "hashseed": "1",
                "tz": "UTC",
                "pid": 900 + index,
                "exit_code": 0,
                "outcome": "pass",
                "failing_nodeids": [],
                "duration_s": 0.1,
            }
            for index in range(1, 5)
        ],
    }
    problems = pc._flaky_report_problems(short, 10)  # noqa: SLF001
    assert any("report records=4 != 10" in problem for problem in problems)
    assert any("report distinct (pid,seed)=4 != 10" in problem for problem in problems)
    assert any("report distinct_pairs=4" in problem for problem in problems)


@pytest.mark.skipif(
    os.environ.get("PAGEHAND_FLAKY_RUN_ID") is not None,
    reason="detector self-test does not run inside a detector run",
)
def test_detector_records_ten_distinct_pid_seed_pairs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(
        suite=(_probe_suite(tmp_path),),
        seed_source="fixed",
        seed_pool=tuple(range(1, 11)),
    )
    result, payload = _run_detector(monkeypatch, tmp_path, settings)
    assert result.status == "PASS", result.detail
    results = payload["results"]
    assert isinstance(results, list)
    assert payload["runs"] == 10
    assert payload["ok"] is True
    assert payload["distinct_pairs"] == 10
    assert len(results) == 10
    pids = {item["pid"] for item in results}
    seeds = {item["seed"] for item in results}
    assert len(pids) == 10
    assert len(seeds) == 10
    assert seeds == set(range(1, 11))
    assert {item["tz"] for item in results} == set(TZ_POOL[:3])
    assert {item["outcome"] for item in results} == {"pass"}
    assert all(item["exit_code"] == 0 for item in results)
    assert len({item["run_id"] for item in results}) == 10
    assert "10 separate pytest processes" in result.detail


@pytest.mark.skipif(
    os.environ.get("PAGEHAND_FLAKY_RUN_ID") is not None,
    reason="detector self-test does not run inside a detector run",
)
def test_detector_catches_the_seeded_flake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _settings(
        suite=(_probe_suite(tmp_path),),
        seed_source="fixed",
        seed_pool=(1, 2, 3, 4, 5, 6, 7, 8, 9, 13),
    )
    result, payload = _run_detector(monkeypatch, tmp_path, settings)
    assert result.status == "FAIL"
    assert "seed=13" in result.detail
    assert "nodeid=" in result.detail
    assert payload["ok"] is False
    results = payload["results"]
    assert isinstance(results, list)
    flaked = [item for item in results if item["outcome"] == "fail"]
    assert flaked
    assert [item["seed"] for item in flaked] == [13]
    assert flaked[0]["failing_nodeids"]
    assert "test_seeded_probe_stays_stable" in flaked[0]["failing_nodeids"][0]
    assert payload["outcomes"] == ["fail", "pass"]


@pytest.mark.skipif(
    os.environ.get("PAGEHAND_FLAKY_RUN_ID") is not None,
    reason="detector self-test does not run inside a detector run",
)
def test_budget_exhaustion_is_a_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _settings(
        suite=(_probe_suite(tmp_path),),
        per_run_timeout_s=0.01,
        total_budget_s=5.0,
        seed_source="fixed",
        seed_pool=tuple(range(1, 11)),
    )
    result, payload = _run_detector(monkeypatch, tmp_path, settings)
    assert result.status == "FAIL"
    assert "budget exceeded" in result.detail
    results = payload["results"]
    assert isinstance(results, list)
    assert len(results) == 10
    assert {item["outcome"] for item in results} == {"timeout"}


def test_seeded_shuffle_is_deterministic_and_seed_scoped() -> None:
    items = [f"node-{index}" for index in range(24)]
    first = shuffled_order(list(items), 7)
    second = shuffled_order(list(items), 7)
    assert first == second
    assert first != items
    assert sorted(first) == sorted(items)
    assert shuffled_order(list(items), 8) != first


def test_seeded_payload_and_clock_are_data_only() -> None:
    payload = seeded_payload(seed=7)
    assert payload["count"] == 3
    items = payload["items"]
    assert isinstance(items, list)
    assert [item["index"] for item in items] == [0, 1, 2]
    assert payload == seeded_payload(seed=7)
    assert payload != seeded_payload(seed=8)
    clock = seeded_clock(seed=7)
    assert clock == seeded_clock(seed=7)
    assert clock.tzinfo is not None
    assert 0 <= (clock - CLOCK_EPOCH).total_seconds() < CLOCK_SPAN_S
    assert (
        os.environ.get("PAGEHAND_FLAKY_SEED") is None or os.environ["PAGEHAND_FLAKY_SEED"].isdigit()
    )

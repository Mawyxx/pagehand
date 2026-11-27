"""M3-S1 — checker depth: producer evidence, oracle tokens, precision, freshness."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts import prime_check as pc


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_t613_err_variant_requires_a_producer_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pagehand.domain.errors import ErrorCode

    src = tmp_path / "src"
    tests = tmp_path / "tests"
    _write(
        src / "producer.py",
        "from pagehand.domain.errors import ErrorCode, PageHandError\n"
        "def make():\n"
        "    raise PageHandError(ErrorCode.SYNTHETIC, 'x')\n",
    )
    test_file = _write(
        tests / "test_synthetic.py",
        "def test_only_names_the_code():\n"
        "    assert 'ErrorCode.SYNTHETIC' == 'ErrorCode.SYNTHETIC'\n",
    )
    monkeypatch.setattr(pc, "SRC", src)
    monkeypatch.setattr(pc, "TESTS", tests)
    monkeypatch.setattr(pc, "_route_handlers", lambda: {})
    monkeypatch.setattr(
        pc,
        "_error_ownership",
        lambda: {member.name: "test" for member in ErrorCode},
    )
    negative = pc.check_err_variant()
    assert negative.status == "FAIL"
    assert "SYNTHETIC" in negative.detail

    test_file.write_text(
        "from producer import make\n"
        "def test_calls_the_producer():\n"
        "    try:\n"
        "        make()\n"
        "    except Exception as exc:\n"
        "        assert 'ErrorCode.SYNTHETIC' in repr(exc)\n",
        encoding="utf-8",
    )
    positive = pc.check_err_variant()
    assert positive.status == "PASS", positive.detail


def test_t614_intent_lock_requires_oracle_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    arch = _write(
        tmp_path / "ARCH.md",
        "acceptance_criteria:\n"
        "  - id: AC-001\n"
        '    oracle: {kind: error_id, assert: "PROFILE_ARCHIVED"}\n',
    )
    test_file = _write(
        tmp_path / "test_oracle.py",
        "def test_name_only():\n    assert 1 == 1\n",
    )
    lock = _write(
        tmp_path / "TDD-LOCK-M3.md",
        "```yaml\n"
        "- id: T-999\n"
        "  family: unit\n"
        "  behavior/op: probe\n"
        "  input: {class: valid, concrete: x}\n"
        "  action: call\n"
        "  oracle: {kind: error_id, assert: 'PROFILE_ARCHIVED'}\n"
        "  expected: fail\n"
        "  priority: P1\n"
        "  links: AC-001 · A34\n"
        "  fails_first: missing\n"
        "```\n\n"
        "```yaml\n"
        f"test_map:\n  '{test_file.as_posix()}':\n    test_name_only: ['T-999']\n"
        "```\n",
    )
    monkeypatch.setattr(pc, "ARCH", arch)
    monkeypatch.setattr(pc, "M3_TDD", lock)
    problems = pc._intent_oracle_problems()  # noqa: SLF001 - gate SSOT
    assert problems
    assert "assert none of" in problems[0]

    test_file.write_text(
        "def test_name_only():\n    assert 'PROFILE_ARCHIVED' == 'PROFILE_ARCHIVED'\n",
        encoding="utf-8",
    )
    assert pc._intent_oracle_problems() == []  # noqa: SLF001


def test_t615_ratchet_uses_json_precision() -> None:
    payload = {"totals": {"percent_covered": 95.37}}
    assert pc._coverage_percent_from_json(payload) == 95.37  # noqa: SLF001
    actual = pc._coverage_percent_from_json(payload)  # noqa: SLF001
    assert actual > 95.30
    assert not (95.29 > 95.30)
    with pytest.raises(ValueError):
        pc._coverage_percent_from_json({"totals": {}})  # noqa: SLF001


def test_t616_reports_freshness_compares_live_counters(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    evidence = "counter: 102 pass / 37 skipped / 139 registered"
    (reports / "prime-check-full.json").write_text(
        json.dumps({"summary": {"pass": 99, "skip": 40, "total": 139}}), encoding="utf-8"
    )
    stale = pc.reports_freshness(
        reports,
        expected_green=102,
        expected_skip=37,
        expected_total=139,
        evidence_text=evidence,
    )
    assert stale
    assert any("stale" in item for item in stale)

    (reports / "prime-check-full.json").write_text(
        json.dumps({"summary": {"pass": 102, "skip": 37, "total": 139}}), encoding="utf-8"
    )
    assert (
        pc.reports_freshness(
            reports,
            expected_green=102,
            expected_skip=37,
            expected_total=139,
            evidence_text=evidence,
        )
        == []
    )


def test_t617_m3_lock_hash_is_frozen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert pc.check_tdd().status == "PASS", pc.check_tdd().detail
    entries = pc._lock_entries(pc.M3_TDD)  # noqa: SLF001
    assert len(entries) == 85
    false_hash = _write(tmp_path / "tdd-lock-m3.sha256", "0" * 64 + "\n")
    monkeypatch.setattr(pc, "M3_LOCK_HASH", false_hash)
    broken = pc.check_tdd()
    assert broken.status == "FAIL"
    assert "hash mismatch" in broken.detail

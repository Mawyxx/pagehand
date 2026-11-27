"""M2-FIX5 — checker honesty: ADR parsing, coverage denominator, one-writer gate."""

from __future__ import annotations

from pathlib import Path

from scripts import prime_check as pc


def _adr(number: int, *, options: str, revisit: bool = True) -> str:
    sections = [
        f"# ADR {number:04d} — test decision",
        "## CONTEXT",
        "A real trade-off exists and must be recorded for the next engineer.",
        "## OPTIONS",
        options,
        "## CHOICE",
        "Option 2 is chosen because it keeps the invariant visible.",
        "## REASON",
        "The chosen option preserves the failure semantics required by the law.",
        "## TRADE-OFF",
        "The rejected option was cheaper but would hide an unknown outcome.",
    ]
    if revisit:
        sections += [
            "## REVISIT-IF",
            "Revisit when the adapter can prove that no request left the process.",
        ]
    return "\n\n".join(sections) + "\n"


GOOD_OPTIONS = (
    "1. **Cheap option.** Rejected: it hides the unknown outcome from the caller.\n"
    "2. **Explicit state.** Chosen: the ledger records dispatch as an explicit fact."
)


def _seed(tmp_path: Path, count: int = 27) -> Path:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    for index in range(1, count + 1):
        (adr_dir / f"{index:04d}-seed.md").write_text(
            _adr(index, options=GOOD_OPTIONS), encoding="utf-8"
        )
    return adr_dir


def test_decision_log_parses_sections_and_option_dispositions(
    tmp_path: Path, monkeypatch: object
) -> None:
    adr_dir = _seed(tmp_path)
    monkeypatch.setattr(pc, "DOCS", tmp_path)  # type: ignore[attr-defined]
    result = pc.check_decision_log()
    assert result.status == "PASS", result.detail
    assert "6 fields" in result.detail

    (adr_dir / "9998-one-option.md").write_text(
        _adr(9998, options="1. **Only option.** Chosen: no alternative was weighed."),
        encoding="utf-8",
    )
    result = pc.check_decision_log()
    assert result.status == "FAIL"
    assert "OPTIONS" in result.detail


def test_decision_log_rejects_missing_section_and_undispositioned_option(
    tmp_path: Path, monkeypatch: object
) -> None:
    _seed(tmp_path)
    monkeypatch.setattr(pc, "DOCS", tmp_path)  # type: ignore[attr-defined]

    (tmp_path / "adr" / "9997-no-revisit.md").write_text(
        _adr(9997, options=GOOD_OPTIONS, revisit=False), encoding="utf-8"
    )
    result = pc.check_decision_log()
    assert result.status == "FAIL"
    assert "REVISIT-IF" in result.detail

    (tmp_path / "adr" / "9997-no-revisit.md").unlink()
    (tmp_path / "adr" / "9996-option-without-reason.md").write_text(
        _adr(
            9996,
            options=(
                "1. **Cheap option.** It is simply cheaper.\n"
                "2. **Explicit state.** Chosen: explicit is honest."
            ),
        ),
        encoding="utf-8",
    )
    result = pc.check_decision_log()
    assert result.status == "FAIL"
    assert "no rejection reason" in result.detail


def test_runtime_denominator_uses_rglob_and_sees_unimported_files(
    tmp_path: Path, monkeypatch: object
) -> None:
    scope = tmp_path / "scope"
    scope.mkdir()
    (scope / "measured.py").write_text("VALUE = 1\n", encoding="utf-8")
    (scope / "never_imported.py").write_text("OTHER = 2\n", encoding="utf-8")
    (scope / "nested").mkdir()
    (scope / "nested" / "deep.py").write_text("DEEP = 3\n", encoding="utf-8")

    monkeypatch.setattr(pc, "_runtime_scope_patterns", lambda: ["scope/**"])
    assert pc._runtime_files(tmp_path) == {
        "scope/measured.py",
        "scope/never_imported.py",
        "scope/nested/deep.py",
    }

    monkeypatch.setattr(pc, "_coverage_reported_files", lambda: {"scope/measured.py"})
    missing = pc._missing_runtime_files(tmp_path)
    assert missing == ["scope/nested/deep.py", "scope/never_imported.py"]


def test_rest_scope_is_runtime_minus_critical() -> None:
    critical = pc._critical_files()
    # Every act_* module belongs to the critical dispatch family, including
    # act_result (settle_failed_claim / unknown_after_dispatch) and act_helpers.
    act_modules = {
        f"src/pagehand/application/{path.name}"
        for path in (pc.ROOT / "src" / "pagehand" / "application").glob("act_*.py")
    }
    assert act_modules, "the act_* family must exist"
    assert act_modules <= critical, sorted(act_modules - critical)
    for path in (
        "src/pagehand/application/action.py",
        "src/pagehand/application/act_result.py",
        "src/pagehand/application/act_helpers.py",
        "src/pagehand/application/invoke_service.py",
        "src/pagehand/application/task_sweep.py",
        "src/pagehand/application/collect.py",
        "src/pagehand/domain/actions.py",
    ):
        assert path in critical, path
    rest = pc._rest_files()
    assert rest, "rest_scope must not be empty"
    assert not (set(rest) & critical)
    assert "src/pagehand/domain/model.py" in rest


def test_concurrency_gate_covers_identical_act_batches() -> None:
    result = pc.check_concurrency()
    assert result.status == "PASS", result.detail
    text = (pc.TESTS / "integration" / "test_concurrency.py").read_text(encoding="utf-8")
    assert "test_parallel_identical_page_act_clicks_once" in text
    assert "ACTION_OUTCOME_UNKNOWN" in text

"""M5-DOWNLOADS checker depth — the frozen downloads lock and the ARCH AC table.

The gates themselves (`--only tdd-lock-gate`, `--only intent-lock-gate`) are the
integration proof; these tests lock the pure decisions so a silent edit is caught
before the gate run.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
import yaml
from scripts import prime_check as pc


def _entry(ident: str = "T-1000", **overrides: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "id": ident,
        "family": "unit",
        "behavior/op": "download_save publishes the exact bytes",
        "input": {"class": "valid", "concrete": "one completed download"},
        "action": "page_capture(action=download_save)",
        "oracle": {"kind": "fs", "assert": "saved path bytes equal sha256"},
        "expected": "exact bytes under the jail",
        "priority": "P0",
        "links": "AC-DL-02 · A61",
        "fails_first": "save writes a truncated file",
    }
    entry.update(overrides)
    return entry


def _write_lock(tmp_path: Path, entries: list[dict[str, object]]) -> Path:
    lock = tmp_path / "TDD-LOCK-DOWNLOADS.md"
    body = yaml.safe_dump(entries, sort_keys=False, allow_unicode=True)
    lock.write_text(f"# TDD-LOCK — M5\n\n```yaml\n{body}```\n", encoding="utf-8")
    return lock


def _write_hash(tmp_path: Path, lock: Path, digest: str | None = None) -> Path:
    recorded = digest if digest is not None else hashlib.sha256(lock.read_bytes()).hexdigest()
    path = tmp_path / "tdd-lock-m5.sha256"
    path.write_text(recorded + "\n", encoding="utf-8")
    return path


def test_valid_single_entry_lock_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry()])
    monkeypatch.setattr(pc, "M5_TDD", lock)
    monkeypatch.setattr(pc, "M5_LOCK_HASH", _write_hash(tmp_path, lock))
    assert pc._m5_lock_problems(expected=1) == []  # noqa: SLF001 - gate SSOT


def test_missing_oracle_kind_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry(oracle={"kind": "", "assert": ""})])
    monkeypatch.setattr(pc, "M5_TDD", lock)
    monkeypatch.setattr(pc, "M5_LOCK_HASH", _write_hash(tmp_path, lock))
    problems = pc._m5_lock_problems(expected=1)  # noqa: SLF001
    assert "T-1000: oracle lacks kind/assert" in problems


def test_unknown_oracle_kind_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry(oracle={"kind": "vibes", "assert": "it works"})])
    monkeypatch.setattr(pc, "M5_TDD", lock)
    monkeypatch.setattr(pc, "M5_LOCK_HASH", _write_hash(tmp_path, lock))
    problems = pc._m5_lock_problems(expected=1)  # noqa: SLF001
    assert "T-1000: oracle kind vibes is not canonical" in problems


def test_hash_mismatch_fails_without_adr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry()])
    monkeypatch.setattr(pc, "M5_TDD", lock)
    monkeypatch.setattr(pc, "M5_LOCK_HASH", _write_hash(tmp_path, lock, "0" * 64))
    problems = pc._m5_lock_problems(expected=1)  # noqa: SLF001
    assert "M5 TDD-LOCK changed without ADR (hash mismatch)" in problems


def test_ids_outside_the_frozen_range_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _write_lock(tmp_path, [_entry("T-999")])
    monkeypatch.setattr(pc, "M5_TDD", lock)
    monkeypatch.setattr(pc, "M5_LOCK_HASH", _write_hash(tmp_path, lock))
    problems = pc._m5_lock_problems()  # noqa: SLF001
    assert any("outside T-1000" in problem for problem in problems)


def test_real_downloads_lock_is_complete() -> None:
    assert pc._m5_lock_problems() == []  # noqa: SLF001
    assert len(pc._m5_entries()) == pc.M5_LOCK_ENTRIES  # noqa: SLF001


def test_real_arch_downloads_table_is_traced() -> None:
    assert pc._m5_dl_intent_problems() == []  # noqa: SLF001


def test_arch_table_missing_an_ac_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    arch = tmp_path / "ARCH-DOWNLOADS.md"
    arch.write_text(
        "| AC | fact | oracle | tests |\n"
        "|---|---|---|---|\n"
        "| AC-DL-01 | a download appears | `fs` | T-1000 |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(pc, "ARCH_DOWNLOADS", arch)
    problems = pc._m5_dl_intent_problems()  # noqa: SLF001
    assert "ARCH-DOWNLOADS AC set mismatch: found 1 ACs" in problems
    assert any("AC-DL-12" in problem for problem in problems)


def test_latest_review_uses_the_filename_date_on_a_fresh_checkout(tmp_path: Path) -> None:
    old = tmp_path / "2026-11-08-old.md"
    new = tmp_path / "2026-11-26-new.md"
    old.write_text("old", encoding="utf-8")
    new.write_text("new", encoding="utf-8")
    stamp = 1_700_000_000
    os.utime(old, (stamp, stamp))
    os.utime(new, (stamp, stamp))
    assert pc._latest(tmp_path) == new  # noqa: SLF001

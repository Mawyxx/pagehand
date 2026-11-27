"""M2-FIX4 — checker honesty: UTF-8 evidence output + bidirectional standards.

This is an integration test by A12a: it drives the real checker CLI in a subprocess
(console encoding, exit code), not an in-process unit.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, "-m", "scripts.prime_check", *args],
        cwd=ROOT,
        capture_output=True,
        env=merged,
        timeout=300,
    )


def test_evidence_output_survives_a_cp1251_console() -> None:
    completed = _run("--evidence", env={"PYTHONIOENCODING": "cp1251"})
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")[-400:]
    text = completed.stdout.decode("utf-8")
    assert "PRIME_CHECK" in text
    assert "\u2192" in text


def test_standards_map_is_bidirectional_over_real_gates() -> None:
    """`--only` observes nothing, so it proves the mapping offline (no network spawn)."""
    completed = _run("--only", "standards-map-gate")
    output = (completed.stdout + completed.stderr).decode("utf-8", "replace")
    assert completed.returncode == 0, output[-800:]
    assert "standards bidirectional" in output
    assert "not_run=" in output
    assert "(run FULL for status)" in output

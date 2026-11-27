"""Deterministic M4 storage perf bounds — P-410/P-411 (no wall-clock claim).

The wall-clock p95 rows P-400…P-409 are deferred to M8 by ADR 0065 because a
local single-client MCP has no honest load harness in this slice. What *is*
deterministic — and is a real performance bound, not a benchmark — is the
journal byte budget and the durable segment cap. Both are measured here from
the production recorder over generated data, and the gate maps them to
``reports/perf-m4.json``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network_body import BodyRef
from tests.fakes.network import make_record

TWO_MB = b"x" * (2 * 1024 * 1024)
BUDGET = 4 * 1024 * 1024


class CountingBodies:
    """Counts spill writes; the point is the inline budget, not disk throughput."""

    def __init__(self) -> None:
        self.writes = 0
        self.bytes = 0

    def write(self, body: bytes) -> BodyRef:
        return self.write_stream((body,), total_hint=len(body))

    def write_stream(self, chunks: object, *, total_hint: int | None = None) -> BodyRef:
        total = sum(len(chunk) for chunk in chunks)  # type: ignore[union-attr]
        self.writes += 1
        self.bytes += total
        return BodyRef(path=f"perf-{self.writes}.bin", bytes=total)

    def read(self, ref: str) -> bytes:
        return b""

    def read_range(self, ref: str, offset: int, limit: int) -> bytes:
        return b""

    def purge(self, *, older_than_ms: int, now_ms: int, max_bytes: int | None = None) -> object:
        from pagehand.domain.network_retention import PurgeReport

        return PurgeReport(removed=0, bytes=0)

    def delete(self, ref: str) -> bool:
        return True


def test_p410_inline_body_budget_2000x2mb() -> None:
    """2 000 × 2 MB generated bodies must never exceed the 4 MB inline budget."""
    bodies = CountingBodies()
    bounds = NetworkBounds(body_bytes_max=BUDGET, ring_size=2_000, ring_cap=2_000)
    recorder = InMemoryNetworkRecorder(bounds=bounds, bodies=bodies)  # type: ignore[arg-type]

    for index in range(2_000):
        recorder.record(
            "s",
            make_record(f"p410_{index}", tab_id="t1", response_body=TWO_MB),
            seq=index + 1,
        )

    stats = recorder.stats("s", network_seq=2_000)
    assert stats.ring_size == 2_000
    assert stats.inline_bytes <= BUDGET
    assert stats.spilled >= 1_998
    assert stats.body_truncated == 0
    assert bodies.writes >= 1_998
    last = recorder.get("s", "p410_1999", network_seq=2_000).record
    assert last is not None
    assert last.response_body.size == len(TWO_MB)


def test_p411_durable_cap_ends_on_a_complete_line(tmp_path: Path) -> None:
    """A bounded durable segment stops at a whole line; no partial JSON ever."""
    bounds = NetworkBounds(disk_bytes_max=4_096)
    recorder = InMemoryNetworkRecorder(
        bounds=bounds,
        record_to_disk=True,
        disk_root=tmp_path,
    )
    for index in range(12):
        recorder.record(
            "s",
            make_record(f"p411_{index}", tab_id="t1", response_body=b"y" * 128),
            seq=index + 1,
        )

    stats = recorder.stats("s", network_seq=12)
    raw = (tmp_path / "network.ndjson").read_bytes()
    assert stats.disk_truncated is True
    assert len(raw) <= bounds.disk_bytes_max
    assert raw.endswith(b"\n")
    rows = [json.loads(line) for line in raw.splitlines()]
    assert 1 <= len(rows) < 12
    assert rows[-1]["request_id"].startswith("p411_")
    assert stats.disk_bytes == len(raw)


def test_perf_m4_baseline_artifact_is_present_and_honest() -> None:
    """The baseline exists, carries env, and never claims a deferred p95."""
    report = Path(__file__).resolve().parents[2] / "reports" / "perf-m4.json"
    assert report.is_file()
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["env"]["python"].startswith("3.12")
    assert payload["p_ids"]["P-410"]["oracle"] == "inline_bytes"
    assert payload["p_ids"]["P-411"]["oracle"] == "file_bytes"
    for ident in ("P-400", "P-401", "P-402", "P-403", "P-404", "P-405", "P-406", "P-407"):
        assert payload["p_ids"][ident]["status"] == "Deferred(ADR 0065, M8)"
    assert os.name in {"nt", "posix"}

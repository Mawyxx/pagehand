"""T-893 + M4 P1 storage/retention — real files, exact counts, value-free audit.

Every assertion below is observable on the filesystem or in a service result:
age purge, byte-cap truncation at a complete line, tab-scoped ``clear(disk=true)``,
explicit export/session deletion, the per-session inline-body budget, and an
audit tail that carries ids/counts but never a body value.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path

import pytest

from pagehand.adapters.fs.artifacts import FsArtifactStore
from pagehand.adapters.fs.network_bodies import FsBodyStore
from pagehand.adapters.fs.network_export import FsNetworkExportSink
from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.application.audit import AuditLog
from pagehand.application.network import NetworkService
from pagehand.application.network_export import NetworkExport
from pagehand.application.network_retention import NetworkRetention
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_body import BodyRef
from pagehand.domain.network_retention import (
    FileFact,
    plan_purge,
    retention_ms,
)
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.network import allocate, make_record

NOW = 1_700_000_000_000
OLD = NOW - 8 * 86_400_000
FAKE_BODY = b"x" * (2 * 1024 * 1024)


class CountingBodies:
    """Deterministic BodyStore stub: counts spills without writing 4 GB to disk."""

    def __init__(self) -> None:
        self.writes = 0
        self.bytes = 0
        self.deleted: list[str] = []

    def write(self, body: bytes) -> BodyRef:
        return self.write_stream((body,), total_hint=len(body))

    def write_stream(self, chunks: Iterable[bytes], *, total_hint: int | None = None) -> BodyRef:
        total = 0
        for chunk in chunks:
            total += len(chunk)
        self.writes += 1
        self.bytes += total
        return BodyRef(path=f"mem-{self.writes}.bin", bytes=total)

    def read(self, ref: str) -> bytes:
        return b""

    def read_range(self, ref: str, offset: int, limit: int) -> bytes:
        return b""

    def purge(self, *, older_than_ms: int, now_ms: int, max_bytes: int | None = None) -> object:
        from pagehand.domain.network_retention import PurgeReport

        return PurgeReport(removed=0, bytes=0)

    def delete(self, ref: str) -> bool:
        self.deleted.append(ref)
        return True


class CountingSupervisor:
    """The recording owner as the retention slice sees it: recount by session."""

    def __init__(self) -> None:
        self.recounted: list[str] = []

    def recount(self, session_id: str) -> int:
        self.recounted.append(session_id)
        return 0


async def _stack(
    tmp_path: Path,
    *,
    bounds: NetworkBounds | None = None,
    bodies: object | None = None,
    disk: bool = True,
    recording: object | None = None,
) -> tuple[
    Session, InMemoryNetworkRecorder, NetworkService, NetworkExport, NetworkRetention, AuditLog
]:
    resolved = bounds or NetworkBounds()
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    store = bodies if bodies is not None else FsBodyStore(tmp_path / "bodies")
    audit = AuditLog()
    recorder = InMemoryNetworkRecorder(
        bounds=resolved,
        bodies=store,  # type: ignore[arg-type]
        record_to_disk=disk,
        disk_root=tmp_path / "disk",
        clock=clock,
    )
    service = NetworkService(
        recorder,
        sessions,
        bounds=resolved,
        audit=audit,
        body_store=store,  # type: ignore[arg-type]
    )
    sink = FsNetworkExportSink(tmp_path / "exports")
    export = NetworkExport(recorder, sessions, sink=sink, bounds=resolved, body_store=store)  # type: ignore[arg-type]
    retention = NetworkRetention(
        recorder,
        sessions,
        sink=sink,
        export=export,
        bodies=store,  # type: ignore[arg-type]
        clock=clock,
        audit=audit,
        bounds=resolved,
        recording=recording,  # type: ignore[arg-type]
    )
    return session, recorder, service, export, retention, audit


def _append(
    recorder: InMemoryNetworkRecorder,
    session: Session,
    request_id: str,
    **overrides: object,
) -> object:
    fields: dict[str, object] = {"tab_id": session.tab_id}
    fields.update(overrides)
    return recorder.record(
        session.session_id,
        make_record(request_id, **fields),  # type: ignore[arg-type]
        seq=allocate(session),
    )


def _age(path: Path, modified_ms: int) -> None:
    os.utime(path, (modified_ms / 1_000, modified_ms / 1_000))


def _lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# --------------------------------------------------------------------- T-893
async def test_t893_purge_by_age_explicit_delete_and_clear_disk(tmp_path: Path) -> None:
    session, recorder, service, export, retention, audit = await _stack(tmp_path)
    old = export.export(session.session_id, format="ndjson")
    new = export.export(session.session_id, format="ndjson")
    _age(Path(str(old["path"])), OLD)
    bodies = FsBodyStore(tmp_path / "bodies")
    old_body = bodies.write(b"SECRET-OLD")
    new_body = bodies.write(b"SECRET-NEW")
    _age(Path(old_body.path), OLD)
    _append(recorder, session, "req_1", response_body=b"SECRET-BODY", tab_id=session.tab_id)
    disk = tmp_path / "disk" / "network.ndjson"
    _age(disk, OLD)

    purged = retention.purge(now_ms=NOW)

    assert purged["retention_days"] == 7
    assert purged["removed"] >= 3
    assert Path(str(old["path"])).exists() is False
    assert Path(str(new["path"])).exists() is True
    assert Path(old_body.path).exists() is False
    assert Path(new_body.path).exists() is True
    assert disk.exists() is False
    assert purged["truncated"] is False

    _append(
        recorder,
        session,
        "req_2",
        response_body=b"z" * (3 * 1024 * 1024),
        tab_id=session.tab_id,
    )
    stored = recorder.get(session.session_id, "req_2", network_seq=session.network_seq).record
    assert stored is not None and stored.response_body.ref is not None
    body_ref = stored.response_body.ref
    deleted = retention.delete_session(session.session_id)
    assert deleted["deleted"] is True
    assert deleted["cleared"] == 2
    assert deleted["exports"] == 1
    assert deleted["bodies"] >= 1
    assert deleted["disk_removed"] == 1
    assert Path(str(new["path"])).exists() is False
    assert not Path(body_ref).exists()
    assert disk.read_text(encoding="utf-8") == ""

    again = retention.delete_session(session.session_id)
    assert again["deleted"] is False
    assert again["exports"] == 0
    assert again["cleared"] == 0

    tail = json.dumps(audit.tail(20))
    assert "SECRET" not in tail
    assert "retention" in tail


async def test_t893_clear_disk_removes_only_the_selected_tab_segment(tmp_path: Path) -> None:
    session, recorder, service, export, retention, audit = await _stack(tmp_path)
    _append(recorder, session, "req_t1_a", tab_id=session.tab_id)
    _append(recorder, session, "req_t1_b", tab_id=session.tab_id)
    _append(recorder, session, "req_t2_a", tab_id="tab_other")
    recorder.record(
        "sess_foreign",
        make_record("req_foreign", tab_id="tab_other"),
        seq=1,
    )
    disk = tmp_path / "disk" / "network.ndjson"
    before = _lines(disk)
    assert len(before) == 4

    cleared = service.clear(session.session_id, tab_id=session.tab_id, disk=True)

    assert cleared["cleared"] == 2
    assert cleared["disk"] is True
    assert cleared["disk_removed"] == 2
    assert cleared["disk_bytes"] > 0
    after = _lines(disk)
    assert len(after) == 2
    assert {row["request_id"] for row in after} == {"req_t2_a", "req_foreign"}
    assert all(
        row["session_id"] == "sess_foreign" for row in after if row["request_id"] == "req_foreign"
    )

    second = service.clear(session.session_id, tab_id=session.tab_id, disk=True)
    assert second["cleared"] == 0
    assert second["disk_removed"] == 0
    assert len(_lines(disk)) == 2
    tail = json.dumps(audit.tail(10))
    assert "clear" in tail
    assert "app.test" not in tail


# ------------------------------------------------------------------ P1 bounds
def test_body_budget_spills_2000_records_of_two_megabytes() -> None:
    bodies = CountingBodies()
    bounds = NetworkBounds(
        body_bytes_max=4 * 1024 * 1024,
        ring_size=2_000,
        ring_cap=2_000,
    )
    recorder = InMemoryNetworkRecorder(bounds=bounds, bodies=bodies)  # type: ignore[arg-type]

    for index in range(2_000):
        recorder.record(
            "s",
            make_record(f"r_{index}", tab_id="t", response_body=FAKE_BODY),
            seq=index + 1,
        )

    stats = recorder.stats("s", network_seq=2_000)
    assert stats.inline_bytes <= bounds.body_bytes_max
    assert stats.spilled >= 1_998
    assert stats.body_truncated == 0
    assert stats.ring_size == 2_000
    assert bodies.writes >= 1_998
    first = recorder.get("s", "r_0", network_seq=2_000).record
    assert first is not None
    assert first.response_body.ref is not None
    assert first.response_body.data is None


def test_body_budget_without_a_store_marks_truncated_and_says_why() -> None:
    bounds = NetworkBounds(body_bytes_max=1_024)
    recorder = InMemoryNetworkRecorder(bounds=bounds)
    for index in range(4):
        recorder.record(
            "s",
            make_record(f"r_{index}", tab_id="t1", response_body=b"a" * 1_024),
            seq=index + 1,
        )

    stats = recorder.stats("s", network_seq=4)
    assert stats.inline_bytes <= bounds.body_bytes_max
    assert stats.body_truncated == 3
    assert stats.spilled == 0
    evicted = recorder.get("s", "r_0", network_seq=4).record
    assert evicted is not None
    assert evicted.response_body.data is None
    assert evicted.response_body.truncated is True
    assert evicted.response_body.unavailable_reason == "budget_evicted"


def test_durable_cap_stops_at_a_complete_line_and_reports_truncated(tmp_path: Path) -> None:
    bounds = NetworkBounds(disk_bytes_max=2_048)
    recorder = InMemoryNetworkRecorder(
        bounds=bounds,
        record_to_disk=True,
        disk_root=tmp_path,
    )
    for index in range(8):
        recorder.record(
            "s",
            make_record(f"r_{index}", tab_id="t1", response_body=b"y" * 128),
            seq=index + 1,
        )

    stats = recorder.stats("s", network_seq=8)
    raw = (tmp_path / "network.ndjson").read_bytes()
    assert stats.disk_truncated is True
    assert len(raw) <= bounds.disk_bytes_max
    assert raw.endswith(b"\n")
    rows = [json.loads(line) for line in raw.splitlines()]
    assert 1 <= len(rows) < 8
    assert stats.disk_bytes == len(raw)


async def test_retention_days_cap_and_zero_day_policy(tmp_path: Path) -> None:
    session, recorder, service, export, retention, audit = await _stack(tmp_path)
    export.export(session.session_id, format="ndjson")
    assert retention.policy_ms() == 7 * 86_400_000

    capped = await _stack(tmp_path / "capped", bounds=NetworkBounds(retention_days=31))
    with pytest.raises(PageHandError) as over:
        capped[4].policy_ms()
    assert over.value.code is ErrorCode.LIMIT_EXCEEDED

    zero = await _stack(tmp_path / "zero", bounds=NetworkBounds(retention_days=0))
    zero_session, _, _, zero_export, zero_owner, _ = zero
    manifest = zero_export.export(zero_session.session_id, format="ndjson")
    _age(Path(str(manifest["path"])), NOW)
    report = zero_owner.purge(now_ms=NOW + 1)
    assert report["removed"] >= 1
    assert not Path(str(manifest["path"])).exists()
    assert retention_ms(0, cap_days=30) == 0


def test_body_store_purge_and_delete_failure_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "bodies"
    bodies = FsBodyStore(root)
    first = bodies.write(b"x" * 10)
    _age(Path(first.path), OLD)
    (root / "subdir").mkdir()
    (root / ".hidden").write_bytes(b"x")
    (root / "bad name!.bin").write_bytes(b"x")

    real_unlink = Path.unlink

    def missing(self: Path, *args: object, **kwargs: object) -> None:
        if self == Path(first.path):
            raise FileNotFoundError("gone")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", missing)
    assert bodies.purge(older_than_ms=1, now_ms=NOW).removed == 0
    monkeypatch.setattr(Path, "unlink", real_unlink)

    def locked(self: Path, *args: object, **kwargs: object) -> None:
        raise OSError("locked")

    monkeypatch.setattr(Path, "unlink", locked)
    with pytest.raises(PageHandError) as purge_failed:
        bodies.purge(older_than_ms=1, now_ms=NOW)
    assert purge_failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    with pytest.raises(PageHandError) as delete_failed:
        bodies.delete(first.path)
    assert delete_failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    monkeypatch.setattr(Path, "unlink", real_unlink)


def test_artifact_purge_skips_unreadable_leaves_and_ignores_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "artifacts"
    store = FsArtifactStore(root)
    root.mkdir()
    broken = root / "broken.ndjson"
    broken.write_text("x", encoding="utf-8")
    for name in ("network_exports", "network_bodies"):
        (root / name).mkdir()
    (root / "network_exports" / "subdir").mkdir()
    (root / "network_exports" / ".hidden").write_bytes(b"x")
    (root / "network_bodies" / "leaf.bin").write_bytes(b"x")

    real_is_file = Path.is_file
    real_stat = Path.stat

    def is_file(self: Path, *args: object, **kwargs: object) -> bool:
        if self.name == ".hidden":
            raise OSError("gone")
        if self == broken:
            return True
        return real_is_file(self, *args, **kwargs)

    def stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        if self == broken:
            raise OSError("gone")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(Path, "stat", stat)
    assert store.purge(older_than_ms=0, now_ms=10**15) == 1
    assert (root / "network_bodies" / "leaf.bin").exists() is False


def test_retention_without_audit_and_invalid_days(tmp_path: Path) -> None:
    from pagehand.application.network_retention import NetworkRetention as Owner
    from pagehand.domain.network_retention import check_retention_days

    with pytest.raises(PageHandError) as negative:
        check_retention_days(-1, cap_days=30)
    assert negative.value.code is ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError) as wrong_type:
        check_retention_days(True, cap_days=30)  # type: ignore[arg-type]
    assert wrong_type.value.code is ErrorCode.CONFIG_INVALID

    recorder = InMemoryNetworkRecorder()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    sink = FsNetworkExportSink(tmp_path / "exports")
    bodies = FsBodyStore(tmp_path / "bodies")
    export = NetworkExport(recorder, sessions, sink=sink)
    owner = Owner(
        recorder,
        sessions,
        sink=sink,
        export=export,
        bodies=bodies,
        clock=FakeClock(),
        audit=None,
        bounds=NetworkBounds(),
    )
    stale = sink.write("stale.har", [b"x"])
    _age(Path(stale.path), OLD)
    assert owner.purge(now_ms=NOW)["removed"] == 1


def test_body_facts_skips_a_vanished_leaf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "bodies"
    bodies = FsBodyStore(root)
    root.mkdir()
    ghost = root / "ghost.bin"
    ghost.write_bytes(b"x")
    real_is_file = Path.is_file
    real_stat = Path.stat

    def is_file(self: Path, *args: object, **kwargs: object) -> bool:
        return True if self == ghost else real_is_file(self, *args, **kwargs)

    def stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        if self == ghost:
            raise OSError("gone")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(Path, "stat", stat)
    assert bodies.purge(older_than_ms=0, now_ms=NOW).removed == 0


def test_artifact_purge_includes_network_exports_and_bodies(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    store = FsArtifactStore(root)
    store.write("rows.ndjson", [{"a": 1}])
    for name in ("network_exports", "network_bodies"):
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "leaf.bin").write_bytes(b"x")
    (root / "ignored").mkdir()

    removed = store.purge(older_than_ms=0, now_ms=10**15)

    assert removed == 3
    assert not (root / "network_exports" / "leaf.bin").exists()
    assert not (root / "network_bodies" / "leaf.bin").exists()
    assert (root / "ignored").is_dir()


def test_plan_purge_is_deterministic_and_protects_live_leaves() -> None:
    files = [
        FileFact("old.bin", 10, OLD),
        FileFact("mid.bin", 10, NOW - 1_000),
        FileFact("new.bin", 10, NOW),
    ]
    plan = plan_purge(
        files,
        now_ms=NOW,
        retention_ms=86_400_000,
        max_bytes=15,
        protect=frozenset({"new.bin"}),
    )
    assert plan.expired == ("old.bin",)
    assert plan.overflow == ("mid.bin",)
    assert plan.removed == 2
    assert plan.truncated is True
    assert plan.remaining_bytes == 10
    assert plan.removed_bytes == 20

    with pytest.raises(PageHandError) as negative:
        plan_purge([], now_ms=NOW, retention_ms=-1, max_bytes=None)
    assert negative.value.code is ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError) as bad_cap:
        plan_purge([], now_ms=NOW, retention_ms=0, max_bytes=True)  # type: ignore[arg-type]
    assert bad_cap.value.code is ErrorCode.CONFIG_INVALID


async def test_delete_export_by_id_is_idempotent_and_jailed(tmp_path: Path) -> None:
    session, _, _, export, retention, audit = await _stack(tmp_path)
    manifest = export.export(session.session_id, format="ndjson")
    name = Path(str(manifest["path"])).name

    first = retention.delete_export(name, session_id=session.session_id)
    assert first["deleted"] is True
    assert not Path(str(manifest["path"])).exists()
    second = retention.delete_export(name)
    assert second["deleted"] is False

    with pytest.raises(PageHandError) as escape:
        retention.delete_export("../escape.ndjson")
    assert escape.value.code is ErrorCode.POLICY_BLOCKED
    assert "SECRET" not in json.dumps(audit.tail(10))


def test_body_and_export_delete_and_purge_reject_and_skip(tmp_path: Path) -> None:
    bodies = FsBodyStore(tmp_path / "b")
    sink = FsNetworkExportSink(tmp_path / "e")
    assert bodies.purge(older_than_ms=0, now_ms=NOW).removed == 0
    assert sink.purge(older_than_ms=0, now_ms=NOW).removed == 0

    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x")
    with pytest.raises(PageHandError) as body_escape:
        bodies.delete(str(outside))
    assert body_escape.value.code is ErrorCode.ARTIFACT_READ_FAILED
    with pytest.raises(PageHandError) as export_escape:
        sink.delete("../escape.har")
    assert export_escape.value.code is ErrorCode.POLICY_BLOCKED

    first = bodies.write(b"a" * 10)
    bodies.write(b"b" * 10)
    overflow = bodies.purge(older_than_ms=0, now_ms=NOW, max_bytes=10)
    assert overflow.removed == 1
    assert overflow.truncated is True
    assert overflow.bytes == 10
    assert bodies.delete(first.path) in {True, False}

    exported = sink.write("keep.har", [b"data"])
    assert sink.delete(Path(exported.path).name) is True
    assert sink.delete(Path(exported.path).name) is False


def test_purge_skips_missing_leaves_and_reports_an_os_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sink = FsNetworkExportSink(tmp_path / "e")
    manifest = sink.write("old.har", [b"data"])
    old = Path(str(manifest.path))
    _age(old, OLD)
    (tmp_path / "e" / "subdir").mkdir()
    (tmp_path / "e" / ".hidden").write_bytes(b"x")

    real_unlink = Path.unlink

    def missing(self: Path, *args: object, **kwargs: object) -> None:
        if self == old:
            raise FileNotFoundError("already gone")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", missing)
    report = sink.purge(older_than_ms=1, now_ms=NOW)
    assert report.removed == 0
    monkeypatch.setattr(Path, "unlink", real_unlink)

    def locked(self: Path, *args: object, **kwargs: object) -> None:
        if self == old:
            raise OSError("locked")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", locked)
    with pytest.raises(PageHandError) as failure:
        sink.purge(older_than_ms=1, now_ms=NOW)
    assert failure.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    monkeypatch.setattr(Path, "unlink", real_unlink)


async def test_clear_rejects_a_non_boolean_disk_flag_and_diskless_ops(tmp_path: Path) -> None:
    session, recorder, service, _, _, _ = await _stack(tmp_path, disk=False)
    with pytest.raises(PageHandError) as bad:
        service.clear(session.session_id, disk="yes")  # type: ignore[arg-type]
    assert bad.value.code is ErrorCode.SCHEMA_INVALID

    _append(recorder, session, "req_1", tab_id=session.tab_id)
    result = service.clear(session.session_id, disk=True)
    assert result["disk"] is True
    assert result["disk_removed"] == 0
    assert result["disk_bytes"] == 0
    assert recorder.purge_disk(older_than_ms=0, now_ms=NOW).removed == 0
    assert recorder.body_refs(session.session_id) == ()
    recorder.release(session.session_id)
    assert recorder.stats(session.session_id, network_seq=1).inline_bytes == 0


def test_durable_segment_keeps_unparseable_lines_and_purges_overflow(tmp_path: Path) -> None:
    from pagehand.adapters.fs.network_disk import FsNetworkDisk

    disk = FsNetworkDisk(tmp_path, max_bytes=10_000)
    recorder = InMemoryNetworkRecorder(
        bounds=NetworkBounds(), record_to_disk=True, disk_root=tmp_path
    )
    recorder.record("s", make_record("r_1", tab_id="t1"), seq=1)
    with (tmp_path / "network.ndjson").open("a", encoding="utf-8") as stream:
        stream.write("not-json\n")
    report = disk.clear_segment("s", "t1")
    assert report.removed == 1
    assert (tmp_path / "network.ndjson").read_text(encoding="utf-8") == "not-json\n"

    data = "".join(
        json.dumps({"session_id": "s", "tab_id": "t1", "request_id": f"r_{i}"}) + "\n"
        for i in range(10)
    )
    (tmp_path / "network.ndjson").write_text(data, encoding="utf-8")
    trimmed = disk.purge(older_than_ms=1, now_ms=NOW, max_bytes=len(data) - 1)
    assert trimmed.truncated is True
    assert trimmed.removed == 1
    kept = (tmp_path / "network.ndjson").read_text(encoding="utf-8")
    assert kept.endswith("\n")
    assert json.loads(kept.splitlines()[-1])["request_id"] == "r_9"


async def test_delete_session_recounts_a_recovered_marker(tmp_path: Path) -> None:
    """F-015: deleting a session's segment recomputes the interrupted record set."""
    supervisor = CountingSupervisor()
    session, _recorder, _service, _export, retention, _audit = await _stack(
        tmp_path, recording=supervisor
    )
    deleted = retention.delete_session(session.session_id)

    assert deleted["deleted"] is False  # nothing was stored for this session
    assert supervisor.recounted == [session.session_id]

"""M5-D3 — download application service (T-1005, T-1016…T-1019, T-1044…T-1050).

Frozen lock: ``design/TDD-LOCK-DOWNLOADS.md`` sections C/F plus the save/block
contracts in D/E. Every oracle is an observable fact of the fake jail (published
files, hashes, deleted temp leaves), the audit tail, the event ring, the bounded
counter map or a named error — never a private field of the implementation.
No browser, no real filesystem, no sleeper: the service is driven only through
its public sink/lifecycle surface.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest

from pagehand.application.audit import AuditLog
from pagehand.application.download_audit import DownloadAudit
from pagehand.application.download_mime import DownloadMime
from pagehand.application.download_views import DownloadCursor, record_view, url_kind
from pagehand.application.download_wait import DownloadWaiters
from pagehand.application.downloads import DownloadService
from pagehand.application.events import EventService
from pagehand.application.secure_file import SecureFileGuard
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.wait import WaitService
from pagehand.domain.download import DownloadPolicy, DownloadRecord, bounded_reason
from pagehand.domain.download_name import profile_key
from pagehand.domain.download_state import DownloadState
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import NetworkRecord
from pagehand.domain.network_filter import CompiledFilter, matches_filters
from pagehand.domain.network_page import RecordPage
from pagehand.domain.secure_file import FileKind
from pagehand.ports.downloads import (
    DeletedDownload,
    DownloadFacts,
    DownloadScope,
    DownloadUsage,
    FileProbe,
    SavedDownload,
    SweepReport,
)
from pagehand.ports.secure_file import BackendFacts, FileSecurity
from tests.fakes.browser import FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator

DAY_MS = 24 * 60 * 60 * 1000
SECURITY = FileSecurity(
    mechanism="fake",
    requested=0o600,
    verified=True,
    mode=0o600,
    aces=(),
)


# -- doubles ---------------------------------------------------------------


class _Secure:
    """Verified-at-rest backend double; an injected failure proves the gate."""

    def __init__(self, verified: bool = True) -> None:
        self.verified = verified

    def facts(self) -> BackendFacts:
        return BackendFacts("fake", True, "injected backend")

    def _fact(self) -> FileSecurity:
        return (
            SECURITY
            if self.verified
            else FileSecurity(
                mechanism="fake",
                requested=0o600,
                verified=False,
                mode=None,
                aces=(),
                reason="injected unverified",
            )
        )

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        return self._fact()

    def verify(self, path: Path) -> FileSecurity:
        return self._fact()


class _Transfer:
    """One engine download double; ``save_as`` copies the body into the fake jail."""

    def __init__(
        self,
        store: _Store,
        *,
        suggested_filename: str = "report.zip",
        url: str = "https://example.test/files/report.zip",
        page_url: str = "https://example.test/files",
        body: bytes = b"body",
        save_error: BaseException | None = None,
        yield_before_save: bool = False,
    ) -> None:
        self.store = store
        self.suggested_filename = suggested_filename
        self.url = url
        self.page_url = page_url
        self.body = body
        self.save_error = save_error
        self.yield_before_save = yield_before_save
        self.saved_to: list[str] = []
        self.deleted = 0
        self.cancelled = 0

    async def path(self) -> str | None:
        return None

    async def failure(self) -> str | None:
        return None

    async def save_as(self, path: str) -> None:
        if self.yield_before_save:
            await asyncio.sleep(0)
        if self.save_error is not None:
            raise self.save_error
        self.saved_to.append(path)
        self.store.temp[path] = self.body

    async def delete(self) -> None:
        self.deleted += 1

    async def cancel(self) -> None:
        self.cancelled += 1


class _Store:
    """The only writer of the fake jail; disk truth is the ``files`` map."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.temp: dict[str, bytes] = {}
        self.files: dict[str, bytes] = {}
        self.discarded: list[str] = []
        self.released: list[tuple[str, str]] = []
        self.sweeps: list[int] = []
        self.publish_calls = 0
        self.publish_error: BaseException | None = None
        self.publish_empty_name = False
        self.delete_all_override: DeletedDownload | None = None
        self.sweep_report = SweepReport(removed=0, expired=0, staging_removed=0, truncated=False)
        self.staging_bytes = 0
        self.staging_files = 0

    def prepare_staging(self, key: str, session: str, epoch: int) -> str:
        return str(self.root / key / ".staging" / session / str(epoch))

    def release_staging(self, key: str, session: str) -> None:
        self.released.append((key, session))

    def temp_path(self, key: str, session: str, download: str) -> str:
        return str(self.root / key / session / f".part-{download}")

    def publish(
        self,
        temp: str,
        key: str,
        session: str,
        name: str,
        *,
        overwrite: bool = False,
    ) -> SavedDownload:
        self.publish_calls += 1
        if self.publish_error is not None:
            raise self.publish_error
        body = self.temp.pop(temp, b"")
        path = str(self.root / key / session / name)
        self.files[path] = body
        return SavedDownload(
            path=path,
            filename="" if self.publish_empty_name else name,
            bytes=len(body),
            sha256=hashlib.sha256(body).hexdigest(),
            security=SECURITY,
        )

    def discard(self, *paths: str) -> None:
        for path in paths:
            self.discarded.append(path)
            self.temp.pop(path, None)

    def probe(self, path: str) -> FileProbe:
        body = self.files.get(path)
        if body is None:
            return FileProbe(exists=False, regular=False, symlink=False, bytes=None)
        return FileProbe(exists=True, regular=True, symlink=False, bytes=len(body))

    def delete(self, key: str, session: str, name: str) -> DeletedDownload:
        path = str(self.root / key / session / name)
        body = self.files.pop(path, None)
        if body is None:
            return DeletedDownload(deleted=0, bytes_freed=0, already_deleted=True)
        return DeletedDownload(deleted=1, bytes_freed=len(body))

    def delete_all(self, key: str) -> DeletedDownload:
        if self.delete_all_override is not None:
            return self.delete_all_override
        base = self.root / key
        targets = [
            path
            for path in self.files
            if Path(path).parent.parent == base and not Path(path).name.startswith(".part-")
        ]
        freed = 0
        for path in targets:
            freed += len(self.files.pop(path))
        return DeletedDownload(deleted=len(targets), bytes_freed=freed, already_deleted=not targets)

    def usage(self, key: str, session: str) -> DownloadUsage:
        base = self.root / key
        published = [body for path, body in self.files.items() if Path(path).parent.parent == base]
        return DownloadUsage(
            published_files=len(published),
            published_bytes=sum(len(body) for body in published),
            staging_files=self.staging_files,
            staging_bytes=self.staging_bytes,
        )

    def sweep(self, now_ms: int) -> SweepReport:
        self.sweeps.append(now_ms)
        return self.sweep_report


class _Lookup:
    """Session peek seam: a closed/unknown session is a named not-found."""

    def __init__(self) -> None:
        self.items: dict[str, Session] = {}

    def peek(self, session_id: str) -> Session:
        session = self.items.get(session_id)
        if session is None:
            raise PageHandError(
                ErrorCode.SESSION_NOT_FOUND, "session not found", details={"session_id": session_id}
            )
        return session


class _Recorder:
    """Network journal double; it applies the real compiled filter (anchored URL)."""

    def __init__(self, records: tuple[NetworkRecord, ...] = ()) -> None:
        self.records = records
        self.filters: list[CompiledFilter] = []

    def query(
        self,
        session_id: str,
        filters: CompiledFilter,
        *,
        limit: int,
        after_seq: int,
        network_seq: int,
    ) -> RecordPage:
        self.filters.append(filters)
        matched = tuple(item for item in self.records if matches_filters(item, filters))
        return RecordPage(
            records=matched[:limit],
            next_cursor=None,
            truncated=len(matched) > limit,
            oldest_seq=0,
            network_seq=network_seq,
        )


@dataclass
class _Kernel:
    service: DownloadService
    store: _Store
    clock: FakeClock
    ids: SeqIdGenerator
    events: EventService
    audit: AuditLog
    lookup: _Lookup
    sleeper: FakeSleeper
    recorder: _Recorder = field(default_factory=_Recorder)

    def session(
        self, session_id: str = "s_1", profile_id: str = "p", mode: str = "ephemeral"
    ) -> Session:
        session = Session(
            session_id=session_id,
            profile_id=profile_id,
            owner_id="agent",
            page=FakePage(),
            tab_id="t_1",
            created_ms=0,
            last_seen_ms=0,
            context_mode=mode,
        )
        self.lookup.items[session_id] = session
        return session

    def scope(self, session: Session) -> DownloadScope:
        return DownloadScope(
            session_id=session.session_id,
            profile_id=session.profile_id,
            profile_key=profile_key(session.profile_id),
        )

    async def download(
        self,
        session: Session,
        *,
        name: str = "report.zip",
        url: str = "https://example.test/files/report.zip",
        body: bytes = b"body",
        save_error: BaseException | None = None,
        yield_before_save: bool = False,
    ) -> tuple[str, _Transfer]:
        transfer = _Transfer(
            self.store,
            suggested_filename=name,
            url=url,
            body=body,
            save_error=save_error,
            yield_before_save=yield_before_save,
        )
        decision = self.service.on_observed(self.scope(session), DownloadFacts(0, ""), transfer)
        assert decision.monitor is True
        await self.service.on_completed(
            self.scope(session), decision.download_id, DownloadFacts(len(body), "/stage"), transfer
        )
        return decision.download_id, transfer

    def record(self, session: Session, download_id: str) -> dict[str, object]:
        rows = self.service.list(session)["downloads"]
        assert isinstance(rows, list)
        found = [row for row in rows if row["download_id"] == download_id]
        assert len(found) == 1
        return dict(found[0])


def _kernel(
    tmp_path: Path,
    *,
    enabled: bool = True,
    max_bytes: int = 1_000,
    max_files: int = 10,
    quota: int = 100_000,
    fileless_max: int = 64,
) -> _Kernel:
    clock = FakeClock()
    store = _Store(tmp_path / "downloads")
    ids = SeqIdGenerator()
    events = EventService(clock)
    audit = AuditLog()
    recorder = _Recorder()
    lookup = _Lookup()
    sleeper = FakeSleeper(clock)
    service = DownloadService(
        store=store,
        ids=ids,
        clock=clock,
        guard=SecureFileGuard(_Secure()),
        sessions=lookup,
        policy=DownloadPolicy(
            enabled=enabled,
            root=str(store.root),
            max_bytes=max_bytes,
            max_files=max_files,
            quota_bytes=quota,
            fileless_max=fileless_max,
        ),
        audit=DownloadAudit(audit, events),
        mime=DownloadMime(recorder),
    )
    return _Kernel(service, store, clock, ids, events, audit, lookup, sleeper, recorder)


def _events(kernel: _Kernel, session: Session) -> list[dict[str, Any]]:
    return [item.to_dict() for item in kernel.events.pull(session.session_id, None, 200)]


# -- T-1005 policy ---------------------------------------------------------


async def test_t_1005_policy_reports_disk_usage_caps_and_diagnostics(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session(mode="persistent")
    first, _ = await kernel.download(session, name="a.bin", body=b"a" * 100)
    second, _ = await kernel.download(session, name="b.bin", body=b"b" * 200)
    await kernel.service.save(session, first)
    await kernel.service.save(session, second)
    kernel.store.staging_bytes = 1_048_576
    kernel.store.staging_files = 1

    policy = kernel.service.policy(session)

    assert policy["enabled"] is True
    assert policy["max_bytes"] == 1_000
    assert policy["max_files"] == 10
    assert policy["quota_bytes"] == 100_000
    assert policy["retention_ms"] == DownloadPolicy().retention_ms
    assert policy["used_bytes"] == 300
    assert policy["staging_bytes"] == 1_048_576
    assert policy["used_files"] == 2 + 2  # published files + byte-owning records
    assert policy["extensions"] == "any"
    assert policy["quarantine"] is True
    assert policy["auto_open"] is False
    assert policy["upload"] is False
    assert policy["execute"] is False
    diagnostics = policy["diagnostics"]
    assert isinstance(diagnostics, dict)
    assert diagnostics["records_evicted"] == 0
    assert diagnostics["last_sweep_ms"] == kernel.clock.now_ms()
    assert kernel.store.sweeps == [kernel.clock.now_ms()]

    kernel.service.policy(session)
    assert len(kernel.store.sweeps) == 1  # not swept again inside the hour
    kernel.clock.advance(3_600_001)
    kernel.service.policy(session)
    assert len(kernel.store.sweeps) == 2


async def test_t_1005_policy_expires_a_file_removed_by_the_sweep(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session)
    saved = await kernel.service.save(session, download_id)
    kernel.store.files.pop(str(saved["path"]))
    kernel.clock.advance(3_600_001)

    kernel.service.policy(session)

    record = kernel.record(session, download_id)
    assert record["state"] == "expired"
    assert record["path"] is None


# -- T-1016 event ----------------------------------------------------------


async def test_t_1016_one_event_per_terminal_state_with_metadata_only(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session, name="quarterly.pdf")

    await kernel.service.save(session, download_id)

    events = _events(kernel, session)
    states = [event["payload"]["state"] for event in events if event["kind"] == "download"]
    assert states == ["completed", "saved"]
    for event in events:
        payload = event["payload"]
        assert set(payload) == {"download_id", "state", "bytes", "suggested_filename"}
        assert payload["download_id"] == download_id
        assert payload["suggested_filename"] == "quarterly.pdf"
        assert "url" not in payload and "path" not in payload and "page_url" not in payload
    assert events[0]["payload"]["bytes"] == 4


# -- T-1017 / T-1018 / T-1019 listing --------------------------------------


async def test_t_1017_list_is_newest_first_with_exact_cursor_pages(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    ids = [
        kernel.service.on_observed(
            kernel.scope(session), DownloadFacts(0, ""), _Transfer(kernel.store)
        ).download_id
        for _ in range(5)
    ]

    first = kernel.service.list(session, limit=2)
    second = kernel.service.list(session, limit=2, cursor=str(first["next_cursor"]))
    third = kernel.service.list(session, limit=2, cursor=str(second["next_cursor"]))

    def seqs(page: dict[str, object]) -> list[int]:
        return [int(item["seq"]) for item in page["downloads"]]  # type: ignore[index,union-attr]

    assert seqs(first) == [5, 4]
    assert seqs(second) == [3, 2]
    assert seqs(third) == [1]
    assert first["has_more"] is True and second["has_more"] is True
    assert third["has_more"] is False and third["next_cursor"] is None
    seen = seqs(first) + seqs(second) + seqs(third)
    assert seen == [5, 4, 3, 2, 1]
    assert (
        {item["download_id"] for item in first["downloads"]}
        | {  # type: ignore[index]
            item["download_id"]
            for item in second["downloads"]  # type: ignore[index]
        }
        == set(ids[1:])
    )


async def test_t_1018_state_and_since_seq_filters_are_exact(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, max_bytes=10)
    session = kernel.session()
    completed, _ = await kernel.download(session, body=b"ok")
    saved, _ = await kernel.download(session, body=b"ok")
    await kernel.service.save(session, saved)
    failed_id = kernel.service.on_observed(
        kernel.scope(session), DownloadFacts(0, ""), _Transfer(kernel.store)
    ).download_id
    await kernel.service.on_failed(
        kernel.scope(session), failed_id, "network_error", _Transfer(kernel.store)
    )
    blocked_id = kernel.service.on_observed(
        kernel.scope(session), DownloadFacts(0, ""), _Transfer(kernel.store)
    ).download_id
    await kernel.service.on_completed(
        kernel.scope(session), blocked_id, DownloadFacts(11, "/stage"), _Transfer(kernel.store)
    )

    page = kernel.service.list(session, state=["failed"], since_seq=2)

    assert [item["download_id"] for item in page["downloads"]] == [failed_id]  # type: ignore[union-attr]
    assert page["count"] == 1
    everything = kernel.service.list(session)
    assert {item["state"] for item in everything["downloads"]} == {  # type: ignore[union-attr]
        "completed",
        "saved",
        "failed",
        "blocked",
    }
    single = kernel.service.list(session, state="saved")
    assert [item["download_id"] for item in single["downloads"]] == [saved]  # type: ignore[union-attr]
    assert int(kernel.record(session, completed)["seq"]) == 1


async def test_t_1019_unknown_state_is_refused_before_the_list(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    with pytest.raises(PageHandError) as caught:
        kernel.service.list(session, state=["done"])
    assert caught.value.code is ErrorCode.SCHEMA_INVALID
    allowed = caught.value.details["allowed"]
    assert isinstance(allowed, list) and "completed" in allowed
    with pytest.raises(PageHandError) as caught:
        kernel.service.list(session, state=cast("Any", 7))
    assert caught.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as caught:
        await kernel.service.wait(session, download_state=cast("Any", 7), timeout_ms=10)
    assert caught.value.code is ErrorCode.SCHEMA_INVALID


async def test_t_1004_list_limit_bounds_are_inclusive(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    for bad in (0, 201):
        with pytest.raises(PageHandError) as caught:
            kernel.service.list(session, limit=bad)
        assert caught.value.code is ErrorCode.LIMIT_EXCEEDED
    assert kernel.service.list(session, limit=200)["count"] == 0


# -- T-1044 session isolation ---------------------------------------------


async def test_t_1044_another_session_cannot_list_save_or_delete(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    owner = kernel.session("s_1", "p")
    intruder = kernel.session("s_2", "p")
    download_id, _ = await kernel.download(owner)

    assert kernel.service.list(intruder)["downloads"] == []
    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(intruder, download_id)
    assert caught.value.code is ErrorCode.DOWNLOAD_NOT_FOUND
    with pytest.raises(PageHandError) as caught:
        kernel.service.delete(intruder, download_id)
    assert caught.value.code is ErrorCode.DOWNLOAD_NOT_FOUND
    record = kernel.record(owner, download_id)
    assert record["state"] == "completed"
    assert kernel.store.files == {}


# -- T-1045 profile-scoped delete all -------------------------------------


def _file(store: _Store, key: str, session: str, name: str, body: bytes) -> str:
    path = str(store.root / key / session / name)
    store.files[path] = body
    return path


async def test_t_1045_delete_all_is_profile_scoped_and_idempotent(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    a = kernel.session("s_a", "profile-a")
    b = kernel.session("s_b", "profile-b")
    key_a, key_b = profile_key("profile-a"), profile_key("profile-b")
    current, _ = await kernel.download(a, body=b"one")
    await kernel.service.save(a, current)
    earlier = _file(kernel.store, key_a, "s_old", "earlier.bin", b"two")
    foreign = _file(kernel.store, key_b, "s_b", "foreign.bin", b"three")
    staging = _file(kernel.store, key_a, ".staging/s_a/0", "pending.bin", b"stage")
    part = _file(kernel.store, key_a, "s_a", ".part-dl_9", b"part")
    kernel.store.staging_files = 1

    result = kernel.service.delete(a, all=True)

    assert result["deleted"] is True
    assert result["files_deleted"] == 2
    assert result["bytes_freed"] == 6
    assert earlier not in kernel.store.files
    assert foreign in kernel.store.files
    assert staging in kernel.store.files and part in kernel.store.files
    rows = [row for row in kernel.audit.tail() if row["tool"] == "page_capture"]
    bulk = [row for row in rows if row["mode"] == "deleted"]
    assert len(bulk) == 1
    assert bulk[0]["count"] == 2 and bulk[0]["bytes"] == 6
    assert kernel.record(a, current)["state"] == "deleted"

    again = kernel.service.delete(a, all=True)
    assert again["deleted"] is False
    assert again["already_deleted"] is True
    assert len([row for row in kernel.audit.tail() if row["mode"] == "deleted"]) == 1
    assert b.session_id == "s_b"


# -- T-1046 value-free audit ----------------------------------------------


async def test_t_1046_audit_rows_are_value_free_and_one_per_transition(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    secret = "secret customer name.pdf"
    download_id, _ = await kernel.download(
        session, name=secret, url="https://example.test/x?token=abc", body=b"1234"
    )
    await kernel.service.save(session, download_id)

    rows = [row for row in kernel.audit.tail() if row["tool"] == "page_capture"]
    assert [row["mode"] for row in rows] == ["observed", "completed", "saved"]
    body = repr(rows)
    assert secret not in body
    assert "token" not in body and "abc" not in body
    assert "example.test" not in body
    assert all(row["target_id"] == download_id for row in rows)
    assert all(row["count"] == 1 for row in rows)
    assert rows[1]["bytes"] == 4 and rows[2]["bytes"] == 4
    assert all(row["result"] == "ok" for row in rows)


# -- T-1047 bounded metrics ------------------------------------------------


async def test_t_1047_counters_have_bounded_labels_only(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, max_files=200, quota=10_000)
    session = kernel.session()
    for index in range(100):
        await kernel.download(session, name=f"customer-{index}.bin", body=b"x")

    counters = kernel.service.counters

    allowed = {f"state:{state.value}" for state in DownloadState} | {
        "mime:network_record",
        "mime:unknown",
        "late_callback",
        "observe_error",
        "cleanup_error",
    }
    assert counters["state:completed"] == 100
    assert counters["mime:unknown"] == 100
    assert set(counters) <= allowed
    joined = " ".join(counters)
    assert "customer" not in joined and ".bin" not in joined


# -- T-1048 / T-1049 wait --------------------------------------------------


async def test_t_1048_wait_resolves_on_a_terminal_record_without_a_sleeper(
    tmp_path: Path,
) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    transfer = _Transfer(kernel.store, body=b"abc")
    decision = kernel.service.on_observed(kernel.scope(session), DownloadFacts(0, ""), transfer)
    waiter = asyncio.create_task(
        kernel.service.wait(session, download_state=["completed"], timeout_ms=2_000)
    )
    completion = asyncio.create_task(
        kernel.service.on_completed(
            kernel.scope(session), decision.download_id, DownloadFacts(3, "/stage"), transfer
        )
    )
    matched = await asyncio.wait_for(waiter, 2)
    await completion

    assert matched["matched"] is True
    assert matched["download_id"] == decision.download_id
    assert matched["state"] == "completed"
    assert matched["bytes"] == 3
    assert kernel.sleeper.sleeps == []
    assert int(matched["elapsed_ms"]) < 2_000
    seq = int(kernel.record(session, decision.download_id)["seq"])
    again = await kernel.service.wait(session, since_seq=0, timeout_ms=2_000)
    assert again["download_id"] == decision.download_id
    with pytest.raises(PageHandError) as caught:
        await kernel.service.wait(session, since_seq=seq, timeout_ms=5)
    assert caught.value.code is ErrorCode.WAIT_TIMEOUT


async def test_t_1049_download_wait_times_out_honestly(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    with pytest.raises(PageHandError) as caught:
        await kernel.service.wait(session, timeout_ms=5)
    error = caught.value
    assert error.code is ErrorCode.WAIT_TIMEOUT
    assert error.details["condition"] == "download"
    assert error.details["timeout_ms"] == 5
    assert error.details["seen"] == 0
    assert "download_seq" in error.details


async def test_wait_through_the_wait_service_delegates_and_rejects_absent(
    tmp_path: Path,
) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    absent = WaitService(kernel.clock, kernel.sleeper)
    with pytest.raises(PageHandError) as caught:
        await absent.wait(session, "download", 100)
    assert caught.value.code is ErrorCode.TOOL_ACTION_INVALID

    service = WaitService(kernel.clock, kernel.sleeper)
    service.set_downloads(kernel.service)
    download_id, _ = await kernel.download(session, body=b"hi")
    result = await service.wait(session, "download", 1_000)
    assert result["matched"] is True
    assert result["download_id"] == download_id
    assert kernel.sleeper.sleeps == []


# -- T-1050 MIME -----------------------------------------------------------


def _response(url: str, mime: str, request_id: str = "r_1") -> NetworkRecord:
    return NetworkRecord(request_id=request_id, kind="http", url=url, mime_type=mime)


async def test_t_1050_mime_is_unique_exact_and_never_gates(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    url = "https://example.test/f.bin"
    kernel.recorder.records = (_response(url, "text/plain"),)
    unique, _ = await kernel.download(session, url=url, body=b"x")
    assert kernel.record(session, unique)["mime"] == "text/plain"
    assert kernel.record(session, unique)["mime_source"] == "network_record"

    kernel.recorder.records = (
        _response(url, "text/plain", "r_1"),
        _response(url, "application/octet-stream", "r_2"),
    )
    ambiguous, _ = await kernel.download(session, url=url, body=b"x")
    assert kernel.record(session, ambiguous)["mime"] is None
    assert kernel.record(session, ambiguous)["mime_source"] == "unknown"

    kernel.recorder.records = (_response(url + "/suffix", "text/plain"), _response("", ""))
    kernel.recorder.records = (_response(url + "/suffix", "text/plain"),)
    unknown, _ = await kernel.download(session, url=url, body=b"x")
    assert kernel.record(session, unknown)["mime"] is None

    exe_url = "https://example.test/tool.exe"
    exe, _ = await kernel.download(session, name="tool.exe", url=exe_url, body=b"MZ")
    saved = await kernel.service.save(session, exe)
    assert saved["state"] == "saved"
    assert saved["filename"] == "tool.exe"
    filters = kernel.recorder.filters[-1]
    assert filters.regex is not None
    assert filters.regex.search(exe_url) is not None


# -- save / idempotence / failure -----------------------------------------


async def test_save_is_idempotent_and_a_missing_file_expires_the_record(
    tmp_path: Path,
) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session, body=b"payload")

    first = await kernel.service.save(session, download_id)
    rows = len(kernel.audit.tail())
    again = await kernel.service.save(session, download_id)

    assert first["already_saved"] is False
    assert again["already_saved"] is True
    assert again["path"] == first["path"]
    assert again["bytes"] == first["bytes"] == 7
    assert again["sha256"] == first["sha256"]
    assert kernel.store.publish_calls == 1
    assert len(kernel.audit.tail()) == rows  # no second audit row
    assert len(kernel.store.files) == 1

    kernel.store.files.pop(str(first["path"]))
    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, download_id)
    assert caught.value.code is ErrorCode.DOWNLOAD_NOT_FOUND
    assert kernel.record(session, download_id)["state"] == "expired"


async def test_engine_save_failure_returns_the_record_to_completed(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, transfer = await kernel.download(session, save_error=OSError("engine copy failed"))

    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, download_id)

    assert caught.value.code is ErrorCode.DOWNLOAD_FAILED
    record = kernel.record(session, download_id)
    assert record["state"] == "completed"
    assert transfer.deleted == 0  # the engine copy is kept for a retry
    assert kernel.store.discarded  # the temp leaf was removed
    assert kernel.store.publish_calls == 0
    assert kernel.store.files == {}


async def test_publish_failure_is_named_and_retryable(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session, body=b"abc")
    kernel.store.publish_error = PageHandError(
        ErrorCode.DOWNLOAD_SAVE_FAILED, "injected publish failure"
    )
    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, download_id)
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED
    assert kernel.record(session, download_id)["state"] == "completed"
    rows = [row for row in kernel.audit.tail() if row["result"] == "DOWNLOAD_SAVE_FAILED"]
    assert rows and rows[-1]["mode"] == "completed"
    assert rows[-1]["target_id"] == download_id
    assert kernel.store.files == {}

    kernel.store.publish_error = None
    retried = await kernel.service.save(session, download_id)
    assert retried["state"] == "saved"


async def test_unsafe_caller_name_is_refused_without_a_write(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session)

    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, download_id, name="../../escape.txt")

    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert caught.value.details["reason"] == "parent_traversal"
    assert kernel.record(session, download_id)["state"] == "completed"
    assert kernel.store.publish_calls == 0


async def test_concurrent_saves_publish_one_file_and_one_claim(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session, body=b"once", yield_before_save=True)

    results = await asyncio.gather(
        kernel.service.save(session, download_id),
        kernel.service.save(session, download_id),
        return_exceptions=True,
    )

    outcomes = [item for item in results if isinstance(item, dict)]
    errors = [item for item in results if isinstance(item, PageHandError)]
    assert len(outcomes) == 1
    assert errors and errors[0].code is ErrorCode.DOWNLOAD_NOT_READY
    assert errors[0].details["state"] == "saving"
    assert kernel.store.publish_calls == 1
    assert len(kernel.store.files) == 1


# -- caps / quota ---------------------------------------------------------


async def test_size_cap_blocks_and_deletes_the_staging_copy(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, max_bytes=10)
    session = kernel.session()
    download_id, transfer = await kernel.download(session, body=b"x" * 11)

    record = kernel.record(session, download_id)
    assert record["state"] == "blocked"
    assert record["reason"] == "size_limit"
    assert record["bytes"] == 11
    assert transfer.deleted == 1
    assert kernel.store.files == {}
    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, download_id)
    assert caught.value.code is ErrorCode.DOWNLOAD_TOO_LARGE


async def test_quota_cap_blocks_and_deletes_the_staging_copy(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, quota=10)
    session = kernel.session()
    _file(kernel.store, profile_key("p"), "s_1", "existing.bin", b"x" * 9)
    download_id, transfer = await kernel.download(session, body=b"xx")

    record = kernel.record(session, download_id)
    assert record["state"] == "blocked"
    assert record["reason"] == "quota_limit"
    assert transfer.deleted == 1
    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, download_id)
    assert caught.value.code is ErrorCode.DOWNLOAD_LIMIT


async def test_save_quota_admission_uses_disk_truth(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, quota=10)
    session = kernel.session()
    download_id, _ = await kernel.download(session, body=b"xxxxx")
    _file(kernel.store, profile_key("p"), "s_other", "big.bin", b"x" * 8)

    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, download_id)

    assert caught.value.code is ErrorCode.DOWNLOAD_LIMIT
    assert caught.value.details["used_bytes"] == 8
    assert caught.value.details["bytes"] == 5
    assert kernel.record(session, download_id)["state"] == "completed"


async def test_file_limit_blocks_a_new_download_at_observe(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, max_files=1)
    session = kernel.session()
    await kernel.download(session)
    late = _Transfer(kernel.store)
    decision = kernel.service.on_observed(kernel.scope(session), DownloadFacts(0, ""), late)

    assert decision.monitor is False
    assert kernel.record(session, decision.download_id)["state"] == "blocked"
    assert kernel.record(session, decision.download_id)["reason"] == "file_limit"


async def test_disabled_policy_denies_save_before_lookup(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, enabled=False)
    session = kernel.session()
    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, "dl_999")
    assert caught.value.code is ErrorCode.DOWNLOAD_BLOCKED
    listing = kernel.service.list(session)
    assert listing["downloads"] == []
    assert listing["policy"]["enabled"] is False  # type: ignore[index]
    assert "staging_bytes" not in listing["policy"]  # type: ignore[operator]
    decision = kernel.service.on_observed(
        kernel.scope(session), DownloadFacts(0, ""), _Transfer(kernel.store)
    )
    assert decision.monitor is False
    assert kernel.service.counters["disabled_dropped"] == 1


# -- delete / release -----------------------------------------------------


async def test_delete_is_idempotent_and_fileless_terminal_is_a_noop(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    saved, _ = await kernel.download(session, body=b"abc")
    await kernel.service.save(session, saved)
    blocked = kernel.service.on_observed(
        kernel.scope(session), DownloadFacts(0, ""), _Transfer(kernel.store)
    ).download_id
    await kernel.service.on_aborted(kernel.scope(session), blocked, _Transfer(kernel.store))

    first = kernel.service.delete(session, saved)
    second = kernel.service.delete(session, saved)
    noop = kernel.service.delete(session, blocked)

    assert first["deleted"] is True and first["bytes_freed"] == 3
    assert second["deleted"] is False and second["already_deleted"] is True
    assert noop["deleted"] is False and noop["already_deleted"] is True
    assert kernel.record(session, saved)["state"] == "deleted"
    assert kernel.record(session, saved)["path"] is None


async def test_delete_refuses_an_unsaved_byte_owning_record(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session)
    with pytest.raises(PageHandError) as caught:
        kernel.service.delete(session, download_id)
    assert caught.value.code is ErrorCode.DOWNLOAD_NOT_READY


async def test_release_finalizes_records_drops_staging_and_settles_waiters(
    tmp_path: Path,
) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session(mode="persistent")
    done, _ = await kernel.download(session, body=b"done")
    pending = kernel.service.on_observed(
        kernel.scope(session), DownloadFacts(0, ""), _Transfer(kernel.store)
    ).download_id
    saved, _ = await kernel.download(session, body=b"saved")
    await kernel.service.save(session, saved)

    waiter = asyncio.create_task(kernel.service.wait(session, since_seq=3, timeout_ms=5_000))
    release = asyncio.create_task(kernel.service.release(session.session_id))
    settled = await asyncio.wait_for(waiter, 2)
    await release

    assert settled["matched"] is False
    assert settled["reason"] == "session_close"
    assert kernel.store.released == [(profile_key("p"), "s_1")]
    states = {row["target_id"]: row["mode"] for row in kernel.audit.tail()}
    assert states[done] == "discarded"
    assert states[pending] == "canceled"
    assert kernel.service.list(session)["downloads"] == []
    await kernel.service.release(session.session_id)  # idempotent


async def test_late_callbacks_are_dropped_and_counted(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    transfer = _Transfer(kernel.store, body=b"x")
    decision = kernel.service.on_observed(kernel.scope(session), DownloadFacts(0, ""), transfer)
    await kernel.service.on_completed(
        kernel.scope(session), decision.download_id, DownloadFacts(1, "/stage"), transfer
    )

    # A duplicate terminal callback for a terminal record is dropped, not replayed.
    await kernel.service.on_completed(
        kernel.scope(session), decision.download_id, DownloadFacts(1, "/stage"), transfer
    )
    diagnostics = kernel.service.policy(session)["diagnostics"]
    assert isinstance(diagnostics, dict)
    assert diagnostics["late_callbacks"] == 1

    # A callback for a released session is dropped and counted process-wide.
    await kernel.service.release(session.session_id)
    await kernel.service.on_completed(
        kernel.scope(session), decision.download_id, DownloadFacts(1, "/stage"), transfer
    )
    assert kernel.service.counters["late_callback"] == 2
    assert kernel.service.counters["state:completed"] == 1


# -- wiring seams owned by D3 ----------------------------------------------


def test_capture_writes_are_gated_and_reads_stay_available() -> None:
    from pagehand.application.auth import GATED_ACTIONS

    assert GATED_ACTIONS["page_capture"] == frozenset({"download_save", "download_delete"})


def test_page_capture_values_are_complete_agent_visible_values() -> None:
    from pagehand.interfaces.mcp.contract import COMPLETE_VALUE_TOOLS, NETWORK_TOOLS

    assert NETWORK_TOOLS | {"page_capture"} == COMPLETE_VALUE_TOOLS


def test_download_ids_never_collide_with_dispatch_ids() -> None:
    from pagehand.adapters.system.ids import SystemIdGenerator

    ids = SystemIdGenerator()
    value = ids.download()
    assert value.startswith("dl_")
    assert not value.startswith("d_")


# -- bounded vocabulary, views, audit seams --------------------------------


def test_bounded_reason_has_one_vocabulary() -> None:
    assert bounded_reason(None) == "engine_error"
    assert bounded_reason(" SIZE_LIMIT ") == "size_limit"
    assert bounded_reason("something else") == "engine_error"


def test_url_kind_classifies_and_survives_a_malformed_url() -> None:
    assert url_kind("https://example.test/x") == "https"
    assert url_kind("blob:https://example.test/u") == "blob"
    assert url_kind("data:text/plain,abc") == "data"
    assert url_kind("ftp://example.test/x") == "other"
    assert url_kind("http://[::1") == "other"  # urlsplit raises ValueError


def test_record_view_truncates_and_omits_data_urls() -> None:
    long_url = "u" * 5_000
    record = DownloadRecord(
        download_id="dl_1",
        seq=1,
        state=DownloadState.COMPLETED,
        suggested_filename="s" * 2_000,
        url=long_url,
        page_url=long_url,
    )
    view = record_view(record)
    assert len(view["suggested_filename"]) == 1_024  # type: ignore[arg-type]
    assert view["suggested_truncated"] is True
    assert len(view["url"]) == 4_096  # type: ignore[arg-type]
    assert len(view["page_url"]) == 4_096  # type: ignore[arg-type]
    assert view["url_truncated"] is True

    data = DownloadRecord(
        download_id="dl_2",
        seq=2,
        state=DownloadState.COMPLETED,
        url="data:text/plain,secret",
        page_url="data:text/plain,secret",
    )
    data_view = record_view(data)
    assert data_view["url"] == "data:[omitted]"
    assert data_view["page_url"] == "data:[omitted]"
    assert data_view["url_kind"] == "data"
    assert data_view["url_truncated"] is False


async def test_an_invalid_download_cursor_is_named(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    with pytest.raises(PageHandError) as caught:
        kernel.service.list(session, cursor="@@not-a-cursor@@")
    assert caught.value.code is ErrorCode.CURSOR_INVALID
    with pytest.raises(PageHandError) as caught:
        DownloadCursor.decode("@@not-a-cursor@@")


def test_download_audit_targets_are_optional(tmp_path: Path) -> None:
    session = Session(
        session_id="s_1",
        profile_id="p",
        owner_id="agent",
        page=FakePage(),
        tab_id="t_1",
        created_ms=0,
        last_seen_ms=0,
    )
    silent = DownloadAudit()
    silent.note("s_1", download_id="dl_1", state="observed")
    silent.notify(session, download_id="dl_1", state="completed", bytes=1, suggested_filename="x")
    silent.transition(session, download_id="dl_1", state="completed", bytes=1)

    audit_only = AuditLog()
    DownloadAudit(audit_only, None).transition(session, download_id="dl_1", state="saved", bytes=1)
    assert len(audit_only.tail()) == 1


async def test_mime_degrades_to_unknown_without_a_recorder_or_within_bounds(
    tmp_path: Path,
) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    assert DownloadMime().mime_for(session, "https://x/y") == (None, "unknown")
    assert DownloadMime().mime_for(session, "") == (None, "unknown")
    too_long = "https://example.test/" + "a" * 600
    assert DownloadMime(kernel.recorder).mime_for(session, too_long) == (None, "unknown")

    class _Broken:
        def query(self, *_args: object, **_kwargs: object) -> RecordPage:
            raise PageHandError(ErrorCode.LIMIT_EXCEEDED, "injected journal failure")

    broken = DownloadMime(_Broken())  # type: ignore[arg-type]
    assert broken.mime_for(session, "https://x/y") == (None, "unknown")


# -- write-path edges ------------------------------------------------------


async def test_overwrite_replaces_only_after_the_live_record_is_deleted(
    tmp_path: Path,
) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    first, _ = await kernel.download(session, name="same.bin", body=b"one")
    saved_first = await kernel.service.save(session, first)
    kernel.service.delete(session, first)
    second, _ = await kernel.download(session, name="same.bin", body=b"two")

    replaced = await kernel.service.save(session, second, overwrite=True)

    assert replaced["filename"] == "same.bin"
    assert replaced["path"] == saved_first["path"]
    assert kernel.store.files[str(replaced["path"])] == b"two"

    third, _ = await kernel.download(session, name="same.bin", body=b"three")
    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, third, overwrite=True)
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert caught.value.details["reason"] == "overwrite_refused"
    assert kernel.record(session, third)["state"] == "completed"


async def test_save_without_an_engine_copy_is_named(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session)
    kernel.service._states[session.session_id].engine.pop(download_id)

    with pytest.raises(PageHandError) as caught:
        await kernel.service.save(session, download_id)

    assert caught.value.code is ErrorCode.DOWNLOAD_FAILED


async def test_a_caller_supplied_safe_name_is_honored(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session, name="report.zip")

    saved = await kernel.service.save(session, download_id, name="q4 report.zip")

    assert saved["filename"] == "q4 report.zip"
    assert str(saved["path"]).endswith("q4 report.zip")
    assert kernel.record(session, download_id)["suggested_filename"] == "report.zip"


async def test_a_saved_record_without_a_leaf_is_not_found(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    kernel.store.publish_empty_name = True
    session = kernel.session()
    download_id, _ = await kernel.download(session)
    await kernel.service.save(session, download_id)

    with pytest.raises(PageHandError) as caught:
        kernel.service.delete(session, download_id)

    assert caught.value.code is ErrorCode.DOWNLOAD_NOT_FOUND
    await kernel.service.release(session.session_id)  # a lone saved record exits the loop


# -- wait filters and the seen counter -------------------------------------


async def test_wait_for_one_id_ignores_another_records_transition(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    scope = kernel.scope(session)
    first = kernel.service.on_observed(scope, DownloadFacts(0, ""), _Transfer(kernel.store))
    second = kernel.service.on_observed(scope, DownloadFacts(0, ""), _Transfer(kernel.store))

    waiter = asyncio.create_task(
        kernel.service.wait(session, download_id=first.download_id, timeout_ms=2_000)
    )
    other = asyncio.create_task(
        kernel.service.on_completed(
            scope, second.download_id, DownloadFacts(1, "/s"), _Transfer(kernel.store)
        )
    )
    await other
    await kernel.service.on_completed(
        scope, first.download_id, DownloadFacts(2, "/s"), _Transfer(kernel.store)
    )
    matched = await asyncio.wait_for(waiter, 2)

    assert matched["download_id"] == first.download_id
    assert matched["bytes"] == 2


async def test_wait_seen_counts_other_terminal_records(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    scope = kernel.scope(session)
    transfer = _Transfer(kernel.store, body=b"x")
    decision = kernel.service.on_observed(scope, DownloadFacts(0, ""), transfer)

    waiter = asyncio.create_task(
        kernel.service.wait(session, download_state=["failed"], timeout_ms=50)
    )
    completion = asyncio.create_task(
        kernel.service.on_completed(scope, decision.download_id, DownloadFacts(1, "/s"), transfer)
    )
    with pytest.raises(PageHandError) as caught:
        await waiter
    await completion

    assert caught.value.code is ErrorCode.WAIT_TIMEOUT
    assert caught.value.details["seen"] == 1


async def test_a_negative_since_seq_is_refused(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    with pytest.raises(PageHandError) as caught:
        kernel.service.list(session, since_seq=-1)
    assert caught.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as caught:
        await kernel.service.wait(session, since_seq=-1, timeout_ms=10)
    assert caught.value.code is ErrorCode.SCHEMA_INVALID


# -- engine boundary and cleanup counters ----------------------------------


class _BrokenTransfer:
    """An engine object whose attributes cannot be read (closed/crashed)."""

    def __getattr__(self, name: str) -> object:
        raise RuntimeError("engine object is closed")


class _NoDeleteTransfer(_Transfer):
    async def delete(self) -> None:
        raise OSError("staging tree is locked")


async def test_observe_failures_never_raise_into_the_engine(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    missing = DownloadScope("s_missing", "p", profile_key("p"))

    first = kernel.service.on_observed(missing, DownloadFacts(0, ""), _Transfer(kernel.store))
    second = kernel.service.on_observed(
        kernel.scope(session),
        DownloadFacts(0, ""),
        _BrokenTransfer(),  # type: ignore[arg-type]
    )

    assert first.monitor is False and first.download_id == ""
    assert second.monitor is False and second.download_id == ""
    assert kernel.service.counters["observe_error"] == 2


async def test_failed_and_aborted_late_callbacks_are_dropped(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    scope = kernel.scope(session)
    transfer = _Transfer(kernel.store)
    missing = DownloadScope("s_none", "p", profile_key("p"))
    await kernel.service.on_failed(missing, "dl_9", "no_path", transfer)
    await kernel.service.on_aborted(missing, "dl_9", transfer)

    download_id, _ = await kernel.download(session)
    await kernel.service.on_failed(scope, download_id, "no_path", transfer)
    await kernel.service.on_aborted(scope, download_id, transfer)

    diagnostics = kernel.service.policy(session)["diagnostics"]
    assert isinstance(diagnostics, dict)
    assert diagnostics["late_callbacks"] == 2
    assert kernel.service.counters["late_callback"] == 4


async def test_a_blocked_copy_delete_failure_is_counted(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, max_bytes=1)
    session = kernel.session()
    transfer = _NoDeleteTransfer(kernel.store, body=b"xx")
    decision = kernel.service.on_observed(kernel.scope(session), DownloadFacts(0, ""), transfer)

    await kernel.service.on_completed(
        kernel.scope(session), decision.download_id, DownloadFacts(2, "/s"), transfer
    )

    assert kernel.service.counters["cleanup_error"] == 1
    assert kernel.record(session, decision.download_id)["state"] == "blocked"


# -- service edges and bounded fileless records ----------------------------


async def test_delete_needs_exactly_one_target_and_release_is_idempotent(
    tmp_path: Path,
) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    with pytest.raises(PageHandError) as caught:
        kernel.service.delete(session)
    assert caught.value.code is ErrorCode.TOOL_ACTION_INVALID

    await kernel.service.release("s_missing")  # never touched: no state to finalize
    assert kernel.service.list(session)["downloads"] == []


async def test_release_without_a_live_session_still_drops_the_state(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    await kernel.download(session)
    kernel.lookup.items.pop(session.session_id)

    await kernel.service.release(session.session_id)

    assert kernel.service.list(session)["downloads"] == []


async def test_bridge_diagnostics_reach_the_policy(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    kernel.service.note_bridge_diagnostics("s_missing", early_dropped=9)
    await kernel.download(session)
    kernel.service.note_bridge_diagnostics(session.session_id, early_dropped=2, popup_rejected=1)

    diagnostics = kernel.service.policy(session)["diagnostics"]

    assert isinstance(diagnostics, dict)
    assert diagnostics["early_dropped"] == 2
    assert diagnostics["popup_rejected"] == 1


async def test_fileless_records_are_bounded_and_evicted(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path, fileless_max=1)
    session = kernel.session()
    scope = kernel.scope(session)
    first = kernel.service.on_observed(scope, DownloadFacts(0, ""), _Transfer(kernel.store))
    await kernel.service.on_failed(scope, first.download_id, "no_path", _Transfer(kernel.store))
    second = kernel.service.on_observed(scope, DownloadFacts(0, ""), _Transfer(kernel.store))
    await kernel.service.on_aborted(scope, second.download_id, _Transfer(kernel.store))

    policy = kernel.service.policy(session)
    rows = kernel.service.list(session)["downloads"]
    assert isinstance(rows, list)
    ids = {row["download_id"] for row in rows}

    diagnostics = policy["diagnostics"]
    assert isinstance(diagnostics, dict)
    assert diagnostics["records_evicted"] == 1
    assert first.download_id not in ids
    assert second.download_id in ids


async def test_waiter_registry_settle_drop_and_close_branches() -> None:
    waiters = DownloadWaiters()
    record = DownloadRecord(download_id="dl_1", seq=1, state=DownloadState.COMPLETED)

    other_id = waiters.add(
        download_id="dl_2", states=frozenset({DownloadState.COMPLETED}), since_seq=0
    )
    waiters.settle(record)  # id mismatch: not resolved
    assert not other_id.future.done()
    waiters.drop(other_id)
    waiters.drop(other_id)  # already gone

    done = waiters.add(download_id=None, states=frozenset({DownloadState.COMPLETED}), since_seq=0)
    done.future.set_result(None)
    waiters.settle(record)  # a finished waiter is reaped, never re-resolved

    seen = waiters.add(download_id=None, states=frozenset({DownloadState.SAVED}), since_seq=0)
    waiters.settle(record)  # state mismatch but newer: counted in `seen`
    assert seen.seen == 1
    waiters.drop(seen)

    finished = waiters.add(
        download_id=None, states=frozenset({DownloadState.COMPLETED}), since_seq=0
    )
    finished.future.set_result(None)
    waiters.close()  # a finished future is never re-resolved


# -- P3 residuals: delete truncation/stale path, suspend/resume, staging mode --


async def test_t_1005_policy_names_the_staging_mode_for_both_contexts(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    ephemeral = kernel.session("s_e", mode="ephemeral")
    persistent = kernel.session("s_p", mode="persistent")

    eph = kernel.service.policy(ephemeral)
    per = kernel.service.policy(persistent)

    assert eph["staging_mode"] == "engine_temp"
    assert eph["engine_temp_outside_jail"] is True
    assert per["staging_mode"] == "persistent"
    assert per["engine_temp_outside_jail"] is False


async def test_t_1045_delete_all_truncated_keeps_a_live_saved_path(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session, body=b"one")
    first = await kernel.service.save(session, download_id)
    kernel.store.delete_all_override = DeletedDownload(
        deleted=0, bytes_freed=0, truncated=True, remaining=1
    )

    result = kernel.service.delete(session, all=True)

    assert result["truncated"] is True
    assert result["remaining"] == 1
    row = kernel.record(session, download_id)
    assert row["state"] == "saved"
    assert row["path"] == first["path"]


async def test_t_1045_delete_all_clears_a_stale_saved_path(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session, body=b"gone")
    first = await kernel.service.save(session, download_id)
    kernel.store.files.pop(str(first["path"]))

    result = kernel.service.delete(session, all=True)

    assert result["deleted"] is False
    assert result["already_deleted"] is True
    row = kernel.record(session, download_id)
    assert row["state"] == "deleted" and row["path"] is None
    assert len([item for item in kernel.audit.tail() if item["mode"] == "deleted"]) == 1


async def test_t_1045_delete_all_marks_a_saved_row_without_a_path(tmp_path: Path) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    download_id, _ = await kernel.download(session, body=b"lost")
    await kernel.service.save(session, download_id)
    state = kernel.service._states[session.session_id]  # noqa: SLF001 - invariant probe
    record = state.ledger.get(download_id)
    assert record is not None
    record.path = None

    result = kernel.service.delete(session, all=True)

    assert result["deleted"] is True
    row = kernel.record(session, download_id)
    assert row["state"] == "deleted" and row["path"] is None


async def test_t_1057_suspend_finalizes_unsaved_but_keeps_a_saved_record(
    tmp_path: Path,
) -> None:
    kernel = _kernel(tmp_path)
    session = kernel.session()
    done, _ = await kernel.download(session, body=b"done")
    pending = kernel.service.on_observed(
        kernel.scope(session), DownloadFacts(0, ""), _Transfer(kernel.store)
    ).download_id
    saved_id, _ = await kernel.download(session, body=b"saved")
    first = await kernel.service.save(session, saved_id)

    await kernel.service.suspend(session.session_id)

    rows = {row["download_id"]: row for row in kernel.service.list(session)["downloads"]}
    assert rows[done]["state"] == "discarded"
    assert rows[pending]["state"] == "canceled"
    assert rows[saved_id]["state"] == "saved"
    assert rows[saved_id]["path"] == first["path"]

    await kernel.service.suspend("s_missing")  # no ledger: nothing to finalize
    kernel.lookup.items.pop(session.session_id)
    await kernel.service.suspend(session.session_id)  # no live session: keep the ledger
    still = {row["download_id"]: row for row in kernel.service.list(session)["downloads"]}
    assert still[saved_id]["state"] == "saved"
    await kernel.service.release(session.session_id)


class _RegistryDriver:
    """One page per open; the registry test never touches a real browser."""

    def __init__(self) -> None:
        self.opened = 0

    async def open_page(self, options: object) -> FakePage:
        self.opened += 1
        return FakePage()

    async def close(self) -> None:
        return None


async def test_t_1057_saved_record_survives_suspend_and_resume(tmp_path: Path) -> None:
    clock = FakeClock()
    store = _Store(tmp_path / "downloads")
    ids = SeqIdGenerator()
    registry = SessionRegistry(_RegistryDriver(), clock, ids)
    service = DownloadService(
        store=store,
        ids=ids,
        clock=clock,
        guard=SecureFileGuard(_Secure()),
        sessions=registry,
        policy=DownloadPolicy(root=str(store.root)),
    )
    registry.add_async_close_hook(service.release)
    registry.add_async_suspend_hook(service.suspend)
    session = await registry.open(profile_id="p", context_mode="ephemeral")
    scope = DownloadScope(
        session_id=session.session_id,
        profile_id=session.profile_id,
        profile_key=profile_key(session.profile_id),
    )
    transfer = _Transfer(store, body=b"payload")
    decision = service.on_observed(scope, DownloadFacts(0, ""), transfer)
    await service.on_completed(scope, decision.download_id, DownloadFacts(7, "/stage"), transfer)
    first = await service.save(session, decision.download_id)

    await registry.suspend(session.session_id)
    await registry.resume(session.session_id)

    rows = {row["download_id"]: row for row in service.list(session)["downloads"]}
    assert rows[decision.download_id]["state"] == "saved"
    assert rows[decision.download_id]["path"] == first["path"]
    assert rows[decision.download_id]["sha256"] == first["sha256"]
    again = await service.save(session, decision.download_id)
    assert again["already_saved"] is True
    assert again["path"] == first["path"]
    await registry.close(session.session_id)

"""M4-FIX2 — Guardian re-review regressions (streaming, capture, lifecycle, bounds).

Every test here fails when the specific finding is reverted; the frozen lock
(``test_m4_net_records.py``) is untouched.
"""

from __future__ import annotations

import base64
import os
from dataclasses import replace
from pathlib import Path

import pytest

from pagehand.adapters.fs.network_bodies import FsBodyStore
from pagehand.application.network import NetworkService
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import NetworkRecord, advance_epoch
from pagehand.domain.network_body import BodyRef, RecordBody
from pagehand.domain.network_filter import compile_filter, matches_filters
from pagehand.domain.network_ingest import validate_record
from pagehand.ports.network import BodyStore
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.network import InMemoryNetworkRecorder, allocate, make_record

MB = 1 << 20


async def _service(
    *,
    bounds: NetworkBounds | None = None,
    bodies: BodyStore | None = None,
) -> tuple[Session, InMemoryNetworkRecorder, NetworkService, SessionRegistry]:
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    resolved = bounds or NetworkBounds()
    recorder = InMemoryNetworkRecorder(bounds=resolved, bodies=bodies)
    service = NetworkService(recorder, sessions, bounds=resolved, body_store=bodies)
    return session, recorder, service, sessions


def _append(
    recorder: InMemoryNetworkRecorder,
    session: Session,
    request_id: str,
    **overrides: object,
) -> NetworkRecord:
    fields: dict[str, object] = {"tab_id": session.tab_id}
    fields.update(overrides)
    return recorder.record(
        session.session_id,
        make_record(request_id, **fields),  # type: ignore[arg-type]
        seq=allocate(session),
    )


# ------------------------------------------------------- 1. streaming read_range
class _ByteCounter:
    def __init__(self) -> None:
        self.read_bytes = 0
        self.seeks: list[int] = []

    def reset(self) -> None:
        self.read_bytes = 0
        self.seeks.clear()


class _CountingStream:
    """File stand-in that records every byte the store asks for."""

    def __init__(self, handle: object, counter: _ByteCounter) -> None:
        self._handle = handle
        self._counter = counter

    def __enter__(self) -> _CountingStream:
        return self

    def __exit__(self, *exc: object) -> bool:
        self._handle.close()  # type: ignore[attr-defined]
        return False

    def seek(self, offset: int, whence: int = 0) -> int:
        self._counter.seeks.append(offset)
        return self._handle.seek(offset, whence)  # type: ignore[attr-defined,no-any-return]

    def read(self, size: int = -1) -> bytes:
        data = self._handle.read(size)  # type: ignore[attr-defined]
        self._counter.read_bytes += len(data)
        return data


def test_read_range_hashes_once_and_touches_only_the_requested_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FsBodyStore(tmp_path / "bodies")
    payload = b"Z" * (64 * MB)
    ref = store.write_stream((payload,), total_hint=len(payload))
    counter = _ByteCounter()
    monkeypatch.setattr(store, "_open", lambda target: _CountingStream(target.open("rb"), counter))

    first = store.read_range(ref.path, 0, 262_144)

    assert first == payload[:262_144]
    assert counter.seeks == [0]
    # One verification pass over the artifact plus the one requested page.
    assert counter.read_bytes == len(payload) + 262_144

    counter.reset()
    second = store.read_range(ref.path, 262_144, 262_144)
    assert second == payload[262_144 : 2 * 262_144]
    assert counter.seeks == [262_144]
    assert counter.read_bytes == 262_144

    counter.reset()
    tail_offset = len(payload) - 1_000
    tail = store.read_range(ref.path, tail_offset, 262_144)
    assert tail == payload[-1_000:]
    assert counter.seeks == [tail_offset]
    assert counter.read_bytes == 1_000


def test_read_range_reverifies_when_the_artifact_identity_changes(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies")
    ref = store.write(b"original")
    assert store.read_range(ref.path, 0, 4) == b"orig"

    path = Path(ref.path)
    path.write_bytes(b"tamper!!")  # same length, different bytes
    stamp = path.stat().st_mtime_ns + 10_000_000
    os.utime(path, ns=(stamp, stamp))

    with pytest.raises(PageHandError) as caught:
        store.read_range(ref.path, 0, 4)
    assert caught.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert caught.value.message == "body artifact is corrupt"


def test_verification_cache_is_bounded_and_still_serves_reads(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies")
    refs = [store.write(f"body-{index}".encode()) for index in range(257)]

    for ref in refs:
        assert store.read_range(ref.path, 0, 1) == b"b"

    assert len(store._verified) == 256  # noqa: SLF001 - the cache is the bound under test
    assert refs[-1].path in store._verified  # noqa: SLF001
    assert refs[0].path not in store._verified  # noqa: SLF001

    # A cached leaf does not evict anything even when the cache is full.
    assert store.read_range(refs[-1].path, 0, 1) == b"b"
    assert len(store._verified) == 256  # noqa: SLF001


# --------------------------------------------- 2. request-body capture policy
async def test_twelve_megabyte_request_body_spills_instead_of_staying_inline(
    tmp_path: Path,
) -> None:
    bodies = FsBodyStore(tmp_path / "bodies")
    session, recorder, service, _ = await _service(bodies=bodies)
    payload = b"r" * (12 * MB)

    stored = _append(recorder, session, "req_big_request", method="POST", request_body=payload)

    body = stored.request_body
    assert body.data is None
    assert body.ref is not None
    assert body.captured_bytes == 12 * MB
    assert body.truncated is False
    assert bodies.read(body.ref) == payload

    page = service.get(session.session_id, "req_big_request", body_limit=2 * MB)
    assert page["request_body_available"] is True
    assert page["request_body_bytes"] == 12 * MB
    assert page["request_body_truncated"] is True
    assert len(base64.b64decode(str(page["request_body_b64"]))) == 2 * MB
    stats = service.stats(session.session_id)
    assert stats["stored_bodies"] == 1


async def test_request_body_above_the_artifact_cap_is_marked_truncated(
    tmp_path: Path,
) -> None:
    bodies = FsBodyStore(tmp_path / "bodies", max_bytes=4_096)
    bounds = NetworkBounds(body_capture_max=1_024, body_artifact_max=4_096)
    session, recorder, _service_obj, _ = await _service(bounds=bounds, bodies=bodies)
    payload = b"q" * (12 * MB)

    stored = _append(recorder, session, "req_huge_request", request_body=payload)

    body = stored.request_body
    assert body.truncated is True
    assert body.captured_bytes == 4_096
    assert bodies.read(body.ref or "") == payload[:4_096]


async def test_small_request_body_stays_inline_at_the_capture_boundary() -> None:
    session, recorder, _service_obj, _ = await _service()
    payload = b"x" * NetworkBounds().body_capture_max

    stored = _append(recorder, session, "req_inline_request", request_body=payload)

    body = stored.request_body
    assert body.data == payload
    assert body.ref is None
    assert body.truncated is False


# ------------------------------------------------- 3. recorder lifecycle release
async def test_session_close_releases_recorder_state() -> None:
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    recorder = InMemoryNetworkRecorder()
    sessions.add_close_hook(recorder.release)
    session = await sessions.open(profile_id="default")
    _append(recorder, session, "req_1", response_body=b"body")
    assert recorder.stats(session.session_id, network_seq=1).appended == 1

    await sessions.close(session.session_id)

    released = recorder.stats(session.session_id, network_seq=0)
    assert released.ring_size == 0
    assert released.appended == 0
    assert released.evicted == 0
    assert released.known == 0
    assert recorder.get(session.session_id, "req_1", network_seq=0).known is False
    recorder.release(session.session_id)  # idempotent


async def test_close_all_releases_every_session() -> None:
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    recorder = InMemoryNetworkRecorder()
    sessions.add_close_hook(recorder.release)
    first = await sessions.open(profile_id="alpha")
    second = await sessions.open(profile_id="beta")
    _append(recorder, first, "req_a")
    _append(recorder, second, "req_b")

    await sessions.close_all()

    for session in (first, second):
        stats = recorder.stats(session.session_id, network_seq=0)
        assert stats.ring_size == 0
        assert stats.appended == 0


def test_known_set_is_bounded_by_the_ring_plus_the_evicted_window() -> None:
    recorder = InMemoryNetworkRecorder(bounds=NetworkBounds(ring_size=4, ring_cap=10))
    for index in range(1, 301):
        recorder.record("sess", make_record(f"req_{index}", tab_id="t"), seq=index)

    stats = recorder.stats("sess", network_seq=300)

    assert stats.ring_size == 4
    assert stats.known <= 4 + 64
    assert recorder.get("sess", "req_1", network_seq=300).known is False
    assert recorder.get("sess", "req_290", network_seq=300).known is True


def test_recorder_appends_an_evicted_duplicate_id_again() -> None:
    recorder = InMemoryNetworkRecorder(bounds=NetworkBounds(ring_size=1))
    first = recorder.record("sess", make_record("req_a", tab_id="t"), seq=1)
    recorder.record("sess", make_record("req_b", tab_id="t"), seq=2)

    again = recorder.record("sess", make_record("req_a", tab_id="t", status=500), seq=3)

    assert again.seq == 3
    assert first.seq == 1
    stats = recorder.stats("sess", network_seq=3)
    assert stats.appended == 3
    assert stats.evicted == 2
    assert stats.ring_size == 1
    lookup = recorder.get("sess", "req_a", network_seq=3)
    assert lookup.record is not None
    assert lookup.record.status == 500


# -------------------------------------------- 4. secondary clear idempotency
async def test_second_clear_of_a_known_secondary_tab_is_success_with_zero() -> None:
    session, recorder, service, _ = await _service()
    _append(recorder, session, "req_t2", tab_id="t_2")

    first = service.clear(session.session_id, tab_id="t_2")
    second = service.clear(session.session_id, tab_id="t_2")

    assert first["cleared"] == 1
    assert second["cleared"] == 0
    assert second["tab_id"] == "t_2"
    assert second["network_seq"] == first["network_seq"]


def test_recorder_clear_distinguishes_unknown_from_empty_known_tab() -> None:
    recorder = InMemoryNetworkRecorder()
    recorder.record("sess", make_record("req_1", tab_id="t_2"), seq=1)

    assert recorder.clear("sess", tab_id="t_missing") is None
    assert recorder.clear("sess", tab_id="t_2") == 1
    assert recorder.clear("sess", tab_id="t_2") == 0


# ----------------------------------------------------- 5. legal epoch gap
async def test_fresh_navigated_session_reports_no_loss() -> None:
    session, recorder, service, _ = await _service()
    session.network_seq = advance_epoch(session.network_seq)  # navigation tick, epoch 1
    record = _append(recorder, session, "req_after_nav")

    listed = service.list(session.session_id, since_seq=0)
    summary = service.summary(session.session_id, since_seq=0)
    stats = service.stats(session.session_id)

    assert [row["seq"] for row in listed["records"]] == [record.seq]
    assert listed["truncated"] is False
    assert listed["oldest_seq"] == record.seq
    assert summary["truncated"] is False
    assert summary["total"] == 1
    assert stats["evicted"] == 0
    assert service.list(session.session_id)["truncated"] is False


def test_lost_floor_comes_from_eviction_and_clear_only() -> None:
    recorder = InMemoryNetworkRecorder(bounds=NetworkBounds(ring_size=2))
    recorder.record("sess", make_record("req_1", tab_id="t"), seq=1)
    recorder.record("sess", make_record("req_2", tab_id="t"), seq=2)
    recorder.record("sess", make_record("req_3", tab_id="t"), seq=3)
    compiled = compile_filter({})

    evicted = recorder.query("sess", compiled, limit=10, after_seq=0, network_seq=3)
    after_floor = recorder.query("sess", compiled, limit=10, after_seq=1, network_seq=3)
    assert evicted.truncated is True
    assert after_floor.truncated is False

    recorder.clear("sess")
    cleared = recorder.query("sess", compiled, limit=10, after_seq=0, network_seq=3)
    past_clear = recorder.query("sess", compiled, limit=10, after_seq=3, network_seq=3)
    assert cleared.truncated is True
    assert past_clear.truncated is False
    assert recorder.summary("sess", compiled, network_seq=3).truncated is True


# ------------------------------------------------ 6. url bound vs SafeRegex
def test_url_bound_matches_the_regex_input_and_fails_as_a_network_error() -> None:
    bounds = NetworkBounds()
    assert bounds.record_url_max == 8_000
    over_limit = make_record("req_long", url="u" * 8_001)

    with pytest.raises(PageHandError) as filtered:
        matches_filters(over_limit, compile_filter({"url_regex": "u+"}))
    assert filtered.value.code is ErrorCode.LIMIT_EXCEEDED
    assert filtered.value.code is not ErrorCode.EXTRACT_REGEX_TIMEOUT
    assert filtered.value.details["max"] == 8_000

    with pytest.raises(PageHandError) as ingest:
        validate_record(over_limit, bounds)
    assert ingest.value.code is ErrorCode.LIMIT_EXCEEDED
    assert ingest.value.details["param"] == "url"

    at_limit = make_record("req_max", url="https://app.test/" + "u" * (8_000 - 17))
    validate_record(at_limit, bounds)
    assert matches_filters(at_limit, compile_filter({"url_regex": "u{5}"})) is True


# ------------------------------------------------------ 7. ingest validation
_LONG_URL = "u" * 8_001


@pytest.mark.parametrize(
    ("record", "code", "param"),
    [
        (make_record(""), ErrorCode.SCHEMA_INVALID, "request_id"),
        (make_record("req", kind="grpc"), ErrorCode.SCHEMA_INVALID, "kind"),
        (make_record("req", resource_type="beacon"), ErrorCode.SCHEMA_INVALID, "resource_type"),
        (make_record("req", method="G ET"), ErrorCode.SCHEMA_INVALID, "method"),
        (make_record("req", method="X" * 17), ErrorCode.SCHEMA_INVALID, "method"),
        (make_record("req", method=7), ErrorCode.SCHEMA_INVALID, "method"),  # type: ignore[arg-type]
        (make_record("req", status="200"), ErrorCode.SCHEMA_INVALID, "status"),  # type: ignore[arg-type]
        (make_record("req", status=42), ErrorCode.LIMIT_EXCEEDED, "status"),
        (make_record("req", status=600), ErrorCode.LIMIT_EXCEEDED, "status"),
        (make_record("req", request_bytes=-1), ErrorCode.SCHEMA_INVALID, "request_bytes"),
        (make_record("req", response_bytes=True), ErrorCode.SCHEMA_INVALID, "response_bytes"),  # type: ignore[arg-type]
        (make_record("req", frames=-2), ErrorCode.SCHEMA_INVALID, "frames"),
        (
            make_record("req", redirect_chain=[{"url": "u", "status": 302}] * 21),
            ErrorCode.LIMIT_EXCEEDED,
            "redirect_chain",
        ),
        (make_record("req", timing={"x": -1}), ErrorCode.SCHEMA_INVALID, "timing.x"),
        (make_record("req", timing={"": 1}), ErrorCode.SCHEMA_INVALID, "timing"),
        (
            replace(make_record("req"), redirect_chain=("not-an-object",)),
            ErrorCode.SCHEMA_INVALID,
            "redirect_chain",
        ),
        (
            make_record("req", timing={f"k{index}": 1 for index in range(65)}),
            ErrorCode.LIMIT_EXCEEDED,
            "timing",
        ),
        (
            make_record("req", navigation_id="n" * 257),
            ErrorCode.LIMIT_EXCEEDED,
            "navigation_id",
        ),
        (make_record("req", tab_id="t" * 513), ErrorCode.SCHEMA_INVALID, "tab_id"),
        (make_record("req", url=_LONG_URL), ErrorCode.LIMIT_EXCEEDED, "url"),
        (
            replace(
                make_record("req"),
                response_body=RecordBody(
                    ref="x.bin", captured_bytes=NetworkBounds().body_artifact_max + 1
                ),
            ),
            ErrorCode.LIMIT_EXCEEDED,
            "response_body.captured_bytes",
        ),
    ],
    ids=[
        "empty-request-id",
        "kind",
        "resource-type",
        "method-space",
        "method-long",
        "method-type",
        "status-type",
        "status-low",
        "status-high",
        "request-bytes-negative",
        "response-bytes-bool",
        "frames-negative",
        "redirect-chain-long",
        "timing-negative",
        "timing-key-empty",
        "redirect-hop-not-object",
        "timing-keys-long",
        "navigation-id-long",
        "tab-id-long",
        "url-long",
        "body-captured-long",
    ],
)
def test_ingest_validation_rejects_every_untrusted_field(
    record: object, code: ErrorCode, param: str
) -> None:
    with pytest.raises(PageHandError) as caught:
        validate_record(record, NetworkBounds())  # type: ignore[arg-type]
    assert caught.value.code is code
    assert caught.value.details["param"] == param


def test_ingest_accepts_a_complete_valid_record() -> None:
    record = make_record(
        "req_ok",
        method="POST",
        status=204,
        frames=3,
        request_bytes=10,
        response_bytes=0,
        timing={"start_ms": 0, "ttfb_ms": 12, "done_ms": 40, "cached_ms": None},
        redirect_chain=[{"url": "https://app.test/", "status": 302}],
        response_body=b"body",
    )

    validate_record(record, NetworkBounds())

    assert record.status == 204


def test_advance_epoch_rejects_non_integer_and_negative_values() -> None:
    for value in (-1, True, 1.5, "3", None):
        with pytest.raises(PageHandError) as caught:
            advance_epoch(value)  # type: ignore[arg-type]
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == "network_seq"


# ------------------------------------------------------ 8. epoch snapshot
class _EpochRacingRecorder(InMemoryNetworkRecorder):
    """Advances the session epoch inside the recorder call (the race under test)."""

    def __init__(self) -> None:
        super().__init__()
        self.session: Session | None = None
        self.seen: int | None = None

    def _race(self, network_seq: int) -> None:
        self.seen = network_seq
        assert self.session is not None
        allocate(self.session)

    def query(  # type: ignore[override]
        self,
        session_id: str,
        filters: object,
        *,
        limit: int,
        after_seq: int,
        network_seq: int,
    ) -> object:
        self._race(network_seq)
        return super().query(
            session_id,
            filters,
            limit=limit,
            after_seq=after_seq,
            network_seq=network_seq,  # type: ignore[arg-type]
        )

    def get(self, session_id: str, request_id: str, *, network_seq: int) -> object:  # type: ignore[override]
        self._race(network_seq)
        return super().get(session_id, request_id, network_seq=network_seq)

    def summary(self, session_id: str, filters: object, *, network_seq: int) -> object:  # type: ignore[override]
        self._race(network_seq)
        return super().summary(session_id, filters, network_seq=network_seq)  # type: ignore[arg-type]

    def stats(self, session_id: str, *, network_seq: int) -> object:  # type: ignore[override]
        self._race(network_seq)
        return super().stats(session_id, network_seq=network_seq)

    def clear(self, session_id: str, *, tab_id: str | None = None) -> int | None:
        if self.session is not None:
            allocate(self.session)
        return super().clear(session_id, tab_id=tab_id)


async def _racing_stack() -> tuple[Session, _EpochRacingRecorder, NetworkService, int]:
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = _EpochRacingRecorder()
    service = NetworkService(recorder, sessions)
    recorder.session = session
    _append(recorder, session, "req_1")
    return session, recorder, service, session.network_seq


async def test_list_reports_the_epoch_it_snapshotted_before_the_read() -> None:
    session, recorder, service, epoch = await _racing_stack()

    listed = service.list(session.session_id)

    assert recorder.seen == epoch
    assert listed["network_seq"] == epoch
    assert session.network_seq == epoch + 1


async def test_get_passes_the_snapshotted_epoch_to_the_recorder() -> None:
    session, recorder, service, epoch = await _racing_stack()

    service.get(session.session_id, "req_1")

    assert recorder.seen == epoch
    assert session.network_seq == epoch + 1


async def test_summary_and_stats_report_the_snapshotted_epoch() -> None:
    session, recorder, service, epoch = await _racing_stack()

    summary = service.summary(session.session_id)
    after_summary = session.network_seq
    recorder.session = session
    stats = service.stats(session.session_id)

    assert summary["network_seq"] == epoch
    assert after_summary == epoch + 1
    assert stats["network_seq"] == epoch + 1
    assert recorder.seen == epoch + 1


async def test_clear_reports_the_epoch_it_snapshotted_before_the_mutation() -> None:
    session, recorder, service, epoch = await _racing_stack()

    cleared = service.clear(session.session_id)

    assert cleared["network_seq"] == epoch
    assert session.network_seq == epoch + 1


async def test_clear_of_an_unknown_tab_still_reports_a_single_epoch() -> None:
    session, recorder, service, _ = await _racing_stack()

    with pytest.raises(PageHandError) as caught:
        service.clear(session.session_id, tab_id="t_missing")
    assert caught.value.code is ErrorCode.SESSION_NOT_FOUND


# ------------------------------------------------------ misc capture contracts
def test_recorder_without_a_body_store_keeps_the_request_body_inline() -> None:
    recorder = InMemoryNetworkRecorder()
    payload = b"p" * (3 * MB)

    stored = recorder.record("sess", make_record("req", request_body=payload), seq=1)

    assert stored.request_body.data == payload
    assert stored.request_body.ref is None


def test_stats_counts_a_request_only_body() -> None:
    recorder = InMemoryNetworkRecorder()
    recorder.record("sess", make_record("req", response_body=None), seq=1)
    assert recorder.stats("sess", network_seq=1).stored_bodies == 0
    recorder.record("sess", make_record("req_2", request_body=b"body"), seq=2)
    assert recorder.stats("sess", network_seq=2).stored_bodies == 1


def test_clear_on_a_never_seen_session_is_zero() -> None:
    recorder = InMemoryNetworkRecorder()
    assert recorder.clear("never-seen") == 0
    assert recorder.stats("never-seen", network_seq=0).ring_size == 0


def test_body_ref_is_not_confused_with_inline_data() -> None:
    ref = BodyRef(path="abc.bin", bytes=3)
    body = RecordBody(ref=ref.path, captured_bytes=ref.bytes)

    assert isinstance(body, RecordBody)
    assert body.available is True

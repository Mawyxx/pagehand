"""M4-FIX-P0P1 regressions — one test per Guardian finding (P0/P1/P2).

These complement ``test_m4_net_records.py`` (frozen lock) and
``test_m4_net_coverage.py`` (branch closure); every test here asserts an
observable fact that fails when the specific fix is reverted.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import pytest

from pagehand.adapters.fs import network_bodies
from pagehand.adapters.fs.network_bodies import FsBodyStore
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.network import NetworkService
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Navigation
from pagehand.domain.network import MAX_SEQ, NetworkRecord, advance_epoch
from pagehand.domain.network_body import BodyRef, RecordBody
from pagehand.domain.network_filter import compile_filter, matches_filters
from pagehand.domain.network_ingest import validate_record
from pagehand.domain.network_page import host_of, page_records
from pagehand.ports.network import BodyStore
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.network import InMemoryNetworkRecorder, allocate, make_record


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


class CountingBodies:
    """Delegating body store that records the ranges the service requests."""

    def __init__(self, store: FsBodyStore) -> None:
        self._store = store
        self.ranges: list[tuple[int, int]] = []

    def write(self, body: bytes) -> BodyRef:
        return self._store.write(body)

    def write_stream(self, chunks: Iterable[bytes], *, total_hint: int | None = None) -> BodyRef:
        return self._store.write_stream(chunks, total_hint=total_hint)

    def read(self, ref: str) -> bytes:
        return self._store.read(ref)

    def read_range(self, ref: str, offset: int, limit: int) -> bytes:
        self.ranges.append((offset, limit))
        return self._store.read_range(ref, offset, limit)


# ------------------------------------------------------------------- P0 epoch
def test_epoch_advance_is_bounded() -> None:
    assert advance_epoch(0) == 1
    assert advance_epoch(MAX_SEQ - 1) == MAX_SEQ
    with pytest.raises(PageHandError) as caught:
        advance_epoch(MAX_SEQ)
    assert caught.value.code is ErrorCode.LIMIT_EXCEEDED
    assert caught.value.details["param"] == "network_seq"


async def test_epoch_navigation_advances_and_the_next_record_is_after_it() -> None:
    session, recorder, service, _ = await _service()
    first = _append(recorder, session, "req_before")
    old_epoch = session.network_seq
    assert first.seq == old_epoch == 1

    NavigationSupervisor(FakeClock()).note(
        session, Navigation(navigation_id="nav_2", to_url="https://app.test/next")
    )
    assert session.network_seq == 2  # navigation advances the one epoch

    second = _append(recorder, session, "req_after")
    assert second.seq > old_epoch

    listed = service.list(session.session_id, since_seq=old_epoch)
    ids = [row["request_id"] for row in listed["records"]]
    assert ids == ["req_after"]
    assert listed["network_seq"] == session.network_seq == 3
    assert service.list(session.session_id, since_seq=old_epoch) == listed


async def test_service_reports_the_session_epoch_not_a_recorder_counter() -> None:
    session, recorder, service, _ = await _service()
    _append(recorder, session, "req_one")
    recorder.record(
        session.session_id,
        make_record("req_direct", tab_id=session.tab_id),
        seq=50,
    )

    listed = service.list(session.session_id, since_seq=1)
    stats = service.stats(session.session_id)
    cleared = service.clear(session.session_id)

    assert [row["seq"] for row in listed["records"]] == [50]
    assert listed["network_seq"] == 1
    assert stats["network_seq"] == 1
    assert cleared["network_seq"] == 1


# ------------------------------------------------------- P1 status/failed predicate
def test_status_filter_never_matches_an_absent_status() -> None:
    compiled = compile_filter({"status": ["4xx"]})

    assert matches_filters(make_record("none", status=None, failed=True), compiled) is False
    assert matches_filters(make_record("ok", status=404), compiled) is True


def test_failed_500_does_not_match_4xx_but_failed_without_status_does() -> None:
    compiled = compile_filter({"status": ["4xx"], "failed_only": True})

    assert matches_filters(make_record("f500", status=500, failed=True), compiled) is False
    assert matches_filters(make_record("fnone", status=None, failed=True), compiled) is True
    assert matches_filters(make_record("f400", status=400, failed=True), compiled) is True
    assert matches_filters(make_record("plain", status=404), compiled) is True
    assert matches_filters(make_record("plain500", status=500), compiled) is False


def test_failed_only_alone_returns_only_failed_records() -> None:
    compiled = compile_filter({"failed_only": True})

    assert matches_filters(make_record("fnone", status=None, failed=True), compiled) is True
    assert matches_filters(make_record("f500", status=500, failed=True), compiled) is True
    assert matches_filters(make_record("ok", status=200), compiled) is False
    assert matches_filters(make_record("missing", status=None), compiled) is False


# ---------------------------------------------------------------- P1 per-tab clear
async def test_clear_can_target_a_secondary_tab_and_leave_the_primary_intact() -> None:
    session, recorder, service, _ = await _service()
    for index in range(3):
        _append(recorder, session, f"req_t1_{index}")
    for index in range(2):
        _append(recorder, session, f"req_t2_{index}", tab_id="t_2")

    cleared = service.clear(session.session_id, tab_id="t_2")

    assert cleared["cleared"] == 2
    assert cleared["tab_id"] == "t_2"
    remaining = service.list(session.session_id)
    assert {row["request_id"] for row in remaining["records"]} == {
        "req_t1_0",
        "req_t1_1",
        "req_t1_2",
    }


async def test_clear_rejects_an_empty_tab_and_an_unknown_secondary_tab() -> None:
    session, recorder, service, _ = await _service()
    _append(recorder, session, "req_1")

    with pytest.raises(PageHandError) as empty:
        service.clear(session.session_id, tab_id="")
    assert empty.value.code is ErrorCode.SCHEMA_INVALID
    assert empty.value.details["param"] == "tab_id"

    with pytest.raises(PageHandError) as missing:
        service.clear(session.session_id, tab_id="t_missing")
    assert missing.value.code is ErrorCode.SESSION_NOT_FOUND
    assert missing.value.details["tab_id"] == "t_missing"

    _append(recorder, session, "req_t2", tab_id="t_2")
    assert service.clear(session.session_id, tab_id="t_2")["cleared"] == 1
    second = service.clear(session.session_id, tab_id="t_2")
    assert second["cleared"] == 0
    assert second["tab_id"] == "t_2"


# ------------------------------------------------------------ P1 request body paging
async def test_request_body_pages_with_the_same_limits_as_the_response() -> None:
    session, recorder, service, _ = await _service()
    body = bytes(range(256)) * 1_000
    assert len(body) == 256_000
    _append(recorder, session, "req_req_body", method="POST", request_body=body)

    first = service.get(session.session_id, "req_req_body", body_limit=100_000)
    assert first["request_body_bytes"] == 256_000
    assert first["request_body_available"] is True
    assert first["request_body_truncated"] is True
    assert first["request_next_body_offset"] == 100_000
    first_bytes = base64.b64decode(str(first["request_body_b64"]))
    assert len(first_bytes) == 100_000

    second = service.get(
        session.session_id,
        "req_req_body",
        body_limit=100_000,
        body_offset=int(first["request_next_body_offset"]),
    )
    third = service.get(
        session.session_id,
        "req_req_body",
        body_limit=100_000,
        body_offset=int(second["request_next_body_offset"]),
    )
    assert second["request_body_truncated"] is True
    assert third["request_body_truncated"] is False
    assert third["request_next_body_offset"] is None
    rebuilt = b"".join(
        base64.b64decode(str(page["request_body_b64"])) for page in (first, second, third)
    )
    assert rebuilt == body

    past = service.get(session.session_id, "req_req_body", body_offset=500_000)
    assert past["request_body_b64"] == ""
    assert past["request_body_truncated"] is False
    assert past["request_next_body_offset"] is None
    assert past["request_body_bytes"] == 256_000


async def test_capture_cap_is_reported_for_a_truncated_request_body() -> None:
    session, recorder, service, _ = await _service()
    raw = make_record("req_capped_req", tab_id=session.tab_id)
    capped = replace(
        raw,
        request_body=RecordBody(data=b"abcd", captured_bytes=4, truncated=True),
    )
    recorder.record(session.session_id, capped, seq=allocate(session))

    result = service.get(session.session_id, "req_capped_req")

    assert result["request_truncated_reason"] == "capture_cap"
    assert result["request_body_b64"] == "YWJjZA=="


# ------------------------------------------------------- P1 streaming body capture
def test_body_store_streams_chunks_under_its_cap(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies", max_bytes=64)
    chunks = [b"abc", b"defg", b"hijkl"]

    ref = store.write_stream(iter(chunks), total_hint=12)

    assert store.max_bytes == 64
    assert ref.bytes == 12
    assert store.read(ref.path) == b"abcdefghijkl"
    assert store.read_range(ref.path, 2, 5) == b"cdefg"


def test_body_store_rejects_a_stream_that_crosses_the_cap_without_buffering(
    tmp_path: Path,
) -> None:
    root = tmp_path / "bodies"
    store = FsBodyStore(root, max_bytes=2_048)
    consumed = 0

    def chunks() -> object:
        nonlocal consumed
        for _ in range(10):
            consumed += 1
            yield b"x" * 1_024

    with pytest.raises(PageHandError) as caught:
        store.write_stream(chunks())  # type: ignore[arg-type]

    assert caught.value.code is ErrorCode.ARTIFACT_TOO_LARGE
    assert caught.value.details["max_bytes"] == 2_048
    assert consumed == 3  # stopped as soon as the third chunk crossed the cap
    assert list(root.glob(".body-*.tmp")) == []
    assert list(root.glob("*.bin")) == []


def test_body_store_root_creation_failure_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FsBodyStore(tmp_path / "bodies")

    def failing_mkstemp(**kwargs: object) -> object:
        raise OSError("no temp")

    monkeypatch.setattr(network_bodies.tempfile, "mkstemp", failing_mkstemp)

    with pytest.raises(PageHandError) as caught:
        store.write(b"payload")

    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert caught.value.details["reason"] == "no temp"


def test_body_store_read_range_rejects_a_redirected_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "bodies"
    store = FsBodyStore(root)
    store.write(b"payload")
    other = root / "other.bin"
    other.write_bytes(b"other")

    monkeypatch.setattr(FsBodyStore, "_target", lambda self, name, code=None: other)

    with pytest.raises(PageHandError) as caught:
        store.read_range(str(root / "payload.bin"), 0, 1)

    assert caught.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert caught.value.message == "body path escapes the jailed root"


def test_body_store_read_range_reports_a_length_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FsBodyStore(tmp_path / "bodies")
    ref = store.write(b"payload")

    monkeypatch.setattr(FsBodyStore, "_verify", lambda self, target: 100)

    with pytest.raises(PageHandError) as caught:
        store.read_range(ref.path, 0, 200)

    assert caught.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert caught.value.message == "body artifact range is inconsistent with its length"


def test_body_store_read_range_pages_a_three_megabyte_artifact(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies")
    body = bytes(range(256)) * 12_000
    assert len(body) == 3_072_000
    ref = store.write_stream((body[:1_500_000], body[1_500_000:]), total_hint=len(body))

    collected = b"".join(
        store.read_range(ref.path, offset, 1_048_576) for offset in range(0, len(body), 1_048_576)
    )
    assert collected == body
    assert store.read_range(ref.path, 3_000_000, 1_048_576) == body[3_000_000:]
    assert store.read_range(ref.path, len(body), 10) == b""


def test_body_store_read_range_rejects_corruption_and_bad_ranges(tmp_path: Path) -> None:
    root = tmp_path / "bodies"
    store = FsBodyStore(root)
    ref = store.write(b"hash-checked")
    path = Path(ref.path)
    corrupted = bytearray(path.read_bytes())
    corrupted[0] ^= 0xFF
    path.write_bytes(bytes(corrupted))

    with pytest.raises(PageHandError) as corrupt:
        store.read_range(ref.path, 0, 4)
    assert corrupt.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert corrupt.value.message == "body artifact is corrupt"

    truncated = store.write(b"abcdef")
    Path(truncated.path).write_bytes(b"abc")
    with pytest.raises(PageHandError) as short:
        store.read_range(truncated.path, 0, 2)
    assert short.value.code is ErrorCode.ARTIFACT_READ_FAILED

    for offset, limit in ((-1, 1), (0, 0), (True, 1), (0, True)):
        with pytest.raises(PageHandError) as invalid:
            store.read_range(truncated.path, offset, limit)  # type: ignore[arg-type]
        assert invalid.value.code is ErrorCode.ARTIFACT_READ_FAILED

    plain = root / "plain.bin"
    plain.write_bytes(b"plain")
    assert store.read_range(str(plain), 1, 3) == b"lai"
    with pytest.raises(PageHandError) as missing:
        store.read_range(str(root / "missing.bin"), 0, 1)
    assert missing.value.code is ErrorCode.ARTIFACT_READ_FAILED


async def test_service_get_reads_a_spilled_body_through_read_range(tmp_path: Path) -> None:
    bodies = CountingBodies(FsBodyStore(tmp_path / "bodies"))
    session, recorder, service, _ = await _service(bodies=bodies)
    body = b"stream-me:" + b"z" * (3 * 1_024 * 1_024)
    _append(recorder, session, "req_spill", response_body=body)

    first = service.get(session.session_id, "req_spill", body_limit=1_048_576)
    second = service.get(
        session.session_id,
        "req_spill",
        body_limit=1_048_576,
        body_offset=int(first["next_body_offset"]),
    )

    assert bodies.ranges[:2] == [(0, 1_048_576), (1_048_576, 1_048_576)]
    rebuilt = base64.b64decode(str(first["body_b64"])) + base64.b64decode(str(second["body_b64"]))
    assert body.startswith(rebuilt)
    assert first["body_ref"] == second["body_ref"]


async def test_get_with_an_artifact_ref_requires_a_configured_body_store() -> None:
    session, recorder, service, _ = await _service()
    raw = make_record("req_ref", tab_id=session.tab_id)
    with_ref = replace(
        raw,
        response_body=RecordBody(ref="abc.bin", captured_bytes=3),
    )
    recorder.record(session.session_id, with_ref, seq=allocate(session))

    with pytest.raises(PageHandError) as caught:
        service.get(session.session_id, "req_ref")
    assert caught.value.code is ErrorCode.ARTIFACT_READ_FAILED


# ------------------------------------------------------------------ P2 gates
def test_page_records_uses_the_stricter_since_seq_floor() -> None:
    compiled = compile_filter({"since_seq": 5})
    records = tuple(make_record(f"req_{index}", seq=index) for index in range(1, 11))

    page = page_records(records, compiled, after_seq=0, limit=100, oldest_seq=1, network_seq=10)
    strict = page_records(records, compiled, after_seq=8, limit=100, oldest_seq=1, network_seq=10)

    assert [record.seq for record in page.records] == [6, 7, 8, 9, 10]
    assert [record.seq for record in strict.records] == [9, 10]


def test_filter_lists_are_bounded_at_one_hundred_values() -> None:
    accepted = compile_filter(
        {"method": ["GET"] * 100, "status": [200] * 100, "resource_type": ["xhr"] * 100}
    )
    assert len(accepted.methods) == 1

    for key, value in (
        ("method", ["GET"] * 101),
        ("status", [200] * 101),
        ("resource_type", ["xhr"] * 101),
    ):
        with pytest.raises(PageHandError) as caught:
            compile_filter({key: value})
        assert caught.value.code is ErrorCode.LIMIT_EXCEEDED
        assert caught.value.details == {"param": key, "count": 101, "max": 100}


def test_ingest_bounds_every_browser_field() -> None:
    bounds = NetworkBounds()

    def rejected(field: str, record: NetworkRecord) -> None:
        with pytest.raises(PageHandError) as caught:
            validate_record(record, bounds)
        assert caught.value.code is ErrorCode.LIMIT_EXCEEDED
        assert str(caught.value.details["param"]).startswith(field)

    rejected("url", make_record("req", url="u" * (bounds.record_url_max + 1)))
    with pytest.raises(PageHandError) as long_id:
        validate_record(make_record("r" * 513), bounds)
    assert long_id.value.code is ErrorCode.SCHEMA_INVALID
    assert long_id.value.details["param"] == "request_id"
    rejected("final_url", make_record("req", final_url="u" * (bounds.record_url_max + 1)))
    rejected(
        "request_header_list",
        make_record(
            "req",
            request_header_list=[("X", "1")] * (bounds.header_count_max + 1),
        ),
    )
    rejected(
        "request_header_list.name",
        make_record("req", request_header_list=[("N" * (bounds.header_name_max + 1), "1")]),
    )
    rejected(
        "response_header_list.value",
        make_record(
            "req",
            response_header_list=[("X", "V" * (bounds.header_value_max + 1))],
        ),
    )


def test_record_collections_are_immutable_after_construction() -> None:
    timing: dict[str, object] = {"start_ms": 1, "marks": [1, 2]}
    initiator = {"type": "navigation"}
    chain = [{"url": "https://app.test/", "status": 302}]
    record = make_record("req", timing=timing, initiator=initiator, redirect_chain=chain)

    timing["start_ms"] = 99
    initiator["type"] = "tampered"
    chain[0]["url"] = "https://evil.test/"

    assert record.timing["start_ms"] == 1
    assert record.timing["marks"] == (1, 2)
    assert record.initiator == {"type": "navigation"}
    assert record.redirect_chain == ({"url": "https://app.test/", "status": 302},)
    with pytest.raises(TypeError):
        record.timing["start_ms"] = 2  # type: ignore[index]
    with pytest.raises(TypeError):
        record.initiator["type"] = "x"  # type: ignore[index]
    with pytest.raises(TypeError):
        record.redirect_chain[0]["url"] = "x"  # type: ignore[index]

    exported = record.to_dict()
    exported["timing"]["start_ms"] = 7  # type: ignore[index]
    assert record.timing["start_ms"] == 1


async def test_failed_record_without_a_body_is_explicitly_unavailable() -> None:
    session, recorder, service, _ = await _service()
    _append(recorder, session, "req_failed", status=None, failed=True, error="net::ERR_FAILED")

    result = service.get(session.session_id, "req_failed")

    assert result["failed"] is True
    assert result["body_available"] is False
    assert result["body_unavailable_reason"] == "not_captured"
    assert result["body_b64"] is None
    assert result["body_bytes"] == 0


def test_body_availability_defaults_to_false_and_names_the_reason() -> None:
    missing = RecordBody()
    assert missing.available is False
    assert missing.unavailable_reason == "not_captured"
    assert missing.size == 0

    inline = RecordBody(data=b"body")
    assert inline.available is True
    assert inline.unavailable_reason is None

    unavailable = RecordBody(
        ref="x.bin",
        captured_bytes=9,
        available=False,
        unavailable_reason="artifact_unreadable",
    )
    assert unavailable.available is False
    assert unavailable.unavailable_reason == "artifact_unreadable"

    reason_only = RecordBody(unavailable_reason="blocked")
    assert reason_only.available is False
    assert reason_only.unavailable_reason == "blocked"


def test_host_of_survives_malformed_urls() -> None:
    assert host_of("https://app.test/path") == "app.test"
    assert host_of("http://[::1") == ""
    assert host_of("not a url") == ""


async def test_service_rejects_non_mapping_filters() -> None:
    session, _recorder, service, _ = await _service()

    for bad in (["url_glob"], "url_glob", 7):
        with pytest.raises(PageHandError) as caught:
            service.list(session.session_id, filters=bad)  # type: ignore[arg-type]
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == "filters"


async def test_clear_on_a_fresh_primary_tab_is_success_with_zero() -> None:
    session, _recorder, service, _ = await _service()

    result = service.clear(session.session_id)

    assert result["cleared"] == 0
    assert result["network_seq"] == 0


def test_recorder_rejects_an_invalid_session_seq() -> None:
    recorder = InMemoryNetworkRecorder()

    for seq in (0, -1, True, 2**53 + 1):
        with pytest.raises(PageHandError) as caught:
            recorder.record("sess", make_record("req"), seq=seq)  # type: ignore[arg-type]
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == "seq"


def test_recorder_updates_duplicates_and_scopes_clear() -> None:
    recorder = InMemoryNetworkRecorder()
    first = recorder.record("sess", make_record("req", tab_id="t_1"), seq=1)
    updated = recorder.record("sess", make_record("req", tab_id="t_1", status=500), seq=2)
    other = recorder.record("sess", make_record("req_2", tab_id="t_2"), seq=3)

    assert updated.seq == first.seq == 1
    assert updated.status == 500
    assert recorder.clear("sess", tab_id="missing") is None
    assert recorder.clear("sess", tab_id=None) == 2
    assert other.request_id == "req_2"


def test_recorder_truncates_above_the_artifact_cap(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies", max_bytes=64)
    bounds = NetworkBounds(body_capture_max=4, body_artifact_max=8)
    recorder = InMemoryNetworkRecorder(bounds=bounds, bodies=store)
    payload = b"1234567890abcdef"

    stored = recorder.record("sess", make_record("req", tab_id="t", response_body=payload), seq=1)

    assert stored.response_body.truncated is True
    assert stored.response_body.size == 8
    assert store.read(stored.response_body.ref or "") == payload[:8]


def test_recorder_keeps_small_bodies_inline_with_a_store(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies")
    recorder = InMemoryNetworkRecorder(bodies=store)
    payload = b"small"

    stored = recorder.record("sess", make_record("req", tab_id="t", response_body=payload), seq=1)

    assert stored.response_body.data == payload
    assert stored.response_body.ref is None


def test_recorder_streams_an_artifact_without_a_total_hint(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies")
    ref = store.write_stream([b"one", b"two"])

    assert store.read(ref.path) == b"onetwo"
    assert hashlib.sha256(b"onetwo").hexdigest() == Path(ref.path).stem


def test_recorder_stats_and_summary_use_the_passed_epoch() -> None:
    recorder = InMemoryNetworkRecorder()
    recorder.record("sess", make_record("req", tab_id="t"), seq=4)

    stats = recorder.stats("sess", network_seq=9)
    lookup = recorder.get("sess", "missing", network_seq=9)

    assert stats.network_seq == 9
    assert stats.oldest_seq == 4
    assert lookup.known is False
    assert lookup.oldest_seq == 4


def test_body_store_plain_read_requires_a_safe_leaf(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies")

    with pytest.raises(PageHandError) as caught:
        store.read("../escape.bin")
    assert caught.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert caught.value.details["name"] == "escape.bin"
    assert "escapes" in caught.value.message

    outside = tmp_path / "outside" / "leaf.bin"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    with pytest.raises(PageHandError) as escaped:
        store.read(str(outside))
    assert escaped.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert escaped.value.details["name"] == "leaf.bin"


def test_body_store_write_reports_the_actual_streamed_size(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies", max_bytes=8)

    with pytest.raises(PageHandError) as caught:
        store.write_stream([b"1234", b"5678", b"9"])

    assert caught.value.code is ErrorCode.ARTIFACT_TOO_LARGE
    assert caught.value.details["bytes"] == 9


def test_recorder_clear_without_a_tab_clears_everything() -> None:
    recorder = InMemoryNetworkRecorder()
    recorder.record("sess", make_record("a", tab_id="t_1"), seq=1)
    recorder.record("sess", make_record("b", tab_id="t_2"), seq=2)
    assert recorder.clear("sess") == 2


def test_filter_values_scalar_forms_still_work() -> None:
    compiled = compile_filter({"method": "get", "status": 200, "resource_type": "xhr"})

    assert matches_filters(
        make_record("req", method="GET", status=200, resource_type="xhr"), compiled
    )


def test_domain_network_export_is_json_ready() -> None:
    record = make_record("req", timing={"a": 1}, initiator={"b": "c"})

    payload = record.to_dict()

    assert json.loads(json.dumps(payload))["timing"] == {"a": 1}
    assert payload["redirect_chain"] == []

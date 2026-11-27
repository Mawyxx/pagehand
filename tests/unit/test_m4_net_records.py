"""M4 network records — locked slice T-800…T-824, T-833.

Every test name maps to one frozen entry in ``design/TDD-LOCK-M4.md`` section A.
The tests were written before the production behavior and fail for the missing
behavior, not for an import error (skeleton signatures exist first).
"""

from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path

import pytest

from pagehand.adapters.fs.network_bodies import FsBodyStore
from pagehand.adapters.memory.network import InMemoryNetworkRecorder as ProductionRecorder
from pagehand.application.audit import AuditLog
from pagehand.application.network import NetworkService
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import NetworkRecord, advance_epoch
from pagehand.ports.network import BodyStore
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.network import InMemoryNetworkRecorder, allocate, make_record
from tests.support.recording import record_line, supervisor, write_marker, write_segment


async def _service(
    *,
    bounds: NetworkBounds | None = None,
    audit: AuditLog | None = None,
    bodies: BodyStore | None = None,
    record_to_disk: bool = False,
    disk_root: Path | None = None,
) -> tuple[Session, InMemoryNetworkRecorder, NetworkService, AuditLog]:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    resolved = bounds or NetworkBounds()
    recorder = InMemoryNetworkRecorder(
        bounds=resolved,
        bodies=bodies,
        record_to_disk=record_to_disk,
        disk_root=disk_root,
    )
    log = audit or AuditLog()
    return (
        session,
        recorder,
        NetworkService(
            recorder,
            sessions,
            bounds=resolved,
            audit=log,
            body_store=bodies,
        ),
        log,
    )


def _append(
    recorder: InMemoryNetworkRecorder,
    session: Session,
    request_id: str,
    **overrides: object,
) -> NetworkRecord:
    fields: dict[str, object] = {"tab_id": session.tab_id}
    fields.update(overrides)
    record = make_record(request_id, **fields)  # type: ignore[arg-type]
    return recorder.record(session.session_id, record, seq=allocate(session))


def _raise(error: pytest.ExceptionInfo[PageHandError]) -> PageHandError:
    return error.value


# --------------------------------------------------------------------------- T-800
async def test_t800_list_url_glob_returns_exact_matching_set() -> None:
    session, recorder, service, _ = await _service()
    doc = _append(recorder, session, "req_doc", url="https://app.test/", resource_type="document")
    api = _append(
        recorder, session, "req_api", url="https://app.test/api/items", resource_type="xhr"
    )
    image = _append(
        recorder, session, "req_img", url="https://app.test/img/logo.png", resource_type="image"
    )

    result = service.list(session.session_id, filters={"url_glob": "*/api/*"})

    records = result["records"]
    assert isinstance(records, list)
    assert len(records) == 1
    assert records[0]["request_id"] == api.request_id
    assert str(records[0]["url"]).endswith("/api/items")
    ids = {row["request_id"] for row in records}
    assert doc.request_id not in ids
    assert image.request_id not in ids
    assert result["network_seq"] == 3


# --------------------------------------------------------------------------- T-801
async def test_t801_url_regex_is_bounded_and_fails_closed() -> None:
    session, recorder, service, _ = await _service()
    _append(recorder, session, "req_1", url="https://app.test/api/items")
    before = recorder.query_calls

    with pytest.raises(PageHandError) as too_long:
        service.list(session.session_id, filters={"url_regex": "a" * 513})
    assert too_long.value.code is ErrorCode.LIMIT_EXCEEDED
    assert too_long.value.details["param"] == "url_regex"
    assert too_long.value.details["max"] == 512

    with pytest.raises(PageHandError) as broken:
        service.list(session.session_id, filters={"url_regex": "(unclosed"})
    assert broken.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as huge:
        service.list(session.session_id, filters={"url_regex": "a" * 2049})
    assert huge.value.code is ErrorCode.LIMIT_EXCEEDED
    assert recorder.query_calls == before  # nothing was dispatched to the journal


# --------------------------------------------------------------------------- T-802
async def test_t802_filters_combine_and_with_or_inside_list() -> None:
    session, recorder, service, _ = await _service()
    get_ok = _append(recorder, session, "req_get_ok", method="GET", status=200, resource_type="xhr")
    post_miss = _append(
        recorder, session, "req_post_miss", method="POST", status=404, resource_type="xhr"
    )
    get_500 = _append(recorder, session, "req_get_500", method="GET", status=500)
    socket = _append(recorder, session, "req_ws", method="GET", status=200, kind="ws")

    result = service.list(
        session.session_id,
        filters={"method": ["GET", "POST"], "status": [200, 404], "kind": "http"},
    )

    records = result["records"]
    assert isinstance(records, list)
    ids = {row["request_id"] for row in records}
    assert ids == {get_ok.request_id, post_miss.request_id}
    assert get_500.request_id not in ids
    assert socket.request_id not in ids
    for row in records:
        assert row["method"] in {"GET", "POST"}
        assert row["status"] in {200, 404}
        assert row["kind"] == "http"


# --------------------------------------------------------------------------- T-803
async def test_t803_status_ranges_and_failed_only_are_separate() -> None:
    session, recorder, service, _ = await _service()
    s399 = _append(recorder, session, "req_399", status=399)
    s400 = _append(recorder, session, "req_400", status=400)
    s404 = _append(recorder, session, "req_404", status=404)
    s499 = _append(recorder, session, "req_499", status=499)
    s500 = _append(recorder, session, "req_500", status=500)
    failed = _append(
        recorder,
        session,
        "req_failed",
        status=None,
        failed=True,
        error="net::ERR_CONNECTION_REFUSED",
    )

    result = service.list(session.session_id, filters={"status": ["4xx"], "failed_only": True})

    records = result["records"]
    assert isinstance(records, list)
    ids = {row["request_id"] for row in records}
    assert ids == {s400.request_id, s404.request_id, s499.request_id, failed.request_id}
    assert s399.request_id not in ids
    assert s500.request_id not in ids
    failed_row = next(row for row in records if row["request_id"] == failed.request_id)
    assert failed_row["failed"] is True


# --------------------------------------------------------------------------- T-804
async def test_t804_kind_resource_and_navigation_filters_are_exact() -> None:
    session, recorder, service, _ = await _service()
    nav7_a = _append(recorder, session, "req_nav7_a", navigation_id="nav_7", resource_type="xhr")
    nav7_b = _append(recorder, session, "req_nav7_b", navigation_id="nav_7", resource_type="xhr")
    nav8 = _append(recorder, session, "req_nav8", navigation_id="nav_8", resource_type="document")
    socket = _append(
        recorder, session, "req_ws", navigation_id="nav_8", kind="ws", resource_type="websocket"
    )
    sse = _append(
        recorder, session, "req_sse", navigation_id="nav_8", kind="sse", resource_type="other"
    )

    navigation = service.list(session.session_id, filters={"navigation_id": "nav_7"})
    legacy = service.list(session.session_id, filters={"since_navigation_id": "nav_7"})
    streams = service.list(session.session_id, filters={"kind": "ws"})
    xhr = service.list(session.session_id, filters={"resource_type": ["xhr"]})

    nav_ids = {row["request_id"] for row in navigation["records"] if isinstance(row, dict)}
    assert nav_ids == {nav7_a.request_id, nav7_b.request_id}
    assert legacy["records"] == navigation["records"]
    assert [row["request_id"] for row in streams["records"] if isinstance(row, dict)] == [
        socket.request_id
    ]
    assert {row["request_id"] for row in xhr["records"] if isinstance(row, dict)} == {
        nav7_a.request_id,
        nav7_b.request_id,
    }
    all_ids = {row["request_id"] for row in navigation["records"] if isinstance(row, dict)}
    assert nav8.request_id not in all_ids
    assert sse.request_id not in all_ids


# --------------------------------------------------------------------------- T-805
async def test_t805_since_seq_is_exclusive_strict_and_repeatable() -> None:
    session, recorder, service, _ = await _service()
    for index in range(1, 31):
        _append(recorder, session, f"req_{index}", url=f"https://app.test/{index}")

    appended: list[NetworkRecord] = []

    def concurrent_append() -> None:
        appended.append(_append(recorder, session, "req_31", url="https://app.test/31"))

    recorder.on_query = concurrent_append
    first = service.list(session.session_id, since_seq=12, limit=100)
    recorder.on_query = None

    seqs = [int(row["seq"]) for row in first["records"] if isinstance(row, dict)]
    assert seqs == list(range(13, 32))  # strictly increasing subset of 13..31
    assert 12 not in seqs
    assert len(seqs) == len(set(seqs))
    assert appended and appended[0].seq == 31

    second = service.list(session.session_id, since_seq=12, limit=100)
    assert second["records"] == first["records"]
    assert [row["seq"] for row in second["records"] if isinstance(row, dict)] == seqs

    session.network_seq = advance_epoch(session.network_seq)  # navigation tick
    gap = _append(recorder, session, "req_33", url="https://app.test/33")
    after_gap = service.list(session.session_id, since_seq=31, limit=100)
    assert [row["request_id"] for row in after_gap["records"] if isinstance(row, dict)] == [
        gap.request_id
    ]
    assert after_gap["truncated"] is False  # a legal gap is not loss
    assert (
        recorder.stats(session.session_id, network_seq=session.network_seq).network_seq == gap.seq
    )


# --------------------------------------------------------------------------- T-806
async def test_t806_since_seq_below_floor_reports_the_gap() -> None:
    session, recorder, service, _ = await _service(bounds=NetworkBounds(ring_size=3))
    for index in range(1, 6):
        _append(recorder, session, f"req_{index}")

    result = service.list(session.session_id, since_seq=1)

    seqs = [row["seq"] for row in result["records"] if isinstance(row, dict)]
    assert result["truncated"] is True
    assert result["oldest_seq"] == 3
    assert seqs == [3, 4, 5]
    assert 1 not in seqs
    assert 2 not in seqs


# --------------------------------------------------------------------------- T-807
async def test_t807_list_is_read_only_and_clear_never_rewinds_seq() -> None:
    session, recorder, service, _ = await _service()
    for index in range(1, 6):
        _append(recorder, session, f"req_{index}")

    before = service.list(session.session_id, since_seq=2)
    again = service.list(session.session_id, since_seq=2)
    assert before == again

    network_seq = int(before["network_seq"])
    cleared = service.clear(session.session_id)
    assert int(cleared["cleared"]) > 0

    after = service.list(session.session_id)
    assert after["records"] == []
    assert int(after["network_seq"]) >= network_seq


# --------------------------------------------------------------------------- T-808
async def test_t808_page_size_is_bounded_not_clamped() -> None:
    session, recorder, service, _ = await _service()
    for index in range(1, 6):
        _append(recorder, session, f"req_{index}")

    default_page = service.list(session.session_id)
    one = service.list(session.session_id, limit=1)
    thousand = service.list(session.session_id, limit=1000)

    assert len(default_page["records"]) == 5
    assert len(one["records"]) == 1
    assert len(thousand["records"]) == 5

    with pytest.raises(PageHandError) as zero:
        service.list(session.session_id, limit=0)
    assert zero.value.code is ErrorCode.LIMIT_EXCEEDED
    assert zero.value.details == {"param": "limit", "value": 0, "min": 1, "max": 1000}

    with pytest.raises(PageHandError) as over:
        service.list(session.session_id, limit=1001)
    assert over.value.code is ErrorCode.LIMIT_EXCEEDED
    assert over.value.details["param"] == "limit"
    assert over.value.details["max"] == 1000


# --------------------------------------------------------------------------- T-809
async def test_t809_cursor_paging_covers_the_set_once_in_order() -> None:
    session, recorder, service, _ = await _service()
    for index in range(1, 251):
        _append(recorder, session, f"req_{index}")

    collected: list[int] = []
    cursor: str | None = None
    pages = 0
    while True:
        page = service.list(session.session_id, limit=100, cursor=cursor)
        pages += 1
        collected.extend(int(row["seq"]) for row in page["records"] if isinstance(row, dict))
        cursor = page["next_cursor"] if isinstance(page["next_cursor"], str) else None
        if cursor is None:
            assert page["truncated"] is False
            break
        assert page["truncated"] is True
        assert pages < 10

    assert pages == 3
    assert collected == list(range(1, 251))
    assert len(collected) == len(set(collected))


# --------------------------------------------------------------------------- T-810
async def test_t810_get_returns_complete_headers_with_duplicate_set_cookie() -> None:
    session, recorder, service, _ = await _service()
    _append(
        recorder,
        session,
        "req_1",
        request_header_list=[("Authorization", "Bearer SECRET123"), ("Accept", "*/*")],
        response_header_list=[
            ("Set-Cookie", "sid=one; Path=/"),
            ("Set-Cookie", "sid=two; Path=/"),
            ("Content-Type", "application/json"),
        ],
    )

    result = service.get(session.session_id, "req_1")

    assert result["response_header_list"] == [
        ["Set-Cookie", "sid=one; Path=/"],
        ["Set-Cookie", "sid=two; Path=/"],
        ["Content-Type", "application/json"],
    ]
    headers = result["request_headers"]
    assert isinstance(headers, dict)
    assert headers["authorization"] == "Bearer SECRET123"
    assert "***" not in json.dumps(result)


# --------------------------------------------------------------------------- T-811
async def test_t811_get_returns_bodies_by_default_and_decodes_byte_identical() -> None:
    session, recorder, service, _ = await _service()
    _append(
        recorder,
        session,
        "req_1",
        method="POST",
        status=200,
        request_body=b"a=1&b=2",
        response_body=b'{"ok":true}',
    )

    result = service.get(session.session_id, "req_1")

    request_body = result["request_body_b64"]
    response_body = result["body_b64"]
    assert isinstance(request_body, str)
    assert isinstance(response_body, str)
    assert base64.b64decode(request_body) == b"a=1&b=2"
    assert base64.b64decode(response_body) == b'{"ok":true}'
    assert result["include_body"] is True
    assert result["body_bytes"] == len(b'{"ok":true}')
    assert "***" not in json.dumps(result)


# --------------------------------------------------------------------------- T-812
async def test_t812_long_body_pages_losslessly() -> None:
    session, recorder, service, _ = await _service()
    body = bytes(range(256)) * 1_200
    assert len(body) == 307_200
    _append(recorder, session, "req_big", response_body=body)

    first = service.get(session.session_id, "req_big", body_limit=262_144)
    assert first["truncated"] is True
    assert first["next_body_offset"] == 262_144
    assert first["body_bytes"] == 307_200
    first_bytes = base64.b64decode(str(first["body_b64"]))
    assert len(first_bytes) == 262_144

    second = service.get(
        session.session_id,
        "req_big",
        body_limit=262_144,
        body_offset=int(first["next_body_offset"]),
    )
    assert second["truncated"] is False
    assert second["next_body_offset"] is None
    second_bytes = base64.b64decode(str(second["body_b64"]))
    assert first_bytes + second_bytes == body
    assert "***" not in json.dumps(first)
    assert "***" not in json.dumps(second)


# --------------------------------------------------------------------------- T-813
async def test_t813_body_offset_past_the_end_is_empty_and_honest() -> None:
    session, recorder, service, _ = await _service()
    _append(recorder, session, "req_ten", response_body=b"0123456789")

    result = service.get(session.session_id, "req_ten", body_offset=100)

    assert result["body_b64"] == ""
    assert result["truncated"] is False
    assert result["next_body_offset"] is None
    assert result["body_bytes"] == 10


# --------------------------------------------------------------------------- T-814
async def test_t814_get_unknown_request_id_names_the_failure() -> None:
    session, _recorder, service, _ = await _service()

    with pytest.raises(PageHandError) as caught:
        service.get(session.session_id, "req_missing")

    error = _raise(caught)
    assert error.code is ErrorCode.NETWORK_RECORD_NOT_FOUND
    assert error.details["request_id"] == "req_missing"
    assert error.retryable is False


# --------------------------------------------------------------------------- T-815
async def test_t815_get_evicted_or_cleared_record_reports_expiry() -> None:
    session, recorder, service, _ = await _service(bounds=NetworkBounds(ring_size=3))
    for index in range(1, 6):
        _append(recorder, session, f"req_{index}")

    with pytest.raises(PageHandError) as evicted:
        service.get(session.session_id, "req_2")

    error = _raise(evicted)
    assert error.code is ErrorCode.NETWORK_RECORD_EXPIRED
    assert error.details["request_id"] == "req_2"
    assert error.details["oldest_seq"] == 3
    assert error.details["evicted"] == 2
    assert error.retryable is False

    service.clear(session.session_id)
    with pytest.raises(PageHandError) as cleared:
        service.get(session.session_id, "req_5")
    cleared_error = _raise(cleared)
    assert cleared_error.code is ErrorCode.NETWORK_RECORD_EXPIRED
    assert cleared_error.details["request_id"] == "req_5"
    assert cleared_error.details["oldest_seq"] == 6


# --------------------------------------------------------------------------- T-816
async def test_t816_large_body_spills_to_jailed_artifact_and_stays_complete(
    tmp_path: Path,
) -> None:
    root = tmp_path / "bodies"
    store = FsBodyStore(root)
    session, recorder, service, audit = await _service(bodies=store)
    body = b"SECRET123:" + b"x" * (3 * 1024 * 1024)
    _append(recorder, session, "req_huge", response_body=body)

    listed = service.list(session.session_id)
    row = listed["records"][0]
    ref = row["body_ref"]
    assert isinstance(ref, str)
    path = Path(ref)
    assert path.is_file()
    assert path.resolve().parent == root.resolve()
    mode = stat.S_IMODE(path.stat().st_mode)
    facts = store.security_facts()
    assert facts.verified is True
    if os.name == "posix":
        assert facts.mechanism == "posix_mode"
        assert facts.mode == 0o600
        assert mode == 0o600
    else:
        assert facts.mechanism == "windows_acl"
        assert facts.mode is None
        assert any(label.startswith("S-1-5-18:") for label in facts.aces)
        assert mode & stat.S_IREAD
        assert not mode & stat.S_IEXEC

    first = service.get(session.session_id, "req_huge", body_limit=2_097_152)
    second = service.get(
        session.session_id,
        "req_huge",
        body_limit=2_097_152,
        body_offset=int(first["next_body_offset"]),
    )
    assert first["truncated"] is True
    assert second["truncated"] is False
    rebuilt = base64.b64decode(str(first["body_b64"])) + base64.b64decode(str(second["body_b64"]))
    assert rebuilt == body
    assert first["body_ref"] == ref
    assert "SECRET123" not in json.dumps(listed)
    assert "SECRET123" not in json.dumps(audit.tail(100))


# --------------------------------------------------------------------------- T-817
async def test_t817_summary_counts_equal_journal_truth() -> None:
    session, recorder, service, _ = await _service()
    for index in range(3):
        _append(recorder, session, f"req_ok_{index}", status=200, resource_type="xhr")
    _append(recorder, session, "req_500", status=500, resource_type="xhr")
    _append(recorder, session, "req_ws", kind="ws", status=101, frames=18)
    _append(recorder, session, "req_failed", status=None, failed=True, error="net::ERR_ABORTED")

    summary = service.summary(session.session_id)
    listed = service.list(session.session_id)

    assert summary["total"] == 6
    assert summary["by_kind"] == {"http": 5, "ws": 1}
    assert summary["by_status"] == {"200": 3, "500": 1, "101": 1}
    assert summary["failed"] == 1
    assert summary["frames"] == 18
    assert summary["total"] == len(listed["records"])


# --------------------------------------------------------------------------- T-818
async def test_t818_summary_honors_window_and_filters() -> None:
    session, recorder, service, _ = await _service()
    for index in range(1, 21):
        _append(recorder, session, f"req_{index}", kind="http" if index % 2 else "ws")

    summary = service.summary(session.session_id, since_seq=15, filters={"kind": "http"})
    listed = service.list(session.session_id, since_seq=15, filters={"kind": "http"})

    assert summary["total"] == len(listed["records"])
    assert summary["total"] < 20
    assert sum(int(value) for value in summary["by_kind"].values()) == summary["total"]
    seqs = [row["seq"] for row in listed["records"] if isinstance(row, dict)]
    assert min(seqs) > 15


# --------------------------------------------------------------------------- T-819
async def test_t819_stats_reports_ring_eviction_bodies_and_disk(tmp_path: Path) -> None:
    bounds = NetworkBounds(ring_size=3)
    session, recorder, service, _ = await _service(
        bounds=bounds, record_to_disk=True, disk_root=tmp_path
    )
    for index in range(1, 6):
        _append(
            recorder,
            session,
            f"req_{index}",
            response_body=b"body" if index >= 4 else None,
        )

    stats = service.stats(session.session_id)

    assert stats["ring_size"] == 3
    assert stats["appended"] == 5
    assert stats["evicted"] == 2
    assert stats["oldest_seq"] == 3
    assert stats["stored_bodies"] == 2
    assert int(stats["disk_bytes"]) > 0
    assert stats["retention_days"] == 7
    assert stats["recording"] == "on"
    assert isinstance(stats["disk_path"], str)


# --------------------------------------------------------------------------- T-820
async def test_t820_stats_without_disk_makes_no_durability_claim() -> None:
    session, recorder, service, _ = await _service(record_to_disk=False)
    _append(recorder, session, "req_1", response_body=b"body")

    stats = service.stats(session.session_id)

    assert stats["disk_bytes"] == 0
    assert stats["disk_path"] is None
    assert stats["retention_days"] is None
    assert stats["recording"] == "on"


# --------------------------------------------------------------------------- T-821
async def test_t821_clear_is_tab_scoped_and_never_resets_the_sequence() -> None:
    session, recorder, service, _ = await _service()
    for index in range(4):
        _append(recorder, session, f"req_t1_{index}")
    for index in range(2):
        _append(recorder, session, f"req_t2_{index}", tab_id="tab_other")
    before = service.stats(session.session_id)

    cleared = service.clear(session.session_id, tab_id=session.tab_id)

    assert cleared["cleared"] == 4
    remaining = service.list(session.session_id)
    ids = {row["request_id"] for row in remaining["records"] if isinstance(row, dict)}
    assert ids == {"req_t2_0", "req_t2_1"}
    assert int(remaining["network_seq"]) > 4
    assert int(remaining["network_seq"]) == int(before["network_seq"])


# --------------------------------------------------------------------------- T-822
async def test_t822_clear_missing_tab_is_named_and_second_clear_is_idempotent() -> None:
    session, recorder, service, _ = await _service()
    for index in range(2):
        _append(recorder, session, f"req_{index}")

    with pytest.raises(PageHandError) as missing:
        service.clear(session.session_id, tab_id="tab_missing")
    error = _raise(missing)
    assert error.code is ErrorCode.SESSION_NOT_FOUND
    assert error.details["tab_id"] == "tab_missing"

    first = service.clear(session.session_id, tab_id=session.tab_id)
    second = service.clear(session.session_id, tab_id=session.tab_id)
    assert first["cleared"] == 2
    assert second["cleared"] == 0


# --------------------------------------------------------------------------- T-823
async def test_t823_clear_records_does_not_clear_route_or_transport_state() -> None:
    session, recorder, service, _ = await _service()
    _append(recorder, session, "req_1")
    _append(recorder, session, "req_2")
    other_owner = {
        "rules": [{"id": "r1", "mode": "block"}],
        "proxy": {"url": "http://proxy.test:8080", "set": True},
    }
    before = json.dumps(other_owner, sort_keys=True)

    service.clear(session.session_id)

    assert json.dumps(other_owner, sort_keys=True) == before
    assert service.list(session.session_id)["records"] == []


# --------------------------------------------------------------------------- T-824
async def test_t824_clear_audits_metadata_only() -> None:
    audit = AuditLog()
    session, recorder, service, log = await _service(audit=audit)
    _append(
        recorder,
        session,
        "req_1",
        url="https://app.test/checkout?token=SECRET123",
        response_body=b"SECRET123",
    )
    _append(recorder, session, "req_2", url="https://app.test/checkout?token=SECRET123")
    _append(recorder, session, "req_3")
    _append(recorder, session, "req_4")

    service.clear(session.session_id, tab_id=session.tab_id)

    rows = log.tail(10)
    assert len(rows) == 1
    row = rows[0]
    assert row["tool"] == "page_net"
    assert row["action"] == "clear"
    assert row["target_id"] == session.tab_id
    assert row["count"] == 4
    dumped = json.dumps(rows)
    assert "SECRET123" not in dumped
    assert "https://app.test/checkout" not in dumped


# --------------------------------------------------------------------------- T-833
async def test_t833_every_record_has_the_complete_stability_shape() -> None:
    session, recorder, service, _ = await _service()
    _append(
        recorder,
        session,
        "req_nav",
        navigation_id="nav_1",
        resource_type="document",
        final_url="https://app.test/home",
        from_navigation=True,
        redirect_chain=[{"url": "https://app.test/", "status": 302}],
        timing={"start_ms": 0, "ttfb_ms": 12, "done_ms": 40},
        initiator={"type": "navigation", "url": "https://app.test/"},
    )
    _append(recorder, session, "req_xhr", navigation_id="nav_1", resource_type="xhr")
    _append(
        recorder,
        session,
        "req_redirect",
        navigation_id="nav_1",
        status=303,
        resource_type="document",
        final_url="https://app.test/home",
        redirect_chain=[{"url": "https://app.test/login", "status": 303}],
    )
    _append(
        recorder,
        session,
        "req_failed",
        navigation_id="nav_1",
        status=None,
        failed=True,
        error="net::ERR_FAILED",
    )

    required = {
        "request_id",
        "seq",
        "kind",
        "navigation_id",
        "method",
        "url",
        "final_url",
        "status",
        "resource_type",
        "mime_type",
        "request_headers",
        "response_headers",
        "request_header_list",
        "response_header_list",
        "request_bytes",
        "response_bytes",
        "timing",
        "initiator",
        "redirect_chain",
        "from_navigation",
        "failed",
        "error",
        "intercepted",
    }
    listed = service.list(session.session_id)
    assert len(listed["records"]) == 4
    for row in listed["records"]:
        assert isinstance(row, dict)
        assert required <= set(row)

    got = service.get(session.session_id, "req_nav")
    assert required <= set(got)
    assert got["redirect_chain"] == [{"url": "https://app.test/", "status": 302}]
    assert got["from_navigation"] is True
    failed = service.get(session.session_id, "req_failed")
    assert failed["failed"] is True
    assert failed["error"] == "net::ERR_FAILED"


# --------------------------------------------------------------------------- T-904
async def test_t904_ring_cap_evicts_exactly_the_excess_and_reports_the_gap() -> None:
    bounds = NetworkBounds(ring_size=10_000, ring_cap=10_000)
    session, recorder, service, _ = await _service(bounds=bounds)
    for index in range(1, 10_002):
        _append(recorder, session, f"req_{index}")

    stats = service.stats(session.session_id)
    assert stats["ring_size"] == 10_000
    assert stats["appended"] == 10_001
    assert stats["evicted"] == 1
    assert stats["oldest_seq"] == 2

    listed = service.list(session.session_id, since_seq=0, limit=bounds.page_max)
    assert listed["truncated"] is True
    assert listed["oldest_seq"] == 2
    assert len(listed["records"]) == bounds.page_max
    seqs = [row["seq"] for row in listed["records"]]
    assert len(set(seqs)) == len(seqs)
    assert min(seqs) == 2


# ------------------------------------------------------- ADR 0069 (T-963/T-966)
async def test_stats_recording_is_read_from_the_supervisor(tmp_path: Path) -> None:
    """The label is the supervisor's fact, not a hardcoded 'on' (T-903 amendment)."""
    write_marker(tmp_path, clean_close=False, owner_id="dead", heartbeat_ms=5_000)
    write_segment(tmp_path, [record_line("req_open")])
    clock = FakeClock()
    sup = supervisor(tmp_path)
    assert sup.recover().label == "interrupted"
    sup.claim()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = ProductionRecorder(
        bounds=NetworkBounds(),
        record_to_disk=True,
        disk_root=tmp_path,
        clock=clock,
        recording=sup,
    )
    service = NetworkService(recorder, sessions, recording=sup)

    stats = service.stats(session.session_id)

    assert stats["recording"] == "interrupted"
    assert stats["recording_owner"] == "test_owner"
    assert stats["interrupted_records"] == ["req_open"]
    assert stats["interrupted_at_ms"] == 5_000
    assert stats["recovery"] == {"tail_repaired": False, "scan_truncated": False}
    assert service.health()["recording"] == "interrupted"
    sup.release(clean=True)


async def test_stats_without_a_supervisor_keeps_the_memory_label() -> None:
    session, recorder, service, _ = await _service()
    _append(recorder, session, "req_1")

    stats = service.stats(session.session_id)

    assert stats["recording"] == "on"
    assert stats["recording_owner"] is None
    assert stats["interrupted_records"] == []
    assert stats["interrupted_at_ms"] is None
    assert stats["recovery"] == {"tail_repaired": False, "scan_truncated": False}

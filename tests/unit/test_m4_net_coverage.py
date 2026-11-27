"""M4 network coverage closure — production branches outside the frozen lock.

The locked slice is ``test_m4_net_records.py`` (T-800…T-833). These tests add
negative/boundary coverage for the same production owners (``compile_filter``,
paging math, ``capture_policy``/``page_body``, ``FsBodyStore`` and
``NetworkService``); none of them re-implements filter or body logic locally.
"""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from pathlib import Path

import pytest

from pagehand.adapters.fs import network_bodies
from pagehand.adapters.fs.network_bodies import FsBodyStore
from pagehand.application.network import NetworkService
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import NetworkRecord, header_object
from pagehand.domain.network_body import RecordBody, capture_policy, page_body
from pagehand.domain.network_filter import compile_filter, matches_filters
from pagehand.domain.network_page import (
    NetworkCursor,
    check_body_limit,
    check_body_offset,
)
from pagehand.domain.secure_file import FileKind
from pagehand.ports.network import BodyStore
from pagehand.ports.secure_file import BackendFacts, FileSecurity
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.network import InMemoryNetworkRecorder, allocate, make_record


async def _stack(
    *,
    bounds: NetworkBounds | None = None,
    bodies: BodyStore | None = None,
) -> tuple[Session, InMemoryNetworkRecorder, NetworkService]:
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    resolved = bounds or NetworkBounds()
    recorder = InMemoryNetworkRecorder(bounds=resolved, bodies=bodies)
    return (
        session,
        recorder,
        NetworkService(recorder, sessions, bounds=resolved, body_store=bodies),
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


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


# --------------------------------------------------------------- filter: strings
def test_filter_rejects_empty_and_non_string_url_values() -> None:
    for key in ("url_glob", "url_regex"):
        with pytest.raises(PageHandError) as caught:
            compile_filter({key: ""})
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == key

        with pytest.raises(PageHandError) as typed:
            compile_filter({key: 42})
        assert typed.value.code is ErrorCode.SCHEMA_INVALID
        assert typed.value.details["param"] == key


def test_filter_accepts_scalar_collections_and_matches_records() -> None:
    compiled = compile_filter({"method": "post", "status": 503, "resource_type": "xhr"})

    matching = make_record("req_ok", method="POST", status=503, resource_type="xhr")
    wrong_method = make_record("req_method", method="GET", status=503, resource_type="xhr")
    wrong_status = make_record("req_status", method="POST", status=502, resource_type="xhr")
    wrong_resource = make_record("req_kind", method="POST", status=503, resource_type="fetch")

    assert matches_filters(matching, compiled) is True
    assert matches_filters(wrong_method, compiled) is False
    assert matches_filters(wrong_status, compiled) is False
    assert matches_filters(wrong_resource, compiled) is False


def test_filter_rejects_collections_that_are_not_lists() -> None:
    for key, value in (("method", {"GET": 1}), ("status", 1.5), ("resource_type", 7)):
        with pytest.raises(PageHandError) as caught:
            compile_filter({key: value})
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == key
        assert "list" in caught.value.message


def test_filter_rejects_malformed_method_tokens() -> None:
    for value in ("", "G3T", "GETS" * 5):
        with pytest.raises(PageHandError) as caught:
            compile_filter({"method": value})
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == "method"


def test_filter_rejects_bad_status_codes_and_ranges() -> None:
    for value in ([True], 99, 600, "6xx", "4x", ["abc"], 404.0):
        with pytest.raises(PageHandError) as caught:
            compile_filter({"status": value})
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == "status"


def test_filter_accepts_every_status_range_class() -> None:
    compiled = compile_filter({"status": ["1xx", "2xx", "3xx", "4xx", "5xx"]})

    def selected(code: int) -> bool:
        return matches_filters(make_record("req", status=code), compiled)

    assert selected(100) is True
    assert selected(299) is True
    assert selected(404) is True
    assert selected(599) is True


def test_filter_rejects_unknown_kind_and_resource_type() -> None:
    with pytest.raises(PageHandError) as kind:
        compile_filter({"kind": "grpc"})
    assert kind.value.code is ErrorCode.SCHEMA_INVALID
    assert kind.value.details["param"] == "kind"

    with pytest.raises(PageHandError) as resource:
        compile_filter({"resource_type": ["xhr", "beacon"]})
    assert resource.value.code is ErrorCode.SCHEMA_INVALID
    assert resource.value.details["param"] == "resource_type"


def test_filter_rejects_conflicting_navigation_ids() -> None:
    with pytest.raises(PageHandError) as caught:
        compile_filter({"navigation_id": "nav_1", "since_navigation_id": "nav_2"})

    assert caught.value.code is ErrorCode.SCHEMA_INVALID
    assert "disagree" in caught.value.message


def test_filter_rejects_invalid_sequence_window() -> None:
    for value in (True, -1, 2**53 + 1, "5"):
        with pytest.raises(PageHandError) as caught:
            compile_filter({"since_seq": value})
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == "since_seq"

    with pytest.raises(PageHandError) as inverted:
        compile_filter({"since_seq": 10, "until_seq": 5})
    assert inverted.value.code is ErrorCode.SCHEMA_INVALID
    assert "after" in inverted.value.message

    equal = compile_filter({"since_seq": 3, "until_seq": 3})
    assert equal.since_seq == 3
    assert equal.until_seq == 3


def test_filter_rejects_body_paging_in_list_and_unknown_keys() -> None:
    with pytest.raises(PageHandError) as body:
        compile_filter({"body_limit": 10})
    error = body.value
    assert error.code is ErrorCode.TOOL_ACTION_INVALID
    assert error.details["tool"] == "page_net"
    assert error.details["action"] == "list"
    assert error.details["param"] == "body_limit"
    assert "url_glob" in error.details["allowed"]

    with pytest.raises(PageHandError) as unknown:
        compile_filter({"status_code": 200})
    assert unknown.value.code is ErrorCode.SCHEMA_INVALID
    assert unknown.value.details["param"] == "status_code"


def test_filter_requires_boolean_failed_only() -> None:
    for value in ("true", 1, None):
        with pytest.raises(PageHandError) as caught:
            compile_filter({"failed_only": value})
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == "failed_only"


# ------------------------------------------------------------------- cursor math
def test_cursor_roundtrips_its_sequence() -> None:
    token = NetworkCursor(seq=42).encode()

    assert NetworkCursor.decode(token) == NetworkCursor(seq=42)
    assert json.loads(base64.urlsafe_b64decode(token)) == {"s": 42}


def test_cursor_decode_rejects_malformed_and_out_of_range_tokens() -> None:
    tokens: list[object] = [
        "",
        b"xx",
        "A" * 4_097,
        _b64(b"not json"),
        _b64(b'{"t":1}'),
        _b64(b'{"s":true}'),
        _b64(b'{"s":-1}'),
        _b64(b'{"s":"7"}'),
        _b64(b'{"s":9007199254740993}'),
        _b64(b"\xff\xfe"),
    ]
    for token in tokens:
        with pytest.raises(PageHandError) as caught:
            NetworkCursor.decode(token)  # type: ignore[arg-type]
        assert caught.value.code is ErrorCode.CURSOR_INVALID
        assert len(str(caught.value.details["cursor"])) <= 120


def test_page_and_body_limits_fail_closed() -> None:
    bounds = NetworkBounds()

    for limit in (0, bounds.body_cap + 1, True):
        with pytest.raises(PageHandError) as caught:
            check_body_limit(limit, bounds)
        assert caught.value.code is ErrorCode.LIMIT_EXCEEDED
        assert caught.value.details["param"] == "body_limit"
        assert caught.value.details["min"] == 1
        assert caught.value.details["max"] == bounds.body_cap

    for offset in (-1, bounds.body_artifact_max + 1):
        with pytest.raises(PageHandError) as caught:
            check_body_offset(offset, bounds)
        assert caught.value.code is ErrorCode.LIMIT_EXCEEDED
        assert caught.value.details["param"] == "body_offset"
        assert caught.value.details["min"] == 0
        assert caught.value.details["max"] == bounds.body_artifact_max


# ------------------------------------------------------------------- body policy
def test_capture_policy_selects_inline_artifact_and_truncated() -> None:
    assert capture_policy(10, capture_max=10, artifact_max=100) == "inline"
    assert capture_policy(11, capture_max=10, artifact_max=100) == "artifact"
    assert capture_policy(100, capture_max=10, artifact_max=100) == "artifact"
    assert capture_policy(101, capture_max=10, artifact_max=100) == "truncated"


def test_page_body_does_not_offer_a_cursor_past_a_truncated_capture() -> None:
    body = RecordBody(data=b"abcdef", truncated=True)

    page = page_body(body, limit=2, offset=0)

    assert page.body_b64 == "YWI="
    assert page.body_bytes == 6
    assert page.next_body_offset is None
    assert page.truncated is False


def test_page_body_reports_captured_bytes_without_inline_data() -> None:
    body = RecordBody(ref="abc.bin", captured_bytes=9)

    page = page_body(body, limit=4, offset=0)

    assert body.size == 9
    assert page.body_b64 == ""
    assert page.body_bytes == 9
    assert page.next_body_offset is None
    assert page.truncated is False
    assert RecordBody(data=b"abc", captured_bytes=99).size == 3


# ------------------------------------------------------------------- body store
def test_body_store_rejects_non_positive_capacity(tmp_path: Path) -> None:
    with pytest.raises(PageHandError) as caught:
        FsBodyStore(tmp_path / "bodies", max_bytes=0)
    assert caught.value.code is ErrorCode.CONFIG_INVALID


def test_body_store_rejects_bodies_over_its_cap(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies", max_bytes=4)

    with pytest.raises(PageHandError) as caught:
        store.write(b"12345")

    assert caught.value.code is ErrorCode.ARTIFACT_TOO_LARGE
    assert caught.value.details == {"bytes": 5, "max_bytes": 4}
    assert not (tmp_path / "bodies").exists()


def test_body_store_rejects_unsafe_leaf_names(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies")

    for name in ("", "bad name!"):
        with pytest.raises(PageHandError) as caught:
            store.read(name)
        assert caught.value.code is ErrorCode.ARTIFACT_READ_FAILED
        assert "safe leaf" in caught.value.message


def test_body_store_rejects_refs_outside_its_root(tmp_path: Path) -> None:
    store = FsBodyStore(tmp_path / "bodies")

    with pytest.raises(PageHandError) as parent:
        store.read("..")
    assert parent.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert parent.value.details["name"] == ".."

    outside = tmp_path / "outside" / "leaf.bin"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    with pytest.raises(PageHandError) as escaped:
        store.read(str(outside))
    assert escaped.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert escaped.value.details["name"] == "leaf.bin"


def test_body_store_read_missing_artifact_is_a_named_error(tmp_path: Path) -> None:
    root = tmp_path / "bodies"
    store = FsBodyStore(root)

    with pytest.raises(PageHandError) as caught:
        store.read(str(root.resolve() / "missing.bin"))

    assert caught.value.code is ErrorCode.ARTIFACT_READ_FAILED
    assert caught.value.message == "body artifact could not be read"
    assert str(caught.value.details["path"]).endswith("missing.bin")
    assert caught.value.details["reason"]


def test_body_store_write_failure_is_named_and_cleans_its_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "bodies"
    store = FsBodyStore(root)

    def failing_fsync(fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(network_bodies.os, "fsync", failing_fsync)

    with pytest.raises(PageHandError) as caught:
        store.write(b"payload")

    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert caught.value.message == "body artifact could not be written"
    assert caught.value.details["reason"] == "disk full"
    assert list(root.glob(".body-*.tmp")) == []


def test_body_store_replace_failure_is_named_and_keeps_no_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "bodies"
    store = FsBodyStore(root)

    def failing_replace(self: Path, target: Path) -> None:
        raise OSError("replace denied")

    monkeypatch.setattr(Path, "replace", failing_replace)

    with pytest.raises(PageHandError) as caught:
        store.write(b"payload")

    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert caught.value.details["reason"] == "replace denied"
    assert list(root.glob(".body-*.tmp")) == []
    assert list(root.glob("*.bin")) == []


def test_body_store_unverified_protection_is_named_and_leaves_no_target(
    tmp_path: Path,
) -> None:
    root = tmp_path / "bodies"

    class _Unverified:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, False, 0o644, (), "chmod denied")

    store = FsBodyStore(root, secure=_Unverified())

    with pytest.raises(PageHandError) as caught:
        store.write(b"payload")

    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert caught.value.details["reason"] == "chmod denied"
    assert store.security_facts().verified is False
    assert list(root.glob(".body-*.tmp")) == []
    assert list(root.glob("*.bin")) == []  # an unproven target is removed


# ---------------------------------------------------------------------- service
async def test_service_rejects_an_unknown_session() -> None:
    _session, _recorder, service = await _stack()

    with pytest.raises(PageHandError) as caught:
        service.list("sess_missing")

    assert caught.value.code is ErrorCode.SESSION_NOT_FOUND
    assert caught.value.details["session_id"] == "sess_missing"


async def test_service_rejects_invalid_request_ids() -> None:
    session, _recorder, service = await _stack()

    for value in ("", "x" * 513, 123):
        with pytest.raises(PageHandError) as caught:
            service.get(session.session_id, value)  # type: ignore[arg-type]
        assert caught.value.code is ErrorCode.SCHEMA_INVALID
        assert caught.value.details["param"] == "request_id"


async def test_service_include_body_must_be_boolean() -> None:
    session, recorder, service = await _stack()
    _append(recorder, session, "req_1", response_body=b"body")

    with pytest.raises(PageHandError) as caught:
        service.get(session.session_id, "req_1", include_body="yes")  # type: ignore[arg-type]

    assert caught.value.code is ErrorCode.SCHEMA_INVALID
    assert caught.value.details["param"] == "include_body"


async def test_service_get_without_body_omits_bytes_but_keeps_metadata() -> None:
    session, recorder, service = await _stack()
    _append(recorder, session, "req_1", request_body=b"a=1", response_body=b"body")

    result = service.get(session.session_id, "req_1", include_body=False)

    assert result["include_body"] is False
    assert result["body_b64"] is None
    assert result["request_body_b64"] is None
    assert result["truncated"] is False
    assert result["next_body_offset"] is None
    assert result["body_bytes"] == 4
    assert result["body_captured_bytes"] == 4


async def test_service_get_unavailable_body_reports_the_reason() -> None:
    session, recorder, service = await _stack()
    raw = make_record("req_gone", tab_id=session.tab_id)
    unavailable = replace(
        raw,
        response_body=RecordBody(
            ref="missing.bin",
            captured_bytes=99,
            available=False,
            unavailable_reason="artifact_unreadable",
        ),
    )
    recorder.record(session.session_id, unavailable, seq=allocate(session))

    result = service.get(session.session_id, "req_gone")

    assert result["body_available"] is False
    assert result["body_unavailable_reason"] == "artifact_unreadable"
    assert result["body_b64"] is None
    assert result["body_bytes"] == 99
    assert result["request_body_b64"] is None


async def test_service_get_marks_a_capture_cap_truncation() -> None:
    session, recorder, service = await _stack()
    raw = make_record("req_capped", tab_id=session.tab_id)
    capped = replace(
        raw,
        response_body=RecordBody(data=b"abcd", captured_bytes=4, truncated=True),
    )
    recorder.record(session.session_id, capped, seq=allocate(session))

    result = service.get(session.session_id, "req_capped")

    assert result["truncated_reason"] == "capture_cap"
    assert result["truncated"] is False
    assert base64.b64decode(str(result["body_b64"])) == b"abcd"


async def test_service_window_bounds_list_and_summary_alike() -> None:
    session, recorder, service = await _stack()
    for index in range(1, 6):
        _append(recorder, session, f"req_{index}", url=f"https://app.test/{index}")

    windowed = service.list(session.session_id, until_seq=3)
    summary = service.summary(session.session_id, until_seq=3)

    assert [row["seq"] for row in windowed["records"]] == [1, 2, 3]
    assert windowed["network_seq"] == 5
    assert summary["total"] == 3
    assert summary["by_host"] == {"app.test": 3}
    assert sum(summary["by_kind"].values()) == summary["total"]


async def test_service_clear_without_an_audit_log_is_still_scoped() -> None:
    session, recorder, service = await _stack()
    _append(recorder, session, "req_1")
    _append(recorder, session, "req_2", tab_id="tab_other")

    result = service.clear(session.session_id)

    assert result["cleared"] == 1
    assert result["network_seq"] == 2
    remaining = service.list(session.session_id)
    assert [row["request_id"] for row in remaining["records"]] == ["req_2"]


def test_header_object_joins_duplicates_and_lowercases_names() -> None:
    record = make_record(
        "req_headers",
        response_header_list=[
            ("Set-Cookie", "a=1"),
            ("set-cookie", "b=2"),
            ("Content-Type", "text/plain"),
        ],
    )

    assert header_object(record.response_header_list) == {
        "set-cookie": "a=1, b=2",
        "content-type": "text/plain",
    }
    assert record.response_headers == header_object(record.response_header_list)
    assert record.to_dict()["response_header_list"] == [
        ["Set-Cookie", "a=1"],
        ["set-cookie", "b=2"],
        ["Content-Type", "text/plain"],
    ]

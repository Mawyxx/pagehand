"""M4 network export — locked slice T-825…T-828, T-830/T-831, T-334, T-894.

Every test maps to one frozen entry in ``design/TDD-LOCK-M4.md`` section A, plus
the empty-journal, multi-page and spill-read edges the same contract implies.
The export reads the one recorder journal, writes through the path jail, and
never touches the network.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import stat
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from pagehand.adapters.fs.network_bodies import FsBodyStore
from pagehand.adapters.fs.network_export import FsNetworkExportSink
from pagehand.application.network_export import (
    DEFAULT_MAX_BYTES,
    MAX_BYTES_CAP,
    NetworkExport,
)
from pagehand.application.network_har import har_query, har_timings
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.network import InMemoryNetworkRecorder, allocate, make_record

EXPORT_ROOT = "export"


async def _setup(
    tmp_path: Path,
    *,
    bounds: NetworkBounds | None = None,
    bodies: FsBodyStore | None = None,
    root: Path | None = None,
) -> tuple[Session, InMemoryNetworkRecorder, NetworkExport, FsNetworkExportSink]:
    resolved = bounds or NetworkBounds()
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = InMemoryNetworkRecorder(bounds=resolved, bodies=bodies)
    sink = FsNetworkExportSink(root or tmp_path / EXPORT_ROOT)
    exporter = NetworkExport(recorder, sessions, sink=sink, bounds=resolved, body_store=bodies)
    return session, recorder, exporter, sink


def _append(
    recorder: InMemoryNetworkRecorder,
    session: Session,
    request_id: str,
    **overrides: object,
) -> object:
    fields: dict[str, object] = {"tab_id": session.tab_id}
    fields.update(overrides)
    record = make_record(request_id, **fields)  # type: ignore[arg-type]
    return recorder.record(session.session_id, record, seq=allocate(session))


def _mode_private(path: Path, sink: FsNetworkExportSink) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    facts = sink.security_facts()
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


def _socket_spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[object, ...]]:
    calls: list[tuple[object, ...]] = []

    def connect(self: socket.socket, address: object) -> None:
        calls.append(("connect", address))
        raise AssertionError("network export attempted an outbound socket")

    def create_connection(address: object, *args: object, **kwargs: object) -> None:
        calls.append(("create_connection", address))
        raise AssertionError("network export attempted an outbound socket")

    def getaddrinfo(host: object, *args: object, **kwargs: object) -> None:
        calls.append(("getaddrinfo", host))
        raise AssertionError("network export attempted DNS")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return calls


# --------------------------------------------------------------------------- T-825
async def test_t825_har_keeps_auth_and_duplicate_cookies_and_is_0600(tmp_path: Path) -> None:
    session, recorder, exporter, sink = await _setup(tmp_path)
    _append(
        recorder,
        session,
        "req_825",
        url="https://app.test/api/items?page=2&tag=a&tag=b",
        method="POST",
        request_header_list=[
            ("Authorization", "Bearer SECRET123"),
            ("Cookie", "sid=SECRET456; theme=dark"),
        ],
        response_header_list=[
            ("Set-Cookie", "sid=SECRET456; Path=/; HttpOnly"),
            ("Set-Cookie", "theme=dark; Path=/api; Secure"),
            ("Content-Type", "application/json"),
        ],
        request_body=b"a=1&b=2",
        response_body=b'{"ok":true}',
    )

    manifest = exporter.export(session.session_id, format="har")
    path = Path(str(manifest["path"]))
    raw = path.read_text(encoding="utf-8")

    assert "***" not in raw
    assert path.parent == (tmp_path / EXPORT_ROOT).resolve()
    har = json.loads(raw)
    assert har["log"]["version"] == "1.2"
    assert har["log"]["creator"]["name"] == "pagehand"
    entry = har["log"]["entries"][0]
    auth = [row for row in entry["request"]["headers"] if row["name"].lower() == "authorization"]
    assert auth == [{"name": "Authorization", "value": "Bearer SECRET123"}]
    cookies = [
        row["value"] for row in entry["response"]["headers"] if row["name"].lower() == "set-cookie"
    ]
    assert cookies == ["sid=SECRET456; Path=/; HttpOnly", "theme=dark; Path=/api; Secure"]
    assert [cookie["name"] for cookie in entry["response"]["cookies"]] == ["sid", "theme"]
    assert entry["response"]["cookies"][0]["httpOnly"] is True
    assert entry["response"]["cookies"][1]["secure"] is True
    assert entry["response"]["cookies"][1]["path"] == "/api"
    assert [cookie["name"] for cookie in entry["request"]["cookies"]] == ["sid", "theme"]
    assert [item["name"] for item in entry["request"]["queryString"]] == ["page", "tag", "tag"]
    assert base64.b64decode(entry["response"]["content"]["text"]) == b'{"ok":true}'
    assert entry["response"]["content"]["encoding"] == "base64"
    assert base64.b64decode(entry["request"]["postData"]["text"]) == b"a=1&b=2"
    _mode_private(path, sink)
    assert manifest["records"] == 1
    assert manifest["truncated"] is False
    security = manifest["security"]
    assert isinstance(security, dict)
    assert security["verified"] is True
    assert security["mechanism"] == sink.security_facts().mechanism
    if os.name == "posix":
        assert security["mechanism"] == "posix_mode"
        assert security["mode"] == "0600"
        assert "aces" not in security
    else:
        assert security["mechanism"] == "windows_acl"
        assert "mode" not in security
        assert any(str(label).startswith("S-1-5-18:") for label in security["aces"])


# --------------------------------------------------------------------------- T-826
async def test_t826_ndjson_honors_include_bodies_and_last_wins(tmp_path: Path) -> None:
    session, recorder, exporter, sink = await _setup(tmp_path)
    _append(recorder, session, "req_upd", status=None, response_body=None)
    _append(
        recorder,
        session,
        "req_upd",
        status=201,
        response_header_list=[("Content-Type", "text/plain")],
        response_body=b"final-body",
    )
    _append(recorder, session, "req_two", response_body=None)
    _append(recorder, session, "req_three", response_body=b"three")

    manifest = exporter.export(session.session_id, format="ndjson")
    path = Path(str(manifest["path"]))
    lines = path.read_text(encoding="utf-8").splitlines()

    assert len(lines) == 3
    rows = [json.loads(line) for line in lines]
    assert all("request_id" in row and "status" in row for row in rows)
    updated = next(row for row in rows if row["request_id"] == "req_upd")
    assert updated["status"] == 201
    assert base64.b64decode(updated["body_b64"]) == b"final-body"
    assert updated["response_header_list"] == [["Content-Type", "text/plain"]]
    assert manifest["records"] == 3
    _mode_private(path, sink)

    plain = exporter.export(session.session_id, format="ndjson", include_bodies=False)
    plain_rows = [
        json.loads(line) for line in Path(str(plain["path"])).read_text("utf-8").splitlines()
    ]
    assert [row["request_id"] for row in plain_rows] == ["req_upd", "req_two", "req_three"]
    assert all(
        "body_b64" not in row and "request_body_b64" not in row and "body_ref" not in row
        for row in plain_rows
    )
    assert plain["path"] != manifest["path"]

    explicit = exporter.export(session.session_id, format="ndjson", include_bodies=True)
    explicit_rows = [
        json.loads(line) for line in Path(str(explicit["path"])).read_text("utf-8").splitlines()
    ]
    assert all("request_id" in row and "request_headers" in row for row in explicit_rows)
    assert any(row.get("body_b64") for row in explicit_rows)


# --------------------------------------------------------------------------- T-827
async def test_t827_max_bytes_and_until_seq_truncate_at_complete_boundaries(
    tmp_path: Path,
) -> None:
    session, recorder, exporter, _ = await _setup(tmp_path)
    body = b"x" * 600_000
    for index in range(3):
        _append(recorder, session, f"req_{index}", response_body=body)

    manifest = exporter.export(session.session_id, format="ndjson", max_bytes=1_000_000)
    raw = Path(str(manifest["path"])).read_bytes()
    assert manifest["truncated"] is True
    assert 1 <= manifest["records"] < 3
    assert raw.endswith(b"\n")
    assert raw.count(b"\n") == manifest["records"]
    assert all(json.loads(line) for line in raw.splitlines())

    har_manifest = exporter.export(session.session_id, format="har", max_bytes=1_000_000)
    har = json.loads(Path(str(har_manifest["path"])).read_text("utf-8"))
    assert har_manifest["truncated"] is True
    assert len(har["log"]["entries"]) == har_manifest["records"]
    assert har_manifest["records"] < 3

    seqs = [
        json.loads(line)["seq"]
        for line in Path(str(manifest["path"])).read_text("utf-8").splitlines()
    ]
    full = exporter.export(session.session_id, format="ndjson", max_bytes=DEFAULT_MAX_BYTES)
    all_seqs = [
        json.loads(line)["seq"] for line in Path(str(full["path"])).read_text("utf-8").splitlines()
    ]
    bounded = exporter.export(
        session.session_id,
        format="ndjson",
        max_bytes=DEFAULT_MAX_BYTES,
        until_seq=all_seqs[1],
    )
    assert bounded["records"] == 2
    assert bounded["truncated"] is False
    assert bounded["until_seq"] == all_seqs[1]
    assert seqs == all_seqs[: len(seqs)]

    with pytest.raises(PageHandError) as raised:
        exporter.export(session.session_id, max_bytes=200 * 1024 * 1024)
    assert raised.value.code is ErrorCode.LIMIT_EXCEEDED
    assert raised.value.details["param"] == "max_bytes"
    assert raised.value.details["max"] == MAX_BYTES_CAP

    with pytest.raises(PageHandError) as tiny:
        exporter.export(session.session_id, format="har", max_bytes=10)
    assert tiny.value.code is ErrorCode.LIMIT_EXCEEDED
    assert tiny.value.details["param"] == "max_bytes"
    assert isinstance(tiny.value.details["min"], int)


async def test_t827_a_body_above_the_remaining_budget_is_marked_omitted(tmp_path: Path) -> None:
    session, recorder, exporter, _ = await _setup(tmp_path)
    _append(recorder, session, "req_big", response_body=b"q" * 20_000)

    manifest = exporter.export(session.session_id, format="ndjson", max_bytes=5_000)
    row = json.loads(Path(str(manifest["path"])).read_text("utf-8").splitlines()[0])

    assert row.get("body_b64") is None
    assert "body_b64" not in row
    assert row["body_omitted"] == "export_cap"
    assert manifest["truncated"] is True
    assert manifest["records"] == 1

    har_manifest = exporter.export(session.session_id, format="har", max_bytes=5_000)
    entry = json.loads(Path(str(har_manifest["path"])).read_text("utf-8"))["log"]["entries"][0]
    assert "text" not in entry["response"]["content"]
    assert "export max_bytes" in entry["response"]["content"]["_comment"]
    assert har_manifest["truncated"] is True


# --------------------------------------------------------------------------- T-828
async def test_t828_export_path_escape_is_rejected_before_any_write(tmp_path: Path) -> None:
    session, _, exporter, _ = await _setup(tmp_path)

    for candidate in ("../../evil.har", "C:\\evil.har", "/tmp/evil.har", "..", "a/b.har", ""):
        with pytest.raises(PageHandError) as raised:
            exporter.export(session.session_id, path=candidate)
        assert raised.value.code is ErrorCode.POLICY_BLOCKED
        assert raised.value.details == {"param": "path"}
        assert "evil" not in json.dumps(raised.value.details)

    assert not (tmp_path / "evil.har").exists()
    assert not (tmp_path.parent / "evil.har").exists()

    safe = exporter.export(session.session_id, path="evidence.har")
    resolved = Path(str(safe["path"]))
    assert resolved.parent == (tmp_path / EXPORT_ROOT).resolve()
    assert resolved.name == "evidence.har"


# ----------------------------------------------------------- T-334 / T-894
async def test_t334_har_is_complete_and_no_socket_is_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _socket_spy(monkeypatch)
    session, recorder, exporter, _ = await _setup(tmp_path)
    _append(
        recorder,
        session,
        "req_334",
        request_header_list=[("Authorization", "Bearer SECRET123")],
        response_header_list=[("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")],
        request_body=b"payload",
        response_body=b'{"ok":true}',
        timing={
            "start": 100,
            "domainLookupStart": 100,
            "domainLookupEnd": 120,
            "connectStart": 120,
            "connectEnd": 170,
            "secureConnectionStart": 140,
            "requestStart": 180,
            "responseStart": 250,
            "responseEnd": 300,
        },
    )

    manifest = exporter.export(session.session_id, format="har")
    har = json.loads(Path(str(manifest["path"])).read_text("utf-8"))
    entry = har["log"]["entries"][0]
    monkeypatch.undo()

    assert entry["request"]["headers"] == [{"name": "Authorization", "value": "Bearer SECRET123"}]
    assert [row["value"] for row in entry["response"]["headers"]] == ["a=1", "b=2"]
    assert entry["timings"] == {
        "blocked": 0,
        "dns": 20,
        "connect": 50,
        "ssl": 30,
        "send": 10,
        "wait": 70,
        "receive": 50,
    }
    assert entry["time"] == 200
    assert "serverIPAddress" not in entry
    assert manifest["records"] == 1
    assert calls == []


async def test_t894_export_is_local_only_and_has_no_upload_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _socket_spy(monkeypatch)
    session, recorder, exporter, _ = await _setup(tmp_path)
    _append(recorder, session, "req_894", response_body=b"local-only")

    manifest = exporter.export(session.session_id, format="ndjson")

    monkeypatch.undo()
    assert Path(str(manifest["path"])).is_file()
    assert manifest["local_only"] is True
    assert manifest["sensitive"] is True
    assert "upload_url" not in manifest
    assert calls == []


# --------------------------------------------------------------- empty journal
async def test_t830_empty_journal_is_a_valid_empty_export(tmp_path: Path) -> None:
    session, _, exporter, _ = await _setup(tmp_path)

    plain = exporter.export(session.session_id, format="ndjson")
    path = Path(str(plain["path"]))
    assert path.is_file()
    assert path.read_bytes() == b""
    assert plain["bytes"] == 0
    assert plain["records"] == 0
    assert plain["truncated"] is False

    har_manifest = exporter.export(session.session_id, format="har")
    har = json.loads(Path(str(har_manifest["path"])).read_text("utf-8"))
    assert har["log"]["version"] == "1.2"
    assert har["log"]["entries"] == []
    assert har_manifest["records"] == 0
    assert har_manifest["truncated"] is False


# ------------------------------------------------------------ uniqueness/hashing
async def test_two_exports_never_overwrite_and_hash_identically(tmp_path: Path) -> None:
    session, recorder, exporter, _ = await _setup(tmp_path)
    _append(recorder, session, "req_831", response_body=b"same")

    first = exporter.export(session.session_id, format="ndjson")
    second = exporter.export(session.session_id, format="ndjson")

    assert first["path"] != second["path"]
    assert first["sha256"] == second["sha256"]
    for manifest in (first, second):
        path = Path(str(manifest["path"]))
        assert path.is_file()
        assert path.stat().st_size > 0


# ---------------------------------------------------------------- journal pages
async def test_export_reads_every_journal_page(tmp_path: Path) -> None:
    session, recorder, exporter, _ = await _setup(tmp_path, bounds=NetworkBounds(page_max=2))
    for index in range(5):
        _append(recorder, session, f"req_page_{index}")

    manifest = exporter.export(session.session_id, format="ndjson")

    assert manifest["records"] == 5
    lines = Path(str(manifest["path"])).read_text("utf-8").splitlines()
    assert [json.loads(line)["request_id"] for line in lines] == [
        f"req_page_{index}" for index in range(5)
    ]


# --------------------------------------------------------- spilled body reading
async def test_export_reads_a_spilled_body_through_the_body_store(tmp_path: Path) -> None:
    bodies = FsBodyStore(tmp_path / "bodies")
    bounds = NetworkBounds(body_capture_max=1_024, body_artifact_max=1_000_000)
    session, recorder, exporter, _ = await _setup(tmp_path, bounds=bounds, bodies=bodies)
    _append(recorder, session, "req_spill", response_body=b"y" * 4_096)

    manifest = exporter.export(session.session_id, format="har")
    entry = json.loads(Path(str(manifest["path"])).read_text("utf-8"))["log"]["entries"][0]

    assert base64.b64decode(entry["response"]["content"]["text"]) == b"y" * 4_096


async def test_capture_truncation_is_marked_in_har_and_ndjson(tmp_path: Path) -> None:
    bodies = FsBodyStore(tmp_path / "bodies")
    bounds = NetworkBounds(body_capture_max=1_024, body_artifact_max=1_024)
    session, recorder, exporter, _ = await _setup(tmp_path, bounds=bounds, bodies=bodies)
    _append(recorder, session, "req_cap", response_body=b"z" * 4_096)

    har_manifest = exporter.export(session.session_id, format="har")
    entry = json.loads(Path(str(har_manifest["path"])).read_text("utf-8"))["log"]["entries"][0]
    content = entry["response"]["content"]
    assert base64.b64decode(content["text"]) == b"z" * 1_024
    assert "capture cap" in content["_comment"]

    plain = exporter.export(session.session_id, format="ndjson")
    row = json.loads(Path(str(plain["path"])).read_text("utf-8").splitlines()[0])
    assert row["body_truncated"] is True
    assert base64.b64decode(row["body_b64"]) == b"z" * 1_024


# ------------------------------------------------------------------- validation
async def test_export_rejects_invalid_format_flags_and_bounds(tmp_path: Path) -> None:
    session, _, exporter, _ = await _setup(tmp_path)

    with pytest.raises(PageHandError) as bad_format:
        exporter.export(session.session_id, format="jsonl")
    assert bad_format.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as bad_flag:
        exporter.export(session.session_id, include_bodies=1)  # type: ignore[arg-type]
    assert bad_flag.value.code is ErrorCode.SCHEMA_INVALID

    for value in (True, 0, "1MB"):
        with pytest.raises(PageHandError) as bad_limit:
            exporter.export(session.session_id, max_bytes=value)  # type: ignore[arg-type]
        assert bad_limit.value.code is ErrorCode.LIMIT_EXCEEDED

    with pytest.raises(PageHandError) as bad_window:
        exporter.export(session.session_id, since_seq=9, until_seq=2)
    assert bad_window.value.code is ErrorCode.SCHEMA_INVALID


async def test_sink_write_failure_is_a_named_artifact_error(tmp_path: Path) -> None:
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("file", encoding="utf-8")
    session, _, exporter, _ = await _setup(tmp_path, root=blocked)

    with pytest.raises(PageHandError) as raised:
        exporter.export(session.session_id, format="ndjson")

    assert raised.value.code is ErrorCode.ARTIFACT_WRITE_FAILED


# ---------------------------------------------------------------------- HAR math
def test_har_timings_are_relative_and_absent_marks_are_minus_one() -> None:
    total, timings = har_timings(
        {
            "start": 100,
            "domainLookupStart": 100,
            "domainLookupEnd": 120,
            "connectStart": 120,
            "connectEnd": 170,
            "secureConnectionStart": 140,
            "requestStart": 180,
            "responseStart": 250,
            "responseEnd": 300,
        }
    )
    assert total == 200
    assert timings == {
        "blocked": 0,
        "dns": 20,
        "connect": 50,
        "ssl": 30,
        "send": 10,
        "wait": 70,
        "receive": 50,
    }

    empty_total, empty = har_timings({})
    assert empty_total == 0
    assert empty["send"] == -1
    assert empty["wait"] == -1
    assert empty["receive"] == -1

    _, invalid = har_timings(
        {"start": True, "domainLookupStart": -1, "domainLookupEnd": 5}  # type: ignore[dict-item]
    )
    assert invalid["blocked"] == -1
    assert invalid["dns"] == -1


# --------------------------------------------------- HAR metadata / cookie edges
async def test_har_keeps_stream_metadata_and_parses_cookie_edges(tmp_path: Path) -> None:
    session, recorder, exporter, _ = await _setup(tmp_path)
    record = make_record(
        "req_meta",
        tab_id=session.tab_id,
        kind="ws",
        failed=True,
        error="socket closed",
        intercepted="blocked",
        frames=3,
        from_navigation=True,
        request_header_list=[
            ("Cookie", "novalue;; a=1; b=2"),
            ("Content-Type", "application/json"),
        ],
        response_header_list=[
            ("Set-Cookie", "broken"),
            ("Set-Cookie", "sid=1; Domain=.app.test; Path=/x; Secure; HttpOnly; SameSite=Lax"),
            ("Location", "https://app.test/next"),
        ],
        request_body=b"{}",
        response_body=b"",
    )
    record = replace(record, response_body_bytes=500)
    recorder.record(session.session_id, record, seq=allocate(session))

    manifest = exporter.export(session.session_id, format="har")
    entry = json.loads(Path(str(manifest["path"])).read_text("utf-8"))["log"]["entries"][0]

    assert entry["_kind"] == "ws"
    assert entry["_failed"] is True
    assert entry["_error"] == "socket closed"
    assert entry["_intercepted"] == "blocked"
    assert entry["_frames"] == 3
    assert entry["_fromNavigation"] is True
    assert entry["response"]["redirectURL"] == "https://app.test/next"
    assert [cookie["name"] for cookie in entry["request"]["cookies"]] == ["a", "b"]
    assert entry["response"]["cookies"] == [
        {
            "name": "sid",
            "value": "1",
            "path": "/x",
            "domain": ".app.test",
            "httpOnly": True,
            "secure": True,
        }
    ]
    assert entry["request"]["postData"]["mimeType"] == "application/json"
    assert entry["response"]["content"]["text"] == ""
    assert entry["response"]["content"]["_decodedBytes"] == 500


async def test_har_without_bodies_writes_every_entry(tmp_path: Path) -> None:
    session, recorder, exporter, _ = await _setup(tmp_path)
    _append(recorder, session, "req_one", response_body=b"one")
    _append(recorder, session, "req_two", response_body=b"two")

    manifest = exporter.export(session.session_id, format="har", include_bodies=False)
    entries = json.loads(Path(str(manifest["path"])).read_text("utf-8"))["log"]["entries"]

    assert [entry["_requestId"] for entry in entries] == ["req_one", "req_two"]
    assert all("text" not in entry["response"]["content"] for entry in entries)
    assert manifest["records"] == 2


# ------------------------------------------------ sparse fallbacks / tiny bounds
async def test_sparse_fallbacks_mark_omitted_bodies_and_stop_at_boundary(
    tmp_path: Path,
) -> None:
    session, recorder, exporter, _ = await _setup(tmp_path)
    _append(
        recorder,
        session,
        "req_dual",
        request_body=b"r" * 400_000,
        response_body=b"s" * 400_000,
    )

    plain = exporter.export(session.session_id, format="ndjson", max_bytes=700_000)
    row = json.loads(Path(str(plain["path"])).read_text("utf-8").splitlines()[0])
    assert row["body_omitted"] == "export_cap"
    assert row["request_body_omitted"] == "export_cap"
    assert plain["records"] == 1
    assert plain["truncated"] is True

    har_manifest = exporter.export(session.session_id, format="har", max_bytes=700_000)
    entry = json.loads(Path(str(har_manifest["path"])).read_text("utf-8"))["log"]["entries"][0]
    assert "text" not in entry["response"]["content"]
    assert "export max_bytes" in entry["response"]["content"]["_comment"]
    assert "export max_bytes" in entry["request"]["_comment"]
    assert har_manifest["records"] == 1
    assert har_manifest["truncated"] is True

    tiny = exporter.export(session.session_id, format="har", max_bytes=200, include_bodies=False)
    tiny_har = json.loads(Path(str(tiny["path"])).read_text("utf-8"))
    assert tiny_har["log"]["entries"] == []
    assert tiny["records"] == 0
    assert tiny["truncated"] is True

    empty = exporter.export(session.session_id, format="ndjson", max_bytes=1)
    assert Path(str(empty["path"])).read_bytes() == b""
    assert empty["records"] == 0
    assert empty["truncated"] is True

    empty_plain = exporter.export(
        session.session_id, format="ndjson", max_bytes=1, include_bodies=False
    )
    assert Path(str(empty_plain["path"])).read_bytes() == b""
    assert empty_plain["records"] == 0
    assert empty_plain["truncated"] is True


async def test_request_body_above_budget_is_marked_in_both_formats(tmp_path: Path) -> None:
    session, recorder, exporter, _ = await _setup(tmp_path)
    _append(
        recorder,
        session,
        "req_reqbig",
        request_body=b"r" * 20_000,
        response_body=b"ok",
    )

    plain = exporter.export(session.session_id, format="ndjson", max_bytes=5_000)
    row = json.loads(Path(str(plain["path"])).read_text("utf-8").splitlines()[0])
    assert row["request_body_omitted"] == "export_cap"
    assert "request_body_b64" not in row
    assert plain["truncated"] is True

    har_manifest = exporter.export(session.session_id, format="har", max_bytes=5_000)
    entry = json.loads(Path(str(har_manifest["path"])).read_text("utf-8"))["log"]["entries"][0]
    assert "postData" not in entry["request"]
    assert "export max_bytes" in entry["request"]["_comment"]
    assert base64.b64decode(entry["response"]["content"]["text"]) == b"ok"


def test_har_query_tolerates_a_malformed_authority() -> None:
    assert har_query("http://[::1") == []


# ------------------------------------------------------------ sink failure edges
def test_sink_cleans_up_mid_write_failures(tmp_path: Path) -> None:
    root = tmp_path / "export"
    sink = FsNetworkExportSink(root)

    def disk_full() -> Iterator[bytes]:
        yield b'{"a":1}\n'
        raise OSError("disk full")

    with pytest.raises(PageHandError) as failed:
        sink.write("mid.ndjson", disk_full())
    assert failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert list(root.iterdir()) == []

    def crash() -> Iterator[bytes]:
        yield b"x"
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        sink.write("crash.ndjson", crash())
    assert list(root.iterdir()) == []


async def test_unverified_export_leaf_is_the_named_failure_and_publishes_nothing(
    tmp_path: Path,
) -> None:
    """F-010: the unverified branch is reachable through the service, not only theory."""
    from pagehand.domain.secure_file import FileKind
    from pagehand.ports.secure_file import BackendFacts, FileSecurity

    class _Unverified:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, False, 0o644, (), "mode denied")

    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = InMemoryNetworkRecorder(bounds=NetworkBounds())
    _append(recorder, session, "req_unproven", response_body=b"secret-body")
    root = tmp_path / EXPORT_ROOT
    sink = FsNetworkExportSink(root, secure=_Unverified())
    exporter = NetworkExport(recorder, sessions, sink=sink)

    with pytest.raises(PageHandError) as caught:
        exporter.export(session.session_id, format="ndjson")

    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert caught.value.details["reason"] == "mode denied"
    assert sink.security_facts().verified is False
    assert list(root.glob("*.ndjson")) == []
    assert list(root.glob(".export-*")) == []

"""Unit — internal state/bundle helpers and service edge paths."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from pagehand.application.bundle_support import (
    checkpoint_payload,
    payload_object,
    require_carriers,
    state_from_payload,
)
from pagehand.application.secrets import SecretService, _error_code
from pagehand.application.session import SessionRegistry
from pagehand.application.storage import StorageService
from pagehand.application.storage_carriers import bounded_value, record_limit, require_name
from pagehand.application.storage_support import (
    cookie_input,
    items_payload,
    no_state,
    page_origin,
    require_key,
    session_only,
    single_origin,
    storage_kind,
    validate_cookie,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import SecretRecord
from pagehand.domain.state import Carrier, CarrierState, OriginStorage, StorageState
from tests.fakes.browser import FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator


def _error(exc: pytest.ExceptionInfo[PageHandError]) -> ErrorCode:
    return exc.value.code


def test_storage_kind_keys_and_cookies() -> None:
    assert storage_kind("local") == "local"
    assert storage_kind("session_storage") == "session"
    with pytest.raises(PageHandError):
        storage_kind("cookies")
    assert require_key("k") == "k"
    for bad in ("", "x" * 257, 5):
        with pytest.raises(PageHandError) as exc:
            require_key(bad)  # type: ignore[arg-type]
        assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as exc:
        validate_cookie("bad")
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as exc:
        validate_cookie({"name": "x"})
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    assert len(cookie_input({"cookies": [{"name": "a", "value": "v", "domain": "app.test"}]})) == 1
    with pytest.raises(PageHandError):
        cookie_input({})
    with pytest.raises(PageHandError):
        cookie_input([])
    too_many = [{"name": "a", "value": "v", "domain": "app.test"}] * 1001
    with pytest.raises(PageHandError) as exc:
        cookie_input(too_many)
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID


def test_origin_helpers_and_payload() -> None:
    assert (
        single_origin(StorageState(origins=(OriginStorage("https://a.test"),))) == "https://a.test"
    )
    for state in (
        StorageState(),
        StorageState(
            origins=(
                OriginStorage("https://a.test"),
                OriginStorage("https://b.test"),
            )
        ),
    ):
        with pytest.raises(PageHandError) as exc:
            single_origin(state)
        assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    assert page_origin(SimpleNamespace(page=FakePage(url="https://a.test/x"))) == "https://a.test"  # type: ignore[arg-type]
    with pytest.raises(PageHandError) as exc:
        page_origin(SimpleNamespace(page=FakePage(url="about:blank")))  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    payload = items_payload("local", "https://a.test", {"b": "2", "a": "1"}, "live")
    assert payload["items"] == {"a": "1", "b": "2"}
    with pytest.raises(PageHandError) as exc:
        no_state()
    assert _error(exc) == ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError) as exc:
        session_only()
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID


def test_carrier_bounds() -> None:
    assert record_limit(None) == 100
    for bad in (0, -1, 1001, True):
        with pytest.raises(PageHandError):
            record_limit(bad)  # type: ignore[arg-type]
    assert require_name("db", param="db") == "db"
    for bad in ("", "x" * 257, 5):
        with pytest.raises(PageHandError):
            require_name(bad, param="db")  # type: ignore[arg-type]
    assert bounded_value({"a": 1}) == {"a": 1}
    with pytest.raises(PageHandError) as exc:
        bounded_value(object())
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as exc:
        bounded_value("x" * (1024 * 1024 + 1))
    assert _error(exc) == ErrorCode.STORAGE_TOO_LARGE


def test_bundle_support_edges() -> None:
    unsupported = StorageState()
    require_carriers(unsupported, ["indexed_db"], explicit=False)
    with pytest.raises(PageHandError) as exc:
        require_carriers(unsupported, ["indexed_db"], explicit=True)
    assert _error(exc) == ErrorCode.IDB_EXPORT_UNSUPPORTED
    with pytest.raises(PageHandError) as exc:
        require_carriers(unsupported, ["caches"], explicit=True)
    assert _error(exc) == ErrorCode.IDB_EXPORT_UNSUPPORTED
    persistent = StorageState(
        idb=CarrierState(Carrier.PERSISTENT, ("db",)),
        caches=CarrierState(Carrier.PERSISTENT, ("c",)),
    )
    require_carriers(persistent, ["indexed_db", "caches"], explicit=True)
    with pytest.raises(PageHandError) as exc:
        payload_object(b"not json")
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError) as exc:
        payload_object(b"[]")
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError) as exc:
        state_from_payload({})
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    assert checkpoint_payload(None)["last_url"] == ""


def test_secret_service_internal_branches() -> None:
    registry = SessionRegistry(
        SimpleNamespace(open_page=None, close=None),
        FakeClock(),
        SeqIdGenerator(),  # type: ignore[arg-type]
    )
    service = SecretService(
        SimpleNamespace(resolve=None),  # type: ignore[arg-type]
        registry,
        SimpleNamespace(act=None),  # type: ignore[arg-type]
        FakeClock(),
        SeqIdGenerator(),
        audit=None,
    )
    record = SecretRecord(
        handle="h",
        label="",
        origins=("https://a.test",),
        fields=(),
        created_ms=0,
        expires_ms=1,
        value=bytearray(b"\xff"),
    )
    with pytest.raises(PageHandError) as exc:
        service._decode(record)  # noqa: SLF001
    assert _error(exc) == ErrorCode.SECRET_HANDLE_INVALID
    assert _error_code("ELEMENT_NOT_FOUND") is ErrorCode.ELEMENT_NOT_FOUND
    assert _error_code("NOPE") is ErrorCode.INTERNAL_ERROR
    assert _error_code(5) is ErrorCode.INTERNAL_ERROR
    service._handles["old"] = SecretRecord(  # noqa: SLF001
        handle="old",
        label="",
        origins=("https://a.test",),
        fields=(),
        created_ms=0,
        expires_ms=0,
        value=bytearray(b"x"),
    )
    service._purge(1)  # noqa: SLF001
    assert service._handles == {}  # noqa: SLF001


def test_storage_service_without_state_or_audit(tmp_path: Path) -> None:
    from tests.fakes.storage import FakeStorageOps

    service = StorageService(
        SimpleNamespace(resolve_existing=None),  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        None,
        FakeStorageOps(),
        FakeClock(),
        audit=None,
    )
    with pytest.raises(PageHandError) as exc:
        service._loaded("p_1")  # noqa: SLF001
    assert _error(exc) == ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError) as exc:
        service.persist("p_1", StorageState(), None)
    assert _error(exc) == ErrorCode.CONFIG_INVALID
    service.audit_state("x", SimpleNamespace(session=None, profile_id="p_1"), "r")  # type: ignore[arg-type]

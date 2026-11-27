"""M3-S2 — state capture bounds, carrier truth and the live-vs-disk merge."""

from __future__ import annotations

import json

import pytest

from pagehand.adapters.playwright.state import PlaywrightStateCapture
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import (
    DEFAULT_VALUE_BYTES,
    MAX_KEYS,
    MAX_VALUE_BYTES,
    STATE_VERSION,
    Carrier,
    CarrierState,
    Cookie,
    OriginStorage,
    StorageState,
    bound_value,
    carrier_for_mode,
    merge_state,
)
from pagehand.domain.state_payload import (
    StateBudget,
    compress_state,
    decompress_state,
    encode_payload,
    enforce_budget,
    parse_state_payload,
    prune_state,
    state_breakdown,
    state_payload,
)
from tests.fakes.browser import FakePage


def _cookie(
    name: str = "sid",
    value: str = "abc",
    domain: str = "example.com",
    expires: int = 100,
) -> Cookie:
    return Cookie(
        name=name,
        value=value,
        domain=domain,
        path="/",
        expires=expires,
        http_only=True,
        secure=True,
        same_site="Lax",
    )


async def _capture(page: FakePage, carrier: Carrier = Carrier.UNSUPPORTED) -> StorageState:
    return await PlaywrightStateCapture().capture(page, carrier=carrier)


async def test_t210_storage_state_capture_keeps_cookies_and_local_but_not_session() -> None:
    page = FakePage(
        url="https://app.example.com/inbox",
        cookies_state=[
            {
                "name": "sid",
                "value": "secret-cookie",
                "domain": "app.example.com",
                "path": "/",
                "expires": 1_900_000_000,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
        local_storage={"https://app.example.com": {"theme": "dark", "token": "local-secret"}},
        session_storage={"draft": "tab-only"},
    )
    state = await _capture(page)
    assert state.cookies[0].name == "sid"
    assert state.cookies[0].http_only is True
    assert state.origins[0].local["token"] == "local-secret"
    assert state.origins[0].session["draft"] == "tab-only"
    assert state.idb.carrier is Carrier.UNSUPPORTED
    payload = encode_payload(state)
    assert b"tab-only" not in payload
    body = json.loads(decompress_state(payload))
    assert "session" not in json.dumps(body)
    assert state_payload(state)["origins"][0]["local"] == [
        ["theme", "dark"],
        ["token", "local-secret"],
    ]


async def test_t211_oversized_value_is_storage_too_large() -> None:
    page = FakePage(local_storage={"https://x.test": {"big": "x" * (MAX_VALUE_BYTES + 1)}})
    with pytest.raises(PageHandError) as exc:
        await _capture(page)
    assert exc.value.code is ErrorCode.STORAGE_TOO_LARGE
    assert exc.value.details["kind"] == "value"


async def test_t212_too_many_keys_is_storage_too_large() -> None:
    many = {f"k{index}": "v" for index in range(MAX_KEYS + 1)}
    page = FakePage(local_storage={"https://x.test": many})
    with pytest.raises(PageHandError) as exc:
        await _capture(page)
    assert exc.value.code is ErrorCode.STORAGE_TOO_LARGE
    assert exc.value.details["kind"] == "local_storage"


def test_t213_live_wins_and_deletions_propagate() -> None:
    disk = StorageState(
        cookies=(_cookie(value="disk"), _cookie(name="gone", value="old")),
        origins=(
            OriginStorage("https://a.test", {"keep": "disk", "deleted": "old"}),
            OriginStorage("https://unvisited.test", {"keep": "disk"}),
        ),
    )
    live = StorageState(
        cookies=(_cookie(value="live"),),
        origins=(OriginStorage("https://a.test", {"keep": "live"}, {"tab": "x"}),),
    )
    merged = merge_state(disk, live)
    cookies = {cookie.name: cookie for cookie in merged.cookies}
    assert cookies["sid"].value == "live"
    assert "gone" not in cookies
    origins = {item.origin: item for item in merged.origins}
    assert origins["https://a.test"].local == {"keep": "live"}
    assert origins["https://a.test"].session == {"tab": "x"}
    assert origins["https://unvisited.test"].local == {"keep": "disk"}


def test_t214_later_cookie_expiry_wins() -> None:
    disk = StorageState(cookies=(_cookie(value="disk", expires=500),))
    live = StorageState(cookies=(_cookie(value="live", expires=100),))
    merged = merge_state(disk, live)
    assert merged.cookies[0].value == "live"
    assert merged.cookies[0].expires == 500
    session_merged = merge_state(
        StorageState(cookies=(_cookie(value="disk", expires=500),)),
        StorageState(cookies=(_cookie(value="live", expires=-1),)),
    )
    assert session_merged.cookies[0].expires == -1


async def test_t215_persistent_carrier_keeps_idb_and_cache_names() -> None:
    page = FakePage(
        url="https://app.test/", idb_names=["app-db", "cache-db"], cache_names=["sw-v1"]
    )
    state = await _capture(page, Carrier.PERSISTENT)
    assert state.idb.carrier is Carrier.PERSISTENT
    assert state.idb.names == ("app-db", "cache-db")
    assert state.caches.names == ("sw-v1",)
    assert carrier_for_mode("persistent") is Carrier.PERSISTENT
    assert carrier_for_mode("ephemeral") is Carrier.UNSUPPORTED


async def test_t216_restore_never_restores_session_storage() -> None:
    page = FakePage(url="https://app.test/page", session_storage={"keep": "tab"})
    state = StorageState(
        cookies=(_cookie(domain="app.test"),),
        origins=(OriginStorage("https://app.test", {"k": "v"}, {"keep": "tab"}),),
    )
    await PlaywrightStateCapture().restore(page, state)
    assert page.restored_state is not None
    assert page.restored_state["cookies"][0]["name"] == "sid"
    assert "session" not in json.dumps(page.restored_state)
    assert page.session_storage == {"keep": "tab"}


async def test_t217_carriers_unsupported_and_engine_without_lists() -> None:
    page = FakePage()
    state = await _capture(page, Carrier.PERSISTENT)
    assert state.idb.names == ()
    capture = PlaywrightStateCapture()

    class _NoIdb(FakePage):
        async def evaluate(self, script: str) -> object:
            if "indexedDB" in script or "caches" in script:
                return None
            return await super().evaluate(script)

    unsupported = await capture.capture(_NoIdb(url="https://x.test"), carrier=Carrier.PERSISTENT)
    assert unsupported.idb.reason.startswith("indexed_db")
    assert unsupported.caches.reason.startswith("caches")

    class _BadIdb(FakePage):
        async def evaluate(self, script: str) -> object:
            if "indexedDB" in script:
                return {"not": "a list"}
            return await super().evaluate(script)

    with pytest.raises(PageHandError) as exc:
        await capture.capture(_BadIdb(url="https://x.test"), carrier=Carrier.PERSISTENT)
    assert exc.value.code is ErrorCode.STATE_CORRUPT


async def test_t218_malformed_storage_state_is_state_corrupt() -> None:
    capture = PlaywrightStateCapture()

    class _BadState(FakePage):
        async def storage_state(self) -> dict[str, object]:
            return {"cookies": "nope", "origins": []}

    with pytest.raises(PageHandError) as exc:
        await capture.capture(_BadState(), carrier=Carrier.UNSUPPORTED)
    assert exc.value.code is ErrorCode.STATE_CORRUPT

    class _BadOrigin(FakePage):
        async def storage_state(self) -> dict[str, object]:
            return {"cookies": [], "origins": [{"localStorage": {}}]}

    with pytest.raises(PageHandError):
        await capture.capture(_BadOrigin(), carrier=Carrier.UNSUPPORTED)

    class _BadLocal(FakePage):
        async def storage_state(self) -> dict[str, object]:
            return {"cookies": [], "origins": [{"origin": "https://x", "localStorage": 4}]}

    with pytest.raises(PageHandError):
        await capture.capture(_BadLocal(), carrier=Carrier.UNSUPPORTED)

    class _BadPair(FakePage):
        async def storage_state(self) -> dict[str, object]:
            return {"cookies": [], "origins": [{"origin": "https://x", "localStorage": {"k": 4}}]}

    with pytest.raises(PageHandError):
        await capture.capture(_BadPair(), carrier=Carrier.UNSUPPORTED)


def test_t219_state_round_trip_payload_and_budget_breakdown() -> None:
    state = StorageState(
        cookies=(_cookie(),),
        origins=(OriginStorage("https://a.test", {"k": "v"}, {"s": "t"}),),
        idb=CarrierState(Carrier.PERSISTENT, ("db",), ""),
        caches=CarrierState(Carrier.PERSISTENT, ("c1",), ""),
        truncated_values=2,
        oversized_values=1,
    )
    body = state_payload(state)
    parsed = parse_state_payload(body)
    assert parsed.cookies[0].key() == ("sid", "example.com", "/")
    assert parsed.origins[0].local == {"k": "v"}
    assert parsed.origins[0].session == {}
    assert parsed.idb.names == ("db",)
    assert parsed.oversized_values == 0
    breakdown = state_breakdown(state)
    assert set(breakdown) == {"cookies", "local_storage", "indexed_db", "caches"}
    assert enforce_budget(state, StateBudget(10_000))["cookies"] > 0
    with pytest.raises(PageHandError) as exc:
        enforce_budget(state, StateBudget(1), stored_bytes=2)
    assert exc.value.code is ErrorCode.STORAGE_TOO_LARGE
    assert set(exc.value.details["breakdown"]) == {
        "cookies",
        "local_storage",
        "indexed_db",
        "caches",
    }


def test_t220_parse_rejects_malformed_records() -> None:
    bad_payloads: list[object] = [
        [],
        {"cookies": "x"},
        {"cookies": [{"name": "n", "domain": "d", "path": "bad"}]},
        {"cookies": [{"name": "n", "domain": "d", "value": 4}]},
        {"cookies": [{"name": "n", "domain": "d", "sameSite": "Maybe"}]},
        {"cookies": [{"name": "n", "domain": "d", "expires": "soon"}]},
        {"cookies": [{"name": "n", "domain": "d", "secure": "yes"}]},
        {"origins": "x"},
        {"origins": [4]},
        {"origins": [{"origin": "https://x", "local": 4}]},
        {"origins": [{"origin": "https://x", "local": [["k"]]}]},
        {"truncated_values": "x"},
        {"idb": 4},
        {"idb": {"carrier": "maybe"}},
        {"idb": {"carrier": "persistent", "names": "x"}},
        {"idb": {"carrier": "persistent", "names": ["x"], "reason": 4}},
        {"idb": {"carrier": "persistent", "names": ["x"], "reason": "", "truncated": "no"}},
    ]
    for payload in bad_payloads:
        with pytest.raises(PageHandError) as exc:
            parse_state_payload(payload)
        assert exc.value.code is ErrorCode.STATE_CORRUPT


def test_t221_cookie_field_validation_and_bounds() -> None:
    with pytest.raises(PageHandError) as exc:
        parse_state_payload({"cookies": [{"name": "", "domain": "d"}]})
    assert exc.value.code is ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError):
        parse_state_payload({"cookies": [{"name": "n" * 300, "domain": "d"}]})
    with pytest.raises(PageHandError) as too_many:
        parse_state_payload(
            {
                "cookies": [],
                "origins": [
                    {
                        "origin": "https://x",
                        "local": [[f"k{i}", "v"] for i in range(MAX_KEYS + 1)],
                    }
                ],
            }
        )
    assert too_many.value.code is ErrorCode.STORAGE_TOO_LARGE
    with pytest.raises(PageHandError):
        bound_value("k", 4)  # type: ignore[arg-type]
    with pytest.raises(PageHandError) as names:
        parse_state_payload(
            {"idb": {"carrier": "persistent", "names": ["d"] * 1_001, "reason": ""}}
        )
    assert names.value.code is ErrorCode.STORAGE_TOO_LARGE


def test_t222_compression_header_and_payload_guards() -> None:
    with pytest.raises(PageHandError) as exc:
        decompress_state(b"not-zlib")
    assert exc.value.code is ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError) as broken:
        decompress_state(b"PHZ1" + b"broken")
    assert broken.value.code is ErrorCode.STATE_CORRUPT
    assert decompress_state(compress_state(b"hello")) == b"hello"
    with pytest.raises(PageHandError):
        StateBudget(0)
    with pytest.raises(PageHandError):
        StateBudget(64 * 1024 * 1024 + 1)


def test_t223_prune_is_explicit_and_keeps_unnamed_state() -> None:
    state = StorageState(
        cookies=(_cookie(),),
        origins=(
            OriginStorage("https://keep.test", {"k": "v"}),
            OriginStorage("https://drop.test", {"k": "v"}),
        ),
        idb=CarrierState(Carrier.PERSISTENT, ("db",), ""),
        caches=CarrierState(Carrier.PERSISTENT, ("c1",), ""),
    )
    pruned = prune_state(state, origins={"https://drop.test"}, carriers={"idb", "local_storage"})
    assert [item.origin for item in pruned.origins] == ["https://keep.test"]
    assert pruned.origins[0].local == {}
    assert pruned.idb.carrier is Carrier.UNSUPPORTED
    assert pruned.caches.carrier is Carrier.PERSISTENT
    only_caches = prune_state(state, carriers={"caches"})
    assert only_caches.caches.carrier is Carrier.UNSUPPORTED
    assert only_caches.idb.carrier is Carrier.PERSISTENT


def test_t224_state_version_and_defaults_are_stable() -> None:
    assert STATE_VERSION == 1
    assert DEFAULT_VALUE_BYTES < MAX_VALUE_BYTES
    empty = StorageState()
    assert empty.idb.carrier is Carrier.UNSUPPORTED
    assert empty.idb.reason
    assert empty.idb.persisted() is False
    assert CarrierState(Carrier.PERSISTENT).persisted() is True


def test_t225_bound_names_rejects_empty_and_deleted_cookies_propagate() -> None:
    from pagehand.domain.state import bound_names

    with pytest.raises(PageHandError) as exc:
        bound_names(["ok", ""], kind="indexed_db")
    assert exc.value.code is ErrorCode.STATE_CORRUPT
    disk = StorageState(cookies=(_cookie(name="keep"), _cookie(name="drop")))
    live = StorageState(cookies=(_cookie(name="keep"),))
    merged = merge_state(disk, live, deleted_cookies={("keep", "example.com", "/")})
    assert merged.cookies == ()
    with pytest.raises(PageHandError) as payload:
        parse_state_payload({"cookies": [4]})
    assert payload.value.code is ErrorCode.STATE_CORRUPT


async def test_t226_adapter_malformed_paths_and_oversized_flag() -> None:
    from pagehand.adapters.playwright.state import carrier_from_mode

    capture = PlaywrightStateCapture()

    class _NonMappingState(FakePage):
        async def storage_state(self) -> dict[str, object]:
            return "nope"  # type: ignore[return-value]

    with pytest.raises(PageHandError) as shape:
        await capture.capture(_NonMappingState(), carrier=Carrier.UNSUPPORTED)
    assert shape.value.code is ErrorCode.STATE_CORRUPT

    class _BadCookie(FakePage):
        async def storage_state(self) -> dict[str, object]:
            return {"cookies": [4], "origins": []}

    with pytest.raises(PageHandError):
        await capture.capture(_BadCookie(), carrier=Carrier.UNSUPPORTED)

    class _BadOrigins(FakePage):
        async def storage_state(self) -> dict[str, object]:
            return {"cookies": [], "origins": 4}

    with pytest.raises(PageHandError):
        await capture.capture(_BadOrigins(), carrier=Carrier.UNSUPPORTED)

    class _BadIdbName(FakePage):
        async def evaluate(self, script: str) -> object:
            if "indexedDB" in script:
                return [4]
            return await super().evaluate(script)

    with pytest.raises(PageHandError):
        await capture.capture(_BadIdbName(url="https://x.test/"), carrier=Carrier.PERSISTENT)

    class _BadSession(FakePage):
        async def evaluate(self, script: str) -> object:
            if "sessionStorage" in script:
                return "nope"
            return await super().evaluate(script)

    with pytest.raises(PageHandError):
        await capture.capture(_BadSession(url="https://x.test/"), carrier=Carrier.UNSUPPORTED)

    class _BadSessionItems(FakePage):
        async def evaluate(self, script: str) -> object:
            if "sessionStorage" in script:
                return {"origin": "https://x.test", "items": 4}
            return await super().evaluate(script)

    with pytest.raises(PageHandError):
        await capture.capture(_BadSessionItems(url="https://x.test/"), carrier=Carrier.UNSUPPORTED)

    class _EmptyOrigin(FakePage):
        async def evaluate(self, script: str) -> object:
            if "sessionStorage" in script:
                return {"origin": "", "items": {"k": "v"}}
            return await super().evaluate(script)

    empty = await capture.capture(_EmptyOrigin(url="https://x.test/"), carrier=Carrier.UNSUPPORTED)
    assert empty.origins == ()

    oversized_page = FakePage(
        local_storage={"https://x.test": {"big": "x" * (DEFAULT_VALUE_BYTES + 1)}}
    )
    oversized = await capture.capture(oversized_page, carrier=Carrier.UNSUPPORTED)
    assert oversized.oversized_values == 1
    assert carrier_from_mode("persistent") is Carrier.PERSISTENT
    assert carrier_from_mode("ephemeral") is Carrier.UNSUPPORTED


async def test_t227_page_state_mixin_transfers_cookies_and_local_only() -> None:
    from pagehand.adapters.playwright.page_state import PageStateMixin

    class _Context:
        def __init__(self) -> None:
            self.cookies: list[object] = []
            self.payload: dict[str, object] = {
                "cookies": [{"name": "sid"}],
                "origins": [{"origin": "https://x.test", "localStorage": {"k": "v"}}],
            }

        async def storage_state(self) -> dict[str, object]:
            return self.payload

        async def add_cookies(self, cookies: list[object]) -> None:
            self.cookies = cookies

    class _RawPage:
        def __init__(self, context: _Context | None) -> None:
            self.context = context
            self.evaluated: list[tuple[str, object]] = []
            self.fail = False

        async def evaluate(self, script: str, arg: object) -> object:
            if self.fail:
                raise RuntimeError("evaluate failed")
            self.evaluated.append((script, arg))
            return None

    class _Harness(PageStateMixin):
        def __init__(self, page: _RawPage, url: str) -> None:
            self._page = page
            self._url = url

        @property
        def url(self) -> str:
            return self._url

    context = _Context()
    raw = _RawPage(context)
    harness = _Harness(raw, "https://x.test/app")
    state = await harness.storage_state()
    assert state["cookies"] == [{"name": "sid"}]
    await harness.restore_state(
        {
            "cookies": [{"name": "sid"}],
            "origins": [{"origin": "https://x.test", "localStorage": {"k": "v"}}],
        }
    )
    assert context.cookies == [{"name": "sid"}]
    assert raw.evaluated

    class _NonDict(_Context):
        async def storage_state(self) -> dict[str, object]:
            return "nope"  # type: ignore[return-value]

    assert await _Harness(_RawPage(_NonDict()), "https://x.test").storage_state() == {}
    with pytest.raises(PageHandError) as missing:
        await _Harness(_RawPage(None), "https://x.test").storage_state()
    assert missing.value.code is ErrorCode.BROWSER_DEGRADED
    failing = _RawPage(context)
    failing.fail = True
    with pytest.raises(PageHandError) as mapped:
        await _Harness(failing, "https://x.test").restore_state(
            {"cookies": [], "origins": [{"origin": "https://x.test", "localStorage": {"k": "v"}}]}
        )
    assert mapped.value.code is ErrorCode.INTERNAL_ERROR

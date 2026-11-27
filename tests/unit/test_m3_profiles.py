"""M3-S1 — profile lifecycle, session delivery and DSL carry-over."""

from __future__ import annotations

import pytest
from scripts import prime_check as pc

from pagehand.adapters.memory.profiles import InMemoryProfileStore
from pagehand.application.audit import AuditLog
from pagehand.application.collect import CollectService
from pagehand.application.keys import KeyService
from pagehand.application.profiles import ProfilesService
from pagehand.application.session import SessionRegistry
from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.actions import parse_action
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Lifecycle, Profile
from pagehand.interfaces.mcp.contract import tools_for
from pagehand.ports.clock import Clock
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.keys import FakeKeyBackend


def _service(
    *, keys: KeyService | None = None, clock: FakeClock | None = None
) -> tuple[ProfilesService, InMemoryProfileStore, SessionRegistry, FakeBrowserDriver, Clock]:
    resolved = clock or FakeClock()
    driver = FakeBrowserDriver(FakePage(url="https://example.com/"))
    ids = SeqIdGenerator()
    store = InMemoryProfileStore()
    registry = SessionRegistry(driver, resolved, ids)
    service = ProfilesService(store, registry, resolved, ids, audit=AuditLog(), keys=keys)
    return service, store, registry, driver, resolved


async def test_t123_profile_ensure_is_idempotent_by_name() -> None:
    service, store, _registry, _driver, _clock = _service()
    first = service.ensure("work")
    second = service.ensure("work")
    assert first.profile_id == second.profile_id
    assert store.stats()["profiles"] == 1
    assert first.lifecycle is Lifecycle.CREATED
    direct = store.ensure(profile_id="other", name="work", now_ms=9)
    assert direct.profile_id == first.profile_id
    renamed = Profile(
        profile_id=first.profile_id,
        name="other",
        lifecycle=Lifecycle.CREATED,
        created_ms=1,
        updated_ms=1,
    )
    with pytest.raises(PageHandError) as conflict:
        store.save(renamed)
    assert conflict.value.code is ErrorCode.PROFILE_CONFLICT


async def test_t124_archive_twice_is_profile_archived() -> None:
    service, _store, registry, _driver, _clock = _service()
    profile = service.ensure("work")
    session = await service.open(profile_id=profile.profile_id)
    with pytest.raises(PageHandError) as busy:
        await service.archive(profile.profile_id)
    assert busy.value.code is ErrorCode.PROFILE_BUSY
    await registry.close(session.session_id)
    archived = await service.archive(profile.profile_id)
    assert archived.lifecycle is Lifecycle.ARCHIVED
    with pytest.raises(PageHandError) as exc:
        await service.archive(profile.profile_id)
    assert exc.value.code is ErrorCode.PROFILE_ARCHIVED


async def test_t125_delete_live_requires_force_and_is_audited() -> None:
    service, _store, _registry, _driver, _clock = _service()
    profile = service.ensure("work")
    await service.open(profile_id=profile.profile_id)
    with pytest.raises(PageHandError) as exc:
        await service.delete(profile.profile_id)
    assert exc.value.code is ErrorCode.PROFILE_BUSY
    assert exc.value.details["force_required"] is True
    deleted = await service.delete(profile.profile_id, force=True)
    assert deleted.lifecycle is Lifecycle.DELETED
    audit = service._audit.tail(1)[0]  # noqa: SLF001 - owner assertion
    assert audit["action"] == "force_delete"
    assert str(audit["result"]).startswith("profile_deleted:")


async def test_t126_status_is_derived_from_live_session() -> None:
    service, _store, registry, _driver, _clock = _service()
    profile = service.ensure("work")
    created = service.list()[0]
    assert created["status"] == "created"
    session = await service.open(profile_id=profile.profile_id)
    active = service.list()[0]
    assert active["status"] == "active"
    assert active["live_session_id"] == session.session_id
    await registry.close(session.session_id)
    assert service.list()[0]["status"] == "created"
    archived = await service.archive(profile.profile_id)
    assert archived.lifecycle is Lifecycle.ARCHIVED
    assert service.list()[0]["status"] == "suspended"


async def test_t210_open_by_profile_name() -> None:
    service, _store, _registry, _driver, _clock = _service()
    session = await service.open(profile_name="alpha")
    profile = service.get(session.profile_id)
    assert profile.name == "alpha"
    assert session.info()["profile_name"] == "alpha"


async def test_t211_open_by_profile_id() -> None:
    service, _store, registry, _driver, _clock = _service()
    session = await service.open(profile_id="p_1")
    assert session.profile_id == "p_1"
    assert service.get("p_1").profile_id == "p_1"
    raw = await registry.open(profile_id="raw")
    assert "profile_name" not in raw.info()


async def test_t212_unknown_profile_is_profile_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _store, _registry, _driver, _clock = _service()
    with pytest.raises(PageHandError) as exc:
        service.get("missing")
    assert exc.value.code is ErrorCode.PROFILE_NOT_FOUND
    with pytest.raises(PageHandError) as invalid:
        service.ensure_id("", "work")
    assert invalid.value.code is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as invalid_name:
        service.ensure("bad name")
    assert invalid_name.value.code is ErrorCode.TOOL_ACTION_INVALID

    def explode(_profile_id: str) -> object:
        raise PageHandError(ErrorCode.INTERNAL_ERROR, "store exploded")

    monkeypatch.setattr(service._store, "get", explode)  # noqa: SLF001
    with pytest.raises(PageHandError) as fatal:
        service.ensure_id("p_1", "work")
    assert fatal.value.code is ErrorCode.INTERNAL_ERROR


async def test_t213_profile_busy_carries_session_and_attachable() -> None:
    service, _store, _registry, _driver, _clock = _service()
    live = await service.open(profile_id="p_1")
    with pytest.raises(PageHandError) as exc:
        await service.open(profile_id="p_1")
    assert exc.value.code is ErrorCode.PROFILE_BUSY
    assert exc.value.details["session_id"] == live.session_id
    assert exc.value.details["attachable"] is True
    service.ensure_id("p_2", "stored")
    with pytest.raises(PageHandError) as disagree:
        await service.open(profile_name="other", profile_id="p_2")
    assert disagree.value.code is ErrorCode.PROFILE_CONFLICT


async def test_t214_attach_true_returns_the_live_session() -> None:
    service, _store, _registry, _driver, _clock = _service()
    live = await service.open(profile_id="p_1")
    attached = await service.open(profile_id="p_1", attach=True)
    assert attached.session_id == live.session_id
    named = await service.open(profile_name="p_1", profile_id="p_1", attach=True)
    assert named.session_id == live.session_id


async def test_t215_refused_attach_opens_no_page() -> None:
    service, _store, _registry, driver, _clock = _service()
    await service.open(profile_id="p_1")
    assert driver.opened == 1
    with pytest.raises(PageHandError):
        await service.open(profile_id="p_1")
    assert driver.opened == 1


async def test_t216_two_profiles_are_isolated() -> None:
    service, _store, _registry, _driver, _clock = _service()
    first = await service.open(profile_id="p_1")
    second = await service.open(profile_id="p_2")
    assert first.session_id != second.session_id
    assert first.profile_id == "p_1"
    assert second.profile_id == "p_2"


async def test_t217_close_releases_the_profile() -> None:
    service, _store, registry, _driver, _clock = _service()
    first = await service.open(profile_id="p_1")
    await registry.close(first.session_id)
    second = await service.open(profile_id="p_1")
    assert second.session_id != first.session_id


async def test_t218_session_tool_envelope_stays_sixteen() -> None:
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(FakePage(url="https://example.com/")),
        clock=FakeClock(),
    )
    try:
        result = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_name": "alpha"}
        )
        assert result.ok is True
        assert result.data is not None
        assert str(result.data["session"]["session_id"]).startswith("s_")
        assert len(tools_for("core")) == 16
        assert "page_profile" not in tools_for("core")
        capabilities = await app.tools.dispatch("page_capabilities", {})
        assert capabilities.data is not None
        assert capabilities.data["profiles"]["full"] == 30
        unknown = await app.tools.dispatch("page_unknown", {})
        assert unknown.error is not None
        assert unknown.error["code"] == ErrorCode.TOOL_DISABLED
    finally:
        await app.close()


async def test_t334_archive_reentry_is_blocked() -> None:
    service, _store, _registry, _driver, _clock = _service()
    profile = service.ensure("work")
    await service.archive(profile.profile_id)
    with pytest.raises(PageHandError) as exc:
        await service.archive(profile.profile_id)
    assert exc.value.code is ErrorCode.PROFILE_ARCHIVED


async def test_t335_deleted_profile_cannot_open() -> None:
    service, _store, _registry, _driver, _clock = _service()
    profile = service.ensure("work")
    await service.delete(profile.profile_id)
    with pytest.raises(PageHandError) as exc:
        await service.open(profile_id=profile.profile_id)
    assert exc.value.code is ErrorCode.PROFILE_ARCHIVED


async def test_t336_delete_archived_is_allowed() -> None:
    service, store, _registry, _driver, _clock = _service()
    profile = service.ensure("work")
    await service.archive(profile.profile_id)
    deleted = await service.delete(profile.profile_id)
    assert deleted.lifecycle is Lifecycle.DELETED
    assert store.get(profile.profile_id).lifecycle is Lifecycle.DELETED
    assert store.load_key(profile.profile_id) is None
    with pytest.raises(PageHandError) as status:
        deleted.status(live=False)
    assert status.value.code is ErrorCode.PROFILE_NOT_FOUND
    with pytest.raises(PageHandError) as archive:
        deleted.archive(1)
    assert archive.value.code is ErrorCode.PROFILE_ARCHIVED
    with pytest.raises(PageHandError) as again:
        deleted.delete(2)
    assert again.value.code is ErrorCode.PROFILE_CONFLICT
    with pytest.raises(PageHandError) as service_delete:
        await service.delete(profile.profile_id)
    assert service_delete.value.code is ErrorCode.PROFILE_NOT_FOUND


async def test_t386_to_t395_new_errors_have_producers_or_slice_mapping() -> None:
    new_codes = {
        "SESSION_PAUSED",
        "SESSION_LEASED",
        "ORIGIN_NOT_ALLOWED",
        "PROFILE_CONFLICT",
        "PROFILE_ARCHIVED",
        "STATE_CORRUPT",
        "KEY_MISMATCH",
        "KEY_BACKEND_UNAVAILABLE",
        "KEYRING_UNAVAILABLE",
        "STALE_CHECKPOINT",
        "CHECKPOINT_FAILED",
        "STORAGE_TOO_LARGE",
        "STATE_WRITE_FAILED",
        "HANDOFF_BUSY",
        "HANDOFF_TIMEOUT",
        "HANDOFF_ABORTED",
        "HANDOFF_CANCELLED",
        "HANDOFF_TOKEN_INVALID",
        "HANDOFF_DENIED",
        "HANDOFF_FAILED",
        "HANDOFF_RESULT_EXPIRED",
        "SECRET_ORIGIN_MISMATCH",
        "SECRET_HANDLE_INVALID",
        "AUTH_STALE",
        "AUTH_CONFLICT",
        "IDB_EXPORT_UNSUPPORTED",
        "STATE_VERSION_UNSUPPORTED",
        "DB_SCHEMA_UNSUPPORTED",
    }
    assert new_codes <= {member.name for member in ErrorCode}
    owners = pc._error_ownership()  # noqa: SLF001 - gate SSOT
    assert new_codes <= set(owners)
    from pagehand.application.dispatch import PRE_DISPATCH

    assert {code for code in ErrorCode if code.name in new_codes} <= PRE_DISPATCH
    assert pc.check_err_variant().status == "PASS", pc.check_err_variant().detail


async def test_t601_archived_name_cannot_be_reensured() -> None:
    service, _store, _registry, _driver, _clock = _service()
    profile = service.ensure("work")
    await service.archive(profile.profile_id)
    with pytest.raises(PageHandError) as exc:
        service.ensure("work")
    assert exc.value.code is ErrorCode.PROFILE_ARCHIVED
    await service.delete(profile.profile_id)
    with pytest.raises(PageHandError) as conflict:
        service.ensure("work")
    assert conflict.value.code is ErrorCode.PROFILE_CONFLICT
    with pytest.raises(PageHandError) as mismatch:
        service.ensure_id("p_other", "work")
    assert mismatch.value.code is ErrorCode.PROFILE_CONFLICT


async def test_t602_force_delete_is_audited() -> None:
    service, _store, _registry, _driver, _clock = _service()
    profile = service.ensure("work")
    await service.open(profile_id=profile.profile_id)
    await service.delete(profile.profile_id, force=True)
    assert service._audit.seq == 1  # noqa: SLF001 - audit owner
    assert service._audit.tail(1)[0]["action"] == "force_delete"  # noqa: SLF001


async def test_t604_attach_is_idempotent() -> None:
    service, _store, _registry, _driver, _clock = _service()
    first = await service.open(profile_id="p_1")
    second = await service.open(profile_id="p_1", attach=True)
    third = await service.open(profile_id="p_1", attach=True)
    assert second.session_id == first.session_id
    assert third.session_id == first.session_id


async def test_t605_click_ready_target_is_accepted() -> None:
    spec = parse_action({"type": "click", "element_id": "el_next", "wait_for": "ready=load"})
    assert spec.wait_for == "ready=load"


async def test_t610_dialog_rejects_unknown_value_preclaim() -> None:
    with pytest.raises(PageHandError) as exc:
        parse_action({"type": "dialog", "value": "maybe"})
    assert exc.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert exc.value.details["param"] == "value"


async def test_t611_dialog_accepts_exactly_two_values() -> None:
    assert parse_action({"type": "dialog", "value": "accept"}).value == "accept"
    assert parse_action({"type": "dialog", "value": "dismiss"}).value == "dismiss"


class _Extracts:
    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, *_args: object, **_kwargs: object) -> dict[str, object]:
        self.calls += 1
        return {"rows": [{"values": {"title": f"row-{self.calls}"}}]}


class _Actions:
    def __init__(self) -> None:
        self.clicks = 0

    async def click_selector(self, *_args: object, **_kwargs: object) -> bool:
        self.clicks += 1
        return True


class _Auth:
    async def check(self, _session: object) -> None:
        raise PageHandError(ErrorCode.AUTH_REQUIRED, "challenge between pages")


async def test_t612_collect_rechecks_auth_per_page() -> None:
    driver = FakeBrowserDriver(FakePage(url="https://example.com/"))
    registry = SessionRegistry(driver, FakeClock(), SeqIdGenerator())
    session = await registry.open(profile_id="p_1")
    extracts = _Extracts()
    actions = _Actions()
    service = CollectService(extracts, actions, None, auth=_Auth())  # type: ignore[arg-type]
    payload = await service.collect(session, {"kind": "list"}, next_spec="a.next", max_pages=3)
    assert payload["stop_reason"] == "auth_required"
    assert payload["status"] == "failed"
    assert extracts.calls == 1
    assert actions.clicks == 1

    no_auth = CollectService(_Extracts(), _Actions(), None)
    allowed = await no_auth.collect(session, {"kind": "list"}, next_spec="a.next", max_pages=2)
    assert allowed["pages"] == 2
    assert allowed["stop_reason"] == "max_pages"

    class _Broken:
        async def check(self, _session: object) -> None:
            raise PageHandError(ErrorCode.INTERNAL_ERROR, "not an auth challenge")

    broken = CollectService(_Extracts(), _Actions(), None, auth=_Broken())  # type: ignore[arg-type]
    with pytest.raises(PageHandError) as exc:
        await broken.collect(session, {"kind": "list"}, next_spec="a.next", max_pages=3)
    assert exc.value.code is ErrorCode.INTERNAL_ERROR


async def test_profile_key_is_wrapped_when_keys_are_wired() -> None:
    clock = FakeClock()
    driver = FakeBrowserDriver(FakePage(url="https://example.com/"))
    ids = SeqIdGenerator()
    store = InMemoryProfileStore()
    registry = SessionRegistry(driver, clock, ids)
    service = ProfilesService(
        store,
        registry,
        clock,
        ids,
        audit=AuditLog(),
        keys=KeyService(FakeKeyBackend(), store),
    )
    profile = service.ensure("work")
    record = store.load_key(profile.profile_id)
    assert record is not None
    assert record.alg == "AES-256-GCM"
    assert driver.opened == 0

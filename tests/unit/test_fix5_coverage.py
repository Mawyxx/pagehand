"""M2-FIX5 — remaining branches on the critical dispatch path (A25 100%)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from pagehand.application.act_dispatch import claim_batch
from pagehand.application.dispatch import (
    RELEASED,
    ClaimOutcome,
    DispatchLedger,
    digest_payload,
)
from pagehand.application.idempotency import IdempotencyStore
from pagehand.application.invoke_service import InvokeService
from pagehand.application.session import Session
from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.actions import parse_batch
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import (
    Attributes,
    Bindings,
    Constraints,
    Element,
    ElementAction,
    ElementState,
    Field,
    Form,
    PageModel,
    TextBlock,
)
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor


def _button(element_id: str = "el_go", selector: str = "#go") -> Element:
    return Element(
        id=element_id,
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Go",
        state=ElementState(),
        attributes=Attributes(),
        selector=selector,
    )


def _form_page() -> FakePage:
    email = Element(
        id="el_email",
        ref=1,
        kind="input",
        role="textbox",
        tag="input",
        name="Email",
        text="",
        state=ElementState(required=True),
        attributes=Attributes(name="email", type="email", form="f_1"),
        bindings=Bindings(form_id="f_1", field_name="email"),
        selector="#email",
    )
    submit = Element(
        id="el_submit",
        ref=2,
        kind="submit",
        role="button",
        tag="button",
        name="Create",
        text="Create",
        state=ElementState(),
        attributes=Attributes(type="submit", form="f_1"),
        bindings=Bindings(form_id="f_1"),
        actions=(ElementAction(op="submit", form_id="f_1"),),
        selector="#submit",
    )
    form = Form(
        id="f_1",
        name="signup",
        action="/register",
        method="POST",
        enctype="application/x-www-form-urlencoded",
        fields=(
            Field(
                element_id="el_email",
                name="email",
                type="email",
                required=True,
                constraints=Constraints(required=True, min_length=3),
            ),
        ),
        submit=("el_submit",),
    )
    return FakePage(elements=(email, submit), forms=(form,))


async def _app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            autonomy=Autonomy.FULL,
            artifact_root=tmp_path / "a",
            upload_root=tmp_path / "u",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "cov"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _schema() -> dict[str, object]:
    return {
        "kind": "list",
        "root": "body",
        "row": "h1",
        "fields": [{"name": "title", "selector": "h1"}],
    }


def _session(page: FakePage) -> Session:
    return Session(
        session_id="s_1",
        profile_id="p",
        owner_id="agent",
        page=page,
        tab_id="t_1",
        created_ms=0,
        last_seen_ms=0,
    )


def test_invoke_service_requires_a_dispatch_ledger() -> None:
    with pytest.raises(ValueError):
        InvokeService(None, None, None, None)  # type: ignore[arg-type]


async def test_invoke_without_cached_model_observes_before_planning() -> None:
    element = _button()
    model = PageModel(
        session_id="s_1",
        snapshot_id="snap_1",
        url="https://example.com/",
        final_url="https://example.com/",
        elements=(element,),
    )

    class Snapshots:
        def __init__(self) -> None:
            self.model: PageModel | None = None
            self.observes = 0

        def last_model_for(self, session: Session) -> PageModel | None:
            return self.model

        async def observe(self, session: Session, refresh: bool = False) -> PageModel:
            self.observes += 1
            self.model = model
            return model

    class Resolver:
        async def resolve_dict(self, session: Session, args: dict[str, object]) -> Element:
            return element

    class Executor:
        def __init__(self) -> None:
            self.calls = 0

        async def execute(
            self, session: Session, element: Element, plan: Any, **kwargs: object
        ) -> None:
            self.calls += 1
            return None

    snapshots = Snapshots()
    executor = Executor()
    ledger = DispatchLedger(FakeClock(), SeqIdGenerator())
    service = InvokeService(
        snapshots,  # type: ignore[arg-type]
        Resolver(),  # type: ignore[arg-type]
        executor,  # type: ignore[arg-type]
        IdempotencyStore(b"x" * 32),
        dispatch=ledger,
    )
    result = await service.invoke(_session(FakePage()), {"element_id": "el_go", "observe": "none"})
    assert result["status"] == "ok"
    assert snapshots.observes == 2
    assert executor.calls == 1


async def test_invoke_replays_a_committed_dispatch_without_a_click(tmp_path: Path) -> None:
    page = _form_page()
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        key = "inv-replay"
        digest = digest_payload({"element_id": "el_submit", "values": {"email": "a@b.c"}})
        claim = app.dispatch.claim(key, digest, session_id=session)
        app.dispatch.commit(key, "ok")
        invoked = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session,
                "element_id": "el_submit",
                "values": {"email": "a@b.c"},
                "idempotency_key": key,
            },
        )
        assert invoked.ok is True, invoked.error
        assert invoked.data is not None
        assert invoked.data["replayed"] is True
        assert invoked.data["dispatched"] is False
        assert invoked.data["dispatch_id"] == claim.record.dispatch_id
        assert page.actions == []
    finally:
        await app.close()


async def test_invoke_in_flight_is_unknown_and_never_clicks(tmp_path: Path) -> None:
    page = _form_page()
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        key = "inv-in-flight"
        digest = digest_payload({"element_id": "el_submit", "values": {"email": "a@b.c"}})
        claim = app.dispatch.claim(key, digest, session_id=session)
        invoked = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session,
                "element_id": "el_submit",
                "values": {"email": "a@b.c"},
                "idempotency_key": key,
            },
        )
        assert invoked.ok is False
        assert invoked.error is not None
        assert invoked.error["code"] == ErrorCode.ACTION_OUTCOME_UNKNOWN
        details = invoked.error["details"]
        assert details["dispatched"] is True
        assert details["safe_to_retry_action"] is False
        assert details["dispatch_id"] == claim.record.dispatch_id
        assert page.actions == []
    finally:
        await app.close()


class FillBlockedPage(FakePage):
    async def fill(self, selector: str, value: str, *, frame_id: str = "f0") -> None:
        raise PageHandError(ErrorCode.POLICY_BLOCKED, "field is policy blocked")


async def test_invoke_pre_dispatch_error_releases_the_claim(tmp_path: Path) -> None:
    page = FillBlockedPage(url="https://example.com/")
    page = _form_page_with(page)
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        invoked = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session,
                "element_id": "el_submit",
                "values": {"email": "a@b.c"},
            },
        )
        assert invoked.ok is False
        assert invoked.error is not None
        assert invoked.error["code"] == ErrorCode.POLICY_BLOCKED
        assert page.actions == []
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


def _form_page_with(base: FakePage) -> FakePage:
    template = _form_page()
    base.elements = template.elements
    base.forms = template.forms
    return base


async def test_act_without_an_auth_gate_still_dispatches(tmp_path: Path) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        app.actions._auth = None  # type: ignore[attr-defined]
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "press", "key": "Tab"}]},
        )
        assert acted.ok is True, acted.error
        assert page.actions == ["press:Tab"]
        assert acted.data is not None
        assert acted.data["dispatched"] is True
    finally:
        await app.close()


async def test_navigate_honours_timeout_and_is_dispatched(tmp_path: Path) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [
                    {"type": "navigate", "url": "https://example.com/next", "timeout_ms": 4_000}
                ],
            },
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        assert acted.data["dispatched"] is True
        assert page.url == "https://example.com/next"
        assert isinstance(acted.data["navigation"], dict)
    finally:
        await app.close()


async def test_click_with_ms_wait_and_timeout_branches(tmp_path: Path) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [
                    {
                        "type": "click",
                        "element_id": "el_go",
                        "wait_for": "ms=5",
                        "timeout_ms": 9_000,
                    }
                ],
            },
        )
        assert acted.ok is True, acted.error
        assert page.actions == ["click:#go"]
    finally:
        await app.close()


def test_released_claim_is_a_tombstone_and_expires() -> None:
    clock = FakeClock()
    ledger = DispatchLedger(clock, SeqIdGenerator(), ttl_ms=100, retention_ms=100)
    claim = ledger.claim("k1", "d1", session_id="s1")
    assert claim.outcome is ClaimOutcome.NEW
    assert ledger.find_in_flight("s1", "d1") is not None
    assert ledger.find_in_flight("s1", "other") is None
    assert ledger.find_in_flight("s2", "d1") is None
    assert ledger.release("k1") is True
    assert ledger.by_key("k1") is None
    tombstone = ledger.get(claim.record.dispatch_id)
    assert tombstone is not None
    assert tombstone.state == RELEASED
    assert tombstone.dispatched is False
    assert ledger.pending() == 0
    assert ledger.release("k1") is False
    clock.advance(101)
    assert ledger.expire() == 0
    assert ledger.get(claim.record.dispatch_id) is None


async def test_post_click_navigation_returns_navigation_payload(tmp_path: Path) -> None:
    page = FakePage(
        url="https://example.com/",
        elements=(_button(),),
        click_navigates_to="https://example.com/next",
    )
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [
                    {"type": "click", "element_id": "el_go", "wait_for": "navigation"},
                ],
            },
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        navigation = cast(dict[str, Any], acted.data["navigation"])
        assert navigation["to_url"] == "https://example.com/next"
        assert acted.data["stop_reason"] == "navigation"
    finally:
        await app.close()


def test_dispatch_commit_after_release_is_an_honest_error() -> None:
    ledger = DispatchLedger(FakeClock(), SeqIdGenerator())
    ledger.claim("k", "d")
    ledger.release("k")
    with pytest.raises(PageHandError):
        ledger.commit("k", "ok")


class _PartialAct:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload

    async def act(
        self, session: Session, actions: list[dict[str, object]], **kwargs: object
    ) -> dict[str, object]:
        return self.payload


async def test_extract_returns_partial_when_the_action_stopped_after_dispatch(
    tmp_path: Path,
) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        payload = {
            "results": [{"index": 0, "type": "click", "status": "ok", "dispatched": True}],
            "page": None,
            "page_revision": "r1",
            "dispatch_id": "d_9",
            "dispatched": True,
            "partial": True,
            "stop_reason": "auth_required",
            "safe_to_retry_action": False,
        }
        app.extracts._actions = _PartialAct(payload)  # type: ignore[attr-defined]
        extracted = await app.tools.dispatch(
            "page_extract",
            {
                "session_id": session,
                "schema": _schema(),
                "action": {"type": "click", "element_id": "el_go"},
            },
        )
        assert extracted.ok is True, extracted.error
        assert extracted.data is not None
        assert extracted.data["partial"] is True
        assert extracted.data["blocked"] == ErrorCode.AUTH_REQUIRED
        assert extracted.data["dispatch_id"] == "d_9"
        assert extracted.data["extracted"] is None
    finally:
        await app.close()


async def test_extract_auth_recheck_without_action_raises(tmp_path: Path) -> None:
    page = FakePage(
        url="https://example.com/",
        elements=(
            Element(
                id="el_c",
                ref=1,
                kind="button",
                role="button",
                tag="button",
                name="CAPTCHA verification",
                text="CAPTCHA verification",
                state=ElementState(),
                attributes=Attributes(),
                selector="#c",
            ),
        ),
        text_blocks=(
            TextBlock(id="tx_c", kind="paragraph", tag="p", text="Please complete the CAPTCHA"),
        ),
    )
    app = await _app(tmp_path, page)
    try:
        session = app.sessions.get(await _open(app))
        with pytest.raises(PageHandError) as error:
            await app.extracts.extract(session, _schema())
        assert error.value.code is ErrorCode.AUTH_REQUIRED
    finally:
        await app.close()


def test_identical_batch_digest_includes_targets_not_only_types() -> None:
    ledger = DispatchLedger(FakeClock(), SeqIdGenerator())
    click_a = parse_batch([{"type": "click", "element_id": "el_a"}])
    click_b = parse_batch([{"type": "click", "element_id": "el_b"}])
    before = None
    key_a, dispatch_a = claim_batch(ledger, "s_1", click_a, before)
    key_b, dispatch_b = claim_batch(ledger, "s_1", click_b, before)
    assert key_a != key_b
    assert dispatch_a != dispatch_b
    with pytest.raises(PageHandError) as in_flight:
        claim_batch(ledger, "s_1", click_a, before)
    assert in_flight.value.code is ErrorCode.ACTION_OUTCOME_UNKNOWN
    assert in_flight.value.details["dispatch_id"] == dispatch_a

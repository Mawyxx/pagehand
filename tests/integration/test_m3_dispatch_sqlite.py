"""M3-S4 — durable dispatch log behind DispatchStore (ADR 0041/0050)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.dispatch import COMMITTED, RELEASED
from pagehand.domain.model import (
    Attributes,
    Bindings,
    Constraints,
    Element,
    ElementAction,
    ElementState,
    Field,
    Form,
)
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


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
    return FakePage(url="https://app.test/", elements=(email, submit), forms=(form,))


async def _app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, durable_profiles=True, db_path=tmp_path / "pagehand.db"),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_name": "work"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_committed_claim_survives_restart_and_replays_without_second_post(
    tmp_path: Path,
) -> None:
    page = _form_page()
    first = await _app(tmp_path, page)
    try:
        session = await _open(first)
        invoked = await first.tools.dispatch(
            "page_invoke",
            {
                "session_id": session,
                "element_id": "el_submit",
                "values": {"email": "a@b.c"},
                "idempotency_key": "stable-key",
            },
        )
        assert invoked.ok is True, invoked.error
        assert page.actions.count("click:#submit") == 1
    finally:
        await first.close()

    second = await _app(tmp_path, page)
    try:
        loaded = second.dispatch.by_key("stable-key")
        assert loaded is not None and loaded.state == COMMITTED
        session = await _open(second)
        invoked = await second.tools.dispatch(
            "page_invoke",
            {
                "session_id": session,
                "element_id": "el_submit",
                "values": {"email": "a@b.c"},
                "idempotency_key": "stable-key",
            },
        )
        assert invoked.ok is True, invoked.error
        assert invoked.data is not None
        assert invoked.data["replayed"] is True
        assert invoked.data["dispatched"] is False
        assert page.actions.count("click:#submit") == 1
    finally:
        await second.close()


async def test_released_tombstone_survives_restart_and_reconciles_not_applied(
    tmp_path: Path,
) -> None:
    page = _form_page()
    first = await _app(tmp_path, page)
    try:
        claim = first.dispatch.claim("released-key", "digest-2", session_id="s_1")
        dispatch_id = claim.record.dispatch_id
        assert first.dispatch.release("released-key") is True
    finally:
        await first.close()

    second = await _app(tmp_path, page)
    try:
        tombstone = second.dispatch.get(dispatch_id)
        assert tombstone is not None
        assert tombstone.state == RELEASED
        assert tombstone.dispatched is False
        assert second.dispatch.by_key("released-key") is None
        reconciled = second.reconcile.handle(dispatch_id, "s_1")
        assert reconciled["outcome"] == "not_applied"
        assert reconciled["redispatched"] is False
    finally:
        await second.close()


async def test_t395_dispatch_table_stores_no_payload_values(tmp_path: Path) -> None:
    page = _form_page()
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        invoked = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session,
                "element_id": "el_submit",
                "values": {"email": "secret-value@example.test"},
                "idempotency_key": "value-free",
            },
        )
        assert invoked.ok is True, invoked.error
    finally:
        await app.close()
    connection = sqlite3.connect(tmp_path / "pagehand.db")
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute("SELECT * FROM dispatch_log WHERE key='value-free'").fetchone()
        assert row is not None
        assert row["state"] == COMMITTED
        assert len(str(row["digest"])) == 64
        encoded = json.dumps(dict(row))
        assert "secret-value@example.test" not in encoded
        assert "email" not in encoded.lower()
    finally:
        connection.close()


async def test_claimed_rows_expire_but_committed_rows_stay(tmp_path: Path) -> None:
    page = _form_page()
    first = await _app(tmp_path, page)
    try:
        first.dispatch.claim("expire-me", "digest-3", session_id="s_1")
        first.dispatch.claim("keep-me", "digest-4", session_id="s_1")
        first.dispatch.commit("keep-me", "ok")
    finally:
        await first.close()
    second = await _app(tmp_path, page)
    try:
        assert second.dispatch.by_key("expire-me") is not None
        assert second.dispatch.by_key("keep-me") is not None
        # ADR 0051: an expired claim becomes an unknown committed tombstone; a
        # crash after a side effect must never allow the same POST to be re-run.
        second.clock.advance(second.config.bounds.dispatch_ttl_ms + 1)
        second.dispatch.expire()
        unknown = second.dispatch.by_key("expire-me")
        assert unknown is not None
        assert unknown.state == "committed"
        assert unknown.outcome == "unknown"
        replay = second.dispatch.claim("expire-me", "digest-3", session_id="s_1")
        assert replay.outcome.value == "existing"
        kept = second.dispatch.by_key("keep-me")
        assert kept is not None and kept.state == COMMITTED
        # Committed retention is bounded: the row is eventually deleted.
        second.clock.advance(second.config.bounds.dispatch_ttl_ms * 10 + 1)
        second.dispatch.expire()
        assert second.dispatch.by_key("keep-me") is None
        assert second.dispatch.by_key("expire-me") is None
    finally:
        await second.close()

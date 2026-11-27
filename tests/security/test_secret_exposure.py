"""M3-FIX1 / T-132 extension — a masked value never reaches a read payload."""

from __future__ import annotations

import json
from pathlib import Path

from pagehand.adapters.extractor.mapping import build_elements
from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.model import Attributes, Element, ElementState, TextBlock
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.secrets import FakeSecretSource

SECRET = "hunter2"
ORIGIN = "https://app.test"


def _raw_password(**overrides: object) -> dict[str, object]:
    raw: dict[str, object] = {
        "tag": "input",
        "type": "password",
        "name": "password",
        "id": "password",
        "text": SECRET,
        "value": SECRET,
        "masked": False,
        "path": "#password",
        "visible": True,
        "in_viewport": True,
    }
    raw.update(overrides)
    return raw


async def _app(tmp_path: Path, elements: tuple[Element, ...]) -> App:
    page = FakePage(
        url=f"{ORIGIN}/login",
        title="Login",
        text_blocks=(TextBlock(id="tx_0000", kind="paragraph", tag="p", text="Sign in"),),
        elements=elements,
    )
    return await build_app(
        Config(
            toolset=Toolset.STATE,
            real_io=False,
            db_path=tmp_path / "pagehand.db",
            persistent_root=tmp_path / "profiles",
            state_bundle_root=tmp_path / "bundles",
            secret_root=tmp_path / "secrets",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=FakeClock(),
        sleeper=FakeSleeper(FakeClock()),
        secret_source=FakeSecretSource({"env:PAGEHAND_SECRET_SITE_PASSWORD": SECRET}),
    )


def test_mapping_never_uses_a_value_as_text_or_name() -> None:
    element = build_elements([_raw_password()], 10)[0]
    assert element.text == "***"
    assert SECRET not in str(element.name)
    assert element.value.current is None
    assert element.attributes.value is None
    assert SECRET not in element.id


async def test_every_read_mode_hides_the_typed_password(tmp_path: Path) -> None:
    elements = tuple(build_elements([_raw_password()], 10))
    app = await _app(tmp_path, elements)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
        assert opened.ok is True, opened.error
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        for mode in ("observe", "snapshot", "text", "find", "outline", "ax", "events"):
            query = "name~password" if mode == "find" else ""
            read = await app.tools.dispatch(
                "page_read", {"mode": mode, "session_id": session_id, "query": query}
            )
            assert read.ok is True, read.error
            assert SECRET not in json.dumps(read.to_dict()), mode
    finally:
        await app.close()


async def test_page_act_observe_and_secret_fill_never_echo_the_value(
    tmp_path: Path,
) -> None:
    elements = tuple(build_elements([_raw_password()], 10))
    app = await _app(tmp_path, elements)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
        assert opened.ok is True and opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        added = await app.tools.dispatch(
            "page_secret",
            {
                "action": "add",
                "source": "env",
                "name": "PAGEHAND_SECRET_SITE_PASSWORD",
                "allowed_origins": [ORIGIN],
            },
        )
        assert added.ok is True, added.error
        assert added.data is not None
        handle = str(added.data["handle"])
        filled = await app.tools.dispatch(
            "page_secret",
            {
                "action": "fill",
                "handle": handle,
                "session_id": session_id,
                "element_id": elements[0].id,
            },
        )
        assert filled.ok is True, filled.error
        assert SECRET not in json.dumps(filled.to_dict())
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "press", "key": "Tab"}],
                "observe": "snapshot",
            },
        )
        assert acted.ok is True, acted.error
        assert SECRET not in json.dumps(acted.to_dict())
        history = json.dumps(app.audit.tail(50))
        assert SECRET not in history
        assert "PAGEHAND_SECRET_SITE_PASSWORD" in history
    finally:
        await app.close()


def test_element_guard_also_masks_a_forged_secret_bound_element() -> None:
    forged = Element(
        id="el_forged",
        ref=1,
        kind="input",
        role=None,
        tag="input",
        name="Password",
        text=SECRET,
        state=ElementState(),
        attributes=_attributes(),
    )
    assert forged.text == "***"


def _attributes() -> Attributes:
    return Attributes(type="password", value=SECRET)

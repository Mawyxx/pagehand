"""M3-FIX2 — a masked select must not leak option values into a snapshot."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from pagehand.adapters.extractor.mapping import build_element
from pagehand.composition import build_app
from pagehand.config import Config, Toolset
from pagehand.domain.model import Attributes, Element, ElementState, Option, Value
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend

SECRET_OPTION = "otp-candidate-987654"


def _masked_select_raw() -> dict[str, object]:
    return {
        "tag": "select",
        "type": "select",
        "id": "el_otp",
        "name": "otp",
        "masked": True,
        "value": "otp-candidate-987654",
        "options": [{"value": SECRET_OPTION, "label": SECRET_OPTION, "selected": True}],
        "path": "#otp",
    }


def test_mapping_blanks_options_of_a_masked_select() -> None:
    element = build_element(_masked_select_raw(), 1)
    assert element.value.masked is True
    assert element.value.current is None
    assert element.options[0].value is None
    assert element.options[0].label == ""
    assert element.options[0].selected is True


def test_element_invariant_blanks_options_even_if_a_caller_forgets() -> None:
    element = Element(
        id="el_otp",
        ref=1,
        kind="select",
        role=None,
        tag="select",
        name="otp",
        text="***",
        state=ElementState(),
        attributes=Attributes(name="otp", type="password"),
        value=Value(present=True, current=None, masked=True),
        options=(Option(value=SECRET_OPTION, label=SECRET_OPTION),),
        selector="#otp",
    )
    assert element.options[0].value is None
    assert element.options[0].label == ""
    assert SECRET_OPTION not in json.dumps(asdict(element.options[0]))


async def test_page_read_snapshot_does_not_expose_masked_option_values(tmp_path: Path) -> None:
    element = build_element(_masked_select_raw(), 1)
    page = FakePage(url="https://app.test/login", elements=(element,))
    clock = FakeClock()
    app = await build_app(
        Config(
            toolset=Toolset.STATE,
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            persistent_root=tmp_path / "profiles",
            state_bundle_root=tmp_path / "bundles",
            secret_root=tmp_path / "secrets",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
        assert opened.ok is True and opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        read = await app.tools.dispatch("page_read", {"mode": "snapshot", "session_id": session_id})
        assert read.ok is True, read.error
        assert read.data is not None
        encoded = json.dumps(read.data)
        assert SECRET_OPTION not in encoded
        assert "***" in encoded
    finally:
        await app.close()

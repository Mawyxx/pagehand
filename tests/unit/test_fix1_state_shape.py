"""M3-FIX1 — Playwright storage_state origins use a name/value list."""

from __future__ import annotations

from pagehand.adapters.playwright.state import PlaywrightStateCapture
from pagehand.domain.state import Carrier
from tests.fakes.browser import FakePage


class _ListOrigins(FakePage):
    async def storage_state(self) -> dict[str, object]:
        return {
            "cookies": [],
            "origins": [
                {
                    "origin": "https://app.test",
                    "localStorage": [{"name": "token", "value": "v1"}],
                }
            ],
        }


async def test_storage_state_list_origins_are_normalized() -> None:
    state = await PlaywrightStateCapture().capture(_ListOrigins(), carrier=Carrier.PERSISTENT)
    assert state.origins[0].origin == "https://app.test"
    assert dict(state.origins[0].local) == {"token": "v1"}

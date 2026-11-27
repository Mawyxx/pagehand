"""Nav payload assembly — one envelope shape, no page logic."""

from __future__ import annotations

from dataclasses import asdict

from pagehand.domain.model import Navigation, PageModel
from pagehand.domain.redact import redact_urls


def nav_payload(navigation: Navigation, page: PageModel) -> dict[str, object]:
    payload: dict[str, object] = {
        "navigation": asdict(navigation),
        "page": page.to_dict(),
        "page_revision": page.page_revision,
        "revision": page.revision,
        "cached": page.cached,
    }
    cleaned = redact_urls(payload)
    return cleaned if isinstance(cleaned, dict) else payload

"""T-115 / T-033…T-035 — extractor bundle: version, sha256, frames, shadow paths."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pagehand.adapters.extractor import js


def _bundle() -> Path:
    return Path(js.__file__).parent / "bundle" / f"extractor@{js.BUNDLE_VERSION}.js"


def test_bundle_version_and_hash_match_manifest() -> None:
    manifest = json.loads(
        (Path(js.__file__).parent / "bundle" / "manifest.json").read_text(encoding="utf-8")
    )
    assert js.BUNDLE_VERSION == "0.2.0"
    assert manifest["version"] == js.BUNDLE_VERSION
    assert manifest["sha256"] == hashlib.sha256(_bundle().read_bytes()).hexdigest()


def test_bundle_removes_stale_ids_before_marking() -> None:
    text = _bundle().read_text(encoding="utf-8")
    assert "removeAttribute('data-pagehand-id')" in text
    assert "data-pagehand-id" in text


def test_bundle_walks_shadow_roots_and_composes_paths() -> None:
    text = _bundle().read_text(encoding="utf-8")
    assert "shadow_root" in text or "shadowRoot" in text
    assert "shadowPathOf" in text
    assert ">>" in text
    assert "shadow_closed" in text

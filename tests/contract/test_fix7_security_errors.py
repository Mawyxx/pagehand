"""Contract — the documented fail-closed code is reachable through the state surface.

F-004 (M4-RESIDUAL-STEP1-FIX2): ``ARTIFACT_PERMISSION_UNVERIFIED`` was reachable via
``page_secret(add, source=file)`` and ``page_transport(set_*_ref)`` but undocumented.
This file drives the real ``LocalSecretSource`` through the tool router so the wire
contract — not the adapter unit — proves the code, and ties both spec lists to it.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from pagehand.adapters.system.secrets import LocalSecretSource
from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase
from tests.fakes.storage import FakeStorageOps

ROOT = Path(__file__).resolve().parents[2]


def _error(result: ToolResult) -> str:
    assert result.ok is False
    assert result.error is not None
    return str(result.error["code"])


async def _app(tmp_path: Path, root: Path) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            toolset=Toolset.NETWORK,
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            persistent_root=tmp_path / "profiles",
            state_bundle_root=tmp_path / "bundles",
            secret_root=root,
            key_root=tmp_path / "keys",
            artifact_root=tmp_path / "artifacts",
        ),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase(),
        secret_source=LocalSecretSource({}, root),
    )


def _loose_secret_file(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    loose = root / "loose-pw.txt"
    loose.write_text("file-secret", encoding="utf-8")
    return loose


async def test_secret_file_ref_requires_verified_protection(tmp_path: Path) -> None:
    """``page_secret(add, source=file)`` on a non-private leaf is the documented code."""
    import os

    root = tmp_path / "secrets"
    loose = _loose_secret_file(root)
    if os.name != "nt":
        loose.chmod(0o644)
    app = await _app(tmp_path, root)
    try:
        result = await app.tools.dispatch(
            "page_secret",
            {
                "action": "add",
                "source": "file",
                "name": loose.name,
                "allowed_origins": ["https://app.test"],
            },
        )
        assert _error(result) == ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
        assert "file-secret" not in json.dumps(result.to_dict())
    finally:
        await app.close()

    contract = yaml.safe_load((ROOT / "openapi" / "mcp-tools.yaml").read_text(encoding="utf-8"))
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in contract["tools"]["page_secret"]["errors"]
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in (ROOT / "docs" / "API-M3.md").read_text(
        encoding="utf-8"
    )

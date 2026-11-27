"""M3-FIX1 — bundle support, size cap and rollback-retention edges."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.composition import build_app
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import StorageState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.secrets import FakePassphrase
from tests.unit.test_m3_export import _app, _config, _ensure, _error, _export, _seed


def test_bundle_support_invalid_checkpoint_and_missing_audit() -> None:
    import pagehand.application.bundles as bundles_module
    from pagehand.application.bundle_support import (
        audit_bundle,
        checkpoint_auth_epoch,
        checkpoint_metadata,
        checkpoint_payload,
    )

    with pytest.raises(PageHandError) as url:
        checkpoint_metadata({"last_url": 1}, None)
    assert url.value.code is ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError) as tabs:
        checkpoint_metadata({"tabs": "nope"}, None)
    assert tabs.value.code is ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError) as item:
        checkpoint_metadata({"tabs": [1]}, None)
    assert item.value.code is ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError) as epoch:
        checkpoint_auth_epoch({"auth_epoch": -1}, None)
    assert epoch.value.code is ErrorCode.STATE_CORRUPT
    assert checkpoint_auth_epoch({}, None) == 0
    assert checkpoint_metadata({"last_url": "https://a.test"}, None)[0] == "https://a.test"
    assert checkpoint_payload(None)["auth_epoch"] == 0
    audit_bundle(None, "export", "b.bin", "profile", "p_1")
    assert bundles_module.MAX_BUNDLE_BYTES > 0


async def test_export_without_state_and_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock()
    app = await build_app(
        _config(tmp_path),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        passphrase=FakePassphrase({"EXPORT": "export-passphrase"}),
    )
    try:
        profile = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "nostate"})
        assert profile.ok is True, profile.error
        assert profile.data is not None
        profile_id = str(profile.data["profile"]["profile_id"])
        missing = await app.tools.dispatch(
            "page_profile", {"action": "export", "profile_id": profile_id}
        )
        assert _error(missing) == ErrorCode.CONFIG_INVALID
        profile = app.profiles.get(profile_id)
        with pytest.raises(PageHandError) as no_state:
            app.bundles._persist(profile, StorageState(), None, {})  # noqa: SLF001
        assert no_state.value.code is ErrorCode.CONFIG_INVALID
    finally:
        await app.close()

    app = await _app(tmp_path / "capped")
    try:
        source_id = await _ensure(app, "capped")
        _seed(app, source_id)
        import pagehand.application.bundles as bundles_module

        monkeypatch.setattr(bundles_module, "MAX_BUNDLE_BYTES", 1)
        too_big = await app.tools.dispatch(
            "page_profile",
            {
                "action": "export",
                "profile_id": source_id,
                "passphrase_ref": "EXPORT",
            },
        )
        assert _error(too_big) == ErrorCode.STORAGE_TOO_LARGE
    finally:
        await app.close()


async def test_import_failure_ignores_delete_failure(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        exported = await _export(app, source_id)
        ref = Path(str(exported["bundle"])).name
        original_persist = app.bundles._persist  # noqa: SLF001
        original_delete = app.profiles.delete

        def explode(*_args: object, **_kwargs: object) -> object:
            raise PageHandError(ErrorCode.STATE_WRITE_FAILED, "boom")

        async def delete_fails(*_args: object, **_kwargs: object) -> object:
            raise PageHandError(ErrorCode.STATE_WRITE_FAILED, "cannot delete")

        app.bundles._persist = explode  # type: ignore[method-assign]  # noqa: SLF001
        app.profiles.delete = delete_fails  # type: ignore[method-assign]
        try:
            failed = await app.tools.dispatch(
                "page_profile",
                {"action": "import", "bundle": ref, "name": "cleanup2", "passphrase_ref": "EXPORT"},
            )
            assert _error(failed) == ErrorCode.STATE_WRITE_FAILED
        finally:
            app.bundles._persist = original_persist  # type: ignore[method-assign]  # noqa: SLF001
            app.profiles.delete = original_delete  # type: ignore[method-assign]
    finally:
        await app.close()


async def test_import_failure_keeps_an_existing_profile(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        exported = await _export(app, source_id)
        ref = Path(str(exported["bundle"])).name
        target = await _ensure(app, "existing")
        original = app.bundles._persist  # noqa: SLF001
        app.bundles._persist = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            PageHandError(ErrorCode.STATE_WRITE_FAILED, "boom")
        )
        try:
            failed = await app.tools.dispatch(
                "page_profile",
                {
                    "action": "import",
                    "bundle": ref,
                    "name": "existing",
                    "passphrase_ref": "EXPORT",
                },
            )
            assert _error(failed) == ErrorCode.STATE_WRITE_FAILED
        finally:
            app.bundles._persist = original  # type: ignore[method-assign]  # noqa: SLF001
        still = await app.tools.dispatch("page_profile", {"action": "get", "profile_id": target})
        assert still.ok is True, still.error
    finally:
        await app.close()

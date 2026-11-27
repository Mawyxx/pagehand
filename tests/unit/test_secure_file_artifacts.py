"""SecureFile migration of the artifact writer — failure paths and read-back facts.

Kept outside the M2 test matrix (``test_m2_*`` files are frozen and mapped); these
tests assert the new fail-closed contract added by M4-RESIDUAL-STEP1.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.adapters.fs.artifacts import FsArtifactStore
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FileKind
from pagehand.ports.secure_file import BackendFacts, FileSecurity


def test_write_oserror_is_named_and_leaves_no_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "artifacts"
    store = FsArtifactStore(root)

    def denied(*_args: object, **_kwargs: object) -> object:
        raise OSError("no temp")

    monkeypatch.setattr("pagehand.adapters.fs.artifacts.tempfile.mkstemp", denied)
    with pytest.raises(PageHandError) as caught:
        store.write("a.ndjson", [{"x": 1}])
    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert caught.value.details["reason"] == "no temp"
    assert list(root.glob(".artifact-*")) == []


def test_unverified_artifact_is_named_and_removed(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"

    class _Unverified:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, False, 0o644, (), "mode denied")

    store = FsArtifactStore(root, secure=_Unverified())
    with pytest.raises(PageHandError) as caught:
        store.write("secret.ndjson", [{"x": 1}])
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert store.security_facts().verified is False
    assert not (root / "secret.ndjson").exists()

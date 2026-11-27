"""Profile-home copy — a copy with unproven protection is removed, source kept.

The copy is the only operation that creates a whole tree at once; if the backend
cannot prove the new directory, the tree must not survive (fail closed, A16).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.adapters.fs.profile_home import FsProfileHome
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FileKind
from pagehand.ports.secure_file import BackendFacts, FileSecurity


class _DeniedTarget:
    def __init__(self, denied: str, *, raise_error: bool = True) -> None:
        self.denied = denied
        self.raise_error = raise_error

    def facts(self) -> BackendFacts:
        return BackendFacts("posix_mode", True, "injected")

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        if path.name == self.denied:
            if self.raise_error:
                raise PageHandError(ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED, "harden denied")
            return FileSecurity("posix_mode", 0o700, False, 0o755, (), "harden unverified")
        return FileSecurity("posix_mode", 0o700, True, 0o700, ())

    def verify(self, path: Path) -> FileSecurity:
        return FileSecurity("posix_mode", 0o700, True, 0o700, ())


def _seed(home: FsProfileHome, name: str) -> Path:
    source = Path(home.ensure(name))
    source.mkdir(parents=True, exist_ok=True)
    (source / "state.json").write_text("{}", encoding="utf-8")
    return source


@pytest.mark.parametrize("raise_error", [True, False])
def test_copy_with_unproven_target_is_removed(tmp_path: Path, raise_error: bool) -> None:
    root = tmp_path / "profiles"
    home = FsProfileHome(root, secure=_DeniedTarget("dst", raise_error=raise_error))
    source = _seed(home, "src")

    with pytest.raises(PageHandError) as caught:
        home.copy("src", "dst")

    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert not (root / "dst").exists()
    assert source.is_dir()
    assert (source / "state.json").read_text(encoding="utf-8") == "{}"


def test_copy_error_propagates_after_cleanup(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    home = FsProfileHome(root, secure=_DeniedTarget("dst"))
    _seed(home, "src")
    with pytest.raises(PageHandError) as caught:
        home.copy("src", "dst")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert "harden denied" in str(caught.value)
    assert list(root.iterdir()) == [root / "src"]


def test_copy_verify_failure_also_removes_the_tree(tmp_path: Path) -> None:
    class _VerifyDenied(_DeniedTarget):
        def verify(self, path: Path) -> FileSecurity:
            if path.name == "dst":
                return FileSecurity("posix_mode", 0o700, False, 0o755, (), "verify denied")
            return super().verify(path)

    root = tmp_path / "profiles"
    home = FsProfileHome(root, secure=_VerifyDenied("never"))
    _seed(home, "src")
    with pytest.raises(PageHandError) as caught:
        home.copy("src", "dst")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert caught.value.details["reason"] == "verify denied"
    assert not (root / "dst").exists()


def test_profile_home_missing_source_and_conflict(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    home = FsProfileHome(root, secure=_DeniedTarget("never"))
    with pytest.raises(PageHandError) as missing:
        home.copy("absent", "dst")
    assert missing.value.code is ErrorCode.PROFILE_NOT_FOUND

    _seed(home, "src")
    with pytest.raises(PageHandError) as conflict:
        home.copy("src", "src")
    assert conflict.value.code is ErrorCode.PROFILE_CONFLICT
    assert home.security_facts().verified is True


def test_ensure_records_the_read_back_facts(tmp_path: Path) -> None:
    home = FsProfileHome(tmp_path / "profiles", secure=_DeniedTarget("never"))
    home.ensure("p_1")
    facts = home.security_facts()
    assert facts.verified is True
    assert facts.mechanism == "posix_mode"

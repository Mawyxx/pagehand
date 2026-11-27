"""Real secure-file fact on the host platform + one real inheritance negative.

POSIX: the exact 0600/0700 bits are read from ``stat``.
Windows: the real DACL is read with GetNamedSecurityInfoW through the shipped
adapter; a freshly created temp leaf inherits ACEs and is not private until the
backend writes and re-reads a protected DACL.

No skip/xfail: the host platform selects which real fact is asserted.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from pagehand.adapters.fs.secure_file import open_secure_file
from pagehand.adapters.win.acl_backend import WindowsAclSecureFile
from pagehand.adapters.win.acl_native import AclError, CtypesAcl
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import (
    ADMINISTRATORS_SID,
    FILE_ALL_ACCESS,
    FILE_MODE,
    SYSTEM_SID,
    AclAce,
    AclPlan,
    FileKind,
    private_acl,
)


def test_real_backend_proves_the_platform_mechanism(tmp_path: Path) -> None:
    backend = open_secure_file()
    facts = backend.facts()
    target = tmp_path / "real-secret.bin"
    target.write_bytes(b"secret")

    if os.name == "nt":
        assert facts.mechanism == "windows_acl"
        assert facts.available is True
        before = backend.verify(target)
        assert before.verified is False
        after = backend.harden(target, FileKind.FILE)
        assert after.verified is True
        assert after.mode is None
        assert any(label.startswith(f"{SYSTEM_SID}:") for label in after.aces)
        assert any(label.startswith(f"{ADMINISTRATORS_SID}:") for label in after.aces)
        assert all(label.endswith(":explicit") for label in after.aces)
    else:
        assert facts.mechanism == "posix_mode"
        assert facts.available is True
        after = backend.harden(target, FileKind.FILE)
        assert after.verified is True
        assert after.mode == FILE_MODE
        assert stat.S_IMODE(target.stat().st_mode) == FILE_MODE


def test_real_native_unparsable_sid_and_denied_path_are_named(tmp_path: Path) -> None:
    """Real ctypes: an unparsable SID / denied path is a named native failure."""
    native = CtypesAcl()
    target = tmp_path / "target.bin"
    target.write_bytes(b"x")
    bad = AclPlan(
        owner=SYSTEM_SID,
        protected=True,
        aces=(AclAce(trustee="not-a-sid", rights=FILE_ALL_ACCESS, allow=True),),
    )
    with pytest.raises(AclError):
        native.write(target, bad)
    assert target.read_bytes() == b"x"

    with pytest.raises(AclError):
        native.write(tmp_path / "absent" / "leaf.bin", private_acl(SYSTEM_SID))


def test_real_ctypes_write_failure_becomes_unverified_and_removes_the_leaf(
    tmp_path: Path,
) -> None:
    """The shipped facade maps a real ctypes write failure to fail-closed cleanup."""

    class _BadPlan(CtypesAcl):
        def write(self, path: Path, plan: AclPlan) -> None:
            super().write(
                path,
                AclPlan(
                    owner=plan.owner,
                    protected=True,
                    aces=(AclAce(trustee="not-a-sid", rights=FILE_ALL_ACCESS, allow=True),),
                ),
            )

    backend = WindowsAclSecureFile(native=_BadPlan())
    leaf = tmp_path / "created-and-removed.bin"
    with pytest.raises(PageHandError) as caught:
        backend.harden(leaf, FileKind.FILE)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert not leaf.exists()


def test_real_inherited_protection_is_rejected_until_hardened(tmp_path: Path) -> None:
    backend = open_secure_file()
    parent = tmp_path / "plain"
    parent.mkdir()
    child = parent / "inherited.txt"
    child.write_bytes(b"x")

    if os.name == "nt":
        inherited = backend.verify(child)
        assert inherited.verified is False
        assert inherited.reason is not None
        assert "inherit" in inherited.reason
        hardened = backend.harden(child, FileKind.FILE)
        assert hardened.verified is True
    else:
        child.chmod(0o644)
        loose = backend.verify(child)
        assert loose.verified is False
        assert loose.mode == 0o644
        assert loose.reason is not None
        tightened = backend.harden(child, FileKind.FILE)
        assert tightened.verified is True
        assert stat.S_IMODE(child.stat().st_mode) == FILE_MODE

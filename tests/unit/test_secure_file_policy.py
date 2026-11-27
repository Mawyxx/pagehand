"""Secure-file policy — ACL allowlist, POSIX modes, fail-closed mapping, publish gate.

Every branch of the pure owner is exercised here: the Windows DACL is not "0600
equivalence", so the tests assert the exact floor (owner + SYSTEM + Administrators,
protected, no inherited ACE) rather than a fake mode.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.application.secure_file import (
    ADMINISTRATORS_SID,
    DIR_MODE,
    FILE_ALL_ACCESS,
    FILE_MODE,
    SYSTEM_SID,
    AclAce,
    AclPlan,
    FileKind,
    SecureFileGuard,
    acl_is_private,
    mode_is_private,
    permission_unverified,
    posix_mode,
    private_acl,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.secure_file import BackendFacts, FileSecurity


def _owner() -> str:
    return "S-1-5-21-1000-2000-3000-1001"


def _full(trustee: str, *, inherited: bool = False) -> AclAce:
    return AclAce(trustee=trustee, rights=FILE_ALL_ACCESS, allow=True, inherited=inherited)


def _plan(*aces: AclAce, protected: bool = True, present: bool = True) -> AclPlan:
    return AclPlan(owner=_owner(), protected=protected, aces=aces, dacl_present=present)


def test_posix_policy_is_exactly_0600_file_and_0700_dir() -> None:
    assert FILE_MODE == 0o600
    assert DIR_MODE == 0o700
    assert posix_mode(FileKind.FILE) == 0o600
    assert posix_mode(FileKind.DIR) == 0o700
    assert mode_is_private(0o600, FileKind.FILE) is True
    assert mode_is_private(0o400, FileKind.FILE) is False
    assert mode_is_private(0o700, FileKind.DIR) is True
    assert mode_is_private(0o750, FileKind.DIR) is False


def test_private_acl_is_owner_system_administrators_full_control() -> None:
    plan = private_acl(_owner())
    assert plan.protected is True
    assert plan.dacl_present is True
    assert [ace.trustee for ace in plan.aces] == [_owner(), SYSTEM_SID, ADMINISTRATORS_SID]
    assert {ace.rights for ace in plan.aces} == {FILE_ALL_ACCESS}
    assert acl_is_private(plan) is True
    assert plan.allowlist() == (_owner(), SYSTEM_SID, ADMINISTRATORS_SID)


def test_private_acl_can_mark_directory_aces_inheritable() -> None:
    plan = private_acl(_owner(), inherit=True)
    assert all(ace.inherit for ace in plan.aces)
    assert acl_is_private(plan) is True


def test_acl_requires_present_and_protected_dacl() -> None:
    complete = (_full(_owner()), _full(SYSTEM_SID), _full(ADMINISTRATORS_SID))
    assert acl_is_private(_plan(*complete, present=False)) is False
    assert acl_is_private(_plan(*complete, protected=False)) is False


def test_acl_rejects_any_inherited_ace() -> None:
    plan = _plan(
        _full(_owner()),
        _full(SYSTEM_SID, inherited=True),
        _full(ADMINISTRATORS_SID),
    )
    assert acl_is_private(plan) is False


def test_acl_rejects_deny_and_unexpected_allow_trustee() -> None:
    deny = AclAce(trustee=_owner(), rights=FILE_ALL_ACCESS, allow=False)
    assert acl_is_private(_plan(deny, _full(SYSTEM_SID), _full(ADMINISTRATORS_SID))) is False
    stranger = _full("S-1-5-21-9999-8888-7777-1002")
    assert (
        acl_is_private(
            _plan(_full(_owner()), _full(SYSTEM_SID), _full(ADMINISTRATORS_SID), stranger)
        )
        is False
    )


def test_acl_rejects_a_missing_or_partial_full_grant() -> None:
    partial = AclAce(trustee=SYSTEM_SID, rights=0x1, allow=True)
    assert acl_is_private(_plan(_full(_owner()), partial, _full(ADMINISTRATORS_SID))) is False
    assert acl_is_private(_plan(_full(_owner()), _full(ADMINISTRATORS_SID))) is False


def test_permission_error_maps_to_one_named_code_with_optional_path() -> None:
    bare = permission_unverified("no NTFS")
    assert bare.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert bare.details == {"reason": "no NTFS"}
    located = permission_unverified("mode mismatch", path="C:/x")
    assert located.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert located.details == {"reason": "mode mismatch", "path": "C:/x"}


class _FakeSecure:
    def __init__(self, security: FileSecurity) -> None:
        self.security = security
        self.hardened: list[tuple[Path, FileKind]] = []

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        self.hardened.append((path, kind))
        return self.security

    def verify(self, path: Path) -> FileSecurity:
        return self.security

    def facts(self) -> BackendFacts:
        return BackendFacts("posix_mode", True, "fake")


def test_guard_returns_verified_facts_and_delegates_hardening() -> None:
    security = FileSecurity("posix_mode", 0o600, True, 0o600, ())
    secure = _FakeSecure(security)
    guard = SecureFileGuard(secure)
    assert guard.prove(Path("a"), FileKind.FILE) is security
    assert guard.harden(Path("d"), FileKind.DIR) is security
    assert secure.hardened == [(Path("d"), FileKind.DIR)]
    assert guard.facts().mechanism == "posix_mode"


def test_guard_refuses_unverified_facts_with_reason_and_default_reason() -> None:
    with_reason = FileSecurity("windows_acl", FILE_ALL_ACCESS, False, None, (), "inherited ACE")
    with pytest.raises(PageHandError) as caught:
        SecureFileGuard(_FakeSecure(with_reason)).prove(Path("a"), FileKind.FILE)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert caught.value.details["reason"] == "inherited ACE"

    silent = FileSecurity("windows_acl", FILE_ALL_ACCESS, False, None, ())
    with pytest.raises(PageHandError) as caught:
        SecureFileGuard(_FakeSecure(silent)).prove(Path("a"), FileKind.FILE)
    assert caught.value.details["reason"] == "protection is unproven"


def test_verify_private_leaf_is_the_one_read_gate(tmp_path: Path) -> None:
    from pagehand.adapters.fs.secure_file import verify_private_leaf

    leaf = tmp_path / "leaf.bin"
    leaf.write_bytes(b"x")
    good = FileSecurity("posix_mode", 0o600, True, 0o600, ())
    assert verify_private_leaf(_FakeSecure(good), leaf) is good

    bad = FileSecurity("posix_mode", 0o600, False, 0o644, (), "0644 is not private")
    with pytest.raises(PageHandError) as caught:
        verify_private_leaf(_FakeSecure(bad), leaf)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert caught.value.details["reason"] == "0644 is not private"


def test_guard_asserts_the_requested_kind(tmp_path: Path) -> None:
    security = FileSecurity("posix_mode", 0o600, True, 0o600, ())
    guard = SecureFileGuard(_FakeSecure(security))
    directory = tmp_path / "dir"
    directory.mkdir()
    with pytest.raises(PageHandError) as caught:
        guard.prove(directory, FileKind.FILE)
    assert "path kind is dir" in str(caught.value.details["reason"])

    leaf = tmp_path / "leaf.bin"
    leaf.write_bytes(b"x")
    with pytest.raises(PageHandError) as caught:
        guard.prove(leaf, FileKind.DIR)
    assert "path kind is file" in str(caught.value.details["reason"])
    assert guard.prove(leaf, FileKind.FILE) is security

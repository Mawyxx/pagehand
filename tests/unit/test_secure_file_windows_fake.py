"""Windows ACL backend — injected kernel32 facade, every branch of set/read/verify.

The fake native is a small state machine: it starts with an inheriting DACL (the
normal temp-file fact), records every write, and can be told to keep an unexpected
ACE, fail a SID lookup, report a non-NTFS volume, or fail the descriptor read.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from pagehand.adapters.win.acl_backend import WindowsAclSecureFile
from pagehand.adapters.win.acl_native import AclError
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import (
    ADMINISTRATORS_SID,
    FILE_ALL_ACCESS,
    SYSTEM_SID,
    AclAce,
    AclPlan,
    FileKind,
)

OWNER = "S-1-5-21-1000-2000-3000-1001"


def _full(trustee: str, *, inherited: bool = False) -> AclAce:
    return AclAce(trustee=trustee, rights=FILE_ALL_ACCESS, allow=True, inherited=inherited)


class FakeNative:
    def __init__(
        self,
        *,
        filesystem: str = "NTFS",
        plan: AclPlan | None = None,
        extra_after_write: AclAce | None = None,
        deny_after_write: bool = False,
        sid_failure: bool = False,
        read_failure: bool = False,
        write_failure: bool = False,
        owner: str = OWNER,
        protected_after_write: bool = True,
        dacl_after_write: bool = True,
        partial_after_write: bool = False,
    ) -> None:
        self.filesystem_name = filesystem
        self.plan = plan or AclPlan(
            owner=owner,
            protected=False,
            aces=(_full(SYSTEM_SID, inherited=True), _full(ADMINISTRATORS_SID, inherited=True)),
        )
        self.extra_after_write = extra_after_write
        self.deny_after_write = deny_after_write
        self.sid_failure = sid_failure
        self.read_failure = read_failure
        self.write_failure = write_failure
        self.owner = owner
        self.protected_after_write = protected_after_write
        self.dacl_after_write = dacl_after_write
        self.partial_after_write = partial_after_write
        self.writes: list[AclPlan] = []

    def filesystem(self, path: Path) -> str:
        return self.filesystem_name

    def read(self, path: Path) -> AclPlan:
        if self.read_failure:
            raise AclError("descriptor unreadable", code=5)
        return self.plan

    def write(self, path: Path, plan: AclPlan) -> None:
        if self.write_failure:
            raise AclError("access denied while applying the DACL", code=5)
        self.writes.append(plan)
        aces: tuple[AclAce, ...] = tuple(
            replace(ace, rights=0x1)
            if self.partial_after_write and ace.trustee == SYSTEM_SID
            else ace
            for ace in plan.aces
        )
        if self.extra_after_write is not None:
            aces = (*aces, self.extra_after_write)
        if self.deny_after_write:
            aces = (
                AclAce(trustee=OWNER, rights=FILE_ALL_ACCESS, allow=False),
                *aces,
            )
        self.plan = AclPlan(
            owner=self.owner,
            protected=self.protected_after_write,
            aces=aces,
            dacl_present=self.dacl_after_write,
        )

    def sid(self, account: str) -> str:
        if self.sid_failure:
            raise AclError("SID lookup failed", code=1332)
        return account


def _backend(**kwargs: object) -> tuple[WindowsAclSecureFile, FakeNative]:
    native = FakeNative(**kwargs)  # type: ignore[arg-type]
    return WindowsAclSecureFile(native=native), native


def test_set_and_verify_writes_owner_system_administrators(tmp_path: Path) -> None:
    backend, native = _backend()
    target = tmp_path / "secret.bin"
    facts = backend.harden(target, FileKind.FILE)
    assert facts.verified is True
    assert facts.mechanism == "windows_acl"
    assert facts.mode is None
    assert facts.requested == FILE_ALL_ACCESS
    assert len(native.writes) == 1
    written = native.writes[0]
    assert written.protected is True
    assert [(ace.trustee, ace.rights, ace.inherit) for ace in written.aces] == [
        (OWNER, FILE_ALL_ACCESS, False),
        (SYSTEM_SID, FILE_ALL_ACCESS, False),
        (ADMINISTRATORS_SID, FILE_ALL_ACCESS, False),
    ]
    assert target.is_file()
    assert backend.verify(target).verified is True


def test_directory_write_marks_aces_inheritable_and_creates_the_dir(tmp_path: Path) -> None:
    backend, native = _backend()
    target = tmp_path / "private"
    facts = backend.harden(target, FileKind.DIR)
    assert facts.verified is True
    assert target.is_dir()
    assert all(ace.inherit for ace in native.writes[0].aces)


def test_inherited_aces_are_replaced_by_one_protected_dacl(tmp_path: Path) -> None:
    backend, native = _backend()
    target = tmp_path / "inherited.bin"
    target.write_bytes(b"x")
    assert backend.verify(target).verified is False
    facts = backend.harden(target, FileKind.FILE)
    assert facts.verified is True
    assert all(not ace.inherited for ace in native.plan.aces)
    labels = backend.verify(target).aces
    assert all(label.endswith(":explicit") for label in labels)


def test_unexpected_allow_ace_fails_closed(tmp_path: Path) -> None:
    stranger = _full("S-1-5-21-9999-8888-7777-1002")
    backend, native = _backend(extra_after_write=stranger)
    with pytest.raises(PageHandError) as caught:
        backend.harden(tmp_path / "x.bin", FileKind.FILE)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert "unexpected trustee" in str(caught.value.details["reason"])
    assert native.writes


def test_deny_ace_fails_closed(tmp_path: Path) -> None:
    backend, _native = _backend(deny_after_write=True)
    target = tmp_path / "x.bin"
    with pytest.raises(PageHandError) as caught:
        backend.harden(target, FileKind.FILE)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert not target.exists()


def test_native_write_failure_is_named_and_removes_the_leaf(tmp_path: Path) -> None:
    backend, native = _backend(write_failure=True)
    target = tmp_path / "denied.bin"
    with pytest.raises(PageHandError) as caught:
        backend.harden(target, FileKind.FILE)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert "access denied" in str(caught.value.details["reason"])
    assert native.writes == []
    assert not target.exists()


def test_native_write_failure_keeps_a_preexisting_leaf(tmp_path: Path) -> None:
    backend, _native = _backend(write_failure=True)
    target = tmp_path / "inherited.bin"
    target.write_bytes(b"old")
    with pytest.raises(PageHandError) as caught:
        backend.harden(target, FileKind.FILE)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert target.read_bytes() == b"old"


def test_remaining_unprotected_or_absent_dacl_fails_closed(tmp_path: Path) -> None:
    unprotected, _ = _backend(protected_after_write=False)
    with pytest.raises(PageHandError) as caught:
        unprotected.harden(tmp_path / "a.bin", FileKind.FILE)
    assert "not protected" in str(caught.value.details["reason"])

    empty, _ = _backend(dacl_after_write=False)
    with pytest.raises(PageHandError) as caught:
        empty.harden(tmp_path / "b.bin", FileKind.FILE)
    assert "no DACL" in str(caught.value.details["reason"])


def test_partial_full_grant_fails_closed(tmp_path: Path) -> None:
    backend, _ = _backend(partial_after_write=True)
    with pytest.raises(PageHandError) as caught:
        backend.harden(tmp_path / "x.bin", FileKind.FILE)
    assert "missing full-control" in str(caught.value.details["reason"])


def test_sid_lookup_failure_fails_closed_before_write(tmp_path: Path) -> None:
    backend, native = _backend(sid_failure=True)
    with pytest.raises(PageHandError) as caught:
        backend.harden(tmp_path / "x.bin", FileKind.FILE)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert "SID lookup failed" in str(caught.value.details["reason"])
    assert native.writes == []


def test_non_ntfs_volume_fails_closed_before_write(tmp_path: Path) -> None:
    backend, native = _backend(filesystem="FAT32")
    target = tmp_path / "x.bin"
    with pytest.raises(PageHandError) as caught:
        backend.harden(target, FileKind.FILE)
    assert "cannot carry a verified DACL" in str(caught.value.details["reason"])
    assert native.writes == []
    assert not target.exists()


def test_unreadable_descriptor_is_named(tmp_path: Path) -> None:
    backend, _ = _backend(read_failure=True)
    with pytest.raises(PageHandError) as caught:
        backend.verify(tmp_path / "x.bin")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert "descriptor unreadable" in str(caught.value.details["reason"])


def test_ownerless_file_fails_closed(tmp_path: Path) -> None:
    backend, _ = _backend(owner="")
    with pytest.raises(PageHandError) as caught:
        backend.harden(tmp_path / "x.bin", FileKind.FILE)
    assert "no readable owner" in str(caught.value.details["reason"])


def test_facts_report_volume_availability_and_native_failure() -> None:
    backend, _ = _backend()
    facts = backend.facts()
    assert facts.mechanism == "windows_acl"
    assert facts.available is True
    assert "NTFS" in facts.detail

    class _BrokenVolume(FakeNative):
        def filesystem(self, path: Path) -> str:
            raise AclError("volume probe failed")

    broken = WindowsAclSecureFile(native=_BrokenVolume())
    assert broken.facts().available is False
    assert broken.facts().detail == "volume probe failed"


def test_verify_reason_names_missing_grants() -> None:
    plan = AclPlan(
        owner=OWNER,
        protected=True,
        aces=(_full(OWNER),),
        dacl_present=True,
    )
    backend = WindowsAclSecureFile(native=FakeNative(plan=plan))
    facts = backend.verify(Path("x"))
    assert facts.verified is False
    assert facts.reason is not None
    assert "missing full-control" in facts.reason

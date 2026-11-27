"""Windows ACL native bindings — the single ctypes composition point (A16 FFI).

Every native call site has a ``# SAFETY:`` block; Windows-owned buffers (descriptors,
built ACLs, SIDs) are freed with ``LocalFree`` in ``finally``. No ``icacls``/subprocess.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path

from pagehand.adapters.win.acl_common import (
    ACCESS_ALLOWED_ACE_TYPE,
    ACCESS_DENIED_ACE_TYPE,
    ACL_SIZE_INFORMATION_CLASS,
    DACL_SECURITY_INFORMATION,
    DENY_ACCESS,
    ERROR_SUCCESS,
    FILESYSTEM_NAME_CHARS,
    INHERIT_CHILDREN,
    INHERITED_ACE,
    NO_INHERITANCE,
    OWNER_SECURITY_INFORMATION,
    PROTECTED_DACL_SECURITY_INFORMATION,
    SE_DACL_PROTECTED,
    SE_FILE_OBJECT,
    SET_ACCESS,
    TRUSTEE_IS_SID,
    TRUSTEE_IS_UNKNOWN,
    VOLUME_NAME_CHARS,
    AclError,
)
from pagehand.domain.secure_file import FILE_ALL_ACCESS, AclAce, AclPlan

_B = wintypes.BYTE
_W = wintypes.WORD
_D = wintypes.DWORD


class _AclSizeInformation(ctypes.Structure):
    _fields_ = [("AceCount", _D), ("AclBytesInUse", _D), ("AclBytesFree", _D)]


class _AceHeader(ctypes.Structure):
    _fields_ = [("AceType", _B), ("AceFlags", _B), ("AceSize", _W)]


class _AccessAllowedAce(ctypes.Structure):
    _fields_ = [("Header", _AceHeader), ("Mask", _D), ("SidStart", _D)]


class _TrusteeW(ctypes.Structure):
    pass


_TrusteeW._fields_ = [
    ("pMultipleTrustee", ctypes.POINTER(_TrusteeW)),
    ("MultipleTrusteeOperation", _D),
    ("TrusteeForm", _D),
    ("TrusteeType", _D),
    ("ptstrName", wintypes.LPWSTR),
]


class _ExplicitAccessW(ctypes.Structure):
    _fields_ = [
        ("grfAccessPermissions", _D),
        ("grfAccessMode", _D),
        ("grfInheritance", _D),
        ("Trustee", _TrusteeW),
    ]


_PVOID = ctypes.POINTER(ctypes.c_void_p)
_HANDLE = ctypes.c_void_p
_LPWSTR = wintypes.LPWSTR
_DWORD = wintypes.DWORD
_ULONG = wintypes.ULONG
_BOOL = wintypes.BOOL
_WORD_PTR = ctypes.POINTER(wintypes.WORD)
_DWORD_PTR = ctypes.POINTER(wintypes.DWORD)
_LPWSTR_PTR = ctypes.POINTER(wintypes.LPWSTR)
_ENTRIES = ctypes.POINTER(_ExplicitAccessW)


def _proto(library: object, name: str, argtypes: list[object], restype: object) -> None:
    # SAFETY: only sets the documented prototype; it never calls the function.
    function = getattr(library, name)
    function.argtypes = argtypes
    function.restype = restype


class _Api:
    """Resolved DLL handles and prototypes; one instance per call, no global state."""

    def __init__(self) -> None:
        # SAFETY: the Win32 DLLs are loaded by name from the system directory; the
        # prototypes below are the documented advapi32/kernel32 signatures. Wrong
        # argtypes would corrupt the stack, so every pointer parameter is c_void_p.
        loader = getattr(ctypes, "WinDLL", None)
        if loader is None:
            raise AclError("Win32 DLL loading is unavailable on this platform")
        advapi = loader("advapi32", use_last_error=True)
        kernel = loader("kernel32", use_last_error=True)
        _proto(
            advapi,
            "GetNamedSecurityInfoW",
            [_LPWSTR, _DWORD, _DWORD, _PVOID, _PVOID, _PVOID, _PVOID, _PVOID],
            _DWORD,
        )
        _proto(
            advapi,
            "SetNamedSecurityInfoW",
            [_LPWSTR, _DWORD, _DWORD, _HANDLE, _HANDLE, _HANDLE, _HANDLE],
            _DWORD,
        )
        _proto(advapi, "SetEntriesInAclW", [_ULONG, _ENTRIES, _HANDLE, _PVOID], _DWORD)
        _proto(advapi, "GetAclInformation", [_HANDLE, _HANDLE, _DWORD, _DWORD], _BOOL)
        _proto(advapi, "GetAce", [_HANDLE, _DWORD, _PVOID], _BOOL)
        _proto(advapi, "GetSecurityDescriptorControl", [_HANDLE, _WORD_PTR, _DWORD_PTR], _BOOL)
        _proto(advapi, "ConvertSidToStringSidW", [_HANDLE, _LPWSTR_PTR], _BOOL)
        _proto(advapi, "ConvertStringSidToSidW", [_LPWSTR, _PVOID], _BOOL)
        _proto(kernel, "GetVolumePathNameW", [_LPWSTR, _LPWSTR, _DWORD], _BOOL)
        _proto(
            kernel,
            "GetVolumeInformationW",
            [_LPWSTR, _LPWSTR, _DWORD, _DWORD_PTR, _DWORD_PTR, _DWORD_PTR, _LPWSTR, _DWORD],
            _BOOL,
        )
        _proto(kernel, "LocalFree", [_HANDLE], _HANDLE)
        self.advapi = advapi
        self.kernel = kernel


class CtypesAcl:
    """The production ``NativeAcl`` facade; tests inject a pure-Python fake instead."""

    def filesystem(self, path: Path) -> str:
        # SAFETY: both buffers are caller-owned ctypes arrays; the calls only write
        # within the declared character capacity and never free caller memory.
        api = _Api()
        volume = ctypes.create_unicode_buffer(VOLUME_NAME_CHARS)
        if not api.kernel.GetVolumePathNameW(str(path), volume, VOLUME_NAME_CHARS):
            raise AclError("volume path could not be resolved", code=_last_error())
        name = ctypes.create_unicode_buffer(FILESYSTEM_NAME_CHARS)
        if not api.kernel.GetVolumeInformationW(
            volume, None, 0, None, None, None, name, FILESYSTEM_NAME_CHARS
        ):
            raise AclError("volume filesystem could not be read", code=_last_error())
        return str(name.value).upper()

    def read(self, path: Path) -> AclPlan:
        # SAFETY: ppSecurityDescriptor receives one LocalAlloc'd descriptor; it is
        # released with LocalFree in the finally block on every exit path.
        api = _Api()
        owner = ctypes.c_void_p()
        dacl = ctypes.c_void_p()
        descriptor = ctypes.c_void_p()
        try:
            code = api.advapi.GetNamedSecurityInfoW(
                str(path),
                SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                ctypes.byref(owner),
                None,
                ctypes.byref(dacl),
                None,
                ctypes.byref(descriptor),
            )
            if code != ERROR_SUCCESS:
                raise AclError("security descriptor could not be read", code=code)
            protected = _is_protected(descriptor)
            return AclPlan(
                owner=_sid_to_string(owner),
                protected=protected,
                aces=_aces(dacl),
                dacl_present=bool(dacl.value),
            )
        finally:
            api.kernel.LocalFree(descriptor)

    def write(self, path: Path, plan: AclPlan) -> None:
        # SAFETY: SetEntriesInAclW allocates the new ACL; each SID from
        # ConvertStringSidToSidW is LocalAlloc'd. All four are freed with LocalFree
        # in finally blocks after SetNamedSecurityInfoW has copied them.
        api = _Api()
        entries = (_ExplicitAccessW * len(plan.aces))()
        sids: list[ctypes.c_void_p] = []
        new_acl = ctypes.c_void_p()
        try:
            for index, ace in enumerate(plan.aces):
                sid = ctypes.c_void_p()
                if not api.advapi.ConvertStringSidToSidW(ace.trustee, ctypes.byref(sid)):
                    raise AclError("trustee SID could not be parsed", code=_last_error())
                sids.append(sid)
                entries[index].grfAccessPermissions = ace.rights
                entries[index].grfAccessMode = SET_ACCESS if ace.allow else DENY_ACCESS
                entries[index].grfInheritance = INHERIT_CHILDREN if ace.inherit else NO_INHERITANCE
                entries[index].Trustee.TrusteeForm = TRUSTEE_IS_SID
                entries[index].Trustee.TrusteeType = TRUSTEE_IS_UNKNOWN
                entries[index].Trustee.ptstrName = ctypes.cast(sid, wintypes.LPWSTR)
            code = api.advapi.SetEntriesInAclW(len(plan.aces), entries, None, ctypes.byref(new_acl))
            if code != ERROR_SUCCESS:
                raise AclError("private ACL could not be built", code=code)
            code = api.advapi.SetNamedSecurityInfoW(
                str(path),
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
                None,
                None,
                new_acl,
                None,
            )
            if code != ERROR_SUCCESS:
                raise AclError("private ACL could not be applied", code=code)
        finally:
            api.kernel.LocalFree(new_acl)
            for sid in sids:
                api.kernel.LocalFree(sid)

    def sid(self, account: str) -> str:
        # SAFETY: ConvertStringSidToSidW returns one LocalAlloc'd SID; it is released
        # with LocalFree in the finally block after its string form is copied.
        api = _Api()
        sid = ctypes.c_void_p()
        try:
            if not api.advapi.ConvertStringSidToSidW(account, ctypes.byref(sid)):
                raise AclError(f"SID lookup failed for {account}", code=_last_error())
            return _sid_to_string(sid)
        finally:
            api.kernel.LocalFree(sid)


def _sid_to_string(sid: ctypes.c_void_p) -> str:
    # SAFETY: ConvertSidToStringSidW returns one LocalAlloc'd string; LocalFree runs
    # in the finally block and the Python str is copied before it is released.
    api = _Api()
    text = wintypes.LPWSTR()
    try:
        if not sid.value or not api.advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise AclError("SID could not be formatted", code=_last_error())
        return str(text.value)
    finally:
        api.kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))


def _is_protected(descriptor: ctypes.c_void_p) -> bool:
    # SAFETY: GetSecurityDescriptorControl only reads the caller-owned descriptor;
    # both out parameters are stack WORD/DWORD values.
    api = _Api()
    control = wintypes.WORD()
    revision = wintypes.DWORD()
    if not api.advapi.GetSecurityDescriptorControl(
        descriptor, ctypes.byref(control), ctypes.byref(revision)
    ):
        raise AclError("security descriptor control could not be read", code=_last_error())
    return bool(control.value & SE_DACL_PROTECTED)


def _aces(dacl: ctypes.c_void_p) -> tuple[AclAce, ...]:
    # SAFETY: GetAce returns a pointer inside the descriptor's ACL allocation, not a
    # new allocation; it is only read here and never freed by this module.
    api = _Api()
    size = _AclSizeInformation()
    if not api.advapi.GetAclInformation(
        dacl, ctypes.byref(size), ctypes.sizeof(size), ACL_SIZE_INFORMATION_CLASS
    ):
        raise AclError("ACL size could not be read", code=_last_error())
    found: list[AclAce] = []
    for index in range(int(size.AceCount)):
        ace_ptr = ctypes.c_void_p()
        if not api.advapi.GetAce(dacl, index, ctypes.byref(ace_ptr)):
            raise AclError("ACL entry could not be read", code=_last_error())
        header = ctypes.cast(ace_ptr, ctypes.POINTER(_AceHeader)).contents
        if header.AceType not in {ACCESS_ALLOWED_ACE_TYPE, ACCESS_DENIED_ACE_TYPE}:
            raise AclError("unsupported ACL entry type", code=int(header.AceType))
        ace = ctypes.cast(ace_ptr, ctypes.POINTER(_AccessAllowedAce)).contents
        sid = ctypes.cast(
            ctypes.addressof(ace) + _AccessAllowedAce.SidStart.offset, ctypes.c_void_p
        )
        found.append(
            AclAce(
                trustee=_sid_to_string(sid),
                rights=int(ace.Mask) & FILE_ALL_ACCESS,
                allow=header.AceType == ACCESS_ALLOWED_ACE_TYPE,
                inherited=bool(header.AceFlags & INHERITED_ACE),
            )
        )
    return tuple(found)


def _last_error() -> int | None:
    getter = getattr(ctypes, "get_last_error", None)
    return int(getter()) if callable(getter) else None

"""Windows ACL constants and the native failure class (no ctypes import)."""

from __future__ import annotations

SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION = 0x00000001
DACL_SECURITY_INFORMATION = 0x00000004
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
ACL_SIZE_INFORMATION_CLASS = 2
SE_DACL_PROTECTED = 0x1000
ACCESS_ALLOWED_ACE_TYPE = 0
ACCESS_DENIED_ACE_TYPE = 1
INHERITED_ACE = 0x10
SET_ACCESS = 2
DENY_ACCESS = 3
NO_INHERITANCE = 0
INHERIT_CHILDREN = 0x03
TRUSTEE_IS_SID = 0
TRUSTEE_IS_UNKNOWN = 0
ERROR_SUCCESS = 0
VOLUME_NAME_CHARS = 261
FILESYSTEM_NAME_CHARS = 261


class AclError(RuntimeError):
    """A native ACL operation failed; the caller maps it to a named fail-closed error."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


__all__ = ["AclError"]

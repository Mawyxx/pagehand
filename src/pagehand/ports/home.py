"""ProfileHome port — persistent context directory ownership (0700 / protected DACL)."""

from __future__ import annotations

from typing import Protocol


class ProfileHome(Protocol):
    def ensure(self, profile_id: str) -> str: ...

    def exists(self, profile_id: str) -> bool: ...

    def remove(self, profile_id: str) -> None: ...

    def copy(self, source_id: str, target_id: str) -> str: ...

"""Environment passphrase source — never accepts a passphrase as a tool argument."""

from __future__ import annotations

import re
from collections.abc import Mapping

from pagehand.domain.errors import ErrorCode, PageHandError

DEFAULT_VAR = "PAGEHAND_PASSPHRASE"
MIN_PASSPHRASE = 8
_VAR = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")


class EnvPassphrase:
    def __init__(self, env: Mapping[str, str], *, default_var: str = DEFAULT_VAR) -> None:
        self._env = env
        self._default_var = default_var

    def resolve(self, ref: str | None) -> bytes:
        name = self._default_var if ref is None else ref
        if _VAR.fullmatch(name) is None:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "passphrase_ref must be an environment variable name",
                details={"param": "passphrase_ref"},
            )
        value = self._env.get(name, "")
        if len(value) < MIN_PASSPHRASE:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "bundle passphrase is missing or too short",
                details={"param": name, "min": MIN_PASSPHRASE},
            )
        return value.encode("utf-8")

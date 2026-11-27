"""Deterministic passphrase and secret-source fakes — values never in tool args."""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.domain.errors import ErrorCode, PageHandError


class FakePassphrase:
    def __init__(
        self, passphrases: Mapping[str, str] | None = None, default: str = "test-passphrase"
    ) -> None:
        self.passphrases = dict(passphrases or {})
        self.default = default

    def resolve(self, ref: str | None) -> bytes:
        if ref is not None and ref not in self.passphrases:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "passphrase reference is unknown",
                details={"param": "passphrase_ref"},
            )
        value = self.default if ref is None else self.passphrases[ref]
        return value.encode("utf-8")


class FakeSecretSource:
    def __init__(self, values: Mapping[str, str] | None = None) -> None:
        self.values = dict(values or {})
        self.calls: list[tuple[str, str]] = []

    def resolve(self, *, source: str, ref: str) -> bytes:
        self.calls.append((source, ref))
        key = f"{source}:{ref}"
        if key not in self.values:
            raise PageHandError(
                ErrorCode.SECRET_HANDLE_INVALID,
                "secret source is empty",
                details={"param": ref},
            )
        return self.values[key].encode("utf-8")

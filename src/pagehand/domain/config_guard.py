"""Dangerous-flag config guard — one owner for prod/staging refusal.

Why: a test/dev flag that reaches production silently disables a protection. The
decision "dangerous flag + protected env → refuse to start" is written once here;
config parsing and the key-backend chain call this owner instead of copying the
check (A46/K3, T-406).
"""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.domain.errors import ErrorCode, PageHandError

PROTECTED_ENVS = frozenset({"production", "staging"})
DANGEROUS_FLAGS = frozenset({"PAGEHAND_DEV_KEYS", "PAGEHAND_TESTING_MODE"})
DANGEROUS_PREFIXES = ("TESTING_", "DEV_", "INSECURE_", "FAIL_OPEN_", "BYPASS_")
_TRUE = frozenset({"1", "true", "yes", "on"})


def normalize_env(raw: object) -> str:
    return str(raw or "development").strip().lower()


def protected(app_env: object) -> bool:
    return normalize_env(app_env) in PROTECTED_ENVS


def enabled(value: object) -> bool:
    return isinstance(value, str) and value.strip().lower() in _TRUE


def dangerous_flags(env: Mapping[str, str]) -> tuple[str, ...]:
    """Every truthy dangerous flag, including prefix-style test/bypass switches."""
    found: list[str] = []
    for key, value in env.items():
        name = key.upper()
        if not enabled(value):
            continue
        if name in DANGEROUS_FLAGS or name.startswith(DANGEROUS_PREFIXES):
            found.append(name)
    return tuple(sorted(found))


def assert_safe_env(env: Mapping[str, str]) -> None:
    """Fail closed: a protected environment may not carry a dangerous flag."""
    app_env = normalize_env(env.get("PAGEHAND_APP_ENV"))
    if app_env not in PROTECTED_ENVS:
        return
    flags = dangerous_flags(env)
    if flags:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            f"{', '.join(flags)} is forbidden in production/staging",
            details={"param": flags[0], "app_env": app_env, "flags": list(flags)},
        )


def assert_no_env_backend(app_env: object) -> None:
    """The plaintext env key backend is development-only, flag or not."""
    if not protected(app_env):
        return
    raise PageHandError(
        ErrorCode.CONFIG_INVALID,
        "PAGEHAND_DEV_KEYS is forbidden in production/staging",
        details={"param": "PAGEHAND_DEV_KEYS", "app_env": normalize_env(app_env)},
    )


__all__ = [
    "DANGEROUS_FLAGS",
    "DANGEROUS_PREFIXES",
    "PROTECTED_ENVS",
    "assert_no_env_backend",
    "assert_safe_env",
    "dangerous_flags",
    "normalize_env",
    "protected",
]

"""Transport client-certificate validation — jailed path plus a key reference.

The path is jailed lexically (``..`` and absolute escapes -> POLICY_BLOCKED);
the adapter repeats the check after resolving symlinks. TLS verification and the
minimum version are fixed by policy, never by caller input (T-882).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from pagehand.domain.transport_bounds import TransportBounds
from pagehand.domain.transport_policy import (
    _check_ref,
    _mapping,
    _reject_unknown,
    _required,
    blocked,
)
from pagehand.domain.transport_types import ClientCertConfig

_CERT_FIELDS = frozenset({"cert", "key_ref", "ca_bundle"})


def build_client_cert(
    raw: Mapping[str, object],
    *,
    bounds: TransportBounds | None = None,
    cert_root: str = "runtime/certs",
) -> ClientCertConfig:
    limits = bounds or TransportBounds()
    entry = _mapping(raw, "client_cert")
    _reject_unknown(entry, _CERT_FIELDS, "client_cert")
    cert = _required(entry.get("cert"), "cert", max_chars=limits.cert_path_max)
    key_ref = _check_ref(entry.get("key_ref"), param="key_ref", limit=limits.ref_max)
    ca_bundle = entry.get("ca_bundle")
    resolved_ca = None
    if ca_bundle is not None:
        raw_ca = _required(ca_bundle, "ca_bundle", max_chars=limits.cert_path_max)
        resolved_ca = _jail(raw_ca, cert_root=cert_root, param="ca_bundle")
    return ClientCertConfig(
        cert=_jail(cert, cert_root=cert_root, param="cert"),
        key_ref=key_ref,
        ca_bundle=resolved_ca,
    )


def _jail(value: str, *, cert_root: str, param: str) -> str:
    candidate = Path(value)
    if ".." in candidate.parts:
        raise blocked(f"{param} path escapes its jail", param=param, reason="path_escape")
    if candidate.is_absolute():
        root_abs = Path(*Path(cert_root).absolute().parts)
        normalized = Path(*candidate.parts)
        if root_abs not in normalized.parents:
            raise blocked(f"{param} path escapes its jail", param=param, reason="path_escape")
        return str(normalized)
    root = Path(cert_root)
    rooted = candidate if candidate.parts[: len(root.parts)] == root.parts else root / candidate
    normalized = Path(*rooted.parts)
    if root not in normalized.parents:
        raise blocked(f"{param} path escapes its jail", param=param, reason="path_escape")
    return str(normalized)


__all__ = ["build_client_cert"]

"""Certificate inspector — jailed path, validity window and best-effort key match.

Why: a client certificate must fail closed before a request. This adapter reads
the cert, parses ``notBefore``/``notAfter`` from DER without a new dependency,
and — only when a key *path* can be resolved — asks the stdlib TLS stack whether
the key matches the cert. No handshake is attempted, no private key bytes are
returned, and the resolved path is re-checked against the cert jail (the domain
check was lexical).
"""

from __future__ import annotations

import base64
import binascii
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pagehand.domain.transport_types import CertificateFacts

KeyPathResolver = Callable[[str], str | None]


class SslCertificateInspector:
    def __init__(
        self,
        *,
        cert_root: str = "runtime/certs",
        key_path_resolver: KeyPathResolver | None = None,
    ) -> None:
        self._root = Path(cert_root)
        self._key_path = key_path_resolver

    def inspect(self, cert_path: str, key_ref: str) -> CertificateFacts:
        target = self._jailed(cert_path)
        if target is None:
            return _parse_error("cert_outside_jail")
        try:
            raw = target.read_bytes()
        except OSError as exc:
            return _parse_error(f"cert_unreadable:{type(exc).__name__}")
        try:
            not_before, not_after = _validity(_der(raw))
        except (ValueError, IndexError, binascii.Error) as exc:
            return _parse_error(f"cert_parse:{type(exc).__name__}")
        matches = self._key_match(target, key_ref)
        return CertificateFacts(
            not_before_ms=not_before,
            not_after_ms=not_after,
            key_matches=matches,
        )

    def _jailed(self, cert_path: str) -> Path | None:
        try:
            candidate = Path(cert_path).resolve()
        except OSError:
            return None
        root = self._root.resolve()
        return candidate if root in candidate.parents else None

    def _key_match(self, cert: Path, key_ref: str) -> bool | None:
        if self._key_path is None:
            return None
        key_path = self._key_path(key_ref)
        if key_path is None:
            return None
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            context.load_cert_chain(certfile=str(cert), keyfile=key_path)
        except (ssl.SSLError, OSError):
            return False
        return True


def _parse_error(reason: str) -> CertificateFacts:
    return CertificateFacts(
        not_before_ms=None,
        not_after_ms=None,
        key_matches=None,
        parse_error=reason,
    )


def _der(raw: bytes) -> bytes:
    if raw.startswith(b"\x30"):
        return raw
    text = raw.decode("ascii", errors="strict")
    if "BEGIN CERTIFICATE" not in text:
        raise ValueError("not a certificate")
    body = text.split("BEGIN CERTIFICATE", 1)[1].split("END CERTIFICATE", 1)[0]
    return base64.b64decode("".join(body.split()))


def _item(data: bytes, offset: int) -> tuple[int, bytes, int]:
    tag = data[offset]
    first = data[offset + 1]
    if first < 0x80:
        length = first
        start = offset + 2
    else:
        count = first & 0x7F
        if count == 0 or count > 4:
            raise ValueError("bad length")
        length = int.from_bytes(data[offset + 2 : offset + 2 + count], "big")
        start = offset + 2 + count
    end = start + length
    if end > len(data):
        raise ValueError("truncated")
    return tag, data[start:end], end


def _children(content: bytes) -> list[tuple[int, bytes]]:
    items: list[tuple[int, bytes]] = []
    offset = 0
    while offset < len(content):
        tag, body, offset = _item(content, offset)
        items.append((tag, body))
    return items


def _validity(der: bytes) -> tuple[int, int]:
    tag, certificate, _ = _item(der, 0)
    if tag != 0x30:
        raise ValueError("not a sequence")
    tbs_tag, tbs, _ = _item(certificate, 0)
    if tbs_tag != 0x30:
        raise ValueError("not a tbs certificate")
    fields = _children(tbs)
    index = 1 if fields and fields[0][0] == 0xA0 else 0
    validity = fields[index + 3]
    if validity[0] != 0x30:
        raise ValueError("not a validity sequence")
    times = _children(validity[1])
    if len(times) != 2:
        raise ValueError("bad validity")
    return (_time_ms(times[0]), _time_ms(times[1]))


def _time_ms(item: tuple[int, bytes]) -> int:
    tag, body = item
    text = body.decode("ascii")
    if tag == 0x17:
        year = 2000 + int(text[0:2]) if int(text[0:2]) < 50 else 1900 + int(text[0:2])
        rest = text[2:]
    elif tag == 0x18:
        year = int(text[0:4])
        rest = text[4:]
    else:
        raise ValueError("not a time")
    rest = rest.rstrip("Z")
    moment = datetime(
        year,
        int(rest[0:2]),
        int(rest[2:4]),
        int(rest[4:6]),
        int(rest[6:8]),
        int(rest[8:10]),
        tzinfo=UTC,
    )
    return int(moment.timestamp() * 1_000)


__all__ = ["SslCertificateInspector"]

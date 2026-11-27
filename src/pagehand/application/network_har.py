"""HAR 1.2 entry serialization — pure mapping, complete values (ADR 0060).

The exporter owns byte bounds and body reads; this module only turns one
``NetworkRecord`` into one HAR entry. Headers keep their wire order and
duplicates, cookies keep their order, and nothing is masked. The journal stores
durations rather than wall-clock timestamps, so ``startedDateTime`` is the
export instant for every entry in the file; that is a stated approximation, not
an invented per-record time.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from urllib.parse import parse_qsl, urlsplit

from pagehand import __version__
from pagehand.domain.network import NetworkRecord

HAR_VERSION = "1.2"
HAR_SUFFIX = b"]}}"


def har_prefix() -> bytes:
    """The byte prefix of every HAR file written by this exporter."""
    creator = f'{{"name":"pagehand","version":"{__version__}"}}'
    return f'{{"log":{{"version":"{HAR_VERSION}","creator":{creator},"entries":['.encode()


def har_entry(
    record: NetworkRecord,
    *,
    started: str,
    response_text: str | None = None,
    request_text: str | None = None,
    response_comment: str | None = None,
    request_comment: str | None = None,
) -> dict[str, object]:
    """One complete HAR 1.2 entry; ``*_text`` is already base64 encoded."""
    total, timings = har_timings(record.timing)
    entry: dict[str, object] = {
        "startedDateTime": started,
        "time": total,
        "request": _request(record, request_text, request_comment),
        "response": _response(record, response_text, response_comment),
        "cache": {},
        "timings": timings,
        "_requestId": record.request_id,
        "_resourceType": record.resource_type,
    }
    entry.update(_entry_meta(record))
    return entry


def _request(
    record: NetworkRecord, request_text: str | None, request_comment: str | None
) -> dict[str, object]:
    request: dict[str, object] = {
        "method": record.method,
        "url": record.url,
        "httpVersion": "",
        "headers": har_headers(record.request_header_list),
        "queryString": har_query(record.url),
        "cookies": har_request_cookies(record.request_header_list),
        "headersSize": -1,
        "bodySize": record.request_bytes,
    }
    if request_text is not None:
        request["postData"] = {
            "mimeType": _content_type(record.request_header_list) or record.mime_type,
            "text": request_text,
            "encoding": "base64",
        }
    elif request_comment:
        request["_comment"] = request_comment
    return request


def _response(
    record: NetworkRecord, response_text: str | None, response_comment: str | None
) -> dict[str, object]:
    content: dict[str, object] = {
        "size": record.response_body.size,
        "mimeType": record.mime_type,
    }
    if response_text is not None:
        content["text"] = response_text
        content["encoding"] = "base64"
    if response_comment:
        content["_comment"] = response_comment
    if record.response_body_bytes and record.response_body_bytes != record.response_body.size:
        content["_decodedBytes"] = record.response_body_bytes
    return {
        "status": record.status if record.status is not None else 0,
        "statusText": "",
        "httpVersion": "",
        "headers": har_headers(record.response_header_list),
        "cookies": har_response_cookies(record.response_header_list),
        "content": content,
        "redirectURL": _header(record.response_header_list, "location") or "",
        "headersSize": -1,
        "bodySize": record.response_bytes,
    }


def _entry_meta(record: NetworkRecord) -> dict[str, object]:
    meta: dict[str, object] = {}
    if record.kind != "http":
        meta["_kind"] = record.kind
    if record.from_navigation:
        meta["_fromNavigation"] = True
    if record.failed:
        meta["_failed"] = True
    if record.error:
        meta["_error"] = record.error
    if record.intercepted:
        meta["_intercepted"] = record.intercepted
    if record.frames:
        meta["_frames"] = record.frames
    return meta


def har_headers(pairs: Sequence[tuple[str, str]]) -> list[dict[str, str]]:
    """Ordered array: duplicate ``Set-Cookie`` values survive verbatim."""
    return [{"name": name, "value": value} for name, value in pairs]


def har_query(url: str) -> list[dict[str, str]]:
    try:
        query = urlsplit(url).query
    except ValueError:
        return []
    return [
        {"name": name, "value": value} for name, value in parse_qsl(query, keep_blank_values=True)
    ]


def har_request_cookies(pairs: Sequence[tuple[str, str]]) -> list[dict[str, object]]:
    cookies: list[dict[str, object]] = []
    for name, value in pairs:
        if name.lower() != "cookie":
            continue
        for part in value.split(";"):
            token = part.strip()
            if not token:
                continue
            key, separator, item = token.partition("=")
            if not separator or not key.strip():
                continue
            cookies.append({"name": key.strip(), "value": item.strip()})
    return cookies


def har_response_cookies(pairs: Sequence[tuple[str, str]]) -> list[dict[str, object]]:
    cookies: list[dict[str, object]] = []
    for name, value in pairs:
        if name.lower() != "set-cookie":
            continue
        segments = value.split(";")
        key, separator, item = segments[0].partition("=")
        if not separator or not key.strip():
            continue
        cookie: dict[str, object] = {"name": key.strip(), "value": item.strip()}
        for attribute in segments[1:]:
            attr_name, _, attr_value = attribute.partition("=")
            label = attr_name.strip().lower()
            if label == "path":
                cookie["path"] = attr_value.strip()
            elif label == "domain":
                cookie["domain"] = attr_value.strip()
            elif label == "httponly":
                cookie["httpOnly"] = True
            elif label == "secure":
                cookie["secure"] = True
        cookies.append(cookie)
    return cookies


def har_timings(timing: Mapping[str, int | None]) -> tuple[int, dict[str, int]]:
    """Map Playwright relative marks to HAR timings; absent marks are ``-1``."""
    start = _mark(timing, "start")
    dns_start = _mark(timing, "domainLookupStart")
    dns_end = _mark(timing, "domainLookupEnd")
    connect_start = _mark(timing, "connectStart")
    connect_end = _mark(timing, "connectEnd")
    secure_start = _mark(timing, "secureConnectionStart")
    request_start = _mark(timing, "requestStart")
    response_start = _mark(timing, "responseStart")
    response_end = _mark(timing, "responseEnd")
    timings = {
        "blocked": _delta(dns_start, start),
        "dns": _delta(dns_end, dns_start),
        "connect": _delta(connect_end, connect_start),
        "ssl": _delta(connect_end, secure_start),
        "send": _delta(request_start, connect_end),
        "wait": _delta(response_start, request_start),
        "receive": _delta(response_end, response_start),
    }
    if start is None or response_end is None:
        return 0, timings
    return max(0, response_end - start), timings


def _mark(timing: Mapping[str, int | None], name: str) -> int | None:
    value = timing.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _delta(end: int | None, start: int | None) -> int:
    if end is None or start is None or end < start:
        return -1
    return end - start


def _header(pairs: Sequence[tuple[str, str]], name: str) -> str | None:
    for key, value in pairs:
        if key.lower() == name:
            return value
    return None


def _content_type(pairs: Sequence[tuple[str, str]]) -> str | None:
    return _header(pairs, "content-type")


__all__ = [
    "HAR_SUFFIX",
    "HAR_VERSION",
    "har_entry",
    "har_headers",
    "har_prefix",
    "har_query",
    "har_request_cookies",
    "har_response_cookies",
    "har_timings",
]

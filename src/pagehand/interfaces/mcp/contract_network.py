"""M4 network subset of the MCP surface — names and short descriptions.

Why a sibling module: `contract.py` stays under the 300-line cap while the one
registry (`contract.TOOLS`) still owns every tool. ADR 0059 fixes the four
owners; ADR 0060 makes their results complete (no masking).
"""

from __future__ import annotations

NETWORK_TOOLS = frozenset({"page_net", "page_route", "page_ws", "page_transport"})

NETWORK_TOOL_DOCS: dict[str, str] = {
    "page_net": (
        "HTTP/WS/SSE journal: list/get/summary/stats/clear/export; complete values. "
        'Example: {"action":"list","session_id":"s_1","filters":{"status":["4xx"]},'
        '"limit":50}'
    ),
    "page_route": (
        "route rules: add/list/remove/clear (allow|block|fulfill|redirect|header|delay). "
        'Example: {"action":"add","session_id":"s_1","rule":'
        '{"match":{"url_glob":"*/analytics*"},"mode":"block"}}'
    ),
    "page_ws": (
        "WS/SSE streams: connections/frames/send/close; payloads complete, paged. "
        'Example: {"action":"frames","session_id":"s_1","connection_id":"c_1",'
        '"payload_limit":4096}'
    ),
    "page_transport": (
        "proxy/mTLS/Basic auth: status/set_proxy/clear_proxy/set_client_cert/"
        "set_basic_auth/clear_basic_auth. "
        'Example: {"action":"status","session_id":"s_1"}'
    ),
}

__all__ = ["NETWORK_TOOL_DOCS", "NETWORK_TOOLS"]

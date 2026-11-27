"""M5 capture subset of the MCP surface — the one download tool.

Why a sibling module: ``contract.py`` stays under the 300-line cap while the one
registry (``contract.TOOLS``) still owns every tool. ADR 0059 fixes the shared
owners; ADR 0072 puts browser downloads in ``page_capture`` and makes ``capture``
an opt-in profile (24 of the 26 design target) while ``full`` stays 30 UNMET.
"""

from __future__ import annotations

CAPTURE_TOOLS = frozenset({"page_capture"})

CAPTURE_TOOL_DOCS: dict[str, str] = {
    "page_capture": (
        "browser downloads in a quarantine jail: downloads/download_save/"
        "download_delete/download_policy. Use page_wait_for(condition='download') "
        "before save. Any extension is stored inert; no URL fetch, no open/execute/upload. "
        'Example: {"action":"download_save","session_id":"s_1","download_id":"dl_1"}'
    ),
}

__all__ = ["CAPTURE_TOOL_DOCS", "CAPTURE_TOOLS"]

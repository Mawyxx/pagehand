"""Toolset membership — one explicit profile map for the MCP surface.

Why a sibling module: ``contract.py`` owns the tool registry and descriptions;
the profile arithmetic (core → state → network → capture) is its own concern and
keeps the registry file under the size law (A11). ADR 0059 fixes the shared
owners; ADR 0072 adds ``capture`` (core + state + network + ``page_capture`` =
24 of the 26 design target). ``full`` exposes what exists today (24) and must
never claim the 30 target as green (AC-043); ``trace``/``scenario``/``custom``
stay at the 23 implemented base and must not leak ``page_capture`` (F-01).
"""

from __future__ import annotations

from pagehand.interfaces.mcp.contract_capture import CAPTURE_TOOLS
from pagehand.interfaces.mcp.contract_network import NETWORK_TOOLS

STATE_TOOLS = frozenset({"page_profile", "page_storage", "page_secret"})
CORE_TOOLS = frozenset(
    {
        "page_session",
        "page_nav",
        "page_read",
        "page_act",
        "page_invoke",
        "page_wait_for",
        "page_extract",
        "page_task",
        "page_foreach",
        "page_collect",
        "page_job",
        "page_reconcile",
        "page_tabs",
        "page_handoff",
        "page_meta",
        "page_capabilities",
    }
)
BASE_TOOLS = CORE_TOOLS | STATE_TOOLS | NETWORK_TOOLS
CAPTURE_PROFILE = BASE_TOOLS | CAPTURE_TOOLS
# The registered surface today: the 23 base tools plus the one capture tool.
IMPLEMENTED_TOOLS = CAPTURE_PROFILE

TOOLSET_TOOLS: dict[str, frozenset[str]] = {
    "core": CORE_TOOLS,
    "state": CORE_TOOLS | STATE_TOOLS,
    "network": BASE_TOOLS,
    "capture": CAPTURE_PROFILE,
    "trace": BASE_TOOLS,
    "scenario": BASE_TOOLS,
    "custom": BASE_TOOLS,
    "full": CAPTURE_PROFILE,
}


def tools_for(toolset: str) -> frozenset[str]:
    """Explicit branches only; an unknown profile exposes nothing (fail closed)."""
    if toolset == "core":
        return CORE_TOOLS
    if toolset == "state":
        return CORE_TOOLS | STATE_TOOLS
    if toolset == "network":
        return BASE_TOOLS
    if toolset == "capture":
        return CAPTURE_PROFILE
    if toolset == "full":
        return CAPTURE_PROFILE
    if toolset in {"trace", "scenario", "custom"}:
        return BASE_TOOLS
    return frozenset()


__all__ = [
    "BASE_TOOLS",
    "CAPTURE_PROFILE",
    "CORE_TOOLS",
    "IMPLEMENTED_TOOLS",
    "STATE_TOOLS",
    "TOOLSET_TOOLS",
    "tools_for",
]

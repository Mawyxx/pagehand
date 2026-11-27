"""M2-FIX6 — spec parity catches openapi/docs drift, not just existence (A21/A22)."""

from __future__ import annotations

import pytest
from scripts import prime_check as pc

_COUNTS = {
    "tool_count": 24,
    "core_tool_count": 16,
    "state_tool_count": 19,
    "network_tool_count": 23,
    "capture_tool_count": 24,
    "capture_target_count": 26,
    "full_tool_count": 30,
}


def test_spec_parity_passes_on_the_live_contract() -> None:
    result = pc.check_spec_parity()
    assert result.status == "PASS", result.detail
    assert "openapi=24" in result.detail
    assert "network=23/23" in result.detail


def test_spec_parity_rejects_openapi_tool_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pc,
        "_openapi_contract",
        lambda: {
            **_COUNTS,
            "tools": {
                "page_session": {
                    "input": {},
                    "result": {},
                    "errors": [],
                    "example": {},
                }
            },
        },
    )
    result = pc.check_spec_parity()
    assert result.status == "FAIL"
    assert "openapi tools disagree" in result.detail


def test_spec_parity_rejects_a_tool_without_the_four_sections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import yaml

    path = pc.ROOT / "openapi" / "mcp-tools.yaml"
    contract = yaml.safe_load(path.read_text(encoding="utf-8"))
    tools = dict(contract["tools"])
    tools["page_read"] = {
        key: value for key, value in tools["page_read"].items() if key != "example"
    }
    monkeypatch.setattr(pc, "_openapi_contract", lambda: {**contract, "tools": tools})
    result = pc.check_spec_parity()
    assert result.status == "FAIL"
    assert "lacks input/result/errors/example" in result.detail


def test_spec_parity_rejects_a_wrong_network_count(monkeypatch: pytest.MonkeyPatch) -> None:
    from pagehand.interfaces.mcp.contract import TOOLS

    tools = {name: {"input": {}, "result": {}, "errors": [], "example": {}} for name in TOOLS}
    monkeypatch.setattr(
        pc,
        "_openapi_contract",
        lambda: {**_COUNTS, "network_tool_count": 19, "tools": tools},
    )
    result = pc.check_spec_parity()
    assert result.status == "FAIL"
    assert "network_tool_count" in result.detail


def test_documented_artifact_codes_are_parsed_per_tool_section() -> None:
    """F-009: the docs ``Errors:`` sentence is the source of truth for that tool."""
    documented = pc._documented_artifact_errors()
    assert documented["page_net"] == {
        "ARTIFACT_PERMISSION_UNVERIFIED",
        "ARTIFACT_WRITE_FAILED",
    }
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in documented["page_collect"]
    assert "ARTIFACT_TOO_LARGE" in documented["page_collect"]
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in documented["page_transport"]
    for tool in ("page_profile", "page_storage", "page_task", "page_foreach"):
        assert "ARTIFACT_PERMISSION_UNVERIFIED" in documented[tool], tool


def test_unverified_docs_cover_the_artifact_sweep_tools() -> None:
    """Reachability is declared for every tool that can publish an artifact (N-1)."""
    covered = {tool for tool, _ in pc._UNVERIFIED_DOCS}
    assert {"page_profile", "page_storage", "page_task", "page_foreach"} <= covered


def test_spec_parity_rejects_a_documented_code_missing_from_openapi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F-009 mutation: dropping the code openapi/page_net used to omit must fail."""
    import yaml

    path = pc.ROOT / "openapi" / "mcp-tools.yaml"
    contract = yaml.safe_load(path.read_text(encoding="utf-8"))
    tools = dict(contract["tools"])
    net = dict(tools["page_net"])
    net["errors"] = [code for code in net["errors"] if code != "ARTIFACT_PERMISSION_UNVERIFIED"]
    assert net["errors"] != tools["page_net"]["errors"], "the mutation must change the spec"
    tools["page_net"] = net
    monkeypatch.setattr(pc, "_openapi_contract", lambda: {**contract, "tools": tools})
    result = pc.check_spec_parity()
    assert result.status == "FAIL"
    assert "page_net" in result.detail
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in result.detail


def test_spec_parity_rejects_a_documented_code_on_an_undocumented_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The comparison is driven by docs sections, not by the openapi list itself."""
    documented = {tool: set(codes) for tool, codes in pc._documented_artifact_errors().items()}
    documented["page_read"] = {"ARTIFACT_WRITE_FAILED"}
    monkeypatch.setattr(pc, "_documented_artifact_errors", lambda: documented)
    result = pc.check_spec_parity()
    assert result.status == "FAIL"
    assert "openapi page_read errors omit documented" in result.detail


_UNVERIFIED_TOOLS = ("page_profile", "page_storage", "page_task", "page_foreach")


@pytest.mark.parametrize("tool", _UNVERIFIED_TOOLS)
def test_spec_parity_rejects_an_unverified_code_missing_from_openapi(
    tool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mutation (docs → openapi): dropping the declared code must fail the gate."""
    import yaml

    path = pc.ROOT / "openapi" / "mcp-tools.yaml"
    contract = yaml.safe_load(path.read_text(encoding="utf-8"))
    tools = dict(contract["tools"])
    entry = dict(tools[tool])
    entry["errors"] = [code for code in entry["errors"] if code != "ARTIFACT_PERMISSION_UNVERIFIED"]
    assert entry["errors"] != tools[tool]["errors"], "the mutation must change the spec"
    tools[tool] = entry
    monkeypatch.setattr(pc, "_openapi_contract", lambda: {**contract, "tools": tools})
    result = pc.check_spec_parity()
    assert result.status == "FAIL"
    assert f"openapi {tool} errors omit ARTIFACT_PERMISSION_UNVERIFIED" in result.detail


@pytest.mark.parametrize("tool", _UNVERIFIED_TOOLS)
def test_spec_parity_rejects_an_unverified_code_missing_from_docs(
    tool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mutation (openapi → docs): the code must also be in that tool's Errors sentence."""
    documented = {name: set(codes) for name, codes in pc._documented_artifact_errors().items()}
    assert "ARTIFACT_PERMISSION_UNVERIFIED" in documented[tool], "the live doc must declare it"
    documented[tool].discard("ARTIFACT_PERMISSION_UNVERIFIED")
    monkeypatch.setattr(pc, "_documented_artifact_errors", lambda: documented)
    result = pc.check_spec_parity()
    assert result.status == "FAIL"
    assert tool in result.detail
    assert "Errors omit ARTIFACT_PERMISSION_UNVERIFIED" in result.detail

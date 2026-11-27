"""Architecture gate: dependency direction and forbidden imports."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "pagehand"

FORBIDDEN = {
    "domain": {
        "playwright",
        "sqlite3",
        "keyring",
        "mcp",
        "os",
        "time",
        "uuid",
        "random",
        "pagehand.application",
        "pagehand.ports",
        "pagehand.adapters",
        "pagehand.interfaces",
        "pagehand.config",
        "pagehand.composition",
    },
    "application": {
        "playwright",
        "sqlite3",
        "keyring",
        "mcp",
        "pagehand.adapters",
        "pagehand.interfaces",
    },
    "adapters": {
        "pagehand.application",
        "pagehand.interfaces",
    },
    "interfaces": {
        "pagehand.adapters",
    },
}


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def test_layer_imports_are_legal() -> None:
    violations: list[str] = []
    for layer, forbidden in FORBIDDEN.items():
        for path in (SRC / layer).rglob("*.py"):
            for name in _imports(path):
                for bad in forbidden:
                    if name == bad or name.startswith(f"{bad}."):
                        violations.append(f"{path.relative_to(SRC)}: imports {name}")
    assert violations == [], "\n".join(violations)

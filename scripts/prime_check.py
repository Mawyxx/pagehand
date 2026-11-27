#!/usr/bin/env python3
"""Mawyxx Prime checker — 139 registered gates (FOCUS + CORE + EXTENDED)."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "pagehand"
TESTS = ROOT / "tests"
DOCS = ROOT / "docs"
REPORTS = ROOT / "reports"
TDD = DOCS / "TDD-LOCK-pagehand.md"
M2_TDD = ROOT / "design" / "TDD-LOCK-M2.md"
M3_TDD = ROOT / "design" / "TDD-LOCK-M3.md"
M4_TDD = ROOT / "design" / "TDD-LOCK-M4.md"
M5_TDD = ROOT / "design" / "TDD-LOCK-DOWNLOADS.md"
ARCH = DOCS / "ARCH-pagehand.md"
ARCH_M4 = ROOT / "design" / "ARCH-M4.md"
ARCH_DOWNLOADS = ROOT / "design" / "ARCH-DOWNLOADS.md"
EVIDENCE = REPORTS / "evidence.md"
M2_LOCK_HASH = REPORTS / "tdd-lock-m2.sha256"
M3_LOCK_HASH = REPORTS / "tdd-lock-m3.sha256"
M4_LOCK_HASH = REPORTS / "tdd-lock-m4.sha256"
M5_LOCK_HASH = REPORTS / "tdd-lock-m5.sha256"
M4_LOCK_ENTRIES = 178
M5_LOCK_ENTRIES = 57
M5_LOCK_IDS = frozenset(f"T-{number}" for number in range(1000, 1057))
ERROR_OWNERSHIP = ROOT / "design" / "M3-ERROR-OWNERSHIP.yaml"
STANDARDS = ROOT / "standards.yaml"

# Populated by main() for the gates that need another gate's observed status.
RESULTS: dict[str, str] = {}


@dataclass(frozen=True)
class Result:
    status: str  # PASS / FAIL / SKIP
    detail: str


@dataclass(frozen=True)
class Gate:
    id: str
    group: str
    tier: str
    check: str
    reason: str = ""


GATES: list[Gate] = []


def add(gate_id: str, group: str, tier: str, check: str, reason: str = "") -> None:
    GATES.append(Gate(gate_id, group, tier, check, reason))


def skip(reason: str) -> Result:
    return Result("SKIP", reason)


def ok(detail: str = "ok") -> Result:
    return Result("PASS", detail)


def fail(detail: str) -> Result:
    return Result("FAIL", detail)


def _execute(cmd: list[str], timeout: int = 120) -> tuple[int, str]:
    """Run once; return (exit code, whole log). Never truncates (F-001)."""
    try:
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, f"{' '.join(cmd)}: {exc}"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def run_log(cmd: list[str], timeout: int = 120) -> tuple[bool, str]:
    """The WHOLE log, not the tail (F-001).

    ``run`` truncates to the last 600 chars so a finding stays readable; a gate that
    parses a line (the collected-test count) must not inherit that truncation, because
    unrelated trailing warnings would hide the fact it looks for.
    """
    code, output = _execute(cmd, timeout)
    return code == 0, output


def run(cmd: list[str], timeout: int = 120) -> Result:
    code, output = _execute(cmd, timeout)
    if code == 0:
        return ok(output[-600:] or "ok")
    return fail(output[-1200:] or f"exit {code}")


def _py(path: Path) -> list[Path]:
    return sorted(path.rglob("*.py"))


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _all_src() -> str:
    return "\n".join(_text(path) for path in _py(SRC))


def _src_sources() -> dict[str, str]:
    """Every runtime module keyed by repo-relative path; the AST gates scan this map."""
    return {path.relative_to(ROOT).as_posix(): _text(path) for path in _py(SRC)}


def _all_tests() -> str:
    return "\n".join(_text(path) for path in _py(TESTS))


def _ast(path: Path) -> ast.AST:
    return ast.parse(_text(path))


def _yaml_blocks(path: Path) -> list[object]:
    blocks = re.findall(r"```yaml\n(.*?)```", _text(path), re.S)
    parsed: list[object] = []
    for block in blocks:
        try:
            parsed.append(yaml.safe_load(block))
        except yaml.YAMLError:
            continue
    return parsed


def _lock_entries(path: Path) -> list[dict[str, object]]:
    for block in _yaml_blocks(path):
        if isinstance(block, list) and block and isinstance(block[0], dict) and "id" in block[0]:
            return [entry for entry in block if isinstance(entry, dict)]
    return []


def _test_map(path: Path) -> dict[str, dict[str, list[str]]]:
    for block in _yaml_blocks(path):
        if isinstance(block, dict) and isinstance(block.get("test_map"), dict):
            result: dict[str, dict[str, list[str]]] = {}
            for file, tests in block["test_map"].items():
                if not isinstance(file, str) or not isinstance(tests, dict):
                    continue
                mapped: dict[str, list[str]] = {}
                for name, ids in tests.items():
                    if isinstance(name, str) and isinstance(ids, list):
                        mapped[name] = [str(item) for item in ids]
                result[file] = mapped
            return result
    return {}


def _function_body(text: str, name: str) -> str | None:
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
            return ast.unparse(node)
    return None


def _module_dict(tree: ast.AST, name: str) -> dict[str, object]:
    if not isinstance(tree, ast.Module):
        return {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        targets = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if name not in targets or not isinstance(node.value, ast.Dict):
            continue
        result: dict[str, object] = {}
        for key, value in zip(node.value.keys, node.value.values, strict=False):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                try:
                    result[key.value] = ast.literal_eval(value)
                except ValueError:
                    return {}
        return result
    return {}


# ---------------------------------------------------------------------------
# Generic checks
# ---------------------------------------------------------------------------


def check_stack() -> Result:
    ver = sys.version_info
    if ver < (3, 12):
        return fail(f"Python {ver.major}.{ver.minor} < 3.12")
    if not (ROOT / "pyproject.toml").exists():
        return fail("pyproject.toml missing")
    return ok(f"Python {ver.major}.{ver.minor}.{ver.micro}")


def check_config() -> Result:
    from pagehand.config import load_config

    config = load_config({})
    if config.toolset.value != "core":
        return fail("default toolset is not core")
    checker = yaml.safe_load((ROOT / "prime_check.config.yaml").read_text(encoding="utf-8"))
    if checker.get("checker_maturity") != "full":
        return fail("prime_check.config.yaml is not full")
    floor = _coverage_section().get("critical_file_floor")
    if isinstance(floor, bool) or not isinstance(floor, int) or floor <= 0:
        return fail("critical_file_floor missing or invalid (must be a positive integer)")
    return ok(f"config defaults valid; checker_maturity=full; critical_file_floor={floor}")


def _workflow(path: Path) -> dict[str, object]:
    """Parse one workflow file; an unreadable/invalid file is an empty mapping."""
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _workflow_triggers(workflow: Mapping[str, object]) -> dict[str, object]:
    """The `on:` block. PyYAML resolves a bare `on` key to boolean True (YAML 1.1).

    Both spellings must work: a hand-written mapping (`"on"` through a loader that
    keeps strings) and the resolved `True` key that `yaml.safe_load` produces.
    """
    for raw_name, value in workflow.items():
        name: object = raw_name
        if name != "on" and name is not True:
            continue
        if isinstance(value, dict):
            return {str(item): setting for item, setting in value.items()}
        if isinstance(value, str):
            return {value: None}
        if isinstance(value, list):
            return {str(item): None for item in value}
        return {}
    return {}


def _ci_workflow() -> dict[str, object]:
    return _workflow(ROOT / ".github" / "workflows" / "ci.yml")


def _ci_commands(workflow: dict[str, object]) -> str:
    chunks: list[str] = []

    def collect(node: object) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "run" and isinstance(value, str):
                    chunks.append(value)
                else:
                    collect(value)
        elif isinstance(node, list):
            for item in node:
                collect(item)

    collect(workflow)
    return "\n".join(chunks)


def check_ci() -> Result:
    path = ROOT / ".github" / "workflows" / "ci.yml"
    if not path.exists():
        return fail("ci.yml missing")
    workflow = _ci_workflow()
    if not workflow:
        return fail("ci.yml is not parseable YAML")
    jobs = workflow.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        return fail("ci.yml has no jobs")
    permissions = workflow.get("permissions")
    if permissions == "write-all":
        return fail("workflow permissions are write-all")
    for name, job in jobs.items():
        if isinstance(job, dict) and job.get("permissions") == "write-all":
            return fail(f"job {name} has write-all permissions")
    commands = _ci_commands(workflow)
    parity = {
        "ruff check": "ruff check",
        "ruff format --check": "ruff format --check",
        "mypy src": "mypy src",
        "pytest": "pytest",
        "prime_check": "prime_check",
    }
    missing = [label for label, token in parity.items() if token not in commands]
    if missing:
        return fail(f"CI/local parity missing commands: {missing}")
    if "python -m scripts.prime_check" not in commands:
        return fail("CI does not run the same prime_check entry point")
    if "--only flaky-detector" not in commands:
        return fail("ci.yml has no dedicated flaky-detector job (`--only flaky-detector`)")
    nightly_path = ROOT / ".github" / "workflows" / "nightly.yml"
    if not nightly_path.exists():
        return fail("nightly.yml missing (A27 nightly full flaky run)")
    nightly = _workflow(nightly_path)
    if not nightly:
        return fail("nightly.yml is not parseable YAML")
    triggers = _workflow_triggers(nightly)
    if "schedule" not in triggers:
        return fail("nightly.yml has no schedule trigger")
    if "workflow_dispatch" not in triggers:
        return fail("nightly.yml has no workflow_dispatch trigger")
    if "--only flaky-detector" not in _ci_commands(nightly):
        return fail("nightly.yml does not run `--only flaky-detector`")
    return ok(
        f"ci.yml parsed; jobs={len(jobs)}; local parity={len(parity)} commands; "
        f"flaky job + nightly schedule ({', '.join(sorted(triggers))})"
    )


def check_lint() -> Result:
    return run(["ruff", "check", "src", "tests", "scripts"])


def check_typecheck() -> Result:
    return run(["mypy", "src", "scripts"])


def check_format() -> Result:
    return run(["ruff", "format", "--check", "src", "tests", "scripts"])


def check_import_graph() -> Result:
    return run(["python", "-m", "pytest", "tests/unit/test_imports.py", "-q"])


def check_port_surface() -> Result:
    ports = ["browser.py", "extractor.py", "clock.py", "ids.py", "profiles.py", "keys.py"]
    missing = [name for name in ports if not (SRC / "ports" / name).exists()]
    if missing:
        return fail(f"missing ports: {missing}")
    if "FakeBrowserDriver" not in _text(TESTS / "fakes" / "browser.py"):
        return fail("FakeBrowserDriver missing")
    if "FakeExtractor" not in _text(TESTS / "fakes" / "extractor.py"):
        return fail("FakeExtractor missing")
    clock = _text(TESTS / "fakes" / "clock.py")
    if "FakeClock" not in clock or "SeqIdGenerator" not in clock:
        return fail("clock/id fakes missing")
    if "FakeKeyBackend" not in _text(TESTS / "fakes" / "keys.py"):
        return fail("FakeKeyBackend missing")
    if "InMemoryProfileStore" not in _text(SRC / "adapters" / "memory" / "profiles.py"):
        return fail("InMemoryProfileStore missing")
    return ok(f"ports={len(ports)} fakes=5")


def check_package() -> Result:
    required = ["domain", "application", "ports", "adapters", "interfaces"]
    missing = [name for name in required if not (SRC / name).is_dir()]
    utils = list(SRC.rglob("utils.py"))
    if missing:
        return fail(f"missing packages: {missing}")
    if utils:
        return fail(f"second-owner utils.py: {utils}")
    return ok("feature slices present; no utils.py")


def check_taxonomy() -> Result:
    families = set(re.findall(r"^  family: ([a-z_]+)$", _text(TDD), re.M))
    allowed = {
        "unit",
        "integration",
        "contract",
        "negative",
        "security",
        "access_control",
        "state_transition",
        "concurrency",
        "idempotency",
        "injection",
        "observability",
        "property",
        "performance",
        "load",
        "soak",
        "spike",
        "edge",
        "boundary",
    }
    bad = sorted(families - allowed)
    return fail(f"unknown families: {bad}") if bad else ok(f"families={len(families)}")


_ORACLE_KINDS = {
    "hwnd",
    "pixels",
    "fs",
    "order",
    "error_id",
    "toast",
    "state",
    "db_row",
    "http_status",
    "json_body",
    "latency_p95",
    "latency_p99",
    "throughput_rps",
    "error_rate",
    "memory_mb",
    "cpu_pct",
    "db_query_ms",
    "cache_hit_rate",
}
_ORACLE_TOKEN = re.compile(
    r"\b(?:[A-Z][A-Z0-9_]{2,}|[a-z]+_[a-z_]+|[a-z]{7,}|\d+(?:\.\d+)?(?:ms|s|%)?|==|sha256|wal)\b"
)
_ORACLE_STOP = {"AC", "PASS", "FAIL", "N/A", "AND", "THE", "DEFAULT", "RETURNS"}


def _ac_oracles(path: Path | None = None) -> dict[str, tuple[str, str]]:
    text = _text(ARCH if path is None else path)
    found: dict[str, tuple[str, str]] = {}
    for match in re.finditer(r"  - id: (AC-\d+)(.*?)(?=\n  - id: |\Z)", text, re.S):
        oracle = re.search(r'oracle: \{kind: ([a-z0-9_]+), assert: "([^"]+)"\}', match.group(2))
        if oracle is not None:
            found[match.group(1)] = (oracle.group(1), oracle.group(2))
    return found


def _oracle_tokens(assertion: str) -> set[str]:
    tokens = {
        token
        for token in _ORACLE_TOKEN.findall(assertion)
        if token.upper() not in _ORACLE_STOP and len(token) > 2
    }
    for token in list(tokens):
        if token.isdigit() and token.startswith("0") and len(token) in {3, 4}:
            tokens.add("0o" + token.lstrip("0"))
            tokens.add(str(int(token, 8)))
    return tokens


def _intent_oracle_problems() -> list[str]:
    """M3 name-lock depth: an AC with mapped tests must be asserted by one body."""
    problems: list[str] = []
    oracles = _ac_oracles()
    entries = {str(entry.get("id")): entry for entry in _lock_entries(M3_TDD)}
    bodies_by_ac: dict[str, list[tuple[str, str]]] = {}
    deferred_acs: set[str] = set()
    mapping = _test_map(M3_TDD)
    for file, tests in mapping.items():
        path = ROOT / file
        if not path.exists():
            problems.append(f"mapped M3 test file missing: {file}")
            continue
        text = _text(path)
        for name, ids in tests.items():
            body = _function_body(text, name)
            if body is None:
                continue
            for ident in ids:
                entry = entries.get(ident)
                if entry is None:
                    continue
                linked = re.findall(r"AC-\d+", str(entry.get("links", "")))
                if "deferred" in entry:
                    deferred_acs.update(linked)
                    continue
                for ac_id in linked:
                    bodies_by_ac.setdefault(ac_id, []).append((name, body))
    for ac_id, bodies in sorted(bodies_by_ac.items()):
        if ac_id in deferred_acs:
            continue
        oracle = oracles.get(ac_id)
        if oracle is None:
            continue
        tokens = _oracle_tokens(oracle[1])
        if not tokens:
            continue
        if not any(token in body for _name, body in bodies for token in tokens):
            problems.append(
                f"{ac_id}: mapped M3 tests assert none of {sorted(tokens)[:4]} "
                f"(e.g. {bodies[0][0]})"
            )
    return problems


def check_intent() -> Result:
    text = _text(ARCH)
    acs = re.findall(r"  - id: (AC-\d+)", text)
    if len(acs) != 47:
        return fail(f"expected 47 ACs, found {len(acs)}")
    oracles = _ac_oracles()
    for ac_id in acs:
        oracle = oracles.get(ac_id)
        if oracle is None:
            return fail(f"{ac_id} has no oracle kind/assert")
        kind, assertion = oracle
        if kind not in _ORACLE_KINDS:
            return fail(f"{ac_id} uses an unknown oracle kind: {kind}")
        if len(assertion.strip()) < 8:
            return fail(f"{ac_id} oracle assert is not observable")
    problems = _intent_oracle_problems()
    if problems:
        return fail("\n".join(problems[:8]))
    m4 = _m4_intent_problems()
    if m4:
        return fail("\n".join(m4[:8]))
    m5 = _m5_dl_intent_problems()
    if m5:
        return fail("\n".join(m5[:8]))
    return ok(
        f"{len(acs)} ACs with kinds; M3 mapped tests assert oracle tokens; "
        f"ARCH-M4 {len(_M4_ACS)} ACs traced to real tests; "
        f"ARCH-DOWNLOADS {len(_M5_DL_ACS)} ACs with kinds + locked tests"
    )


_M4_ACS = frozenset(f"AC-{number:03d}" for number in range(48, 64))
# The ACs this slice actually lands. Each must be asserted by the named test
# body; the remaining M4 ACs are proven by the service-level locked tests.
_M4_AC_TESTS: dict[str, list[tuple[str, str]]] = {
    "AC-061": [
        ("tests/contract/test_m4_toolset.py", "test_network_profile_is_23_and_full_is_not_claimed")
    ],
    "AC-062": [
        (
            "tests/contract/test_m4_toolset.py",
            "test_every_network_tool_rejects_unknown_actions_and_fields",
        )
    ],
}


def _m4_intent_problems() -> list[str]:
    """M4 depth: every AC-048…AC-063 has an observable oracle and a real test path."""
    if not ARCH_M4.exists():
        return ["design/ARCH-M4.md missing"]
    text = _text(ARCH_M4)
    problems: list[str] = []
    acs = [match.group(1) for match in re.finditer(r"  - id: (AC-\d+)", text)]
    if frozenset(acs) != _M4_ACS:
        problems.append(f"ARCH-M4 AC set mismatch: found {len(acs)} ACs")
    oracles = _ac_oracles(ARCH_M4)
    for ac_id in sorted(_M4_ACS):
        oracle = oracles.get(ac_id)
        if oracle is None:
            problems.append(f"{ac_id}: no oracle kind/assert")
            continue
        if oracle[0] not in _ORACLE_KINDS:
            problems.append(f"{ac_id}: unknown oracle kind {oracle[0]}")
        if len(oracle[1].strip()) < 8:
            problems.append(f"{ac_id}: oracle assert is not observable")
    lock_ids = {str(entry.get("id")) for entry in _m4_entries()}
    for entry in _m4_entries():
        for ac_id in re.findall(r"AC-\d+", str(entry.get("links", ""))):
            if ac_id not in _M4_ACS:
                problems.append(f"{entry.get('id')}: links unknown {ac_id}")
    for match in re.finditer(r"  - id: (AC-\d+)(.*?)(?=\n  - id: |\Z)", text, re.S):
        ac_id = match.group(1)
        test_line = re.search(r"test: ([^\n]+)", match.group(2))
        mapped = re.findall(r"T-\d+", test_line.group(1)) if test_line else []
        if not mapped:
            problems.append(f"{ac_id}: no locked test reference")
        missing = sorted(set(mapped) - lock_ids)
        if missing:
            problems.append(f"{ac_id}: tests not in the M4 lock: {missing[:4]}")
    for ac_id, pairs in _M4_AC_TESTS.items():
        oracle = oracles.get(ac_id)
        if oracle is None:
            continue
        tokens = _oracle_tokens(oracle[1])
        bodies: list[str] = []
        for file, name in pairs:
            path = ROOT / file
            body = _function_body(_text(path), name) if path.exists() else None
            if body is None:
                problems.append(f"{ac_id}: mapped test {file}:{name} is missing")
            else:
                bodies.append(body)
        if tokens and bodies and not any(token in body for body in bodies for token in tokens):
            problems.append(f"{ac_id}: mapped tests assert none of {sorted(tokens)[:4]}")
    return problems


_M5_DL_ACS = tuple(f"AC-DL-{number:02d}" for number in range(1, 13))


def _m5_dl_intent_problems() -> list[str]:
    """M5 downloads: AC-DL-01…12 parsed from the ARCH-DOWNLOADS oracle table.

    A name-only lock is forbidden by A34: each row must name a canonical oracle
    kind, state an observable fact, and point at locked tests that exist.
    """
    if not ARCH_DOWNLOADS.exists():
        return ["design/ARCH-DOWNLOADS.md missing"]
    rows: dict[str, list[str]] = {}
    for match in re.finditer(r"^\|\s*(AC-DL-\d{2})\s*\|.*$", _text(ARCH_DOWNLOADS), re.M):
        cells = [cell.strip() for cell in match.group(0).strip().strip("|").split("|")]
        rows[match.group(1)] = cells
    problems: list[str] = []
    if tuple(sorted(rows)) != _M5_DL_ACS:
        problems.append(f"ARCH-DOWNLOADS AC set mismatch: found {len(rows)} ACs")
    lock_ids = {str(entry.get("id")) for entry in _m5_entries()}
    for ac_id in _M5_DL_ACS:
        row = rows.get(ac_id)
        if row is None or len(row) < 4:
            problems.append(f"{ac_id}: missing oracle/test row")
            continue
        statement, oracle_cell, tests_cell = row[1], row[2], row[3]
        kinds = [
            name for name in re.findall(r"`([a-z0-9_]+)`", oracle_cell) if name in _ORACLE_KINDS
        ]
        if not kinds:
            problems.append(f"{ac_id}: no canonical oracle kind")
        if len(statement) < 8:
            problems.append(f"{ac_id}: statement is not observable")
        mapped = re.findall(r"T-\d+", tests_cell)
        if not mapped:
            problems.append(f"{ac_id}: no locked test reference")
        unknown = sorted(set(mapped) - lock_ids)
        if unknown:
            problems.append(f"{ac_id}: tests not in the M5 lock: {unknown[:4]}")
    return problems


def check_tdd() -> Result:
    text = _text(TDD)
    ids = re.findall(r"^- id: (T-\d+)", text, re.M)
    if len(ids) != 256:
        return fail(f"expected 256 locked tests, found {len(ids)}")
    missing: list[str] = []
    for block in re.split(r"^- id: ", text, flags=re.M)[1:]:
        for key in ("family:", "oracle:", "links:", "fails_first:"):
            if key not in block:
                missing.append(f"{block.splitlines()[0]}: {key}")
    if missing:
        return fail("\n".join(missing[:10]))
    m2 = _lock_entries(M2_TDD)
    if len(m2) != 60:
        return fail(f"expected 60 M2 locked tests, found {len(m2)}")
    m2_missing: list[str] = []
    for entry in m2:
        for key in (
            "id",
            "family",
            "behavior/op",
            "input",
            "oracle",
            "expected",
            "links",
            "fails_first",
        ):
            if key not in entry:
                m2_missing.append(f"{entry.get('id', '?')}: {key}")
        oracle = entry.get("oracle")
        if not isinstance(oracle, dict) or not oracle.get("kind") or not oracle.get("assert"):
            m2_missing.append(f"{entry.get('id', '?')}: oracle")
    if m2_missing:
        return fail("\n".join(m2_missing[:10]))
    m2_ids = [str(entry["id"]) for entry in m2]
    if len(set(m2_ids)) != len(m2_ids):
        return fail("duplicate ids inside the M2 lock")
    if not M2_LOCK_HASH.exists():
        return fail("reports/tdd-lock-m2.sha256 missing")
    expected = M2_LOCK_HASH.read_text(encoding="utf-8").strip()
    actual = hashlib.sha256(M2_TDD.read_bytes()).hexdigest()
    if expected != actual:
        return fail("M2 TDD-LOCK changed without ADR (update the recorded hash)")
    exceptions = _text(M2_TDD)
    for token in ("T-202", "T-204", "T-209", "T-354", "T-375"):
        if token not in exceptions.split("## Test mapping")[0]:
            return fail(f"M2 lock exception not recorded: {token}")
    m3 = _m3_lock_problems()
    if m3:
        return fail("\n".join(m3[:10]))
    m4 = _m4_lock_problems()
    if m4:
        return fail("\n".join(m4[:10]))
    m5 = _m5_lock_problems()
    if m5:
        return fail("\n".join(m5[:10]))
    return ok(
        f"locks 256+60+85+{M4_LOCK_ENTRIES}+{M5_LOCK_ENTRIES} complete; M2/M3/M4/M5 hashes recorded"
    )


_M3_RANGES = (
    (123, 126),
    (210, 218),
    (300, 309),
    (312, 319),
    (329, 339),
    (386, 395),
    (601, 624),
    (625, 632),
)


def _m3_required_ids() -> set[str]:
    required = {f"T-{number}" for start, end in _M3_RANGES for number in range(start, end + 1)}
    required.add("T-404")
    return required


def _m3_lock_problems() -> list[str]:
    if not M3_TDD.exists():
        return ["design/TDD-LOCK-M3.md missing"]
    entries = _lock_entries(M3_TDD)
    problems: list[str] = []
    if len(entries) != 85:
        problems.append(f"expected 85 M3 locked tests, found {len(entries)}")
    ids = {str(entry.get("id")) for entry in entries}
    missing_ids = sorted(_m3_required_ids() - ids)
    if missing_ids:
        problems.append(f"M3 lock ranges incomplete: {missing_ids[:8]}")
    for entry in entries:
        ident = str(entry.get("id", "?"))
        for key in ("family", "behavior/op", "input", "oracle", "expected", "links", "fails_first"):
            if key not in entry:
                problems.append(f"{ident}: missing {key}")
        oracle = entry.get("oracle")
        if not isinstance(oracle, dict) or not oracle.get("kind") or not oracle.get("assert"):
            problems.append(f"{ident}: empty oracle")
    if not M3_LOCK_HASH.exists():
        problems.append("reports/tdd-lock-m3.sha256 missing")
    else:
        recorded = M3_LOCK_HASH.read_text(encoding="utf-8").strip()
        if recorded != hashlib.sha256(M3_TDD.read_bytes()).hexdigest():
            problems.append("M3 TDD-LOCK changed without ADR (hash mismatch)")
    mapped = {
        ident for tests in _test_map(M3_TDD).values() for ids in tests.values() for ident in ids
    }
    for entry in entries:
        ident = str(entry.get("id"))
        if ident not in mapped and "deferred" not in entry:
            problems.append(f"{ident}: neither mapped to a test nor marked deferred")
    return problems


_M4_REQUIRED_FIELDS = (
    "family",
    "behavior/op",
    "input",
    "oracle",
    "expected",
    "priority",
    "links",
    "fails_first",
)


def _m4_entries() -> list[dict[str, object]]:
    """The M4 lock splits entries across one YAML block per section A–G; aggregate all."""
    entries: list[dict[str, object]] = []
    for block in _yaml_blocks(M4_TDD):
        if isinstance(block, list):
            entries.extend(entry for entry in block if isinstance(entry, dict) and "id" in entry)
    return entries


def _m4_lock_problems(expected: int = M4_LOCK_ENTRIES) -> list[str]:
    if not M4_TDD.exists():
        return ["design/TDD-LOCK-M4.md missing"]
    entries = _m4_entries()
    problems: list[str] = []
    if len(entries) != expected:
        problems.append(f"expected {expected} M4 locked tests, found {len(entries)}")
    ids = [str(entry.get("id")) for entry in entries]
    seen: set[str] = set()
    duplicates: list[str] = []
    for ident in ids:
        if ident in seen and ident not in duplicates:
            duplicates.append(ident)
        seen.add(ident)
    if duplicates:
        problems.append(f"duplicate M4 ids: {duplicates[:8]}")
    for entry in entries:
        ident = str(entry.get("id", "?"))
        for key in _M4_REQUIRED_FIELDS:
            value = entry.get(key)
            if key not in entry or value is None:
                problems.append(f"{ident}: missing {key}")
            elif isinstance(value, str) and not value.strip():
                problems.append(f"{ident}: empty {key}")
        oracle = entry.get("oracle")
        if not isinstance(oracle, dict):
            problems.append(f"{ident}: oracle is not a mapping")
        elif not str(oracle.get("kind", "")).strip() or not str(oracle.get("assert", "")).strip():
            problems.append(f"{ident}: oracle lacks kind/assert")
    if not M4_LOCK_HASH.exists():
        problems.append("reports/tdd-lock-m4.sha256 missing")
    else:
        recorded = M4_LOCK_HASH.read_text(encoding="utf-8").strip()
        if recorded != hashlib.sha256(M4_TDD.read_bytes()).hexdigest():
            problems.append("M4 TDD-LOCK changed without ADR (hash mismatch)")
    return problems


def _m5_entries() -> list[dict[str, object]]:
    """The downloads lock splits entries across one YAML block per section A–G."""
    entries: list[dict[str, object]] = []
    for block in _yaml_blocks(M5_TDD):
        if isinstance(block, list):
            entries.extend(entry for entry in block if isinstance(entry, dict) and "id" in entry)
    return entries


def _m5_lock_problems(expected: int = M5_LOCK_ENTRIES) -> list[str]:
    """M5-DOWNLOADS lock: 57 entries T-1000…T-1056, complete blueprints, frozen hash."""
    if not M5_TDD.exists():
        return ["design/TDD-LOCK-DOWNLOADS.md missing"]
    entries = _m5_entries()
    problems: list[str] = []
    if len(entries) != expected:
        problems.append(f"expected {expected} M5 locked tests, found {len(entries)}")
    ids = [str(entry.get("id")) for entry in entries]
    seen: set[str] = set()
    duplicates: list[str] = []
    for ident in ids:
        if ident in seen and ident not in duplicates:
            duplicates.append(ident)
        seen.add(ident)
    if duplicates:
        problems.append(f"duplicate M5 ids: {duplicates[:8]}")
    missing_ids = sorted(M5_LOCK_IDS - seen)
    extra_ids = sorted(seen - M5_LOCK_IDS)
    if expected == M5_LOCK_ENTRIES:
        if missing_ids:
            problems.append(f"M5 id range incomplete: {missing_ids[:8]}")
        if extra_ids:
            problems.append(f"M5 ids outside T-1000…T-1056: {extra_ids[:8]}")
    for entry in entries:
        ident = str(entry.get("id", "?"))
        for key in _M4_REQUIRED_FIELDS:
            value = entry.get(key)
            if key not in entry or value is None:
                problems.append(f"{ident}: missing {key}")
            elif isinstance(value, str) and not value.strip():
                problems.append(f"{ident}: empty {key}")
        oracle = entry.get("oracle")
        if not isinstance(oracle, dict):
            problems.append(f"{ident}: oracle is not a mapping")
            continue
        kind = str(oracle.get("kind", "")).strip()
        assertion = str(oracle.get("assert", "")).strip()
        if not kind or not assertion:
            problems.append(f"{ident}: oracle lacks kind/assert")
        elif kind not in _ORACLE_KINDS:
            problems.append(f"{ident}: oracle kind {kind} is not canonical")
    if not M5_LOCK_HASH.exists():
        problems.append("reports/tdd-lock-m5.sha256 missing")
    else:
        recorded = M5_LOCK_HASH.read_text(encoding="utf-8").strip()
        if recorded != hashlib.sha256(M5_TDD.read_bytes()).hexdigest():
            problems.append("M5 TDD-LOCK changed without ADR (hash mismatch)")
    return problems


def check_test_quality() -> Result:
    violations: list[str] = []
    for path in TESTS.rglob("test_*.py"):
        text = _text(path)
        if "assert True" in text:
            violations.append(f"{path}: assert True")
        if re.search(r"pytest\.skip\(", text):
            violations.append(f"{path}: pytest.skip")
        if re.search(r"pytest\.mark\.xfail", text):
            violations.append(f"{path}: xfail")
    return fail("\n".join(violations)) if violations else ok("no empty/skipped tests")


def check_regression() -> Result:
    baseline = REPORTS / "tdd-lock.sha256"
    if not baseline.exists():
        return fail("reports/tdd-lock.sha256 missing")
    expected = baseline.read_text(encoding="utf-8").strip()
    actual = hashlib.sha256(TDD.read_bytes()).hexdigest()
    return ok("TDD-LOCK unchanged") if expected == actual else fail("TDD-LOCK changed without ADR")


def check_pytest_unit() -> Result:
    # Same headroom as `check_flaky`/`_coverage_run`: the combined unit+contract+
    # security suite crosses the 120 s default on branch-traced PRIME runs. A killed
    # pass still surfaces as FAIL through run(), never as green.
    return run(
        ["python", "-m", "pytest", "tests/unit", "tests/contract", "tests/security", "-q"],
        timeout=600,
    )


def check_no_secrets() -> Result:
    patterns = ["AKIA", "BEGIN PRIVATE KEY", "PAGEHAND_MASTER_KEY="]
    hits: list[str] = []
    for path in list(_py(SRC)) + list(_py(TESTS)):
        text = _text(path)
        for pattern in patterns:
            if pattern in text:
                hits.append(f"{path}: {pattern}")
    return fail("\n".join(hits)) if hits else ok("no secret literals")


def check_dependency_audit() -> Result:
    return run(
        [
            "python",
            "-m",
            "pip_audit",
            "-r",
            "requirements-check.txt",
            "--no-deps",
        ],
        timeout=180,
    )


def check_no_debug() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        text = _text(path)
        if "breakpoint(" in text or "pdb.set_trace" in text:
            hits.append(str(path))
    return fail("\n".join(hits)) if hits else ok("no debug bypass")


def check_param_bounds() -> Result:
    snapshot = _text(SRC / "application" / "snapshot.py")
    wait = _text(SRC / "application" / "wait.py")
    if "check_observe" not in snapshot or "check_range" not in snapshot:
        return fail("snapshot does not validate bounds")
    if "check_timeout" not in wait:
        return fail("wait does not validate timeout")

    # M4 network boundary: filters, page size and body range are all checked at
    # the service/DTO edge, not deep in the journal.
    network_filter = _text(SRC / "domain" / "network_filter.py")
    network_page = _text(SRC / "domain" / "network_page.py")
    network_service = _text(SRC / "application" / "network.py")
    filter_tokens = ("config.glob_max", "config.regex_max", "config.filter_values_max", "MAX_SEQ")
    missing_filter = [token for token in filter_tokens if token not in network_filter]
    if missing_filter:
        return fail(f"network filter bounds missing: {missing_filter}")
    page_tokens = ("def check_page_limit", "def check_body_limit", "def check_body_offset")
    missing_page = [token for token in page_tokens if token not in network_page]
    if missing_page:
        return fail(f"network page/body bounds missing: {missing_page}")
    if "compiled.since_seq" not in network_page:
        return fail("network page does not honor the compiled since_seq floor")
    service_tokens = ("check_page_limit(", "check_body_limit(", "check_body_offset(")
    missing_service = [token for token in service_tokens if token not in network_service]
    if missing_service:
        return fail(f"network service does not apply bounds: {missing_service}")
    return ok("bounds validated at service boundary (snapshot/wait/network filters+page+body)")


def _evidence_skips(text: str) -> set[str]:
    skips: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if "[" not in stripped or "]" not in stripped:
            continue
        body = stripped[stripped.find("[") + 1 : stripped.rfind("]")]
        for token in body.split(","):
            name = token.strip().strip("'\"")
            if name and " " not in name:
                skips.add(name)
    return skips


def reports_freshness(
    reports: Path,
    *,
    expected_green: int,
    expected_skip: int,
    expected_total: int,
    evidence_text: str,
) -> list[str]:
    """Stale reports are a lie in the handoff artifact (A22/A26)."""
    problems: list[str] = []
    counter = re.search(
        r"(\d+)\s+pass\s*/\s*(\d+)\s+skipped\s*/\s*(\d+)\s+registered", evidence_text
    )
    if counter is None:
        problems.append("evidence counter missing")
    elif tuple(int(item) for item in counter.groups()) != (
        expected_green,
        expected_skip,
        expected_total,
    ):
        problems.append(
            "evidence counter is stale: "
            f"{counter.group(1)}/{counter.group(2)}/{counter.group(3)} != "
            f"{expected_green}/{expected_skip}/{expected_total}"
        )
    path = reports / "prime-check-full.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.append(f"reports/prime-check-full.json unreadable: {exc}")
        return problems
    summary = payload.get("summary") if isinstance(payload, dict) else None
    if not isinstance(summary, dict):
        problems.append("prime-check-full.json has no summary")
        return problems
    actual = (
        int(summary.get("pass", -1)),
        int(summary.get("skip", -1)),
        int(summary.get("total", -1)),
    )
    if actual != (expected_green, expected_skip, expected_total):
        problems.append(
            f"prime-check-full.json is stale: {actual} != "
            f"{(expected_green, expected_skip, expected_total)}"
        )
    return problems


def _collected_tests() -> int | None:
    """Live collection count parsed from the full log (F-001: never the tail)."""
    passed, output = run_log(
        ["python", "-m", "pytest", "--collect-only", "-q", "-o", "addopts="], timeout=180
    )
    if not passed:
        return None
    match = re.search(r"(\d+)\s+tests collected", output)
    return None if match is None else int(match.group(1))


_ATTESTATION_KEYS = ("reasoning", "adversarial", "decisions_logged")
_ABSOLUTE_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/])")


def _attestation_problems(text: str, root: Path) -> list[str]:
    """Every ``reasoning/adversarial/decisions_logged`` value names a file under ROOT.

    Attestation is not a gate (it is PRESENT/MISSING), but a path that does not
    exist or that escapes the repo is not evidence at all (A26/B09). An empty or
    malformed line fails instead of being skipped.
    """
    problems: list[str] = []
    resolved_root = root.resolve()
    for line in text.splitlines():
        match = re.match(r"^\s*(reasoning|adversarial|decisions_logged):\s*(.*)$", line)
        if match is None:
            continue
        key, body = match.group(1), match.group(2).strip()
        if not body:
            problems.append(f"{key}: empty path")
            continue
        items = [part.strip() for part in body.split(",")] if key == "decisions_logged" else [body]
        if any(not item for item in items):
            problems.append(f"{key}: empty path in list")
            continue
        for item in items:
            if _ABSOLUTE_PATH.match(item) or ".." in Path(item).parts:
                problems.append(f"{key}: path escapes root: {item}")
                continue
            candidate = (resolved_root / item).resolve()
            if resolved_root not in candidate.parents:
                problems.append(f"{key}: path escapes root: {item}")
                continue
            if not candidate.is_file():
                problems.append(f"{key}: missing path: {item}")
    return problems


def _evidence_tests(text: str) -> list[str]:
    """The TESTS and COVERAGE lines are claims; validate them, not just counters."""
    problems: list[str] = []
    tests = re.search(
        r"tests:\s*(\d+)\s+passed\s*/\s*(\d+)\s+skipped\s*/\s*(\d+)\s+collected", text
    )
    if tests is None:
        problems.append("evidence tests line (passed/skipped/collected) missing")
    else:
        passed, skipped, collected = (int(group) for group in tests.groups())
        if passed <= 0 or passed + skipped != collected:
            problems.append("evidence tests line is inconsistent")
        live = _collected_tests()
        if live is None:
            problems.append("evidence tests line is unverified: live collection count unavailable")
        elif collected != live:
            problems.append(f"evidence tests line is stale: collected={collected} != {live}")
    critical = re.search(r"critical:\s*(\d+(?:\.\d+)?)%", text)
    rest = re.search(r"rest:\s*(\d+(?:\.\d+)?)%", text)
    if critical is None or float(critical.group(1)) < 100.0:
        problems.append("evidence coverage critical line is missing or below 100%")
    if rest is None or float(rest.group(1)) < 90.0:
        problems.append("evidence coverage rest line is missing or below 90%")
    return problems


def _publish_full_summary(
    *,
    report: list[dict[str, object]],
    passes: int,
    skips: int,
    failed: list[dict[str, object]],
) -> None:
    """Publish this full run's counters into the machine-readable artifact (A22/A26).

    The file is never hand-written and never edited by a failing gate: a run with
    any red gate except a one-run-behind evidence artifact leaves the old file in
    place, so evidence-block stays red until a real green full run publishes it.
    """
    stale_only = (
        len(failed) == 1
        and failed[0]["id"] == "evidence-block"
        and "prime-check-full.json is stale" in str(failed[0]["detail"])
    )
    if failed and not stale_only:
        return
    green = passes + (1 if stale_only else 0)
    (REPORTS / "prime-check-full.json").write_text(
        json.dumps(
            {
                "summary": {
                    "pass": green,
                    "fail": 0,
                    "skip": skips,
                    "total": len(report),
                }
            }
        ),
        encoding="utf-8",
    )


def check_evidence() -> Result:
    if not EVIDENCE.exists():
        return fail("reports/evidence.md missing")
    text = _text(EVIDENCE)
    required = [
        "PRIME_CHECK",
        "COVERAGE",
        "TAXONOMY",
        "SURFACE",
        "SECRETS",
        "PERF",
        "ARTIFACTS",
        "skip_reasons",
        "M2",
    ]
    missing = [key for key in required if key not in text]
    if missing:
        return fail(f"missing: {missing}")
    if "line+branch" not in text.lower() and "line + branch" not in text.lower():
        return fail("COVERAGE does not state line+branch")
    claims = _evidence_tests(text)
    if claims:
        return fail("; ".join(claims))
    attestation = _attestation_problems(text, ROOT)
    if attestation:
        return fail("; ".join(attestation[:12]))
    counter = re.search(r"(\d+)\s+pass\s*/\s*(\d+)\s+skipped\s*/\s*(\d+)\s+registered", text)
    if counter is None:
        return fail("evidence counter (pass/skipped/registered) missing")
    green, skipped, registered = (int(group) for group in counter.groups())
    expected_skip = {gate.id for gate in GATES if gate.check == "skip"}
    if registered != len(GATES):
        return fail(f"evidence registered={registered} != registry={len(GATES)}")
    if skipped != len(expected_skip):
        return fail(f"evidence skipped={skipped} != registry skips={len(expected_skip)}")
    if green != registered - skipped:
        return fail(f"steps_green {green} != registered - skipped {registered - skipped}")
    listed = _evidence_skips(text.split("## SKIP_REASONS")[-1].split("## SURFACE")[0])
    absent = sorted(expected_skip - listed)
    if absent:
        return fail(f"skipped gates without a reason: {absent[:12]}")
    extra = sorted(listed - expected_skip)
    if extra:
        return fail(f"skip reasons name non-skipped gates: {extra[:12]}")
    freshness = reports_freshness(
        REPORTS,
        expected_green=registered - skipped,
        expected_skip=skipped,
        expected_total=registered,
        evidence_text=text,
    )
    if freshness:
        return fail("; ".join(freshness))
    return ok(f"evidence honest: green={green} skipped={skipped} registered={registered}")


def check_dead_code() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        text = _text(path)
        if "if False:" in text or "while False:" in text:
            hits.append(str(path))
    return fail("\n".join(hits)) if hits else ok("no dead branches")


def check_file_size() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        lines = len(_text(path).splitlines())
        if lines > 300:
            hits.append(f"{path}: {lines} lines")
    return fail("\n".join(hits)) if hits else ok("files <= 300 lines")


_COMPLEX = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.ExceptHandler,
    ast.IfExp,
    ast.BoolOp,
)


def _complexity(fn: ast.AST) -> int:
    score = 1
    for node in ast.walk(fn):
        if isinstance(node, _COMPLEX):
            score += 1
        if isinstance(node, ast.BoolOp):
            score += len(node.values) - 1
    return score


def check_cyclomatic() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        tree = _ast(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                score = _complexity(node)
                if score > 15:
                    hits.append(f"{path}:{node.name} complexity={score}")
    return fail("\n".join(hits[:10])) if hits else ok("cyclomatic <= 15")


def check_import_boundaries() -> Result:
    violations: list[str] = []
    for path in _py(SRC / "adapters"):
        for name in _imports(path):
            if name.startswith("pagehand.application") or name.startswith("pagehand.interfaces"):
                violations.append(f"{path}: imports {name}")
    return (
        fail("\n".join(violations)) if violations else ok("adapters do not import app/interfaces")
    )


def check_deterministic() -> Result:
    hits: list[str] = []
    for path in _py(SRC / "domain"):
        text = _text(path)
        if re.search(r"\b(time\.|uuid\.|random\.|os\.environ)", text):
            hits.append(str(path))
    return fail("\n".join(hits)) if hits else ok("domain deterministic")


def _public_none_returns(path: Path) -> list[str]:
    hits: list[str] = []
    tree = _ast(path)
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if node.name.startswith("_"):
            continue
        annotation = ast.unparse(node.returns) if node.returns else ""
        if "None" in annotation:
            continue
        for child in ast.walk(node):
            if isinstance(child, ast.Return) and (
                child.value is None
                or (isinstance(child.value, ast.Constant) and child.value.value is None)
            ):
                hits.append(f"{path}:{node.name}")
    return hits


def check_anti_null() -> Result:
    hits: list[str] = []
    for path in list(_py(SRC / "domain")) + list(_py(SRC / "application")):
        hits.extend(_public_none_returns(path))
    return fail("\n".join(hits)) if hits else ok("no public None returns in domain/application")


def check_anemic() -> Result:
    hits: list[str] = []
    for path in list(_py(SRC / "domain")) + list(_py(SRC / "application")):
        for line in _text(path).splitlines():
            if line and not line[0].isspace() and re.search(r"\.status\s*=", line):
                hits.append(f"{path}: {line.strip()}")
    return fail("\n".join(hits)) if hits else ok("no module-level anemic status assignment")


def check_di_purity() -> Result:
    hits: list[str] = []
    for path in _py(SRC / "application"):
        for name in _imports(path):
            if name.startswith("pagehand.adapters"):
                hits.append(f"{path}: imports {name}")
    return fail("\n".join(hits)) if hits else ok("application depends on ports only")


def check_composition_root() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        if path.name == "composition.py":
            continue
        text = _text(path)
        for token in ("PlaywrightDriver(", "SystemClock(", "SystemIdGenerator("):
            if token in text:
                hits.append(f"{path}: {token}")
    return fail("\n".join(hits)) if hits else ok("adapters constructed only in composition")


def _safe_pragma_int(node: ast.JoinedStr) -> bool:
    literal = "".join(
        part.value
        for part in node.values
        if isinstance(part, ast.Constant) and isinstance(part.value, str)
    )
    if "PRAGMA " not in literal.upper():
        return False
    formatted = [part for part in node.values if isinstance(part, ast.FormattedValue)]
    return bool(formatted) and all(
        isinstance(part.value, ast.Call)
        and isinstance(part.value.func, ast.Name)
        and part.value.func.id == "int"
        for part in formatted
    )


def check_no_string_sql() -> Result:
    """Parameterized SQL only: fail string-built statements, allow int PRAGMAs + params."""
    hits: list[str] = []
    for path in _py(SRC):
        tree = _ast(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else func.id
                if isinstance(func, ast.Name)
                else ""
            )
            if name not in {"execute", "executemany", "executescript"} or not node.args:
                continue
            first = node.args[0]
            built = isinstance(first, ast.BinOp)
            if isinstance(first, ast.JoinedStr):
                built = not _safe_pragma_int(first)
            if isinstance(first, ast.Call) and isinstance(first.func, ast.Attribute):
                built = first.func.attr in {"format", "join", "replace"}
            if built:
                hits.append(f"{path}:{node.lineno}: string-built SQL")
    return fail("\n".join(hits[:10])) if hits else ok("parameterized SQL only")


def check_no_ddl() -> Result:
    text = _all_src().upper()
    bad = [word for word in ("CREATE TABLE", "ALTER TABLE", "DROP TABLE") if word in text]
    return fail(f"DDL in src: {bad}") if bad else ok("no DDL in app")


def _migration_sql() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((SRC / "adapters" / "sqlite" / "migrations").glob("*.sql"))
    )


def check_migration_path() -> Result:
    directory = SRC / "adapters" / "sqlite" / "migrations"
    files = sorted(directory.glob("*.sql"))
    if not files:
        return fail("no versioned migrations")
    names = [path.name for path in files]
    if not names[0].startswith("001_"):
        return fail("first migration is not 001")
    sql = _migration_sql()
    required = (
        "schema_migrations",
        "profiles",
        "profile_keys",
        "profile_state",
        "session_manifests",
    )
    absent = [table for table in required if f"TABLE IF NOT EXISTS {table}" not in sql]
    if absent:
        return fail(f"migration 001 lacks tables: {absent}")
    ddl = check_no_ddl()
    if ddl.status != "PASS":
        return ddl
    test = TESTS / "integration" / "test_m3_profile_sqlite.py"
    if not test.exists():
        return fail("migration test missing")
    return ok(f"migrations={len(files)}; DDL only in SQL; test present")


def check_schema_drift() -> Result:
    from pagehand.adapters.sqlite.db import connect
    from pagehand.adapters.sqlite.migrate import apply, latest_version

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "drift.db"
        connection = connect(path)
        try:
            first = apply(connection, now_ms=1)
            second = apply(connection, now_ms=2)
            tables = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            expected = {
                "schema_migrations",
                "profiles",
                "profile_keys",
                "profile_state",
                "session_manifests",
                "dispatch_log",
            }
            if tables != expected:
                return fail(f"schema drift: tables={sorted(tables)}")
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(profile_state)").fetchall()
            }
            wanted = {"profile_id", "version", "nonce", "ciphertext", "aad", "updated_ms"}
            if columns != wanted:
                return fail(f"profile_state columns drifted: {sorted(columns)}")
            rows = connection.execute("SELECT COUNT(*) AS n FROM schema_migrations").fetchone()
            if int(rows["n"]) != len(
                list((SRC / "adapters" / "sqlite" / "migrations").glob("*.sql"))
            ):
                return fail("schema_migrations row count != migration files")
        finally:
            connection.close()
    if first != latest_version() or second != latest_version():
        return fail("user_version does not match the latest migration")
    return ok(f"schema drift clean; user_version={second}; tables=5")


def check_static_security() -> Result:
    return run(["ruff", "check", "--select", "S", "src"])


def check_pii_log() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        for line in _text(path).splitlines():
            if ("logger." in line or "print(" in line) and re.search(
                r"password|token|cookie|secret", line, re.I
            ):
                hits.append(f"{path}: {line.strip()[:80]}")
    return fail("\n".join(hits)) if hits else ok("no PII in logs")


def _identifiers(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
    return names


def check_session_token() -> Result:
    tree = _ast(SRC / "application" / "session.py")
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "session"
    ]
    if not calls:
        return fail("session id is not generated by an IdGenerator.session() call")
    leaked = sorted(
        name for name in _identifiers(tree) if name.lower() in {"token", "access_token", "cookie"}
    )
    if leaked:
        return fail(f"session registry carries token/cookie identifiers: {leaked}")
    return ok("AST: opaque session id owner; no token/cookie field")


def check_trust_pipeline() -> Result:
    boundary = SRC / "interfaces" / "mcp"
    for path in _py(boundary):
        tree = _ast(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "pagehand.adapters"
            ):
                return fail(f"tool boundary imports adapters: {path.name}:{node.lineno}")
            if isinstance(node, ast.Import) and any(
                alias.name.startswith("pagehand.adapters") for alias in node.names
            ):
                return fail(f"tool boundary imports adapters: {path.name}:{node.lineno}")
            if isinstance(node, ast.Attribute) and node.attr == "page":
                return fail(f"tool boundary touches the page directly: {path.name}:{node.lineno}")
    dispatcher = _ast(boundary / "tools.py")
    dispatched = [
        node
        for node in ast.walk(dispatcher)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "enforce_tool_gate"
    ]
    if not dispatched:
        return fail("dispatch does not call the auth gate (enforce_tool_gate)")
    handlers = 0
    required = {name for names in _route_handlers().values() for name in names}
    for filename in ("routes.py", "routes_profile.py", "routes_state.py"):
        tree = _ast(boundary / filename)
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef) or node.name not in required:
                continue
            handlers += 1
            called = {
                child.func.id
                for child in ast.walk(node)
                if isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
            }
            called |= {
                child.func.attr
                for child in ast.walk(node)
                if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
            }
            validators = {
                "_str",
                "_opt_str",
                "_opt_int",
                "_invalid_action",
                "_string_list",
                "session_action",
                "handoff",
                "handle",
                "route_extract",
                "capabilities_payload",
                "meta_payload",
                "get",
                "peek",
            }
            if not called & validators:
                return fail(f"handler {filename}:{node.name} has no schema/authz call site")
    return ok(
        f"AST: schema-first boundary; validator call sites={handlers}; authz N/A(single-tenant)"
    )


def _class_members(node: ast.ClassDef, bases: dict[str, ast.ClassDef]) -> set[str]:
    """Direct members plus inherited ones — a subclass satisfies the Protocol."""
    members: set[str] = set()
    for item in node.body:
        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
            members.add(item.name)
        elif isinstance(item, ast.Assign):
            members.update(target.id for target in item.targets if isinstance(target, ast.Name))
        elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            members.add(item.target.id)
    for base in node.bases:
        if isinstance(base, ast.Name) and base.id in bases:
            members |= _class_members(bases[base.id], bases)
    return members


def _class_index() -> dict[str, ast.ClassDef]:
    found: dict[str, ast.ClassDef] = {}
    for folder in ("adapters", "application", "interfaces", "domain", "ports"):
        for path in _py(SRC / folder):
            for node in ast.walk(_ast(path)):
                if isinstance(node, ast.ClassDef):
                    found.setdefault(node.name, node)
    for name in ("app.py", "composition.py", "composition_services.py"):
        path = SRC / name
        if not path.is_file():
            continue
        for node in ast.walk(_ast(path)):
            if isinstance(node, ast.ClassDef):
                found.setdefault(node.name, node)
    return found


def _protocol_members(name: str) -> set[str] | None:
    for path in _py(SRC / "ports"):
        for node in ast.walk(_ast(path)):
            if isinstance(node, ast.ClassDef) and node.name == name:
                return _class_members(node, {})
    return None


def _annotation_names(node: ast.AST | None) -> set[str]:
    if node is None:
        return set()
    return {item.id for item in ast.walk(node) if isinstance(item, ast.Name)}


def _port_call_sites(port: str) -> int:
    """AST call sites: an annotated parameter, or self._x assigned from one."""
    calls = 0
    for path in [*_py(SRC / "application"), *_py(SRC / "interfaces")]:
        tree = _ast(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                annotated = {
                    arg.arg
                    for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
                    if port in _annotation_names(arg.annotation)
                }
                for call in ast.walk(node):
                    if (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id in annotated
                    ):
                        calls += 1
            if not isinstance(node, ast.ClassDef):
                continue
            init = next(
                (
                    item
                    for item in node.body
                    if isinstance(item, ast.FunctionDef) and item.name == "__init__"
                ),
                None,
            )
            if init is None:
                continue
            owned = {
                arg.arg
                for arg in (*init.args.posonlyargs, *init.args.args, *init.args.kwonlyargs)
                if port in _annotation_names(arg.annotation)
            }
            attrs = {
                target.attr
                for item in ast.walk(init)
                if isinstance(item, ast.Assign)
                and isinstance(item.value, ast.Name)
                and item.value.id in owned
                for target in item.targets
                if isinstance(target, ast.Attribute)
            }
            for method in node.body:
                if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                for call in ast.walk(method):
                    if (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Attribute)
                        and isinstance(call.func.value.value, ast.Name)
                        and call.func.value.value.id == "self"
                        and call.func.value.attr in attrs
                    ):
                        calls += 1
    return calls


def _constructed_names() -> set[str]:
    """Adapter factories are part of the composition root's construction graph."""
    names: set[str] = set()
    architecture = _checker_config().get("architecture")
    raw = architecture.get("composition_root_scope") if isinstance(architecture, dict) else None
    scopes = raw if isinstance(raw, list) and raw else ["src/pagehand/composition.py"]
    paths: list[Path] = []
    for scope in scopes:
        path = ROOT / str(scope)
        paths.append(path) if path.is_file() else paths.extend(_py(path))
    paths.extend(_py(SRC / "adapters"))
    for path in paths:
        for node in ast.walk(_ast(path)):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)
    return names


def check_live_surface() -> Result:
    declared = _checker_config().get("ports")
    outbound = declared.get("outbound") if isinstance(declared, dict) else None
    inbound = declared.get("inbound") if isinstance(declared, dict) else None
    if not isinstance(outbound, list) or not outbound:
        return fail("prime_check.config.yaml ports.outbound is missing")
    classes = _class_index()
    members = {name: _class_members(node, classes) for name, node in classes.items()}
    constructed = _constructed_names()
    problems: list[str] = []
    for raw_port in outbound:
        port = str(raw_port)
        methods = _protocol_members(port)
        if not methods:
            problems.append(f"{port}: no Protocol in src/pagehand/ports")
            continue
        implementations = [name for name, own in members.items() if methods <= own]
        built = [name for name in implementations if name in constructed]
        if not built:
            problems.append(f"{port}: no implementation constructed in composition/factories")
        calls = _port_call_sites(port)
        if calls < 1:
            problems.append(f"{port}: no application call site on an annotated port")
    for raw_port in inbound if isinstance(inbound, list) else []:
        port = str(raw_port)
        if not _protocol_members(port):
            problems.append(f"{port}: no inbound Protocol")
        elif _port_call_sites(port) < 1:
            problems.append(f"{port}: no application call site on an inbound port")
    if problems:
        return fail(f"live-surface: {problems[:8]}")
    return ok(
        f"AST: outbound ports={len(outbound)} constructed+called; "
        f"inbound={len(inbound or [])} called"
    )


_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_LOCAL_ACTION = "./"


def _permission_problems(scope: str, value: object) -> list[str]:
    """Explicit permissions only; every granted scope must be read/none (A40/A23)."""
    if value is None:
        return [f"{scope}: permissions are not declared"]
    if isinstance(value, str):
        if value.strip().lower() == "read-all":
            return []
        return [f"{scope}: permissions={value!r} is not least privilege"]
    if not isinstance(value, dict):
        return [f"{scope}: permissions are not a mapping"]
    problems: list[str] = []
    for key, granted in value.items():
        if isinstance(granted, str) and granted.strip().lower().startswith("write"):
            problems.append(f"{scope}: {key} has {granted!r}")
    return problems


def _uses_problem(uses: str) -> str | None:
    if uses.startswith(_LOCAL_ACTION):
        return None
    if "@" not in uses:
        return f"action {uses!r} has no ref"
    ref = uses.split("@", 1)[1].split()[0]
    if not _SHA40.fullmatch(ref):
        return f"action {uses!r} is not pinned to a 40-hex commit SHA"
    return None


def ci_harden_problems(workflow: Mapping[str, object]) -> list[str]:
    """Semantic CI hardening: parsed YAML, least privilege, pinned actions, no exfil."""
    problems: list[str] = _permission_problems("workflow", workflow.get("permissions"))
    raw_jobs = workflow.get("jobs")
    if not isinstance(raw_jobs, dict) or not raw_jobs:
        return [*problems, "ci.yml has no jobs"]
    for name, raw_job in raw_jobs.items():
        if not isinstance(raw_job, dict):
            problems.append(f"job {name}: not a mapping")
            continue
        problems.extend(_permission_problems(f"job {name}", raw_job.get("permissions")))
        raw_steps = raw_job.get("steps")
        steps = raw_steps if isinstance(raw_steps, list) else []
        for step in steps:
            if not isinstance(step, dict):
                continue
            uses = step.get("uses")
            if isinstance(uses, str):
                problem = _uses_problem(uses)
                if problem is not None:
                    problems.append(f"job {name}: {problem}")
        if "windows" in str(name).lower() and "secrets." in json.dumps(raw_job):
            problems.append(f"job {name}: references secrets outside the allowlist")
    return problems


def check_ci_harden() -> Result:
    workflow = _ci_workflow()
    if not workflow:
        return fail("ci.yml is not parseable YAML")
    problems = [f"ci.yml: {problem}" for problem in ci_harden_problems(workflow)]
    nightly_path = ROOT / ".github" / "workflows" / "nightly.yml"
    if nightly_path.exists():
        nightly = _workflow(nightly_path)
        if not nightly:
            problems.append("nightly.yml is not parseable YAML")
        else:
            problems.extend(f"nightly.yml: {problem}" for problem in ci_harden_problems(nightly))
    if problems:
        return fail("; ".join(problems[:8]))
    parsed = "ci.yml + nightly.yml" if nightly_path.exists() else "ci.yml"
    return ok(
        f"{parsed} parsed; explicit read-only permissions per job; no write scope; "
        "every action pinned to a 40-hex SHA; windows job has no secret reference"
    )


def check_no_swallow() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        tree = _ast(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if node.type is None:
                hits.append(f"{path}: bare except")
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                hits.append(f"{path}: except/pass")
            caught = ast.unparse(node.type) if node.type is not None else ""
            body = ast.unparse(node)
            if "CancelledError" in caught and "raise" not in body:
                hits.append(f"{path}: CancelledError swallowed")
            if (
                caught in {"Exception", "BaseException"}
                and ("application" in path.parts or "domain" in path.parts)
                and not any(token in body for token in ("raise", "map_exception", "_fail"))
            ):
                hits.append(f"{path}: generic exception not mapped")
    return fail("\n".join(hits)) if hits else ok("no swallowed errors or cancellation")


def _checker_constants(tree: ast.AST) -> tuple[set[str], set[str]]:
    """Registered check names and the names CHECKS really contains."""
    if not isinstance(tree, ast.Module):
        return set(), set()
    checks: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign | ast.AnnAssign):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(target, ast.Name) and target.id == "CHECKS":
                value = node.value
                if isinstance(value, ast.Dict):
                    checks = {
                        key.value
                        for key in value.keys
                        if isinstance(key, ast.Constant) and isinstance(key.value, str)
                    }
    registered: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "add"
            and len(node.args) >= 4
            and isinstance(node.args[3], ast.Constant)
            and isinstance(node.args[3].value, str)
        ):
            registered.add(node.args[3].value)
    return registered, checks


def _always_pass(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    body = [
        item
        for item in node.body
        if not (
            isinstance(item, ast.Expr)
            and isinstance(item.value, ast.Constant)
            and isinstance(item.value.value, str)
        )
    ]
    if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
        return False
    value = body[0].value
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        if value.func.id == "ok":
            return True
        if value.func.id == "Result" and value.args:
            first = value.args[0]
            return isinstance(first, ast.Constant) and first.value == "PASS"
    return False


def check_checker_integrity() -> Result:
    hits: list[str] = []
    scripts = sorted((ROOT / "scripts").glob("*.py"))
    for path in scripts:
        tree = _ast(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.If | ast.While):
                test = node.test
                if isinstance(test, ast.Constant) and not test.value:
                    hits.append(f"{path}:{node.lineno}: constant-false branch")
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if not node.name.startswith("check_"):
                    continue
                if _always_pass(node):
                    hits.append(f"{path}:{node.lineno}: always-pass function {node.name}")
                for child in ast.walk(node):
                    if not isinstance(child, ast.Return):
                        continue
                    if isinstance(child.value, ast.List) and not child.value.elts:
                        hits.append(f"{path}:{child.lineno}: return []")
                    if isinstance(child.value, ast.Name) and child.value.id == "GREEN":
                        hits.append(f"{path}:{child.lineno}: return GREEN")
    checker_path = ROOT / "scripts" / "prime_check.py"
    registered, checks = _checker_constants(_ast(checker_path))
    if not registered or not checks:
        hits.append("checker registry/CHECKS could not be parsed")
    unknown = sorted(name for name in registered if name != "skip" and name not in checks)
    if unknown:
        hits.append(f"registered checks without a runner: {unknown[:10]}")
    orphan = sorted(name for name in checks if name not in registered and name != "skip")
    if orphan:
        hits.append(f"runners with no registered gate: {orphan[:10]}")
    return (
        fail("\n".join(hits))
        if hits
        else ok(f"checker AST clean; gates={len(registered)} runners={len(checks)}")
    )


def check_ignored_test() -> Result:
    hits: list[str] = []
    for path in _py(TESTS):
        text = _text(path)
        if re.search(r"@pytest\.mark\.skip\(", text) or re.search(r"@pytest\.mark\.xfail", text):
            hits.append(str(path))
    return fail("\n".join(hits)) if hits else ok("no ignored tests")


def _call_graph() -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    for root in (SRC, TESTS):
        for path in _py(root):
            try:
                tree = _ast(path)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                called = graph.setdefault(node.name, set())
                for child in ast.walk(node):
                    if not isinstance(child, ast.Call):
                        continue
                    func = child.func
                    if isinstance(func, ast.Name):
                        called.add(func.id)
                    elif isinstance(func, ast.Attribute):
                        called.add(func.attr)
    return graph


def _reachable(seed: set[str], graph: dict[str, set[str]]) -> set[str]:
    seen: set[str] = set()
    todo = list(seed)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo.extend(graph.get(name, ()))
    return seen


def _route_handlers() -> dict[str, set[str]]:
    """tool name -> handler call names, parsed from the real router dict."""
    routes: dict[str, set[str]] = {}
    tree = _ast(SRC / "interfaces" / "mcp" / "tools.py")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        targets = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if "routes" not in targets or not isinstance(node.value, ast.Dict):
            continue
        for key, value in zip(node.value.keys, node.value.values, strict=False):
            if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                continue
            names: set[str] = set()
            if isinstance(value, ast.Attribute):
                names.add(value.attr)
            routes[key.value] = names
    return routes


def _string_constants(node: ast.AST) -> set[str]:
    return {
        child.value
        for child in ast.walk(node)
        if isinstance(child, ast.Constant) and isinstance(child.value, str)
    }


def _module_producers() -> dict[str, list[tuple[Path, set[str]]]]:
    producers: dict[str, list[tuple[Path, set[str]]]] = {}
    for path in _py(SRC):
        tree = _ast(path)
        module_tokens = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        }
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "PageHandError"
                and node.args
                and isinstance(node.args[0], ast.Attribute)
                and isinstance(node.args[0].value, ast.Name)
                and node.args[0].value.id == "ErrorCode"
            ):
                continue
            code = node.args[0].attr
            producers.setdefault(code, []).append((path, module_tokens))
    return producers


def _error_ownership() -> dict[str, str]:
    try:
        loaded = yaml.safe_load(ERROR_OWNERSHIP.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(loaded, dict) or not isinstance(loaded.get("owners"), dict):
        return {}
    return {str(code): str(owner) for code, owner in loaded["owners"].items()}


def _function_strings() -> dict[str, set[str]]:
    """String constants per function, built in one pass over src+tests."""
    found: dict[str, set[str]] = {}
    for root in (TESTS, SRC):
        for path in _py(root):
            try:
                tree = _ast(path)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    found.setdefault(node.name, set()).update(_string_constants(node))
    return found


def _test_reach_index(
    graph: dict[str, set[str]], routes: dict[str, set[str]]
) -> list[tuple[str, set[str]]]:
    """(test body, reachable symbols incl. routed tool handlers) for every test."""
    strings = _function_strings()
    index: list[tuple[str, set[str]]] = []
    for path in _py(TESTS):
        text = _text(path)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and node.name.startswith("test_")
            ):
                continue
            body = ast.get_source_segment(text, node) or ""
            called = {
                child.func.id
                for child in ast.walk(node)
                if isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
            } | {
                child.func.attr
                for child in ast.walk(node)
                if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
            }
            reachable = _reachable(called, graph)
            tools = {
                tool for name in reachable for tool in routes.keys() & strings.get(name, set())
            }
            for tool in tools:
                reachable |= _reachable(routes.get(tool, set()), graph)
            index.append((body, reachable))
    return index


def check_err_variant() -> Result:
    """Every produced code needs a test that reaches its producer/return site.

    A token-only assertion is not evidence. Codes with no production path in this
    slice must be mapped to a slice in design/M3-ERROR-OWNERSHIP.yaml.
    """
    from pagehand.domain.errors import ErrorCode

    producers = _module_producers()
    graph = _call_graph()
    routes = _route_handlers()
    index = _test_reach_index(graph, routes)
    problems: list[str] = []
    produced_codes = set(producers)
    for code in sorted(produced_codes):
        tokens = set().union(*(module for _, module in producers[code]))
        observed = any(
            (f"ErrorCode.{code}" in body or f'"{code}"' in body) and bool(tokens & reachable)
            for body, reachable in index
        )
        if not observed:
            problems.append(f"{code}: no test calls the producer/return site")
    owners = _error_ownership()
    members = {member.name for member in ErrorCode}
    unknown = sorted(set(owners) - members)
    if unknown:
        problems.append(f"ownership map names unknown codes: {unknown}")
    unmapped = sorted(
        member for member in members if member not in produced_codes and member not in owners
    )
    if unmapped:
        problems.append(f"enum-only codes without producer or slice mapping: {unmapped}")
    return (
        fail("\n".join(problems[:10]))
        if problems
        else ok(f"produced codes={len(produced_codes)} ownership-mapped={len(owners)}")
    )


def check_pytest_integration() -> Result:
    return run(["python", "-m", "pytest", "tests/integration", "-q"])


def check_pytest_property() -> Result:
    return run(["python", "-m", "pytest", "tests/unit/test_properties.py", "-q"])


def check_pytest_contract() -> Result:
    return run(["python", "-m", "pytest", "tests/contract", "-q"])


_SECURE_FILE_OWNERS = {
    "src/pagehand/adapters/fs/secure_file.py",
    "src/pagehand/adapters/win/acl_backend.py",
    "src/pagehand/adapters/win/acl_native.py",
}
_MODE_MUTATIONS = frozenset(
    {"chmod", "fchmod", "lchmod", "copymode", "umask", "SetNamedSecurityInfoW"}
)
_FS_CREATORS = frozenset(
    {
        "write_text",
        "write_bytes",
        "NamedTemporaryFile",
        "mkstemp",
        "mkdtemp",
        "mkdir",
        "makedirs",
        "copytree",
        "copy2",
        "copyfile",
    }
)


def _called_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


_WRITE_MODE_CHARS = frozenset("wax+")
_MODE_READ, _MODE_LITERAL, _MODE_DYNAMIC = "read", "literal", "dynamic"


def _write_mode(node: ast.Call) -> tuple[str, str]:
    """Classify the mode argument of a *file* ``open`` call.

    ``open(path, mode)``/``builtins.open``/``io.open`` are the file forms. ``x.open(arg)``
    is an ordinary method call (ObjectStore, cipher, socket), so only a literal write mode
    makes it a creator — the prior behaviour, kept deliberately. A non-literal mode on the
    real file form is ``dynamic``: the gate cannot prove it is read-only (F-007), and
    ``r+``/``r+b`` write because they contain ``+``.
    """
    if _called_name(node) != "open" or _is_os_open(node):
        return _MODE_READ, ""
    func = node.func
    file_open = isinstance(func, ast.Name) or (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id in {"builtins", "io"}
    )
    if file_open:
        candidate = node.args[1] if len(node.args) > 1 else None
    else:
        candidate = node.args[0] if node.args else None
    for keyword in node.keywords:
        if keyword.arg == "mode":
            candidate = keyword.value
    if candidate is None:
        return _MODE_READ, ""
    if isinstance(candidate, ast.Constant) and isinstance(candidate.value, str):
        return _MODE_LITERAL, candidate.value
    return (_MODE_DYNAMIC, "") if file_open else (_MODE_READ, "")


def _is_os_open(node: ast.Call) -> bool:
    func = node.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "open"
        and isinstance(func.value, ast.Name)
        and func.value.id == "os"
    )


def _creates_path(node: ast.Call) -> str | None:
    """Name the call when it creates a file/dir leaf, else ``None``."""
    name = _called_name(node)
    if name in _FS_CREATORS:
        return name
    if _is_os_open(node):
        return "os.open"
    if name == "open":
        kind, mode = _write_mode(node)
        if kind == _MODE_DYNAMIC:
            return "open(<non-literal mode>)"
        if kind == _MODE_LITERAL and set(mode) & _WRITE_MODE_CHARS:
            return f"open({mode})"
        return None
    if name == "touch" and not node.args:
        # ``path.touch()`` creates a leaf; ``session.touch(now_ms)`` takes an argument.
        return "touch"
    return None


def _string_arguments(node: ast.Call) -> list[str]:
    return [
        child.value
        for child in ast.walk(node)
        if isinstance(child, ast.Constant) and isinstance(child.value, str)
    ]


def _uses_name(tree: ast.AST, name: str) -> bool:
    """True when ``name`` is real code (a name, attribute, import alias or definition).

    Comments, docstrings and string literals are data, so a comment-only module cannot
    satisfy a marker check.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == name:
            return True
        if isinstance(node, ast.Attribute) and node.attr == name:
            return True
        if isinstance(node, ast.alias) and node.name == name:
            return True
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
            return True
    return False


def _functions(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


def _call_names(function: ast.AST) -> set[str]:
    """Names/attributes this function calls — the intra-module edge of the writer graph."""
    names: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            name = _called_name(node)
            if name:
                names.add(name)
    return names


def _harden_call_names(function: ast.AST) -> set[str]:
    return {
        node.func.attr
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"harden", "verify"}
    }


def fs_writer_hits(sources: Mapping[str, str]) -> list[str]:
    """Every creator must be proved by a ``harden``/``verify`` call in its own function (F-007).

    A module-scoped token elsewhere in the file is not proof: the creator's enclosing
    function must call the SecureFile port, or an in-module caller of that function must
    (``network_disk._create_leaf`` is reached from ``append``, which hardens first).
    """
    hits: list[str] = []
    for rel, text in sources.items():
        if rel in _SECURE_FILE_OWNERS:
            continue
        tree = ast.parse(text)
        functions = _functions(tree)
        guarded = bool(_harden_call_names(tree))
        if not guarded:
            creators = [
                f"{creator}:{node.lineno}"
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and (creator := _creates_path(node))
            ]
            if creators:
                hits.append(f"{rel}: {', '.join(creators[:3])} (no harden/verify call)")
            continue
        harden_callers = {function.name for function in functions if _harden_call_names(function)}
        for function in functions:
            creators = [
                f"{creator}:{node.lineno}"
                for node in ast.walk(function)
                if isinstance(node, ast.Call) and (creator := _creates_path(node))
            ]
            if not creators or function.name in harden_callers:
                continue
            callers = {fn.name for fn in functions if function.name in _call_names(fn)}
            if callers & harden_callers:
                continue
            hits.append(f"{rel}: {', '.join(creators[:3])} in {function.name}")
    return hits


# ------------------------------------------------------------------ path-jail AST
_JAIL_COMPARES = (ast.NotEq, ast.Eq)


def _attribute_calls(tree: ast.AST, attr: str) -> list[ast.Call]:
    found: list[ast.Call] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == attr
        ):
            found.append(node)
    return found


def _resolved_parent(node: ast.AST) -> tuple[str, bool] | None:
    """``target.parent`` → (name, False); ``candidate.resolve().parent`` → (name, True).

    The flag says the canonical path is proved at the comparison site, which is the
    only alternative to returning a name that was itself assigned from ``.resolve()``.
    """
    if not isinstance(node, ast.Attribute) or node.attr != "parent":
        return None
    base = node.value
    if isinstance(base, ast.Name):
        return base.id, False
    if (
        isinstance(base, ast.Call)
        and isinstance(base.func, ast.Attribute)
        and base.func.attr == "resolve"
        and isinstance(base.func.value, ast.Name)
    ):
        return base.func.value.id, True
    return None


def _contains_resolve(node: ast.AST) -> bool:
    return any(
        isinstance(call.func, ast.Attribute) and call.func.attr == "resolve"
        for call in ast.walk(node)
        if isinstance(call, ast.Call)
    )


def _jail_guard(function: ast.AST) -> bool:
    """True when this function returns a resolved target proved against a resolved root.

    The returned operand itself must be canonical (assigned from ``.resolve()``) or
    compared as ``X.resolve().parent``; comparing an unresolved ``X.parent`` with a
    resolved root proves nothing (the mutated-but-green case F-011 names).
    """
    resolved_names = {
        target.id
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name) and _contains_resolve(node.value)
    }
    returned = {
        node.value.id
        for node in ast.walk(function)
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Name)
    }
    if not returned:
        return False
    for node in ast.walk(function):
        if not isinstance(node, ast.Compare):
            continue
        if not any(isinstance(op, _JAIL_COMPARES) for op in node.ops):
            continue
        operands = [node.left, *node.comparators]
        parents: dict[str, bool] = {}
        for operand in operands:
            found = _resolved_parent(operand)
            if found is not None:
                parents[found[0]] = found[1]
        others = {operand.id for operand in operands if isinstance(operand, ast.Name)}
        if not others & resolved_names:
            continue
        for name, resolved_at_site in parents.items():
            if name in returned and (resolved_at_site or name in resolved_names):
                return True
    return False


def jail_problems(text: str) -> list[str]:
    """AST proof that a module resolves and compares parents; prose tokens do not count."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [f"does not parse: {exc.msg}"]
    problems: list[str] = []
    if not _attribute_calls(tree, "resolve"):
        problems.append("no .resolve() call")
    if not _attribute_calls(tree, "fullmatch"):
        problems.append("no regex fullmatch call")
    if not any(_jail_guard(function) for function in _functions(tree)):
        problems.append("no resolved-parent comparison in the function that returns the target")
    return problems


def escape_test_problems(text: str, code: str) -> list[str]:
    """A named test body must provoke ``../`` through a call and assert the named error."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [f"does not parse: {exc.msg}"]
    for function in _functions(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if not function.name.startswith("test_"):
            continue
        if not _provokes_escape(function):
            continue
        if _asserts_error(function, code):
            return []
    return [f"no test body provokes ../ and asserts {code}"]


def _provokes_escape(function: ast.AST) -> bool:
    for node in ast.walk(function):
        if not isinstance(node, ast.Call):
            continue
        if any(
            isinstance(child, ast.Constant)
            and isinstance(child.value, str)
            and "../" in child.value
            for child in ast.walk(node)
        ):
            return True
    return False


def _asserts_error(function: ast.AST, code: str) -> bool:
    for node in ast.walk(function):
        if not isinstance(node, ast.Assert) or not isinstance(node.test, ast.Compare):
            continue
        for operand in [node.test.left, *node.test.comparators]:
            if isinstance(operand, ast.Attribute) and operand.attr == code:
                return True
            if isinstance(operand, ast.Constant) and operand.value == code:
                return True
    return False


def check_source(path: Path) -> str:
    """Seam for the mutation tests; the gate reads the real file by default (A22)."""
    return _text(path)


def mode_mutation_hits(sources: Mapping[str, str]) -> list[str]:
    """Mode/ACL mutations outside the one secure-file owner (A39/K3)."""
    hits: list[str] = []
    for rel, text in sources.items():
        if rel in _SECURE_FILE_OWNERS:
            continue
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _called_name(node)
            if name in _MODE_MUTATIONS:
                hits.append(f"{rel}:{node.lineno}:{name}")
                continue
            if any("icacls" in value.lower() for value in _string_arguments(node)):
                hits.append(f"{rel}:{node.lineno}:icacls")
    return hits


_JAILS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "artifact",
        "adapters/fs/artifacts.py",
        "unit/test_m2_artifacts.py",
        "ARTIFACT_WRITE_FAILED",
        "FILE_MODE",
    ),
    (
        "profile home",
        "adapters/fs/profile_home.py",
        "integration/test_m3_state_sqlite.py",
        "TOOL_ACTION_INVALID",
        "DIR_MODE",
    ),
    (
        "bundle",
        "adapters/fs/bundles.py",
        "unit/test_m3_export.py",
        "POLICY_BLOCKED",
        "FILE_MODE",
    ),
    (
        "network body",
        "adapters/fs/network_bodies.py",
        "unit/test_m4_net_fixes.py",
        "ARTIFACT_READ_FAILED",
        "read_range",
    ),
    (
        "network export",
        "adapters/fs/network_export.py",
        "unit/test_m4_net_retention.py",
        "POLICY_BLOCKED",
        "delete",
    ),
)


def check_path_escape() -> Result:
    # F-002: the jail is proved by AST (resolve + resolved-parent compare inside the
    # function that returns the target + a named-error ../ test body), so a comment or
    # docstring that merely contains the old tokens cannot pass this gate.
    for label, source, tests, code, marker in _JAILS:
        path = SRC / source
        if not path.exists():
            return fail(f"{label} adapter missing")
        text = check_source(path)
        problems = jail_problems(text)
        if problems:
            return fail(f"{label} path jail is not a real jail: {', '.join(problems)}")
        if not _uses_name(ast.parse(text), marker):
            return fail(f"{label} jail lost its private-mode/read marker: {marker}")
        test_text = check_source(TESTS / tests)
        escape = escape_test_problems(test_text, code)
        if escape:
            return fail(f"{label} root: {', '.join(escape)}")

    chmod_hits = mode_mutation_hits(_src_sources())
    if chmod_hits:
        return fail(f"mode/ACL mutation outside the SecureFile owner: {chmod_hits[:8]}")
    writer_hits = fs_writer_hits(_src_sources())
    if writer_hits:
        return fail(
            f"fs writers without a same-function/caller harden-verify call: {writer_hits[:8]}"
        )
    for name in ("test_secure_file_policy.py", "test_secure_file_posix.py"):
        if not (TESTS / "unit" / name).exists():
            return fail(f"secure-file policy test missing: {name}")
    if not (TESTS / "security" / "test_secure_file_real.py").exists():
        return fail("real secure-file fact test missing")
    if not (TESTS / "unit" / "test_path_escape_gate.py").exists():
        return fail("path-escape gate mutation tests missing")
    if "ARTIFACT_PERMISSION_UNVERIFIED" not in _text(
        TESTS / "unit" / "test_secure_file_windows_fake.py"
    ):
        return fail("unverified-protection failure is not asserted by the ACL tests")
    return ok(
        "AST jails (a resolved returned target compared against a resolved root — parent "
        "of a .resolve() result or a name assigned from .resolve() — plus a named-error "
        "../ test body) for artifact/profile-home/bundle/network body/export; "
        "AST: chmod/fchmod/lchmod/copymode/umask/SetNamedSecurityInfoW/icacls only in the "
        "SecureFile owner; every fs creator is covered by a harden/verify call in the same "
        "function or its in-module caller"
    )


FFI_MODULES = ("ctypes", "cffi", "winreg")
FFI_COMPOSITION_POINT = "src/pagehand/adapters/win/acl_native.py"
_NATIVE_MARKERS = ("ctypes.", ".argtypes", ".restype", "WinDLL(", "windll.")
_FREE_CALLS = {"LocalFree", "CloseHandle", "RegCloseKey"}


def _ffi_imports(text: str) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return [
        name
        for name in names
        if any(name == module or name.startswith(f"{module}.") for module in FFI_MODULES)
    ]


def _finally_call_ids(function: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Try):
            for statement in node.finalbody:
                ids.update(id(child) for child in ast.walk(statement))
    return ids


def ffi_safety_problems(sources: Mapping[str, str]) -> list[str]:
    """AST safety rules for the one FFI composition point (A16/CWE-416/CWE-787).

    * exactly one module may import ctypes/cffi/winreg;
    * every function with a native call carries a ``SAFETY:`` block;
    * every LocalFree/CloseHandle/RegCloseKey call sits in a ``finally`` block.
    """
    problems: list[str] = []
    importers: dict[str, str] = {}
    for path, text in sources.items():
        try:
            found = _ffi_imports(text)
        except SyntaxError:
            problems.append(f"{path}: unparseable source")
            continue
        if found:
            importers[path] = text
    if not importers:
        return problems
    extra = sorted(set(importers) - {FFI_COMPOSITION_POINT})
    if extra:
        problems.append(f"duplicate FFI composition point: {extra}")
    if FFI_COMPOSITION_POINT not in importers:
        problems.append(f"declared FFI composition point missing: {FFI_COMPOSITION_POINT}")
        return problems
    text = importers[FFI_COMPOSITION_POINT]
    tree = ast.parse(text)
    for function in (
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ):
        segment = ast.get_source_segment(text, function) or ""
        if any(marker in segment for marker in _NATIVE_MARKERS) and "SAFETY:" not in segment:
            problems.append(
                f"{FFI_COMPOSITION_POINT}:{function.lineno}: {function.name} "
                "has a native call without a SAFETY block"
            )
        safe_ids = _finally_call_ids(function)
        for call in ast.walk(function):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
                continue
            if call.func.attr in _FREE_CALLS and id(call) not in safe_ids:
                problems.append(
                    f"{FFI_COMPOSITION_POINT}:{call.lineno}: "
                    f"{call.func.attr} is not inside a finally block"
                )
    return problems


def ffi_profile_problems(profile: bool, sources: Mapping[str, str]) -> list[str]:
    """`ffi_profile: true` iff a ctypes/cffi/winreg importer exists in src (A16)."""
    importers = sorted(path for path, text in sources.items() if _ffi_imports(text))
    if profile == bool(importers):
        return []
    return [
        f"ffi_profile must be {str(bool(importers)).lower()} for this src tree; "
        f"ctypes/cffi/winreg importers={importers}"
    ]


def check_ffi_safety() -> Result:
    sources = _src_sources()
    problems = ffi_safety_problems(sources)
    profile = _checker_config().get("ffi_profile")
    problems.extend(ffi_profile_problems(profile is True, sources))
    if problems:
        return fail("; ".join(problems[:8]))
    test = TESTS / "unit" / "test_ffi_safety.py"
    if not test.exists():
        return fail("ffi safety gate has no mutation test")
    return ok(
        "single ctypes composition point; every native block has SAFETY; "
        "LocalFree only in finally; ffi_profile matches the importers; gate mutation tests present"
    )


def _m3_matrix_problems() -> list[str]:
    problems: list[str] = []
    mapping = _test_map(M3_TDD)
    if not mapping:
        return ["M3 test mapping missing"]
    entries = {str(entry["id"]): entry for entry in _lock_entries(M3_TDD)}
    mapped: set[str] = set()
    for file, tests in mapping.items():
        path = ROOT / file
        if not path.exists():
            problems.append(f"mapped M3 test file missing: {file}")
            continue
        text = _text(path)
        actual = set(re.findall(r"^(?:async )?def (test_[A-Za-z0-9_]+)", text, re.M))
        for name, ids in tests.items():
            if name not in actual:
                problems.append(f"{file}::{name} does not exist")
                continue
            for locked in ids:
                if locked not in entries:
                    problems.append(f"{file}::{name} maps unknown M3 lock id {locked}")
                else:
                    mapped.add(locked)
        orphans = sorted(actual - set(tests))
        if orphans:
            problems.append(f"orphan M3 tests in {file}: {orphans[:5]}")
    for ident, entry in entries.items():
        if ident not in mapped and "deferred" not in entry:
            problems.append(f"{ident}: neither mapped nor deferred")
    return problems


def check_test_matrix() -> Result:
    mapping = _test_map(M2_TDD)
    if not mapping:
        return fail("M2 test mapping missing")
    m1_ids = set(re.findall(r"^- id: (T-\d+)", _text(TDD), re.M))
    m2_ids = {str(entry["id"]) for entry in _lock_entries(M2_TDD)}
    known = m1_ids | m2_ids
    problems: list[str] = []
    mapped_ids: set[str] = set()
    mapped_tests = 0
    for file, tests in mapping.items():
        path = ROOT / file
        if not path.exists():
            problems.append(f"mapped test file missing: {file}")
            continue
        actual = set(re.findall(r"^(?:async )?def (test_[A-Za-z0-9_]+)", _text(path), re.M))
        for name, ids in tests.items():
            if name not in actual:
                problems.append(f"{file}::{name} does not exist")
                continue
            mapped_tests += 1
            for locked in ids:
                if locked not in known:
                    problems.append(f"{file}::{name} maps unknown lock id {locked}")
                else:
                    mapped_ids.add(locked)
    scope = (
        list((TESTS / "unit").glob("test_m2_*.py"))
        + list((TESTS / "integration").glob("test_m2_*.py"))
        + list((TESTS / "contract").glob("test_m2_*.py"))
    )
    for path in scope:
        rel = path.relative_to(ROOT).as_posix()
        if rel not in mapping:
            problems.append(f"orphan test file (not mapped): {rel}")
            continue
        actual = set(re.findall(r"^(?:async )?def (test_[A-Za-z0-9_]+)", _text(path), re.M))
        orphans = sorted(actual - set(mapping[rel]))
        if orphans:
            problems.append(f"orphan tests in {rel}: {orphans[:5]}")
    orphan_entries = sorted(m2_ids - mapped_ids)
    if orphan_entries:
        problems.append(f"lock entries without a test: {orphan_entries}")
    problems.extend(_m3_matrix_problems())
    if problems:
        return fail("; ".join(problems[:10]))
    return ok(f"M2 matrix: {mapped_tests} tests -> {len(mapped_ids)} entries; M3 matrix green")


def check_boundary() -> Result:
    count = _text(TDD).count("class: boundary")
    return ok(f"boundary cases={count}") if count else fail("no boundary cases")


def check_negative() -> Result:
    count = _text(TDD).count("class: invalid")
    return ok(f"invalid cases={count}") if count else fail("no negative cases")


def check_fsm() -> Result:
    tdd = _text(TDD)
    count = len(re.findall(r"^  family: state_transition$", tdd, re.M))
    if not count:
        return fail("no FSM tests in TDD-LOCK")
    task = _text(SRC / "domain" / "task.py")
    job = _text(SRC / "domain" / "job.py")
    required = (
        "class TaskStatus",
        "class JobStatus",
        "def resume",
        "def finish",
        "def cancel",
    )
    missing = [token for token in required if token not in task and token not in job]
    if missing:
        return fail(f"FSM owner missing: {missing}")
    for status in ("active", "paused", "done", "failed", "cancelled"):
        if status not in task:
            return fail(f"task status missing: {status}")
    for status in ("queued", "running", "paused", "done", "failed", "cancelled"):
        if status not in job:
            return fail(f"job status missing: {status}")
    tests = _text(TESTS / "unit" / "test_m2_task.py") + _text(TESTS / "unit" / "test_m2_job.py")
    for token in ("TASK_INVALID", "JOB_INVALID", "TaskStatus.CANCELLED", "JobStatus.CANCELLED"):
        if token not in tests:
            return fail(f"FSM edge unproven: {token}")
    checkpoint = _text(SRC / "domain" / "checkpoint.py")
    for token in ("class SessionPhase", "class SessionEvent", "_TRANSITIONS", "def advance"):
        if token not in checkpoint:
            return fail(f"session FSM owner missing: {token}")
    session_tests = _text(TESTS / "unit" / "test_m3_checkpoint.py")
    for token in ("SessionPhase.SUSPENDED", "SessionEvent.RESUME", "SESSION_BUSY"):
        if token not in session_tests:
            return fail(f"session FSM edge unproven: {token}")
    return ok(f"task+job+session edges covered; tdd transitions={count}")


def _coverage_run() -> Result:
    # The full PRIME suite runs well past the 120 s default once branch tracing is
    # on; a killed measurement must surface as a failure, never as partial data.
    return run(["coverage", "run", "--branch", "-m", "pytest", "-q"], timeout=600)


def _runtime_scope_patterns() -> list[str]:
    raw = _checker_config().get("runtime_scope")
    if not isinstance(raw, list) or not raw:
        return ["src/**"]
    return [str(item) for item in raw]


def _coverage_reported_files() -> set[str]:
    pattern = ",".join(_runtime_scope_patterns())
    proc = subprocess.run(
        ["coverage", "report", f"--include={pattern}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    listed: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("src") or stripped.startswith("lib"):
            listed.add(stripped.split()[0].replace("\\", "/"))
    return listed


def _runtime_files(root: Path | None = None) -> set[str]:
    """Every runtime_scope .py file — rglob, because `glob('src/**')` yields dirs."""
    base = ROOT if root is None else root
    expected: set[str] = set()
    for pattern in _runtime_scope_patterns():
        head = pattern.split("*", 1)[0].rstrip("/\\")
        target = base / head if head else base
        if target.is_file():
            expected.add(target.relative_to(base).as_posix())
            continue
        if not target.is_dir():
            continue
        for path in sorted(target.rglob("*.py")):
            if path.is_file() and "__pycache__" not in path.parts:
                expected.add(path.relative_to(base).as_posix())
    return expected


def _critical_files() -> set[str]:
    patterns = _scope_patterns("critical_scope").split(",")
    return {
        path.relative_to(ROOT).as_posix()
        for pattern in patterns
        for path in ROOT.glob(pattern)
        if path.is_file() and path.suffix == ".py"
    }


def _zero_match_patterns(key: str) -> list[str]:
    """A scope pattern that matches no file silently shrinks 100% coverage."""
    patterns = _scope_patterns(key).split(",")
    return [
        pattern for pattern in patterns if not any(path.is_file() for path in ROOT.glob(pattern))
    ]


def _rest_files() -> list[str]:
    """rest_scope = runtime_scope minus critical_scope (A25 SSOT, no second list)."""
    return sorted(_runtime_files() - _critical_files())


def _missing_runtime_files(root: Path | None = None) -> list[str]:
    expected = _runtime_files(root)
    listed = _coverage_reported_files()
    return sorted(expected - listed)


def _checker_config() -> dict[str, object]:
    try:
        loaded = yaml.safe_load((ROOT / "prime_check.config.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _coverage_section() -> dict[str, object]:
    section = _checker_config().get("coverage")
    return section if isinstance(section, dict) else {}


def _scope_patterns(key: str) -> str:
    raw = _coverage_section().get(key)
    if not isinstance(raw, list) or not raw:
        raise RuntimeError(f"coverage.{key} must be a non-empty list in prime_check.config.yaml")
    return ",".join(str(item) for item in raw)


def _critical_floor_problem(actual: int, reported: int, floor: object) -> str | None:
    """The floor is measured on both sides so scope and report can never shrink.

    ``actual`` is the configured critical scope on disk; ``reported`` is what the
    coverage JSON measured. A bool is not an int here: ``True`` must read as invalid.
    """
    if isinstance(floor, bool) or not isinstance(floor, int) or floor <= 0:
        return "coverage.critical_file_floor missing or invalid (must be a positive integer)"
    if actual < floor:
        return (
            f"critical_scope files {actual} < floor {floor}; "
            "deleting/renaming a critical file is not a way to 100%"
        )
    if reported < floor:
        return f"critical coverage report files {reported} < floor {floor}"
    return None


def check_coverage_critical() -> Result:
    zero = _zero_match_patterns("critical_scope")
    if zero:
        return fail(f"critical_scope patterns match no file: {zero}")
    actual = len(_critical_files())
    floor = _coverage_section().get("critical_file_floor")
    measured = _coverage_run()
    if measured.status != "PASS":
        return fail(f"coverage measurement failed: {measured.detail}")
    include = _scope_patterns("critical_scope")
    target = REPORTS / ".coverage-critical.json"
    generated = run(["coverage", "json", "--quiet", "-o", str(target), f"--include={include}"])
    if generated.status != "PASS":
        return generated
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fail("coverage-critical json is unreadable")
    files = payload.get("files") or {}
    reported = {_relative_coverage_path(str(name)) for name in files}
    problem = _critical_floor_problem(actual, len(reported), floor)
    if problem:
        return fail(problem)
    missing = sorted(_critical_files() - reported)
    if missing:
        return fail(f"critical files absent from the coverage report: {missing}")
    critical = _critical_files()
    stubs: list[str] = []
    low: list[str] = []
    for name, entry in files.items():
        relative = _relative_coverage_path(str(name))
        if relative not in critical:
            continue
        summary = entry.get("summary") if isinstance(entry, dict) else None
        if not isinstance(summary, dict):
            low.append(f"{relative} (no summary)")
            continue
        statements = summary.get("num_statements")
        percent = summary.get("percent_covered")
        if isinstance(statements, bool) or not isinstance(statements, int) or statements <= 0:
            stubs.append(relative)
        elif isinstance(percent, int | float) and float(percent) < 100.0:
            low.append(f"{relative} {float(percent):.2f}%")
    if stubs:
        return fail(
            f"critical files with num_statements==0 cannot prove 100% (empty stub): {sorted(stubs)}"
        )
    if low:
        return fail(f"critical files below 100%: {sorted(low)[:12]}")
    return ok(f"critical files={len(reported)} floor={floor} at 100%")


def _relative_coverage_path(name: str) -> str:
    path = Path(name)
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def check_coverage_rest() -> Result:
    measured = _coverage_run()
    if measured.status != "PASS":
        return fail(f"coverage measurement failed: {measured.detail}")
    files = _rest_files()
    if not files:
        return fail("rest_scope (runtime minus critical) is empty")
    result = run(
        [
            "coverage",
            "report",
            f"--fail-under={_coverage_section().get('rest_line', 90.0)}",
            f"--include={','.join(files)}",
        ]
    )
    if result.status != "PASS":
        return result
    missing = _missing_runtime_files()
    if missing:
        return fail(f"runtime_scope files absent from coverage denominator: {missing}")
    return ok(f"{result.detail}; rest files={len(files)}")


def _coverage_percent_from_json(payload: dict[str, object]) -> float:
    totals = payload.get("totals")
    if not isinstance(totals, dict) or "percent_covered" not in totals:
        raise ValueError("coverage JSON has no totals.percent_covered")
    return float(totals["percent_covered"])


def _coverage_percent(include: str) -> float:
    target = REPORTS / ".coverage-m3.json"
    result = run(["coverage", "json", "--quiet", "-o", str(target), f"--include={include}"])
    if result.status != "PASS":
        raise ValueError(f"coverage json failed: {result.detail[:200]}")
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"coverage json unreadable: {exc}") from exc
    return _coverage_percent_from_json(payload)


def check_coverage_ratchet() -> Result:
    baseline = REPORTS / "coverage-baseline.txt"
    if not baseline.exists():
        return fail("reports/coverage-baseline.txt missing")
    expected = float(baseline.read_text(encoding="utf-8").strip())
    measured = _coverage_run()
    if measured.status != "PASS":
        return fail(f"coverage measurement failed: {measured.detail}")
    files = _rest_files()
    if not files:
        return fail("rest_scope (runtime minus critical) is empty")
    try:
        actual = _coverage_percent(",".join(_runtime_scope_patterns()))
    except ValueError as exc:
        return fail(str(exc))
    if actual + 1e-9 < expected:
        return fail(f"coverage ratchet: {actual:.2f} < {expected:.2f}")
    return ok(f"coverage ratchet: {actual:.2f} >= {expected:.2f} (JSON precision)")


def check_no_pragma() -> Result:
    hits = [str(path) for path in _py(SRC) if "pragma: no cover" in _text(path)]
    return fail("\n".join(hits)) if hits else ok("no pragma: no cover")


def check_api_contract() -> Result:
    from pagehand.interfaces.mcp.contract import TOOLS

    toolets = _text(DOCS / "TOOLSETS.md")
    missing = sorted(tool for tool in TOOLS if f"`{tool}`" not in toolets)
    return (
        fail(f"tools absent from TOOLSETS: {missing}")
        if missing
        else ok(f"tool contract={len(TOOLS)}")
    )


def check_snapshot_contract() -> Result:
    tests = list((TESTS / "contract").glob("test_*.py"))
    return (
        ok(f"contract snapshots={len(tests)}")
        if len(tests) >= 2
        else fail("contract snapshots missing")
    )


def check_health() -> Result:
    return run(["pagehand-health"])


def check_prod_guard() -> Result:
    owner = SRC / "domain" / "config_guard.py"
    if not owner.exists():
        return fail("central dangerous-flag owner domain/config_guard.py missing")
    tree = _ast(owner)
    text = _text(owner)
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    guard = functions.get("assert_safe_env")
    if guard is None:
        return fail("config_guard owner has no assert_safe_env")
    calls = {
        node.func.id
        for node in ast.walk(guard)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    if "dangerous_flags" not in calls:
        return fail("assert_safe_env does not consult the flag owner")
    if not any(isinstance(node, ast.Raise) for node in ast.walk(guard)):
        return fail("assert_safe_env does not fail closed on a protected env")
    for token in ("PROTECTED_ENVS", '"production"', '"staging"', "CONFIG_INVALID"):
        if token not in text:
            return fail(f"config_guard owner is missing {token}")
    for token in ("TESTING_", "DEV_", "INSECURE_", "FAIL_OPEN_", "BYPASS_"):
        if token not in text:
            return fail(f"config_guard owner is missing dangerous prefix {token}")
    call_sites = {
        "config.py": "assert_safe_env",
        "adapters/crypto/keys.py": "assert_safe_env",
        "adapters/crypto/backends.py": "assert_no_env_backend",
    }
    for relative, function in call_sites.items():
        module = _text(SRC / relative)
        if "pagehand.domain.config_guard" not in module or function not in module:
            return fail(f"{relative} does not call the central config guard ({function})")
    duplicates = [
        str(path)
        for path in _py(SRC)
        if path != owner and "is forbidden in production/staging" in _text(path)
    ]
    if duplicates:
        return fail(f"duplicate prod/staging refusal outside the owner: {duplicates}")
    return ok("central dangerous-flag owner + prod/staging refusal at config and key backends")


def check_immutability() -> Result:
    hits: list[str] = []
    for path in _py(SRC / "domain"):
        for line in _text(path).splitlines():
            if (
                line.strip() == "@dataclass" or line.strip().startswith("@dataclass(")
            ) and "frozen=True" not in line:
                hits.append(f"{path}: {line.strip()}")
    return fail("\n".join(hits)) if hits else ok("domain DTOs frozen")


def check_context_leak() -> Result:
    hits: list[str] = []
    for path in _py(SRC / "application"):
        for line in _text(path).splitlines():
            if re.match(r"^[A-Z_]+\s*[:=].*(\[\]|\{\})", line):
                hits.append(f"{path}: {line.strip()}")
    return fail("\n".join(hits)) if hits else ok("no module-level mutable state")


def check_error_context() -> Result:
    text = _text(SRC / "domain" / "errors.py")
    if "context" not in text or "to_dict" not in text:
        return fail("error context missing")
    return ok("error context present")


def check_no_transport() -> Result:
    hits: list[str] = []
    for path in _py(SRC / "domain"):
        for name in _imports(path):
            if name.split(".")[0] in {"requests", "httpx", "aiohttp", "socket", "http"}:
                hits.append(f"{path}: {name}")
    return fail("\n".join(hits)) if hits else ok("no transport in domain")


def check_di_graph() -> Result:
    composition = _text(SRC / "composition.py")
    required = ["BrowserDriver", "PageExtractor", "Clock", "Sleeper", "IdGenerator"]
    missing = [name for name in required if name not in composition]
    return fail(f"unwired ports: {missing}") if missing else ok("all ports wired")


def check_port_double() -> Result:
    return check_port_surface()


def check_dto_boundary() -> Result:
    bad = ("playwright", "sqlite3", "keyring", "mcp", "requests", "httpx")
    hits: list[str] = []
    for path in _py(SRC / "domain"):
        for name in _imports(path):
            if name.split(".")[0] in bad:
                hits.append(f"{path}: {name}")
    return fail("\n".join(hits)) if hits else ok("domain DTO boundary clean")


def check_event_contract() -> Result:
    model = _text(SRC / "domain" / "model.py")
    trace = _text(SRC / "domain" / "trace.py")
    required = ("navigation", "console", "page_errors", "trace_seq")
    missing = [name for name in required if name not in model]
    if missing or "TraceEntry" not in trace:
        return fail(f"event/response contract missing: {missing}")
    return ok("event/response contract present")


def check_handler_purity() -> Result:
    boundary = "\n".join(_text(path) for path in _py(SRC / "interfaces" / "mcp"))
    return (
        fail("tools import adapters")
        if "pagehand.adapters" in boundary
        else ok("handlers call app only")
    )


def _count_def(name: str) -> int:
    return sum(
        1
        for path in _py(SRC)
        for line in _text(path).splitlines()
        if line.strip().startswith(f"def {name}(")
    )


def check_anti_fork() -> Result:
    counts = {name: _count_def(name) for name in ("map_exception", "element_id", "redact_url")}
    bad = {name: count for name, count in counts.items() if count > 1}
    return fail(f"forked owners: {bad}") if bad else ok("single owners")


class _CloneShape(ast.NodeTransformer):
    """Strip identifiers/literals; keep control flow, call kinds and attributes."""

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.copy_location(ast.Name(id="_", ctx=node.ctx), node)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        node.arg = "_"
        return node

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        return ast.copy_location(ast.Constant(value="_"), node)


def _relpath(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _clone_fingerprint(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    minimum = 8
    configured = _checker_config().get("behavior_ssot")
    if isinstance(configured, dict):
        raw = configured.get("min_body_stmts")
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            minimum = raw
    if len(node.body) < minimum:
        return None
    module = ast.Module(body=node.body, type_ignores=[])
    normalized = ast.fix_missing_locations(_CloneShape().visit(ast.parse(ast.unparse(module))))
    return hashlib.sha256(ast.dump(normalized, include_attributes=False).encode()).hexdigest()


def _clone_clusters() -> dict[str, list[tuple[str, str]]]:
    clusters: dict[str, list[tuple[str, str]]] = {}
    for path in _py(SRC):
        for node in ast.walk(_ast(path)):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                fingerprint = _clone_fingerprint(node)
                if fingerprint is not None:
                    clusters.setdefault(fingerprint, []).append((_relpath(path), node.name))
    return {key: rows for key, rows in clusters.items() if len(rows) >= 2}


def _calls_named(path: Path, owner: str) -> bool:
    for node in ast.walk(_ast(path)):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == owner:
                return True
            if isinstance(node.func, ast.Attribute) and node.func.attr == owner:
                return True
    return False


def check_behavior_ssot() -> Result:
    owners = {name: _count_def(name) for name in ("map_exception", "element_id", "redact_url")}
    wrong = [name for name, count in owners.items() if count != 1]
    if wrong:
        return fail(f"owner count wrong: {wrong}")
    clusters = _clone_clusters()
    findings: list[str] = []
    for rows in clusters.values():
        names = {name for _, name in rows}
        called = any(
            _calls_named(ROOT / path, name)
            for path, name in rows
            for other in names
            if other != name
        )
        if not called:
            findings.append(" == ".join(f"{name}@{path}" for path, name in rows[:3]))
    if findings:
        return fail(f"clone clusters without an owner call: {findings[:3]}")
    return ok(f"AST: owners unique; clone fingerprints={len(clusters)} unresolved")


def check_sbom() -> Result:
    path = REPORTS / "sbom.txt"
    if not path.exists() or path.stat().st_size < 100:
        return fail("reports/sbom.txt missing or empty")
    return ok(f"sbom bytes={path.stat().st_size}")


def check_channel_secret() -> Result:
    text = _text(ROOT / ".github" / "workflows" / "ci.yml")
    if "secrets." in text:
        return fail("CI references secrets")
    return ok("no secrets in CI")


FLAKY_MIN_RUNS = 10
FLAKY_REPORT_NAME = "flaky.json"
FLAKY_NIGHTLY_REPORT_NAME = "flaky-nightly.json"
FLAKY_REPORT_NAMES = {"pr": FLAKY_REPORT_NAME, "nightly": FLAKY_NIGHTLY_REPORT_NAME}
FLAKY_PROFILES = ("pr", "nightly")
FLAKY_DEFAULT_PROFILE = "pr"
_FLAKY_PROFILE_ENV = "PAGEHAND_FLAKY_PROFILE"
_FLAKY_DEFAULT_TZ = ("UTC",)
_FLAKY_ORDER = "random"


@dataclass(frozen=True)
class FlakySettings:
    """`flaky_detector` block, already resolved against the environment (ADR 0071).

    Shared top-level keys (runs · concurrency · order · tz_pool · seed_source ·
    max_run_utilization) merge with the selected `profiles.<name>` block; the flat
    top-level `suite`/`per_run_timeout_s`/`total_budget_s` keys remain a legacy
    fallback for repositories without a `profiles` mapping.
    """

    runs: int
    concurrency: int
    per_run_timeout_s: float
    total_budget_s: float
    suite: tuple[str, ...]
    order: str
    tz_pool: tuple[str, ...]
    seed_source: str
    seed_pool: tuple[int, ...]
    error: str = ""
    profile: str = FLAKY_DEFAULT_PROFILE
    max_run_utilization: float = 0.9


class FlakyRun(TypedDict):
    """One independent detector process; the report matrix is a list of these."""

    run: int
    run_id: str
    seed: int
    hashseed: str
    tz: str
    pid: int | None
    exit_code: int | None
    outcome: str
    failing_nodeids: list[str]
    duration_s: float
    detail: str


def _flaky_int(value: object, default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _flaky_float(value: object, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return default
    return float(value)


def _flaky_str(value: object, default: str) -> str:
    return value if isinstance(value, str) and value.strip() else default


def _flaky_str_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item.strip())


def _flaky_int_tuple(value: object) -> tuple[int, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, int) and not isinstance(item, bool))


def _flaky_config() -> tuple[dict[str, object], str]:
    """The `flaky_detector` block plus a parse error (empty block when absent)."""
    path = ROOT / "prime_check.config.yaml"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return {}, f"prime_check.config.yaml unreadable: {exc}"
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return {}, f"prime_check.config.yaml is not YAML: {exc}"
    section = loaded.get("flaky_detector") if isinstance(loaded, dict) else None
    if not isinstance(section, dict):
        return {}, "prime_check.config.yaml has no flaky_detector block"
    return section, ""


def _flaky_settings() -> FlakySettings:
    """Shared keys merged with `profiles.<name>`; `PAGEHAND_FLAKY_PROFILE` selects it.

    An unknown profile (env or config) is an error carried into
    `_flaky_settings_problems`, never a silent fallback to another profile.
    """
    section, error = _flaky_config()
    profiles = section.get("profiles")
    requested = os.environ.get(_FLAKY_PROFILE_ENV, "").strip()
    profile = requested or _flaky_str(section.get("default_profile"), FLAKY_DEFAULT_PROFILE)
    shared = {
        key: value for key, value in section.items() if key not in {"profiles", "default_profile"}
    }
    if isinstance(profiles, dict) and profiles:
        block = profiles.get(profile)
        if not isinstance(block, dict):
            known = ", ".join(sorted(str(name) for name in profiles))
            return FlakySettings(
                runs=_flaky_int(shared.get("runs"), 0),
                concurrency=_flaky_int(shared.get("concurrency"), 0),
                per_run_timeout_s=_flaky_float(shared.get("per_run_timeout_s"), 0.0),
                total_budget_s=_flaky_float(shared.get("total_budget_s"), 0.0),
                suite=(),
                order=_flaky_str(shared.get("order"), ""),
                tz_pool=_flaky_str_tuple(shared.get("tz_pool")) or _FLAKY_DEFAULT_TZ,
                seed_source=_flaky_str(shared.get("seed_source"), ""),
                seed_pool=_flaky_int_tuple(shared.get("seed_pool")),
                error=error or f"unknown flaky profile {profile!r} (known: [{known}])",
                profile=profile,
                max_run_utilization=_flaky_float(shared.get("max_run_utilization"), 0.9),
            )
        merged: dict[str, object] = {**shared, **block}
    elif isinstance(profiles, dict) and not profiles:
        merged = shared
        error = error or "flaky_detector.profiles is empty"
    else:
        # Legacy flat fallback: no `profiles` mapping at all.
        merged = shared
    if not error and profile not in FLAKY_PROFILES:
        error = f"unknown flaky profile {profile!r} (known profiles: {list(FLAKY_PROFILES)})"
    raw_suite = _flaky_str(merged.get("suite"), "")
    suite_value = merged.get("suite")
    if not raw_suite and isinstance(suite_value, list):
        raw_suite = " ".join(str(item) for item in suite_value if str(item).strip())
    suite = tuple(part for part in raw_suite.split() if part)
    tz_pool = _flaky_str_tuple(merged.get("tz_pool")) or _FLAKY_DEFAULT_TZ
    return FlakySettings(
        runs=_flaky_int(merged.get("runs"), 0),
        concurrency=_flaky_int(merged.get("concurrency"), 0),
        per_run_timeout_s=_flaky_float(merged.get("per_run_timeout_s"), 0.0),
        total_budget_s=_flaky_float(merged.get("total_budget_s"), 0.0),
        suite=suite,
        order=_flaky_str(merged.get("order"), ""),
        tz_pool=tz_pool,
        seed_source=_flaky_str(merged.get("seed_source"), ""),
        seed_pool=_flaky_int_tuple(merged.get("seed_pool")),
        error=error,
        profile=profile,
        max_run_utilization=_flaky_float(merged.get("max_run_utilization"), 0.9),
    )


def _flaky_waves(settings: FlakySettings) -> int:
    """Concurrency waves needed for `runs` processes (ceil division, min 1)."""
    if settings.runs < 1 or settings.concurrency < 1:
        return 0
    return math.ceil(settings.runs / settings.concurrency)


def _flaky_min_total_budget(settings: FlakySettings) -> float:
    """The smallest honest budget: every wave at full timeout plus one wave of slack.

    The old `900 == 3 x 300` configuration had zero slack, so a single slow run
    turned into a budget kill; this floor makes that shape a config FAIL instead.
    """
    if settings.per_run_timeout_s <= 0 or settings.concurrency < 1 or settings.runs < 1:
        return 0.0
    waves = _flaky_waves(settings)
    return waves * settings.per_run_timeout_s + min(60.0, max(1.0, settings.per_run_timeout_s))


def _flaky_settings_problems(settings: FlakySettings) -> list[str]:
    """A27 shape: N>=10 separate processes, randomized order, bounded honest budget."""
    if settings.error:
        return [settings.error]
    problems: list[str] = []
    if settings.runs < FLAKY_MIN_RUNS:
        problems.append(
            f"flaky_detector.runs={settings.runs} < {FLAKY_MIN_RUNS} "
            "(A27: same test x10 in SEPARATE processes)"
        )
    if settings.concurrency < 1:
        problems.append(f"flaky_detector.concurrency={settings.concurrency} < 1")
    if settings.per_run_timeout_s <= 0:
        problems.append("flaky_detector.per_run_timeout_s must be > 0")
    if settings.total_budget_s <= 0:
        problems.append("flaky_detector.total_budget_s must be > 0")
    if not 0 < settings.max_run_utilization <= 1:
        problems.append(
            f"flaky_detector.max_run_utilization={settings.max_run_utilization} must be in (0, 1]"
        )
    if not problems:
        minimum = _flaky_min_total_budget(settings)
        if settings.total_budget_s < minimum:
            waves = _flaky_waves(settings)
            problems.append(
                f"flaky_detector.total_budget_s={settings.total_budget_s:g} < "
                f"min_total={minimum:g} ({waves} waves x "
                f"{settings.per_run_timeout_s:g}s + slack); a zero-slack budget "
                "kills a slow run and hides the timeout"
            )
    if not settings.suite:
        problems.append(f"flaky_detector.{settings.profile}.suite is empty")
    if settings.order != _FLAKY_ORDER:
        problems.append(f"flaky_detector.order={settings.order!r} (A27 requires randomized order)")
    if not settings.tz_pool:
        problems.append("flaky_detector.tz_pool is empty")
    if settings.seed_source not in {"random", "fixed"}:
        problems.append(f"flaky_detector.seed_source={settings.seed_source!r} (random | fixed)")
    if settings.seed_source == "fixed" and len(set(settings.seed_pool)) < settings.runs:
        problems.append("flaky_detector.seed_source=fixed needs >= runs distinct seed_pool values")
    return problems


def _flaky_seeds(settings: FlakySettings) -> list[int]:
    """`runs` distinct seeds; `fixed` replays a recorded pool (reproduction)."""
    if settings.seed_source == "fixed":
        return list(dict.fromkeys(settings.seed_pool))[: settings.runs]
    rng = random.SystemRandom()
    seeds: list[int] = []
    while len(seeds) < settings.runs:
        candidate = rng.randrange(1, 2**31 - 1)
        if candidate not in seeds:
            seeds.append(candidate)
    return seeds


def _flaky_hashseed(seed: int) -> str:
    """A stable PYTHONHASHSEED per run; 0 would disable hash randomization."""
    return str(seed % 4_294_967_294 + 1)


def _flaky_command(settings: FlakySettings) -> list[str]:
    """Exactly the A27 command, in the interpreter that invoked the checker."""
    return [
        sys.executable,
        "-m",
        "pytest",
        *settings.suite,
        "-q",
        "-p",
        "no:cacheprovider",
    ]


def _flaky_failing_nodeids(output: str) -> list[str]:
    matches = re.findall(r"^(?:FAILED|ERROR)\s+(\S+)", output, re.M)
    return list(dict.fromkeys(matches))


def _flaky_one(
    *,
    run_index: int,
    seed: int,
    tz: str,
    settings: FlakySettings,
    deadline: float,
) -> FlakyRun:
    """Run one independent pytest process with its own seed/hash/TZ/run id."""
    run_id = f"flaky-{run_index:02d}-{seed}"
    record: FlakyRun = {
        "run": run_index,
        "run_id": run_id,
        "seed": seed,
        "hashseed": _flaky_hashseed(seed),
        "tz": tz,
        "pid": None,
        "exit_code": None,
        "outcome": "timeout",
        "failing_nodeids": [],
        "duration_s": 0.0,
        "detail": "",
    }
    timeout = min(settings.per_run_timeout_s, deadline - time.monotonic())
    if timeout <= 0:
        record["detail"] = "total budget exhausted before launch"
        return record
    env = os.environ.copy()
    env.update(
        {
            "PAGEHAND_FLAKY_SEED": str(seed),
            "PYTHONHASHSEED": record["hashseed"],
            "TZ": tz,
            "PAGEHAND_FLAKY_RUN_ID": run_id,
        }
    )
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            _flaky_command(settings),
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            start_new_session=os.name != "nt",
        )
    except OSError as exc:
        record["outcome"] = "launch-failed"
        record["detail"] = f"{type(exc).__name__}: {exc}"
        return record
    record["pid"] = proc.pid
    try:
        stdout, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _flaky_kill_tree(proc)
        stdout, _ = proc.communicate()
        record["outcome"] = "timeout"
        record["duration_s"] = round(time.monotonic() - started, 3)
        record["failing_nodeids"] = _flaky_failing_nodeids(stdout or "")
        record["detail"] = f"killed after {timeout:.1f}s"
        return record
    output = stdout or ""
    record["duration_s"] = round(time.monotonic() - started, 3)
    record["exit_code"] = proc.returncode
    record["failing_nodeids"] = _flaky_failing_nodeids(output)
    if proc.returncode == 0:
        record["outcome"] = "pass"
    else:
        record["outcome"] = "fail"
        record["detail"] = output.strip().splitlines()[-1][:200] if output.strip() else ""
    return record


def _flaky_kill_tree(proc: subprocess.Popen[str]) -> None:
    """Kill the whole process tree — a pytest run spawns its own children.

    A bare `proc.kill()` leaves grandchildren alive; they keep the CPU busy and poison
    the next runs, so a budget kill must be a tree kill (Windows: taskkill /T).
    """
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
        )
        return
    # POSIX group kill. `os.killpg`/`os.getpgid` are absent from Windows stubs (the
    # `nt` branch above returns first), so resolve them dynamically to stay type-clean
    # on every platform instead of a platform-conditional ignore.
    killpg = getattr(os, "killpg", None)
    getpgid = getattr(os, "getpgid", None)
    if killpg is None or getpgid is None:
        proc.kill()
        return
    try:
        killpg(getpgid(proc.pid), 9)
    except (OSError, ProcessLookupError):
        proc.kill()


def _flaky_record(record: FlakyRun) -> str:
    """The identifying facts of one run — a failure must name them (A27)."""
    nodeids = ",".join(record["failing_nodeids"]) or "none"
    return (
        f"run={record['run']} seed={record['seed']} tz={record['tz']} "
        f"pid={record['pid']} run_id={record['run_id']} "
        f"outcome={record['outcome']} nodeid={nodeids}"
    )


def _flaky_verdict_problems(results: list[FlakyRun], expected_runs: int) -> list[str]:
    """A27 verdict: every run passes, one outcome, N distinct (pid, seed) records."""
    problems: list[str] = []
    if len(results) != expected_runs:
        problems.append(f"completed {len(results)} of {expected_runs} expected processes")
    timeouts = [record for record in results if record["outcome"] == "timeout"]
    if timeouts:
        problems.append(f"per-run/total budget exceeded: {_flaky_record(timeouts[0])}")
    not_pass = [record for record in results if record["outcome"] != "pass"]
    if not_pass:
        problems.append(f"first failure: {_flaky_record(not_pass[0])}")
    outcomes = sorted({record["outcome"] for record in results})
    if len(outcomes) > 1:
        problems.append(f"mixed outcomes {outcomes}")
    pairs = {(record["pid"], record["seed"]) for record in results}
    if len(pairs) != expected_runs:
        problems.append(
            f"distinct (pid, seed) records {len(pairs)} != {expected_runs} "
            "(separate processes required)"
        )
    if any(record["pid"] is None for record in results):
        problems.append("a run has no pid (process never started)")
    return problems


def _flaky_report_problems(
    payload: object, expected_runs: int, report_name: str = FLAKY_REPORT_NAME
) -> list[str]:
    """Re-read the written report: missing or short reports are a FAIL, not a pass."""
    if payload is None:
        return [f"reports/{report_name} missing"]
    if not isinstance(payload, dict):
        return [f"reports/{report_name} is not a JSON object"]
    problems: list[str] = []
    if payload.get("profile") not in (None, *FLAKY_PROFILES):
        problems.append(f"report profile={payload.get('profile')!r} is unknown")
    if payload.get("runs") != expected_runs:
        problems.append(f"report runs={payload.get('runs')!r} != {expected_runs}")
    results = payload.get("results")
    if not isinstance(results, list):
        return [*problems, "report has no results matrix"]
    if len(results) != expected_runs:
        problems.append(f"report records={len(results)} != {expected_runs}")
    pairs: set[tuple[object, object]] = set()
    seeds: set[object] = set()
    required = (
        "run",
        "run_id",
        "seed",
        "hashseed",
        "tz",
        "pid",
        "exit_code",
        "outcome",
        "failing_nodeids",
        "duration_s",
    )
    for index, item in enumerate(results):
        if not isinstance(item, dict):
            problems.append(f"report result #{index} is not an object")
            continue
        missing = [key for key in required if key not in item]
        if missing:
            problems.append(f"report result #{index} lacks {missing}")
            continue
        pairs.add((item["pid"], item["seed"]))
        seeds.add(item["seed"])
    if len(pairs) != expected_runs:
        problems.append(f"report distinct (pid,seed)={len(pairs)} != {expected_runs}")
    if len(seeds) != expected_runs:
        problems.append(f"report distinct seeds={len(seeds)} != {expected_runs}")
    if payload.get("distinct_pairs") != expected_runs:
        problems.append(f"report distinct_pairs={payload.get('distinct_pairs')!r}")
    return problems


def _flaky_report_path(profile: str = FLAKY_DEFAULT_PROFILE) -> Path:
    """Per-profile report: `flaky.json` for pr, `flaky-nightly.json` for nightly."""
    return REPORTS / FLAKY_REPORT_NAMES.get(profile, FLAKY_REPORT_NAME)


def _flaky_headroom_problems(results: list[FlakyRun], settings: FlakySettings) -> list[str]:
    """A clean run must still leave headroom below the per-run timeout.

    Evaluated only after the timeout verdict is clean, so a budget kill keeps its
    own "budget exceeded" message instead of being masked by a headroom finding.
    """
    limit = settings.max_run_utilization * settings.per_run_timeout_s
    problems: list[str] = []
    for record in results:
        if record["duration_s"] > limit:
            problems.append(
                f"headroom exceeded: run={record['run']} seed={record['seed']} "
                f"tz={record['tz']} pid={record['pid']} duration={record['duration_s']:.1f}s "
                f"> {settings.max_run_utilization:g}x{settings.per_run_timeout_s:g}s={limit:.1f}s"
            )
    return problems


def _flaky_payload(
    settings: FlakySettings, results: list[FlakyRun], elapsed_s: float
) -> dict[str, object]:
    pairs = {(record["pid"], record["seed"]) for record in results}
    headroom_s = settings.max_run_utilization * settings.per_run_timeout_s
    durations = [record["duration_s"] for record in results]
    return {
        "gate": "flaky-detector",
        "profile": settings.profile,
        "suite": list(settings.suite),
        "runs": settings.runs,
        "concurrency": settings.concurrency,
        "per_run_timeout_s": settings.per_run_timeout_s,
        "total_budget_s": settings.total_budget_s,
        "max_run_utilization": settings.max_run_utilization,
        "waves": _flaky_waves(settings),
        "min_total_budget_s": _flaky_min_total_budget(settings),
        "headroom_s": round(headroom_s, 3),
        "max_duration_s": round(max(durations), 3) if durations else 0.0,
        "order": settings.order,
        "tz_pool": list(settings.tz_pool),
        "seed_source": settings.seed_source,
        "elapsed_s": round(elapsed_s, 3),
        "distinct_pairs": len(pairs),
        "outcomes": sorted({record["outcome"] for record in results}),
        "ok": not _flaky_verdict_problems(results, settings.runs),
        "results": results,
    }


def check_flaky() -> Result:
    """A27 flaky detector: N separate pytest processes, randomized seed/order/TZ.

    One process cannot prove stability: order, hash seed and clock state are per-process.
    This gate refuses N<10, runs up to `concurrency` processes at once, gives each one a
    distinct PAGEHAND_FLAKY_SEED / PYTHONHASHSEED / TZ / PAGEHAND_FLAKY_RUN_ID, enforces
    a per-run and a total budget (a kill is a FAIL), and requires exactly N distinct
    (pid, seed) records — re-read from reports/flaky.json — before it can be green.
    """
    # Defense in depth: a detector process that launches another detector multiplies
    # processes until the budget kills the tree. The child carries its run id, so a
    # nested invocation is refused before any settings/spawn work happens.
    if os.environ.get("PAGEHAND_FLAKY_RUN_ID"):
        return fail("nested flaky-detector run refused (PAGEHAND_FLAKY_RUN_ID set)")
    settings = _flaky_settings()
    problems = _flaky_settings_problems(settings)
    if problems:
        return fail("; ".join(problems))
    seeds = _flaky_seeds(settings)
    if len(set(seeds)) != settings.runs:
        return fail(f"seed generation produced {len(set(seeds))} distinct of {settings.runs}")
    deadline = time.monotonic() + settings.total_budget_s
    started = time.monotonic()
    results: list[FlakyRun] = []
    try:
        with ThreadPoolExecutor(max_workers=settings.concurrency) as pool:
            futures = [
                pool.submit(
                    _flaky_one,
                    run_index=index,
                    seed=seed,
                    tz=settings.tz_pool[(index - 1) % len(settings.tz_pool)],
                    settings=settings,
                    deadline=deadline,
                )
                for index, seed in enumerate(seeds, start=1)
            ]
            for future in as_completed(futures):
                results.append(future.result())
    except OSError as exc:
        return fail(f"flaky detector could not start processes: {type(exc).__name__}: {exc}")
    results.sort(key=lambda record: record["run"])
    elapsed = time.monotonic() - started
    payload = _flaky_payload(settings, results, elapsed)
    path = _flaky_report_path(settings.profile)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return fail(f"cannot write/read reports/{path.name}: {exc}")
    verdict = _flaky_verdict_problems(results, settings.runs)
    report = _flaky_report_problems(written, settings.runs, path.name)
    if verdict or report:
        return fail("; ".join([*verdict, *report])[:1200])
    headroom = _flaky_headroom_problems(results, settings)
    if headroom:
        return fail("; ".join(headroom)[:1200])
    tz_seen = sorted({record["tz"] for record in results})
    return ok(
        f"profile={settings.profile} · {settings.runs} separate pytest processes · "
        f"suite={' '.join(settings.suite)} · "
        f"{len({(record['pid'], record['seed']) for record in results})} distinct (pid,seed) · "
        f"tz={','.join(tz_seen)} · order={settings.order} · {elapsed:.1f}s · "
        f"headroom={settings.max_run_utilization * settings.per_run_timeout_s:.0f}s"
    )


def check_exclude_honesty() -> Result:
    hits: list[str] = []
    for path in list(_py(SRC)) + list(_py(TESTS)):
        for line in _text(path).splitlines():
            if re.search(r"#\s*noqa\s*$", line):
                hits.append(f"{path}: bare noqa")
    if hits:
        return fail("\n".join(hits))

    exclusions: list[str] = []
    configured = _coverage_section().get("exclude_coverage")
    if isinstance(configured, list):
        exclusions.extend(str(item) for item in configured)
    try:
        pyproject = ROOT / "pyproject.toml"
        if pyproject.exists():
            with pyproject.open("rb") as stream:
                data = tomllib.load(stream)
            tool = data.get("tool")
            coverage = tool.get("coverage") if isinstance(tool, dict) else None
            run_section = coverage.get("run") if isinstance(coverage, dict) else None
            omit = run_section.get("omit") if isinstance(run_section, dict) else None
            if isinstance(omit, list):
                exclusions.extend(str(item) for item in omit)
    except (OSError, tomllib.TOMLDecodeError):
        return fail("pyproject.toml is not valid TOML for coverage exclusion parsing")
    coveragerc = ROOT / ".coveragerc"
    if coveragerc.exists():
        for line in _text(coveragerc).splitlines():
            stripped = line.strip()
            if stripped.startswith("omit") and "=" in stripped:
                exclusions.extend(
                    item.strip() for item in stripped.split("=", 1)[1].split(",") if item.strip()
                )
            elif stripped.startswith(("src/", "*/", "tests/")) and "omit" not in stripped:
                exclusions.append(stripped)

    adrs = "\n".join(_text(path) for path in sorted((DOCS / "adr").glob("*.md")))
    integration = "\n".join(_text(path) for path in _py(TESTS / "integration"))
    problems: list[str] = []
    for pattern in sorted(set(exclusions)):
        if not pattern:
            continue
        greenfield_forbidden = any(
            token in pattern for token in ("composition", "adapter", "handler", "interfaces")
        )
        if greenfield_forbidden:
            problems.append(f"greenfield exclusion of composition/adapter/handler: {pattern}")
            continue
        if pattern not in adrs:
            problems.append(f"coverage exclusion without ADR: {pattern}")
            continue
        if "sunset" not in adrs.split(pattern, 1)[1][:800].lower():
            problems.append(f"coverage exclusion ADR has no sunset: {pattern}")
            continue
        if pattern not in integration and pattern.strip("*/") not in integration:
            problems.append(f"coverage exclusion without an integration test: {pattern}")
    return (
        fail("; ".join(problems))
        if problems
        else ok(f"no greenfield coverage exclusions; omit entries={len(exclusions)}")
    )


def check_e2e_only() -> Result:
    unit = list((TESTS / "unit").glob("test_*.py"))
    return ok(f"unit tests={len(unit)}") if unit else fail("only e2e tests present")


def check_concurrency() -> Result:
    result = run(["python", "-m", "pytest", "tests/integration/test_concurrency.py", "-q"])
    if result.status != "PASS":
        return result
    test = _text(TESTS / "integration" / "test_m2_tasks.py")
    body = _function_body(test, "test_t508_concurrent_resume_has_one_writer")
    if body is None:
        return fail("concurrent task writer test missing")
    if "asyncio.gather" not in body or "TASK_BUSY" not in body:
        return fail("concurrent resume does not assert TASK_BUSY")
    act = _text(TESTS / "integration" / "test_concurrency.py")
    act_body = _function_body(act, "test_parallel_identical_page_act_clicks_once")
    if act_body is None:
        return fail("concurrent page_act one-writer test missing")
    for token in ("asyncio.gather", "ACTION_OUTCOME_UNKNOWN", "pending()"):
        if token not in act_body:
            return fail(f"concurrent page_act oracle missing: {token}")
    return ok("profile + task + act one-writer oracles")


def check_ttl() -> Result:
    text = _text(DOCS / "STATE.md")
    if "allow_auto_purge=true" not in text or "default **false**" not in text:
        return fail("profile auto-purge policy missing")
    leases = _text(TESTS / "unit" / "test_m3_leases.py")
    for token in ("FakeClock", "clock.advance", "SESSION_LEASED", "ttl_ms"):
        if token not in leases:
            return fail(f"lease TTL is not asserted with the fake clock: {token}")
    lease_owner = _text(SRC / "domain" / "lease.py")
    if "def expired" not in lease_owner or "MAX_TTL_MS" not in lease_owner:
        return fail("lease TTL owner missing")
    return ok("profile auto-purge off; lease TTL expires via FakeClock")


def check_secret_validation() -> Result:
    if not (SRC / "domain" / "redact.py").exists():
        return fail("redaction owner missing")
    if "***" not in _text(SRC / "domain" / "redact.py"):
        return fail("mask marker missing")
    return ok("secret redaction present")


def check_crypto_params() -> Result:
    aead = SRC / "adapters" / "crypto" / "aead.py"
    keys = SRC / "adapters" / "crypto" / "keys.py"
    tests = TESTS / "unit" / "test_m3_keys.py"
    if not aead.exists() or not keys.exists() or not tests.exists():
        return fail("AEAD/key backend or tests missing")
    body = _text(aead)
    required = ("AESGCM", "Scrypt", "HKDF", "KEY_BYTES", "NONCE_BYTES")
    missing = [token for token in required if token not in body]
    if missing:
        return fail(f"crypto parameters missing: {missing}")
    if "os.urandom" in body or "random." in body:
        return fail("home-made or non-CSPRNG randomness in the AEAD owner")
    if "KEY_BACKEND_UNAVAILABLE" not in _text(keys):
        return fail("key backend does not fail closed")
    text = _text(tests)
    for token in ("KEY_MISMATCH", "AES-256-GCM", "KEY_BACKEND_UNAVAILABLE"):
        if token not in text:
            return fail(f"crypto negative oracle missing: {token}")
    return ok("AES-256-GCM + scrypt(N=2^14) + HKDF; tamper and no-backend oracles")


def check_perf_budget() -> Result:
    result = run(["python", "-m", "pytest", "tests/perf", "-q"])
    if result.status != "PASS":
        return result
    locks = sorted((ROOT / "design").glob("PERF-LOCK-*.md"))
    if not locks:
        return fail("design/PERF-LOCK-*.md missing")
    tests = _all_tests() + "\n".join(path.name for path in TESTS.rglob("test_*.py"))
    adrs = {path.name: _text(path) for path in (DOCS / "adr").glob("*.md")}
    problems: list[str] = []
    mapped = 0
    for lock_path in locks:
        lock = _text(lock_path)
        # Every lock that exists in the repo must be read: a new PERF-LOCK with
        # missing entries cannot silently pass because the gate only knew M2.
        rows = [
            line for line in lock.splitlines() if re.search(r"\|\s*\**\s*P-\d+\s*\**\s*\|", line)
        ]
        if not rows:
            problems.append(f"{lock_path.name}: no P- ids")
            continue
        measured = 0
        for row in rows:
            match = re.search(r"P-\d+", row)
            if match is None:
                continue
            perf_id = match.group(0)
            if "deferred-perf" in row or "Deferred(ADR" in row:
                adr_match = re.search(r"ADR[\s-]+(\d{4})", row)
                if adr_match is None:
                    problems.append(f"{perf_id}: deferred without ADR id")
                    continue
                adr_name = next(
                    (name for name in adrs if name.startswith(adr_match.group(1))), None
                )
                if adr_name is None or "sunset" not in adrs[adr_name].lower():
                    problems.append(f"{perf_id}: deferral ADR missing or has no sunset")
                mapped += 1
                continue
            measured += 1
            mapped += 1
            named = re.findall(r"test_[A-Za-z0-9_]+", row)
            if not named or not all(name in tests for name in named):
                problems.append(f"{perf_id}: measured claim has no mapped test")
        if measured and lock_path.name == "PERF-LOCK-M4.md":
            if not (TESTS / "perf" / "test_m4_net_perf.py").is_file():
                problems.append("PERF-LOCK-M4 has measured claims but no perf test file")
            if not (REPORTS / "perf-m4.json").is_file():
                problems.append(
                    "PERF-LOCK-M4 measured claims have no reports/perf-m4.json baseline"
                )
    if problems:
        return fail("; ".join(problems[:8]))
    return ok(
        f"perf tests green; locks={len(locks)} ids mapped={mapped} (test or explicit deferral)"
    )


def check_resource_bounds() -> Result:
    bounds = _text(SRC / "domain" / "bounds.py")
    if "class Bounds" not in bounds:
        return fail("bounds missing")
    return ok("resource bounds present")


def check_cache_policy() -> Result:
    cache = _text(SRC / "application" / "cache.py")
    snapshot = _text(SRC / "application" / "snapshot.py")
    required = ("ttl_ms", "max_entries", "move_to_end", "class SingleFlight")
    missing = [token for token in required if token not in cache]
    if missing:
        return fail(f"cache policy missing: {missing}")
    if "_single_flight.run(" not in snapshot:
        return fail("single-flight is not called by the read path")
    tests = _all_tests()
    if "test_concurrent_identical_reads_extract_once" not in tests:
        return fail("single-flight oracle missing")
    collect = _text(SRC / "application" / "collect.py")
    if "artifact_inline_rows" not in collect or ".manifest(" not in collect:
        return fail("collect does not route overflow through the artifact owner")
    if "context_chars" not in collect:
        return fail("collect does not report context budget")
    if "test_t373_thousand_rows_go_to_an_artifact" not in tests:
        return fail("artifact overflow oracle missing")
    return ok("TTL + LRU + revision key + single-flight + artifact overflow")


def check_retry() -> Result:
    snapshot = _text(SRC / "application" / "snapshot.py")
    if "_extract_with_retry" not in snapshot:
        return fail("read retry missing")
    if not (TESTS / "integration" / "test_read_retry.py").exists():
        return fail("retry test missing")
    guard = _text(SRC / "application" / "transport_guard.py")
    for token in ("class TransportGuard", "classify(", "read=True", "read=False", "rate_limited"):
        if token not in guard:
            return fail(f"transport retry guard missing: {token}")
    navigation = _text(SRC / "application" / "navigation.py")
    if "transport.navigate(" not in navigation:
        return fail("navigation does not route through the transport guard")
    action = _text(SRC / "application" / "action.py")
    if "check_act_result(" not in action:
        return fail("act does not report a write 429 without retrying")
    tests = _text(TESTS / "unit" / "test_m4_transport_guard.py")
    for token in (
        "test_read_429_retries_with_retry_after_within_one_budget",
        "test_write_429_is_reported_and_never_redispatched",
    ):
        if token not in tests:
            return fail(f"429 retry oracle missing: {token}")
    return ok("reads retry inside one budget; write 429 never re-dispatched")


def check_rate_limit() -> Result:
    """The runtime politeness/429/robots policy must reach real traffic (A50)."""
    guard = _text(SRC / "application" / "transport_guard.py")
    for token in (
        "class TransportGuard",
        "def check_robots",
        "def navigate",
        "def check_act_result",
    ):
        if token not in guard:
            return fail(f"rate-limit guard missing: {token}")
    origin = _text(SRC / "application" / "transport_origin.py")
    for token in ("class OriginPacer", "per_origin_concurrency", "pace_delay"):
        if token not in origin:
            return fail(f"per-origin pacing owner missing: {token}")
    navigation = _text(SRC / "application" / "navigation.py")
    for token in ("check_egress", "transport"):
        if token not in navigation:
            return fail(f"navigation guard wiring missing: {token}")
    transport = _text(SRC / "application" / "transport.py")
    for token in ("def policy_for", "classify_response", "proxy_failure"):
        if token not in transport:
            return fail(f"transport owner missing: {token}")
    tests = _text(TESTS / "unit" / "test_m4_transport_guard.py")
    for token in (
        "test_read_429_exhaustion_is_rate_limited_with_the_delay",
        "test_write_429_is_reported_and_never_redispatched",
        "test_proxy_failure_fails_closed_without_a_direct_fallback",
        "test_per_origin_concurrency_is_one_by_default",
    ):
        if token not in tests:
            return fail(f"rate-limit oracle missing: {token}")
    return ok("429 reads only, write never retried, robots/proxy/per-origin wired")


def check_dep_isolation() -> Result:
    return check_import_boundaries()


def check_api_hygiene() -> Result:
    text = _text(SRC / "interfaces" / "mcp" / "tools.py")
    if "ToolResult" not in text or "TOOLS" not in text:
        return fail("tool envelope/registry missing")
    return ok("tool hygiene present")


def _openapi_contract() -> dict[str, object]:
    path = ROOT / "openapi" / "mcp-tools.yaml"
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _server_signatures() -> dict[str, set[str]]:
    """Real MCP handler parameter names, parsed from the server modules."""
    signatures: dict[str, set[str]] = {}
    for name in (
        "server.py",
        "server_state.py",
        "server_network.py",
        "server_capture.py",
        "server_lifecycle.py",
    ):
        tree = _ast(SRC / "interfaces" / "mcp" / name)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                arguments = node.args
                signatures[node.name] = {
                    item.arg
                    for item in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
                }
    return signatures


_EXPORT_SECURITY_FIELDS = frozenset({"mechanism", "verified"})
_EXPORT_PLATFORM_FIELDS = frozenset({"mode", "aces", "reason"})
_UNVERIFIED = "ARTIFACT_PERMISSION_UNVERIFIED"
_UNVERIFIED_DOCS = (
    ("page_secret", "API-M3.md"),
    ("page_transport", "API-M4.md"),
    ("page_net", "API-M4.md"),
    ("page_collect", "API-M2.md"),
    ("page_profile", "API-M3.md"),
    ("page_storage", "API-M3.md"),
    ("page_task", "API-M2.md"),
    ("page_foreach", "API-M2.md"),
)
_ARTIFACT_ERROR = re.compile(r"`(ARTIFACT_[A-Z_]+)`")
_TOOL_HEADING = re.compile(r"^#{2,4}\s+(?:[\d.]+\s+)?`(page_[a-z_]+)`")
_SECTION_HEADING = re.compile(r"^#{2,4}\s")
_DOC_ERROR_FILES = ("API-M2.md", "API-M3.md", "API-M4.md")


def _documented_artifact_errors() -> dict[str, set[str]]:
    """tool → ARTIFACT_* codes named in that tool's documented ``Errors:`` sentence.

    A section is keyed by its ``page_*`` heading; the error sentence may wrap and ends
    at the first blank line. Prose outside the sentence is not a contract (A21/F-009).
    """
    documented: dict[str, set[str]] = {}
    for name in _DOC_ERROR_FILES:
        path = DOCS / name
        if not path.exists():
            continue
        tool: str | None = None
        in_sentence = False
        for line in _text(path).splitlines():
            heading = _TOOL_HEADING.match(line)
            if heading:
                tool = heading.group(1)
                in_sentence = False
                continue
            if _SECTION_HEADING.match(line):
                tool = None
                in_sentence = False
                continue
            if tool is None:
                continue
            if "Errors:" in line:
                in_sentence = True
            if not in_sentence:
                continue
            if not line.strip():
                in_sentence = False
                continue
            documented.setdefault(tool, set()).update(_ARTIFACT_ERROR.findall(line))
    return documented


def _artifact_error_drift_problems(spec_tools: Mapping[str, object]) -> list[str]:
    """F-009: every documented ARTIFACT_* code must be in that tool's openapi errors."""
    problems: list[str] = []
    for tool, documented in sorted(_documented_artifact_errors().items()):
        entry = spec_tools.get(tool)
        declared = entry.get("errors") if isinstance(entry, dict) else None
        if not isinstance(declared, list):
            continue  # unknown tools are reported by the tool-set comparison
        missing = sorted(documented - set(declared))
        if missing:
            problems.append(f"openapi {tool} errors omit documented {missing}")
    return problems


def _export_result_problems(spec_tools: Mapping[str, object]) -> list[str]:
    """The export result must publish ``security{mechanism,verified,mode|aces}`` (F-003)."""
    entry = spec_tools.get("page_net")
    result = entry.get("result") if isinstance(entry, dict) else None
    properties = result.get("properties") if isinstance(result, dict) else None
    if not isinstance(properties, dict):
        return ["openapi page_net result properties missing"]
    problems: list[str] = []
    security = properties.get("security")
    declared = set(security.get("properties", {})) if isinstance(security, dict) else set()
    if not declared >= _EXPORT_SECURITY_FIELDS:
        problems.append("page_net result.security lacks mechanism/verified")
    if not _EXPORT_PLATFORM_FIELDS & declared:
        problems.append("page_net result.security lacks mode/aces")
    if "mode" in properties:
        problems.append("page_net result declares a top-level mode instead of security.mode")
    return problems


_NET_STATS_FIELDS = frozenset(
    {"recording", "recording_owner", "interrupted_records", "interrupted_at_ms", "recovery"}
)
_RECORDING_LABELS = frozenset({"on", "interrupted", "degraded"})


def _net_stats_result_problems(spec_tools: Mapping[str, object]) -> list[str]:
    """F-009: page_net(stats) publishes the recording facts it actually returns."""
    entry = spec_tools.get("page_net")
    result = entry.get("result") if isinstance(entry, dict) else None
    properties = result.get("properties") if isinstance(result, dict) else None
    if not isinstance(properties, dict):
        return ["openapi page_net result properties missing"]
    problems: list[str] = []
    missing = sorted(_NET_STATS_FIELDS - set(properties))
    if missing:
        problems.append(f"page_net result omits stats fields {missing}")
    recording = properties.get("recording")
    labels = set(recording.get("enum") or []) if isinstance(recording, dict) else set()
    if labels != _RECORDING_LABELS:
        problems.append("page_net result.recording is not the on|interrupted|degraded enum")
    recovery = properties.get("recovery")
    keys = set(recovery.get("properties", {})) if isinstance(recovery, dict) else set()
    if keys != {"tail_repaired", "scan_truncated"}:
        problems.append("page_net result.recovery lacks tail_repaired/scan_truncated")
    return problems


def _unverified_error_problems(spec_tools: Mapping[str, object]) -> list[str]:
    """ARTIFACT_PERMISSION_UNVERIFIED is reachable from file/cert/artifact refs.

    Reachability is asserted in both directions, per tool: the openapi ``errors``
    list must name the code, and that tool's documented ``Errors:`` sentence must
    name it too. A code on only one side is drift (A21/F-009), not a pass.
    """
    documented = _documented_artifact_errors()
    problems: list[str] = []
    for tool, doc in _UNVERIFIED_DOCS:
        entry = spec_tools.get(tool)
        errors = entry.get("errors") if isinstance(entry, dict) else None
        if not isinstance(errors, list) or _UNVERIFIED not in errors:
            problems.append(f"openapi {tool} errors omit {_UNVERIFIED}")
        if _UNVERIFIED not in documented.get(tool, set()):
            problems.append(f"docs/{doc} {tool} Errors omit {_UNVERIFIED}")
    return problems


def check_spec_parity() -> Result:
    if not (DOCS / "TOOLSETS.md").exists():
        return fail("TOOLSETS missing")
    if not (DOCS / "API-M2.md").exists():
        return fail("docs/API-M2.md missing")
    if not (DOCS / "API-M3.md").exists():
        return fail("docs/API-M3.md missing")
    if not (DOCS / "API-M4.md").exists():
        return fail("docs/API-M4.md missing")
    from pagehand.interfaces.mcp.contract import (
        CAPTURE_TOOLS,
        CORE_TOOLS,
        NETWORK_TOOLS,
        STATE_TOOLS,
        TOOL_GROUPS,
        TOOLS,
        tools_for,
    )

    toolsets = _text(DOCS / "TOOLSETS.md")
    core = re.search(r"\| `core`.*?\|\s*(\d+)\s*\|", toolsets)
    state = re.search(r"\| `state`.*?\|\s*(\d+)\s*\|", toolsets)
    network = re.search(r"\| `network`.*?\|\s*(\d+)\s*\|", toolsets)
    capture = re.search(r"\| `capture`.*?\|\s*(\d+)\s*\|", toolsets)
    full = re.search(r"\| `full`.*?\|\s*(\d+)\s*\|", toolsets)
    if core is None or state is None or network is None or capture is None or full is None:
        return fail("TOOLSETS profile counts (core/state/network/capture/full) are missing")
    expected_core = int(core.group(1))
    expected_state = int(state.group(1))
    expected_network = int(network.group(1))
    expected_capture = int(capture.group(1))
    expected_full = int(full.group(1))
    target = re.search(r"(\d+)\s+of\s+(\d+)\s+target", toolsets)
    if target is None or int(target.group(1)) != expected_capture:
        return fail("TOOLSETS capture note must state the implemented N of M target count")
    expected_capture_target = int(target.group(2))
    if len(tools_for("core")) != expected_core:
        return fail(f"spec parity: core tools={len(tools_for('core'))} != spec {expected_core}")
    if len(tools_for("state")) != expected_state:
        return fail(f"spec parity: state tools={len(tools_for('state'))} != spec {expected_state}")
    if len(tools_for("network")) != expected_network:
        return fail(
            f"spec parity: network tools={len(tools_for('network'))} != spec {expected_network}"
        )
    if expected_network != 23:
        return fail(f"spec parity: network must stay 23, spec says {expected_network}")
    implemented = CORE_TOOLS | STATE_TOOLS | NETWORK_TOOLS | CAPTURE_TOOLS
    if len(TOOLS) != len(implemented):
        return fail(
            f"spec parity: registered tools={len(TOOLS)} != implemented "
            f"core|state|network|capture={len(implemented)}"
        )
    if len(tools_for("capture")) != expected_capture or len(implemented) != expected_capture:
        return fail(
            f"spec parity: capture tools={len(tools_for('capture'))} != spec {expected_capture}"
        )
    if expected_capture_target != 26:
        return fail(
            f"spec parity: capture target must stay 26, spec says {expected_capture_target}"
        )
    if "page_capture" not in tools_for("capture"):
        return fail("spec parity: page_capture is not exposed by the capture profile")
    for profile in ("network", "trace", "scenario", "custom"):
        if "page_capture" in tools_for(profile):
            return fail(f"spec parity: page_capture leaked into the {profile} profile (F-01)")
    if not set(TOOLS) >= NETWORK_TOOLS:
        return fail("spec parity: the four M4 network owners are not all registered")
    if len(tools_for("full")) != len(implemented):
        return fail("spec parity: full must expose exactly the implemented 24 today")
    if expected_full <= len(TOOLS):
        return fail(f"spec parity: full={expected_full} must stay above implemented={len(TOOLS)}")
    if expected_full != 30:
        return fail(f"spec parity: full target must stay 30, spec says {expected_full}")
    covered = [name for group in TOOL_GROUPS.values() for name in group]
    if sorted(covered) != sorted(TOOLS):
        return fail("spec parity: capability groups do not partition the registered surface")
    contract = _openapi_contract()
    spec_tools = contract.get("tools")
    if not isinstance(spec_tools, dict) or not spec_tools:
        return fail("openapi/mcp-tools.yaml tools map missing")
    if contract.get("tool_count") != len(TOOLS):
        return fail("spec parity: openapi tool_count != code")
    if contract.get("core_tool_count") != expected_core:
        return fail("spec parity: openapi core_tool_count != spec")
    if contract.get("state_tool_count") != expected_state:
        return fail("spec parity: openapi state_tool_count != spec")
    if contract.get("network_tool_count") != expected_network:
        return fail("spec parity: openapi network_tool_count != spec")
    if contract.get("capture_tool_count") != expected_capture:
        return fail("spec parity: openapi capture_tool_count != spec")
    if contract.get("capture_target_count") != expected_capture_target:
        return fail("spec parity: openapi capture_target_count != spec")
    if contract.get("full_tool_count") != expected_full:
        return fail("spec parity: openapi full_tool_count != spec")
    drifted = sorted(set(spec_tools) ^ set(TOOLS))
    if drifted:
        return fail(f"spec parity: openapi tools disagree with code: {drifted}")
    export_problems = _export_result_problems(spec_tools)
    if export_problems:
        return fail("spec parity: " + "; ".join(export_problems))
    stats_problems = _net_stats_result_problems(spec_tools)
    if stats_problems:
        return fail("spec parity: " + "; ".join(stats_problems))
    unverified = _unverified_error_problems(spec_tools)
    if unverified:
        return fail("spec parity: " + "; ".join(unverified))
    artifact_drift = _artifact_error_drift_problems(spec_tools)
    if artifact_drift:
        return fail("spec parity: " + "; ".join(artifact_drift))
    for name in sorted(TOOLS):
        entry = spec_tools.get(name)
        if not isinstance(entry, dict) or not {"input", "result", "errors", "example"} <= set(
            entry
        ):
            return fail(f"spec parity: openapi tool {name} lacks input/result/errors/example")
        properties = entry.get("input", {}).get("properties", {})
        if name in NETWORK_TOOLS | CAPTURE_TOOLS:
            if not isinstance(properties, dict) or not properties:
                return fail(f"spec parity: openapi tool {name} declares no input properties")
            if entry.get("input", {}).get("additionalProperties") is not False:
                return fail(f"spec parity: openapi tool {name} allows additionalProperties")
    signatures = _server_signatures()
    for name in sorted(TOOLS):
        entry = spec_tools.get(name)
        properties = (entry or {}).get("input", {}).get("properties", {})
        declared = set(properties) if isinstance(properties, dict) else set()
        args = signatures.get(name)
        if args is None:
            return fail(f"spec parity: server handler {name} is not discoverable by AST")
        missing = sorted(declared - args)
        extra = sorted(args - declared)
        if missing or extra:
            return fail(
                f"spec parity: {name} server signature differs "
                f"(missing={missing}, undocumented={extra})"
            )
    core_doc = _text(DOCS / "API-M2.md")
    absent_core = [name for name in sorted(tools_for("core")) if f"`{name}`" not in core_doc]
    if absent_core:
        return fail(f"docs/API-M2.md does not document: {absent_core}")
    state_doc = _text(DOCS / "API-M3.md")
    absent_state = [
        name
        for name in sorted(tools_for("state") - tools_for("core"))
        if f"`{name}`" not in state_doc
    ]
    if absent_state:
        return fail(f"docs/API-M3.md does not document: {absent_state}")
    network_doc = _text(DOCS / "API-M4.md")
    absent_network = [name for name in sorted(NETWORK_TOOLS) if f"`{name}`" not in network_doc]
    if absent_network:
        return fail(f"docs/API-M4.md does not document: {absent_network}")
    trace = _text(ARCH)
    if "AC-043" not in trace or "UNMET" not in trace.split("AC-043", 1)[1][:1_500]:
        return fail("AC-043 status block must say UNMET in ARCH-pagehand.md")
    tools_text = _text(SRC / "interfaces" / "mcp" / "aux_tools.py")
    for expected in (
        expected_full,
        expected_state,
        expected_network,
        expected_core,
        expected_capture,
        expected_capture_target,
    ):
        if str(expected) not in tools_text:
            return fail(f"page_capabilities does not report the spec count {expected}")
    if '"profiles"' not in tools_text or '"network_status"' not in tools_text:
        return fail("page_capabilities does not report the network profile status")
    if '"capture_status"' not in tools_text:
        return fail("page_capabilities does not report the partial capture status")
    return ok(
        f"core={len(tools_for('core'))}/{expected_core} "
        f"state={len(tools_for('state'))}/{expected_state} "
        f"network={len(tools_for('network'))}/{expected_network} "
        f"capture={len(tools_for('capture'))}/{expected_capture}"
        f"(of {expected_capture_target} target) "
        f"groups={len(TOOL_GROUPS)} openapi={len(spec_tools)} "
        f"full={expected_full} UNMET(AC-043, INVESTIGATE)"
    )


_REASONING_SECTIONS = ("CONTEXT", "INTENT", "RULE", "WHY", "FIT", "ALT", "CHOICE", "VERIFY")
_REVIEW_LABELS = (
    "q1_input_1000x",
    "q2_double_call",
    "q3_parallel",
    "q4_dep_down",
    "q5_empty_data",
    "q6_hostile_user",
    "q7_prod",
    "q8_wrong",
)


def _latest(directory: Path) -> Path | None:
    files = list(directory.glob("*.md")) if directory.is_dir() else []
    if not files:
        return None
    # The filename carries the task date. mtime is identical on a fresh CI
    # checkout, so name-first ordering is the deterministic tie-breaker.
    return max(files, key=lambda path: (path.name, path.stat().st_mtime))


def _sections(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            if current is not None:
                result[current] = "\n".join(buffer).strip()
            current = line[3:].strip().upper()
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        result[current] = "\n".join(buffer).strip()
    return result


def check_reasoning() -> Result:
    path = _latest(DOCS / "reasoning")
    if path is None:
        return fail("docs/reasoning/<date>-<task>.md missing")
    sections = _sections(_text(path))
    missing = [name for name in _REASONING_SECTIONS if len(sections.get(name, "")) < 20]
    if missing:
        return fail(f"{path.name}: empty/short sections {missing}")
    if len(sections.get("ALT", "")) < 40:
        return fail(f"{path.name}: ALT has no real alternative")
    verify = sections.get("VERIFY", "")
    if not re.search(r"test_[A-Za-z0-9_]+|-gate|prime_check", verify):
        return fail(f"{path.name}: VERIFY has no concrete test/gate reference")
    return ok(f"reasoning {path.name}: 8 sections + concrete VERIFY")


def _test_names() -> set[str]:
    names: set[str] = set()
    for path in _py(TESTS):
        for node in ast.walk(_ast(path)):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
                "test_"
            ):
                names.add(node.name)
    return names


def _gate_ids_from_ast() -> set[str]:
    ids: set[str] = set()
    for node in ast.walk(_ast(ROOT / "scripts" / "prime_check.py")):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "add"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            ids.add(node.args[0].value)
    return ids


def _registered_gate_ids() -> set[str]:
    if GATES:
        return {gate.id for gate in GATES}
    return _gate_ids_from_ast()


def check_adversarial() -> Result:
    path = _latest(DOCS / "reviews")
    if path is None:
        return fail("docs/reviews/<date>-<task>.md missing")
    text = _text(path)
    problems: list[str] = []
    for label in _REVIEW_LABELS:
        if label not in text:
            problems.append(f"missing {label}")
    tests = _test_names()
    gates = _registered_gate_ids()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or not any(stripped.startswith(label) for label in _REVIEW_LABELS):
            continue
        referenced = re.findall(r"test_[A-Za-z0-9_]+", stripped)
        gate_refs = re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-gate", stripped)
        if not referenced and not gate_refs:
            problems.append(f"{stripped.split(':', 1)[0]}: no concrete test/gate")
        problems.extend(
            f"{stripped.split(':', 1)[0]}: unknown test {name}"
            for name in referenced
            if name not in tests
        )
        problems.extend(
            f"{stripped.split(':', 1)[0]}: unknown gate {name}"
            for name in gate_refs
            if name not in gates and name.removesuffix("-gate") not in gates
        )
    if problems:
        return fail("; ".join(problems[:8]))
    return ok(f"adversarial {path.name}: 8 questions + existing test/gate references")


_ADR_SECTIONS = ("CONTEXT", "OPTIONS", "CHOICE", "REASON", "TRADE-OFF", "REVISIT-IF")


def _adr_options(body: str) -> list[tuple[str, str]]:
    """Numbered options and their bodies (a rejection reason must live in the body)."""
    matches = list(re.finditer(r"(?m)^\s*\d+\.\s+", body))
    options: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        options.append((match.group(0).strip(), body[match.end() : end].strip()))
    return options


def check_decision_log() -> Result:
    """Parse every ADR: six fields, >=2 options, each option with a disposition."""
    paths = sorted((DOCS / "adr").glob("*.md"))
    if len(paths) < 27:
        return fail(f"adrs={len(paths)} < 27")
    problems: list[str] = []
    for path in paths:
        sections = _sections(_text(path))
        missing = [name for name in _ADR_SECTIONS if len(sections.get(name, "").strip()) < 20]
        if missing:
            problems.append(f"{path.name}: empty/short sections {missing}")
            continue
        options = _adr_options(sections["OPTIONS"])
        if len(options) < 2:
            problems.append(f"{path.name}: OPTIONS has {len(options)} option(s), need >=2")
            continue
        for label, body in options:
            if re.search(r"rejected|chosen", body, re.I) is None:
                problems.append(f"{path.name}: option {label} has no rejection reason")
    if problems:
        return fail("; ".join(problems[:10]))
    return ok(f"adrs={len(paths)}: 6 fields + >=2 options with dispositions")


def check_standards_map() -> Result:
    """Bidirectional §3.1 check over standards.yaml — never an existence test.

    a) every claimed ID maps to gates that all ran and are green;
    b) every security gate that ran is mapped to at least one claimed ID.

    Observation is local: only this process's `RESULTS` count. A gate that this run
    never executed is `NOT-RUN`, not something to launch here — `--only
    standards-map-gate` must stay offline and side-effect free. A FULL run fills
    `RESULTS`, so a red gate still fails the mapping.
    """
    if not STANDARDS.exists():
        return fail("standards.yaml missing (SSOT for standards-map-gate)")
    try:
        mapping = yaml.safe_load(STANDARDS.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return fail(f"standards.yaml is invalid: {exc}")
    if not isinstance(mapping, dict):
        return fail("standards.yaml must be a mapping of standard -> id -> gates")
    claimed = _claimed_standards()
    if not claimed:
        return fail("evidence standards: line is missing or claims no IDs")
    claimed_gates: set[str] = set()
    observed: dict[str, str] = {}
    for standard, ids in claimed.items():
        table = mapping.get(standard)
        if not isinstance(table, dict):
            return fail(f"unknown standards namespace: {standard}")
        for ident in ids:
            mapped = table.get(ident)
            if not isinstance(mapped, list) or not mapped:
                return fail(f"unknown or empty standards id: {standard}.{ident}")
            gates = [str(gate) for gate in mapped]
            statuses = {gate: _observed_gate_status(gate) for gate in gates}
            observed.update(statuses)
            red = sorted(
                gate for gate, status in statuses.items() if status not in {"PASS", "NOT-RUN"}
            )
            if red:
                return fail(
                    f"{standard}.{ident} claims gates that did not run green: "
                    + "; ".join(f"{gate}={statuses[gate]}" for gate in red)
                )
            claimed_gates.update(gates)
    missing_ids = sorted(
        gate.id
        for gate in GATES
        if gate.group == "SECURITY"
        and gate.id in RESULTS
        and RESULTS[gate.id] != "SKIP"
        and gate.id not in claimed_gates
    )
    if missing_ids:
        return fail(f"security gates ran without a claimed standard id: {missing_ids}")
    not_run = sum(1 for status in observed.values() if status == "NOT-RUN")
    if not_run == len(observed):
        return ok(
            f"standards bidirectional: mapping proven; "
            f"claims={sum(len(ids) for ids in claimed.values())} "
            f"gates={len(claimed_gates)} not_run={not_run} (run FULL for status)"
        )
    return ok(
        f"standards bidirectional: claims={sum(len(ids) for ids in claimed.values())} "
        f"gates={len(claimed_gates)} ran={len(observed) - not_run} not_run={not_run}"
    )


def _claimed_standards() -> dict[str, set[str]]:
    if not EVIDENCE.exists():
        return {}
    result: dict[str, set[str]] = {}
    for line in _text(EVIDENCE).splitlines():
        stripped = line.strip()
        if not stripped.startswith("standards:"):
            continue
        body = stripped.split(":", 1)[1]
        for chunk in body.split("·"):
            if "=" not in chunk:
                continue
            standard, raw_ids = chunk.split("=", 1)
            standard = standard.strip()
            raw_ids = raw_ids.strip()
            if not standard or not raw_ids or raw_ids.startswith("N/A"):
                continue
            result.setdefault(standard, set()).update(
                item.strip() for item in raw_ids.split(",") if item.strip()
            )
    return result


def _observed_gate_status(gate_id: str) -> str:
    """Status observed in THIS process only; never runs a checker.

    The standards gate is an observation of the run that is already happening. Executing
    an arbitrary runner here would make `--only standards-map-gate` spawn subprocesses,
    touch the network (dependency-audit) and report on a check nobody asked for.
    """
    return RESULTS.get(gate_id, "NOT-RUN")


def check_mass_assign() -> Result:
    invoke = _text(SRC / "domain" / "invoke.py")
    if "FIELD_UNKNOWN" not in invoke:
        return fail("invoke does not reject unknown form fields")
    if "allow_extra" not in invoke:
        return fail("no explicit allow_extra escape hatch")
    for path in _py(SRC):
        text = _text(path)
        if "**values" in text or "setattr(" in text:
            return fail(f"{path}: mass assignment pattern")
    if "FIELD_UNKNOWN" not in _all_tests():
        return fail("unknown-field rejection untested")
    return ok("form fields whitelisted; unknown fields rejected")


def check_atomicity() -> Result:
    text = _text(SRC / "domain" / "invoke.py")
    submit_at = text.find('InvokeStep(op="submit"')
    invalid_at = text.find("ErrorCode.FORM_INVALID")
    if submit_at == -1:
        return fail("submit step missing from invoke plan")
    if invalid_at == -1 or invalid_at > submit_at:
        return fail("submit step appended before full validation")
    executor = _text(SRC / "application" / "plan_exec.py")
    if "except" in executor:
        return fail("invoke executor swallows or retries failures")
    dispatch = _text(SRC / "application" / "dispatch.py")
    for token in ("def claim", "def commit", "def release", "def expire", "PRE_DISPATCH"):
        if token not in dispatch:
            return fail(f"dispatch atomicity owner missing: {token}")
    tests = _all_tests()
    for name in (
        "test_invalid_value_dispatches_no_partial_writes",
        "test_t369_replay_returns_stored_status_without_second_post",
        "test_t368_resume_after_crash_skips_completed_items",
    ):
        if name not in tests:
            return fail(f"atomic dispatch behaviour untested: {name}")
    return ok("plan fully validated before dispatch; claim/release/commit owner present")


def check_idempotency_matrix() -> Result:
    text = _text(SRC / "application" / "idempotency.py")
    if "hmac.new" not in text or "hashlib.sha256" not in text:
        return fail("idempotency key is not a keyed sha256 hash")
    if "self._seen[self._hash(key, payload)] = status" not in text:
        return fail("ledger must key on the hash and store status only")
    if re.search(r"self\._seen\[[^\]]+\]\s*=\s*(payload|raw)\b", text):
        return fail("ledger stores the raw payload")
    dispatch = (
        _text(SRC / "application" / "dispatch.py") + "\n" + _text(SRC / "domain" / "dispatch.py")
    )
    for token in (
        "class DispatchRecord",
        "def claim",
        "def commit",
        "def release",
        "digest_payload",
    ):
        if token not in dispatch:
            return fail(f"dispatch ledger owner missing: {token}")
    if re.search(r"self\._by_key\[[^\]]+\]\s*=\s*(payload|raw|values)\b", dispatch):
        return fail("dispatch ledger stores values instead of a digest")
    tests = _all_tests()
    for name in (
        "test_ledger_never_stores_values",
        "test_idempotency_prevents_double_submit",
        "test_t369_replay_returns_stored_status_without_second_post",
        "test_t377_post_dispatch_timeout_is_unknown_not_retryable",
    ):
        if name not in tests:
            return fail(f"idempotency behaviour untested: {name}")
    return ok("keyed hash + status; dispatch digest only; replay proven")


def check_tx_isolation() -> Result:
    state = _text(SRC / "adapters" / "sqlite" / "state.py")
    for token in ("BEGIN IMMEDIATE", "COMMIT", "ROLLBACK", "STATE_WRITE_FAILED"):
        if token not in state:
            return fail(f"state vault transaction owner missing: {token}")
    leases = _text(SRC / "application" / "leases.py")
    for token in ("SESSION_LEASED", "_in_flight", "begin_action", "force_lease"):
        if token not in leases:
            return fail(f"one-writer/lease owner missing: {token}")
    tests = _text(TESTS / "unit" / "test_m3_leases.py")
    for token in ("force_steals_and_is_audited", "pin_during_action_blocks_force"):
        if token not in tests:
            return fail(f"lease isolation oracle missing: {token}")
    state_tests = _text(TESTS / "integration" / "test_m3_state_sqlite.py")
    if "STATE_WRITE_FAILED" not in state_tests:
        return fail("state transaction failure is not asserted")
    return ok("state write in one transaction; one writer; pinned action blocks force")


def check_crash_recovery() -> Result:
    dispatch = _text(SRC / "application" / "dispatch.py")
    for token in ("def release", "def expire", "ttl_ms", "CLAIMED"):
        if token not in dispatch:
            return fail(f"claim recovery owner missing: {token}")
    test = _text(TESTS / "integration" / "test_m2_tasks.py")
    body = _function_body(test, "test_t368_resume_after_crash_skips_completed_items")
    if body is None:
        return fail("crash-after-claim test missing")
    for token in ("dispatch_ttl_ms", "pending()", "resume"):
        if token not in body:
            return fail(f"crash recovery oracle missing: {token}")
    problem = _recording_crash_problems()
    if problem:
        return fail(problem)
    return ok(
        "release + janitor TTL + resume oracle; recording supervisor crash oracle (T-961/966/967)"
    )


def _recording_crash_problems() -> str:
    """F-007: Step 4's recording supervisor is in this gate, not outside it.

    The lifecycle machine and its durable adapter are inspected for the recovery
    owners, and the real killed-child oracle (own interpreter, READY, Popen.kill)
    must exist with its assertions. Behaviour is also proven by a live test run;
    this narrow check catches a deleted/renamed owner between runs (A22).
    """
    machine = _text(SRC / "application" / "recording.py")
    for token in (
        "class RecordingMachine",
        "def begin",
        "def claim",
        "def release",
        "def attach_recovery",
        "RECORDING_STATE_INVALID",
    ):
        if token not in machine:
            return f"recording lifecycle owner missing: {token}"
    supervisor = _text(SRC / "adapters" / "fs" / "recording_state.py")
    for token in (
        "class FsRecordingSupervisor",
        "def recover",
        "def claim",
        "def heartbeat",
        "def release",
        "def recount",
        "truncate_segment",
        "LOCK_NAME",
        "STATE_NAME",
    ):
        if token not in supervisor:
            return f"recording supervisor owner missing: {token}"
    disk = _text(SRC / "adapters" / "fs" / "recording_disk.py")
    for token in ("def scan_segment", "def write_marker", "def read_marker", "def prove_leaf"):
        if token not in disk:
            return f"recording disk owner missing: {token}"
    test_path = TESTS / "integration" / "test_m4_recording_crash.py"
    test = _text(test_path)
    for token in ("Popen", "kill(", "READY", "crash_worker"):
        if token not in test:
            return f"the recording crash oracle is not a real killed child: {token}"
    for name in (
        "test_t961_killed_child_is_reported_interrupted_by_the_parent",
        "test_t966_health_after_crash_reports_the_interrupted_fact",
        "test_t967_durable_config_off_and_on_controls_the_supervisor",
    ):
        body = _function_body(test, name)
        if body is None:
            return f"recording crash oracle missing: {name}"
        if "assert " not in body:
            return f"recording crash oracle has no assertion: {name}"
    return ""


def check_scenario_matrix() -> Result:
    path = TESTS / "integration" / "test_m2_scenarios.py"
    if not path.exists():
        return fail("scenario matrix tests missing")
    tree = _ast(path)
    scenarios = _module_dict(tree, "SCENARIOS")
    if len(scenarios) < 6:
        return fail(f"scenario matrix too small: {len(scenarios)}")
    functions = {
        node.name: ast.unparse(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    missing: list[str] = []
    for key, oracle in scenarios.items():
        name = f"test_scenario_{key}"
        body = functions.get(name)
        if body is None:
            missing.append(f"{key}: no {name}")
            continue
        if str(oracle) not in body:
            missing.append(f"{key}: oracle {oracle!r} not asserted")
        if "assert " not in body:
            missing.append(f"{key}: no assert")
    return fail("; ".join(missing)) if missing else ok(f"scenarios={len(scenarios)}")


def check_async_safety() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        text = _text(path)
        if "time.sleep(" in text:
            hits.append(f"{path}: blocking sleep")
        if "asyncio.ensure_future" in text:
            hits.append(f"{path}: ensure_future")
        for line in text.splitlines():
            if "asyncio.create_task(" in line and "=" not in line:
                hits.append(f"{path}: unawaited task")
    job = _text(SRC / "application" / "job.py")
    if "_running[job.job_id] = asyncio.create_task(" not in job:
        hits.append("job runner is not strongly referenced")
    if "except asyncio.CancelledError" not in job or "raise" not in job:
        hits.append("job does not re-raise CancelledError")
    return fail("\n".join(hits)) if hits else ok("tasks referenced; cancellation re-raised")


def _ast_calls(node: ast.AST) -> set[str]:
    """Names of every direct call inside a node (``obj.method()`` -> ``method``)."""
    names: set[str] = set()
    for item in ast.walk(node):
        if not isinstance(item, ast.Call):
            continue
        func = item.func
        if isinstance(func, ast.Attribute):
            names.add(func.attr)
        elif isinstance(func, ast.Name):
            names.add(func.id)
    return names


def _ast_attrs(node: ast.AST) -> set[str]:
    """Attribute names read/written inside a node (``self._closed`` -> ``_closed``)."""
    return {item.attr for item in ast.walk(node) if isinstance(item, ast.Attribute)}


def _ast_functions(tree: ast.AST) -> dict[str, ast.AST]:
    return {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def _sse_producer_problems() -> list[str]:
    """ADR 0068: the CDP SSE producer, the bounded join and promote-on-evidence.

    Narrow on purpose (A22): the CDP domain and its four events, listener removal,
    the 64-offer/10 s bounds, URL normalization, the named reasons and the one
    promote owner. Behaviour is proven by the locked T-951…T-974 tests.
    """
    cdp = SRC / "adapters" / "playwright" / "cdp_events.py"
    correlator = SRC / "adapters" / "playwright" / "sse_correlator.py"
    join = SRC / "adapters" / "playwright" / "sse_join.py"
    offers = SRC / "adapters" / "playwright" / "sse_offers.py"
    frames = SRC / "adapters" / "playwright" / "sse_frames.py"
    bridge = SRC / "adapters" / "playwright" / "sse_capture.py"
    problems: list[str] = []
    for path in (cdp, correlator, join, offers, frames, bridge):
        if not path.exists():
            problems.append(f"missing {path.name}")
    if problems:
        return problems
    cdp_text = _text(cdp)
    for token in (
        "Network.enable",
        "Network.eventSourceMessageReceived",
        "Network.responseReceived",
        "Network.loadingFinished",
        "Network.loadingFailed",
        'EVENT_CLOSE = "close"',
    ):
        if token not in cdp_text:
            problems.append(f"cdp_events does not name {token}")
    if "drop_listener" not in cdp_text:
        problems.append("cdp_events does not remove its CDP listeners on detach")
    if "on_detached" not in cdp_text or "on_detached" not in _text(bridge):
        problems.append("the real CDPSession close event does not reach the sink (F-003)")
    offers_text = _text(offers)
    for token in (
        "MAX_PENDING = 64",
        "LINK_TTL_MS = 10_000",
        "RECORD_WINDOW_MS = 2_000",
        "EARLY_MAX = 64",
        "def normalize_url",
        "def in_window",
        "sha256",
    ):
        if token not in offers_text:
            problems.append(f"sse_offers lacks {token}")
    join_text = _text(join)
    for token in ("def can_buffer", "def _supersede", "_pending("):
        if token not in join_text:
            problems.append(f"sse_join lacks {token}")
    if "duplicates += 1" not in join_text:
        problems.append("sse_join does not count a duplicate pre-link offer (F-005)")
    bridge_text = _text(bridge)
    for token in (
        "SSE_CAPTURE_AMBIGUOUS",
        "SSE_CAPTURE_NO_EVENT",
        "SSE_CAPTURE_DETACHED",
        "STREAM_END",
        "NETWORK_ERROR",
        "on_detached",
        "def _replay",
    ):
        if token not in bridge_text:
            problems.append(f"sse_capture lacks {token}")
    if "payload_cap_exceeded" not in _text(frames) or "uid=" not in _text(frames):
        problems.append("sse_frames does not build the capped id-bearing frame")
    if "stream_capture" not in _text(SRC / "application" / "network_ingest.py"):
        problems.append("network_ingest has no stream_capture()")
    if "def promote_capture" not in _text(SRC / "adapters" / "memory" / "streams.py"):
        problems.append("InMemoryStreamStore has no promote_capture()")
    reasons = _text(SRC / "domain" / "stream.py")
    for token in (
        "awaiting_correlation",
        "no_event_observed",
        "correlation_ambiguous",
        "capture_detached",
        "cdp_unavailable",
    ):
        if token not in reasons:
            problems.append(f"domain.stream lacks the reason {token}")
    if "record_missing" in reasons:
        problems.append("domain.stream still claims the unused record_missing reason (F-008)")
    return problems


def check_websocket_lifecycle() -> Result:
    """Browser-side WS bridge lifecycle and the routed transmit edge (ADR 0067).

    A56 server concerns (connect auth, heartbeat, backpressure) are N/A because
    PageHand only observes and writes the browser's sockets. The gate is
    AST-based: it verifies one producer per direction (forward before record),
    that the bridge installs ``route_web_socket``, resolves ``connect_to_server``
    and writes through one sink (stream_open/stream_frame/stream_close), that
    transmit goes to the server handle and loses its frame on refusal, that
    connection ids are bridge ordinals (never ``id(socket)``), and that ingest
    still rejects closed/foreign streams and caps a frame above the acceptance
    limit without classifying the cap hit as a failure.
    """
    bridge_path = SRC / "adapters" / "playwright" / "socket_bridge.py"
    wire_path = SRC / "adapters" / "playwright" / "socket_wire.py"
    sink_path = SRC / "adapters" / "playwright" / "socket_sink.py"
    ingest_tree = _ast(SRC / "application" / "network_ingest.py")
    types_tree = _ast(SRC / "domain" / "network_ingest_types.py")
    domain_ingest_tree = _ast(SRC / "domain" / "network_ingest.py")
    bridge_fns = _ast_functions(_ast(bridge_path))
    wire_fns = _ast_functions(_ast(wire_path))
    sink_fns = _ast_functions(_ast(sink_path))
    ingest_fns = _ast_functions(ingest_tree)
    type_fns = _ast_functions(types_tree)
    domain_fns = _ast_functions(domain_ingest_tree)
    problems: list[str] = []

    bridge_calls = {
        "_bind_route": {"_connect", "next_id", "open"},
        "transmit": {"transmit"},
        "close": {"close"},
        "shutdown": {"close", "drop_listener"},
        "_route_message": {"forward", "frame"},
        "_server_message": {"forward", "frame"},
    }
    # ``getattr(context, "route_web_socket")`` and ``connect_to_server`` are
    # attribute reads, not calls: assert the attribute is read in the owner.
    for name, token in (("attach", "route_web_socket"), ("_connect", "connect_to_server")):
        node = bridge_fns.get(name)
        if node is None:
            problems.append(f"socket_bridge has no {name}()")
        elif token not in ast.unparse(node):
            problems.append(f"socket_bridge.{name} does not use {token}")
    for name, required in bridge_calls.items():
        node = bridge_fns.get(name)
        if node is None:
            problems.append(f"socket_bridge has no {name}()")
            continue
        missing = sorted(required - _ast_calls(node))
        if missing:
            problems.append(f"socket_bridge.{name} does not call {missing}")
    for name in ("attach", "_handler", "_live"):
        node = bridge_fns.get(name)
        if node is not None and "_closed" not in _ast_attrs(node):
            problems.append(f"socket_bridge.{name} has no closed bridge guard")

    bridge_text = _text(bridge_path) + _text(wire_path)
    if "id(websocket)" in bridge_text or "id(route)" in bridge_text:
        problems.append("the socket edge derives a connection id from object identity")
    if '"on_close"' in bridge_text:
        problems.append(
            "on_close is registered although Playwright 1.61 raises KeyError('code') "
            "in its own close listener (ADR 0067)"
        )

    # Forward-first-then-record: the record call must follow the forward call.
    for name in ("_route_message", "_server_message"):
        node = bridge_fns.get(name)
        if node is None:
            continue
        order = [
            child.func.attr
            for child in ast.walk(node)
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
        ]
        if (
            "forward" in order
            and "frame" in order
            and order.index("forward") > order.index("frame")
        ):
            problems.append(f"socket_bridge.{name} records before it forwards")

    wire_calls = {
        "transmit": {"send", "_entry", "mark_wire_closed"},
        "close": {"close_peer", "_entry"},
        "forward": {"note_failure", "send"},
        "close_peer": {"note_failure", "close"},
    }
    for name, required in wire_calls.items():
        node = wire_fns.get(name)
        if node is None:
            problems.append(f"socket_wire has no {name}()")
            continue
        missing = sorted(required - _ast_calls(node))
        if missing:
            problems.append(f"socket_wire.{name} does not call {missing}")
    entry_fn = wire_fns.get("_entry")
    if entry_fn is None:
        problems.append("socket_wire has no _entry()")
    else:
        attrs = _ast_attrs(entry_fn)
        if "NETWORK_TRANSMIT_UNAVAILABLE" not in attrs:
            problems.append("_entry does not refuse an absent routed handle")
    closed_fn = wire_fns.get("_closed_error")
    if closed_fn is None or "NETWORK_STREAM_CLOSED" not in _ast_attrs(closed_fn):
        problems.append("the wire does not name a closed socket NETWORK_STREAM_CLOSED")

    sink_calls = {
        "open": {"stream_open"},
        "frame": {"stream_frame"},
        "close": {"stream_close"},
    }
    for name, required in sink_calls.items():
        node = sink_fns.get(name)
        if node is None:
            problems.append(f"socket_sink has no {name}()")
            continue
        missing = sorted(required - _ast_calls(node))
        if missing:
            problems.append(f"socket_sink.{name} does not call {missing}")
    note = sink_fns.get("note_error")
    if note is None:
        problems.append("socket_sink has no note_error()")
    else:
        attrs = _ast_attrs(note)
        if "LIMIT_EXCEEDED" not in attrs:
            problems.append("note_error does not classify a frame cap hit")
        if "capped" not in attrs or "failures" not in attrs:
            problems.append("note_error does not separate capped from failures")
    next_id = sink_fns.get("next_id")
    if next_id is None or ":ws" not in _text(sink_path):
        problems.append("socket_sink does not derive the bridge ordinal connection id")

    problems.extend(_sse_producer_problems())

    for name in ("stream_open", "stream_frame", "stream_close", "release"):
        if name not in ingest_fns:
            problems.append(f"network_ingest has no {name}()")
    frame_fn = ingest_fns.get("stream_frame")
    if frame_fn is None:
        problems.append("network_ingest has no stream_frame()")
    else:
        calls = _ast_calls(frame_fn)
        if "require_frame" not in calls or "require_stream" not in calls:
            problems.append("stream_frame does not validate frame metadata/lookup")
        if "require_stream_open" not in calls:
            problems.append("stream_frame does not reject a closed stream")
        limit_fn = ingest_fns.get("_frame_limit")
        if limit_fn is None:
            problems.append("network_ingest has no _frame_limit()")
        else:
            if "min" not in _ast_calls(limit_fn):
                problems.append("_frame_limit does not clamp to the absolute cap")
            limit_attrs = _ast_attrs(limit_fn)
            for field in ("frame_payload_max", "frame_payload_cap"):
                if field not in limit_attrs:
                    problems.append(f"_frame_limit does not read {field}")
    require_fn = type_fns.get("require_frame")
    if require_fn is None:
        problems.append("network_ingest_types has no require_frame()")
    else:
        require_attrs = _ast_attrs(require_fn)
        if "LIMIT_EXCEEDED" not in require_attrs:
            problems.append("require_frame does not enforce the frame cap")
        if "size" not in require_attrs:
            problems.append("require_frame does not check the frame size")
    close_fn = ingest_fns.get("stream_close")
    if close_fn is None or "require_stream" not in _ast_calls(close_fn):
        problems.append("stream_close does not reject a foreign/unknown connection")
    stream_owner = domain_fns.get("require_stream")
    closed_owner = domain_fns.get("require_stream_open")
    if stream_owner is None or "NETWORK_STREAM_NOT_FOUND" not in _ast_attrs(stream_owner):
        problems.append("domain.network_ingest.require_stream does not name the stream error")
    if closed_owner is None or "NETWORK_STREAM_CLOSED" not in _ast_attrs(closed_owner):
        problems.append("domain.network_ingest.require_stream_open does not name the close error")

    test_names: set[str] = set()
    for path in (
        TESTS / "unit" / "test_m4_playwright_bridge.py",
        TESTS / "unit" / "test_m4_net_ingest.py",
        TESTS / "unit" / "test_m4_ws_transmit.py",
        TESTS / "unit" / "test_m4_sse_cdp.py",
        TESTS / "unit" / "test_m4_sse_join.py",
        TESTS / "unit" / "test_m4_sse_edges.py",
        TESTS / "integration" / "test_m4_sse_capture.py",
    ):
        test_names.update(_ast_functions(_ast(path)))
    for test_name in (
        "test_websocket_open_frames_close_maps_to_one_connection_in_order",
        "test_t902_tab_crash_closes_the_stream_and_send_fails_fast",
        "test_cross_session_stream_callbacks_are_rejected",
        "test_release_drops_streams_and_network_binding",
        "test_websocket_frame_above_the_payload_cap_is_rejected",
        "test_frame_at_the_cap_is_accepted_and_above_it_is_capped_not_failed",
        "test_t942_transmit_forwards_the_exact_payload_and_records_once",
        "test_t943_refused_transmit_is_named_and_records_no_frame",
        "test_t944_without_a_routed_handle_the_write_fails_closed",
        "test_t945_close_is_accepted_only_when_the_wire_accepts_it",
        "test_t946_wire_close_tombstones_once_and_a_late_send_is_refused",
        "test_t947_thousand_page_frames_forward_and_record_in_order",
        "test_t948_one_wire_frame_is_recorded_exactly_once",
        "test_t949_refused_forward_records_nothing_and_counts_one_failure",
        "test_t950_late_callbacks_after_teardown_are_dropped_not_recorded",
    ):
        if test_name not in test_names:
            problems.append(f"websocket oracle missing: {test_name}")
    for test_name in (
        "test_t951_event_frame_carries_exact_identity_payload_and_wire",
        "test_t952_events_keep_callback_order_not_timestamp_order",
        "test_t953_multiline_and_unicode_data_are_stored_byte_exact",
        "test_t954_loading_finished_closes_and_a_late_event_is_counted_not_stored",
        "test_t955_reconnect_stores_last_event_id_redelivery_on_the_new_stream",
        "test_t956_empty_sse_stream_is_available_and_reports_no_events",
        "test_t957_producer_failure_keeps_unavailable_named_and_fabricates_nothing",
        "test_t958_event_above_the_per_kind_cap_is_one_counted_metadata_row",
        "test_t959_sse_ring_eviction_is_counted_not_silent",
        "test_t960_unknown_request_id_messages_are_counted_and_store_nothing",
        "test_t971_total_frames_does_not_double_count_and_has_more_is_explicit",
        "test_promote_capture_legality_and_idempotency",
        "test_correlation_ambiguity_and_missing_record_are_named",
        "test_pending_record_times_out_open_with_no_event_observed",
        "test_detach_marks_capture_detached_and_closes_once",
        "test_real_sse_events_are_readable_and_close_on_stream_end",
        # Guardian Step 3/4 (F-002…F-005, F-011, F-013): the attribution fixes
        # are only green while their oracles exist and run.
        "test_early_event_before_the_record_offer_is_replayed_in_order",
        "test_event_that_races_the_cdp_offer_is_replayed_on_link",
        "test_cdp_session_close_event_marks_capture_detached",
        "test_stale_pending_record_never_links_a_later_connection",
        "test_duplicate_pre_link_response_offer_is_counted_once",
        "test_newer_record_supersedes_an_expired_pending_record",
        "test_candidate_outside_the_record_window_is_dropped_as_stale",
        "test_candidate_queue_holds_64_and_the_65th_overflow_is_counted",
        "test_record_queue_holds_64_and_the_65th_overflow_is_counted",
        "test_digest_ring_holds_256_and_a_257th_evicts_the_oldest_id",
        "test_closed_id_ring_holds_256_and_a_257th_is_unknown_not_late",
        "test_the_early_buffer_is_bounded_by_the_candidate_slots",
        "test_idless_repeat_is_a_new_event_and_id_bearing_repeat_is_a_duplicate",
    ):
        if test_name not in test_names:
            problems.append(f"sse capture oracle missing: {test_name}")
    if problems:
        return fail("; ".join(problems[:8]))
    return ok(
        "AST-verified route install (context.route_web_socket) + connect_to_server + "
        "forward-before-record per direction; transmit→server.send (frame kept by the "
        "service, none on refusal); close→server then page; ordinal ids; no on_close "
        "(Playwright 1.61 defect); SSE capture via CDP Network.enable + "
        "eventSourceMessageReceived with a bounded exact-URL join and promote-on-evidence; "
        "ingest rejects closed/foreign streams and clamps the ws frame cap "
        "(64 KiB default/512 KiB ceiling) while an SSE event has its own 512 KiB cap; "
        "no server WS endpoint"
    )


def check_pagination() -> Result:
    bounds = _text(SRC / "domain" / "bounds.py")
    required = (
        "collect_pages: int = 20",
        "collect_pages_max: int = 100",
        "collect_items: int = 1_000",
        "collect_items_max: int = 10_000",
        "def check_collect",
    )
    missing = [token for token in required if token not in bounds]
    if missing:
        return fail(f"pagination bounds missing: {missing}")
    collect = _text(SRC / "application" / "collect.py")
    for token in (
        "max_pages",
        "max_items",
        "dedupe_by",
        "no_next",
        "max_pages",
        "max_items",
        "stop_reason",
        "truncated",
        "self._actions.click_selector",
    ):
        if token not in collect:
            return fail(f"collect owner missing: {token}")
    tests = _text(TESTS / "integration" / "test_m2_collect.py")
    for token in ("test_t371_five_pages_dedupe_and_no_next", "stop_reason", "unique"):
        if token not in tests:
            return fail(f"pagination oracle missing: {token}")
    return ok("max pages/items + dedupe + stop reasons + action owner")


def check_upload_safety() -> Result:
    safety = _text(SRC / "domain" / "safety.py")
    required = ("def check_upload_path", "is_relative_to", "suffix", "max_bytes")
    missing = [token for token in required if token not in safety]
    if missing:
        return fail(f"upload path jail missing: {missing}")
    action = _text(SRC / "application" / "action.py") + _text(SRC / "application" / "act_exec.py")
    if "check_upload_path(" not in action:
        return fail("upload action does not call the path jail owner")
    tests = _text(TESTS / "unit" / "test_m2_fix3_safety.py")
    for token in ("outside", "extension", "max_bytes", "POLICY_BLOCKED", "LIMIT_EXCEEDED"):
        if token not in tests:
            return fail(f"upload safety oracle missing: {token}")
    return ok("upload root jail + extension/size allowlist + negative tests")


def check_ssrf() -> Result:
    safety = _text(SRC / "domain" / "safety.py")
    for token in ("def check_navigation_url", "_NAV_SCHEMES", "file"):
        if token not in safety:
            return fail(f"navigation scheme allowlist missing: {token}")
    navigation = _text(SRC / "application" / "navigation.py")
    if "check_navigation_url(" not in navigation:
        return fail("navigation supervisor does not enforce the scheme allowlist")
    route_guard = _text(SRC / "application" / "route_egress.py")
    for token in ("class RouteTargetGuard", "deny_literal", "parse_target", "_origin_denied"):
        if token not in route_guard:
            return fail(f"redirect egress guard missing: {token}")
    routes = _text(SRC / "application" / "routes.py")
    if "_check_target(" not in routes:
        return fail("RouteService.add does not check the redirect target")
    bridge = _text(SRC / "adapters" / "playwright" / "route_bridge.py")
    if "_target_check(" not in bridge:
        return fail("route bridge does not revalidate a redirect at apply time")
    tests = _text(TESTS / "unit" / "test_m2_fix3_safety.py")
    for token in ("file://", "javascript:", "https://"):
        if token not in tests:
            return fail(f"navigation allowlist oracle missing: {token}")
    redirect_tests = _text(TESTS / "unit" / "test_m4_route_egress.py")
    if "test_redirect_hostname_resolving_to_metadata_is_blocked_at_add" not in redirect_tests:
        return fail("redirect DNS SSRF oracle missing")
    return ok("nav allowlist + redirect DNS/allowlist at add and apply time")


def check_pii_inventory() -> Result:
    security = _text(ROOT / "design" / "SECURITY-M2.md")
    for token in ("PII inventory", "extracted rows", "retention", "ArtifactService.delete"):
        if token not in security:
            return fail(f"PII inventory missing: {token}")
    m3 = _text(ROOT / "design" / "SECURITY-M3.md")
    for token in (
        "Profile state inventory",
        "cookies",
        "localStorage",
        "sessionStorage",
        "IndexedDB",
    ):
        if token not in m3:
            return fail(f"M3 state PII inventory missing: {token}")
    return ok("PII inventory present for page/artifact/secret/state classes")


def check_retention() -> Result:
    config = _text(ROOT / "src" / "pagehand" / "config.py")
    if "artifact_retention_ms" not in config:
        return fail("artifact retention config missing")
    if "PAGEHAND_ARTIFACT_RETENTION_MS" not in config:
        return fail("artifact retention env override missing")
    store = _text(SRC / "adapters" / "fs" / "artifacts.py")
    for token in ("def purge", "def delete", "unlink"):
        if token not in store:
            return fail(f"artifact retention owner missing: {token}")
    architecture = _checker_config().get("architecture")
    raw = architecture.get("composition_root_scope") if isinstance(architecture, dict) else None
    scopes = raw if isinstance(raw, list) and raw else ["src/pagehand/composition.py"]
    lifecycle = "\n".join(
        _text(ROOT / str(scope)) for scope in scopes if (ROOT / str(scope)).is_file()
    )
    if "artifacts.purge(" not in lifecycle:
        return fail("artifact purge is not called by the composition lifecycle")
    if "network_retention.purge(" not in lifecycle:
        return fail("network retention purge is not called by the composition lifecycle")
    for token in ("network_exports", "network_bodies"):
        if token not in store:
            return fail(f"artifact purge is top-level only (missing {token})")
    network = _text(SRC / "application" / "network_retention.py")
    for token in ("def purge", "def delete_session", "def delete_export", "purge_disk"):
        if token not in network:
            return fail(f"network retention owner missing: {token}")
    recorder = _text(SRC / "adapters" / "memory" / "network.py")
    for token in ("def purge_disk", "def clear_disk", "def body_refs"):
        if token not in recorder:
            return fail(f"durable network retention missing: {token}")
    net_tests = _text(TESTS / "unit" / "test_m4_net_retention.py")
    for token in ("retention_days", "body_bytes_max", "disk_truncated", "delete_session"):
        if token not in net_tests:
            return fail(f"network retention oracle missing: {token}")
    purged = _purge_probe()
    if purged is not None:
        return purged
    state_tests = _text(TESTS / "integration" / "test_m3_state_sqlite.py")
    for token in ("vault.delete", "profile_state"):
        if token not in state_tests:
            return fail(f"state deletion oracle missing: {token}")
    return ok("retention window + explicit delete + behavioral purge probe")


def _purge_probe() -> Result | None:
    """Behavior, not SQL tokens: a purged profile has no rows anywhere."""
    from pagehand.adapters.sqlite.profiles import SqliteProfileStore

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "retention.db"
        store = SqliteProfileStore(path, now_ms=1)
        profile = store.ensure(profile_id="p_ret", name="retention", now_ms=1)
        store.save_key(
            profile_id=profile.profile_id,
            key_id="k",
            wrapped=b"w",
            alg="AES-256-GCM",
            now_ms=1,
        )
        store.connection.execute(
            "INSERT INTO profile_state(profile_id, version, nonce, ciphertext, aad, updated_ms)"
            " VALUES (?,?,?,?,?,?)",
            (profile.profile_id, 1, b"n", b"c", "a", 1),
        )
        store.connection.commit()
        if not store.purge(profile.profile_id):
            store.close()
            return fail("profile purge reported no deleted row")
        rows = {
            table: int(
                store.connection.execute(
                    f"SELECT COUNT(*) AS n FROM {table} WHERE profile_id=?",
                    (profile.profile_id,),
                ).fetchone()["n"]
            )
            for table in ("profiles", "profile_keys", "profile_state", "session_manifests")
        }
        store.close()
    if any(rows.values()):
        return fail(f"deleted profile left rows: {rows}")
    return None


def check_injection_fuzz() -> Result:
    hits: list[str] = []
    for path in _py(SRC):
        if re.search(r"evaluate\(\s*f[\"']", _text(path)):
            hits.append(f"{path}: interpolated evaluate script")
    if hits:
        return fail("; ".join(hits))
    executor = _text(SRC / "application" / "plan_exec.py")
    if "page.fill(" not in executor or "step.value" not in executor:
        return fail("fill value is not passed as a distinct data argument")
    tests = _all_tests()
    if "test_planner_keeps_values_verbatim" not in tests:
        return fail("injection fuzz values untested")
    if "test_injection_payload_is_filled_as_data" not in tests:
        return fail("end-to-end payload test missing")
    return ok("values flow as data; fuzz matrix present")


# ---------------------------------------------------------------------------
# Registry — 139 gates
# ---------------------------------------------------------------------------


def build_registry() -> None:
    # FOCUS 31
    add("stack-detect", "PREFLIGHT", "FOCUS", "stack")
    add("config-valid", "PREFLIGHT", "FOCUS", "config")
    add("ci-parity", "PREFLIGHT", "FOCUS", "ci")
    add("lint", "STATIC", "FOCUS", "lint")
    add("typecheck", "STATIC", "FOCUS", "typecheck")
    add("format-check", "STATIC", "FOCUS", "format")
    add("import-graph-gate", "ARCH", "FOCUS", "import_graph")
    add("port-surface-gate", "ARCH", "FOCUS", "port_surface")
    add("package-cohesion-gate", "ARCH", "FOCUS", "package")
    add("test-taxonomy-gate", "TESTS", "FOCUS", "taxonomy")
    add("intent-lock-gate", "TESTS", "FOCUS", "intent")
    add("tdd-lock-gate", "TESTS", "FOCUS", "tdd")
    add("test-quality-gate", "TESTS", "FOCUS", "test_quality")
    add("regression-lock", "TESTS", "FOCUS", "regression")
    add("pytest-unit", "TESTS", "FOCUS", "pytest_unit")
    add("gitleaks-history", "SECURITY", "FOCUS", "skip", "N/A(no gitleaks binary, sunset M8)")
    add("no-secrets", "SECURITY", "FOCUS", "no_secrets")
    add("dependency-audit", "SECURITY", "FOCUS", "dependency_audit")
    add("no-debug-bypass", "SECURITY", "FOCUS", "no_debug")
    add("zta-matrix-gate", "SECURITY", "FOCUS", "skip", "N/A(no HTTP/auth surface)")
    add("trust-pipeline-gate", "SECURITY", "FOCUS", "trust_pipeline")
    add("idor-ownership-gate", "SECURITY", "FOCUS", "skip", "N/A(no multi-tenant)")
    add("mass-assign-gate", "SECURITY", "FOCUS", "mass_assign")
    add("path-escape-gate", "SECURITY", "FOCUS", "path_escape")
    add("coverage-critical-100", "COVERAGE", "FOCUS", "coverage_critical")
    add("coverage-diff-100", "COVERAGE", "FOCUS", "skip", "N/A(no git diff baseline)")
    add("migration-path-only", "DATA", "FOCUS", "migration_path")
    add("param-bounds-gate", "HARDENING", "FOCUS", "param_bounds")
    add("atomicity-gate", "HARDENING", "FOCUS", "atomicity")
    add("standards-map-gate", "TRACE", "FOCUS", "standards_map")
    add("evidence-block", "OUTPUT", "FOCUS", "evidence")

    # CORE non-FOCUS 40
    add("dead-code-gate", "STATIC", "CORE", "dead_code")
    add("file-size-guard", "STATIC", "CORE", "file_size")
    add("cyclomatic-gate", "STATIC", "CORE", "cyclomatic")
    add("import-boundaries", "ARCH", "CORE", "import_boundaries")
    add("deterministic-runtime", "ARCH", "CORE", "deterministic")
    add("anti-null-gate", "ARCH", "CORE", "anti_null")
    add("anemic-mutation-gate", "ARCH", "CORE", "anemic")
    add("di-purity", "ARCH", "CORE", "di_purity")
    add("composition-root-gate", "ARCH", "CORE", "composition_root")
    add("no-string-sql", "ARCH", "CORE", "no_string_sql")
    add("no-ddl-in-app", "ARCH", "CORE", "no_ddl")
    add("static-security", "SECURITY", "CORE", "static_security")
    add("pii-log-scan", "SECURITY", "CORE", "pii_log")
    add("session-token-gate", "SECURITY", "CORE", "session_token")
    add("ci-harden-gate", "SECURITY", "CORE", "ci_harden")
    add("security-headers-gate", "SECURITY", "CORE", "skip", "N/A(stdio MCP, no HTTP)")
    add("cors-csrf-gate", "SECURITY", "CORE", "skip", "N/A(no browser-facing service)")
    add("live-surface-gate", "TESTS", "CORE", "live_surface")
    add("no-swallow-gate", "TESTS", "CORE", "no_swallow")
    add("checker-integrity-gate", "TESTS", "CORE", "checker_integrity")
    add("ignored-test-gate", "TESTS", "CORE", "ignored_test")
    add("err-variant-gate", "TESTS", "CORE", "err_variant")
    add("pytest-integration", "TESTS", "CORE", "pytest_integration")
    add("pytest-contract", "TESTS", "CORE", "pytest_contract")
    add("test-matrix-gate", "TESTS", "CORE", "test_matrix")
    add("boundary-value-gate", "TESTS", "CORE", "boundary")
    add("negative-path-gate", "TESTS", "CORE", "negative")
    add("route-matrix-gate", "TESTS", "CORE", "skip", "N/A(no HTTP routes)")
    add("fsm-transition-gate", "TESTS", "CORE", "fsm")
    add("coverage-rest-90", "COVERAGE", "CORE", "coverage_rest")
    add("coverage-ratchet", "COVERAGE", "CORE", "coverage_ratchet")
    add("no-pragma-no-cover", "COVERAGE", "CORE", "no_pragma")
    add("schema-drift", "DATA", "CORE", "schema_drift")
    add("api-contract-drift", "DATA", "CORE", "api_contract")
    add("snapshot-contract", "DATA", "CORE", "snapshot_contract")
    add("docker-security", "INFRA/OPS", "CORE", "skip", "N/A(no Docker)")
    add("compose-security", "INFRA/OPS", "CORE", "skip", "N/A(no compose)")
    add("prod-config", "INFRA/OPS", "CORE", "skip", "N/A(no prod config)")
    add("health-gate", "INFRA/OPS", "CORE", "health")
    add("prod-guard-gate", "HARDENING", "CORE", "prod_guard")

    # EXTENDED 68
    add("immutability-gate", "ARCHITECTURE", "EXTENDED", "immutability")
    add("context-leak-gate", "ARCHITECTURE", "EXTENDED", "context_leak")
    add("idempotency-matrix-gate", "ARCHITECTURE", "EXTENDED", "idempotency_matrix")
    add("error-context-gate", "ARCHITECTURE", "EXTENDED", "error_context")
    add("no-transport-in-domain", "ARCHITECTURE", "EXTENDED", "no_transport")
    add("di-graph-gate", "ARCHITECTURE", "EXTENDED", "di_graph")
    add("port-test-double-gate", "ARCHITECTURE", "EXTENDED", "port_double")
    add("dto-boundary-gate", "ARCHITECTURE", "EXTENDED", "dto_boundary")
    add("inbound-port-gate", "ARCHITECTURE", "EXTENDED", "skip", "N/A(one inbound MCP)")
    add("plugin-boundary-gate", "ARCHITECTURE", "EXTENDED", "skip", "N/A(no plugins)")
    add("event-contract-gate", "ARCHITECTURE", "EXTENDED", "event_contract")
    add("handler-purity-gate", "ARCHITECTURE", "EXTENDED", "handler_purity")
    add("anti-fork-gate", "ARCHITECTURE", "EXTENDED", "anti_fork")
    add("behavior-ssot-gate", "ARCHITECTURE", "EXTENDED", "behavior_ssot")
    add("sbom", "SECURITY", "EXTENDED", "sbom")
    add("injection-fuzz", "SECURITY", "EXTENDED", "injection_fuzz")
    add("ssrf-gate", "SECURITY", "EXTENDED", "ssrf")
    add("channel-secret-gate", "SECURITY", "EXTENDED", "channel_secret")
    add("iac-scan-gate", "SECURITY", "EXTENDED", "skip", "N/A(no IaC)")
    add("e2e-ui", "TESTS", "EXTENDED", "skip", "N/A(no UI)")
    add("flaky-detector", "TESTS", "EXTENDED", "flaky")
    add("exclude-honesty-gate", "TESTS", "EXTENDED", "exclude_honesty")
    add("ffi-safety-gate", "TESTS", "EXTENDED", "ffi_safety")
    add("blast-radius-gate", "TESTS", "EXTENDED", "skip", "N/A(no git baseline)")
    add("pytest-property", "TESTS", "EXTENDED", "pytest_property")
    add("e2e-only-anti-pattern", "TESTS", "EXTENDED", "e2e_only")
    add("scenario-matrix-gate", "TESTS", "EXTENDED", "scenario_matrix")
    add("concurrency-gate", "TESTS", "EXTENDED", "concurrency")
    add("crash-recovery-gate", "TESTS", "EXTENDED", "crash_recovery")
    add("ttl-gate", "TESTS", "EXTENDED", "ttl")
    add("secret-validation-gate", "TESTS", "EXTENDED", "secret_validation")
    add("crypto-params-gate", "TESTS", "EXTENDED", "crypto_params")
    add("perf-budget-gate", "PERFORMANCE", "EXTENDED", "perf_budget")
    add("query-hygiene-gate", "PERFORMANCE", "EXTENDED", "skip", "N/A(no SQL)")
    add("pagination-gate", "PERFORMANCE", "EXTENDED", "pagination")
    add("cache-policy-gate", "PERFORMANCE", "EXTENDED", "cache_policy")
    add("resource-bounds-gate", "PERFORMANCE", "EXTENDED", "resource_bounds")
    add("tx-isolation-gate", "DATA", "EXTENDED", "tx_isolation")
    add("lock-order-gate", "DATA", "EXTENDED", "skip", "N/A(no DB)")
    add("backfill-gate", "DATA", "EXTENDED", "skip", "N/A(no DB)")
    add("api-hygiene-gate", "API", "EXTENDED", "api_hygiene")
    add("rate-limit-gate", "API", "EXTENDED", "rate_limit")
    add(
        "metrics-cardinality-gate",
        "OBSERVABILITY",
        "EXTENDED",
        "skip",
        "N/A(no metrics surface, sunset M5)",
    )
    add("log-sampling-gate", "OBSERVABILITY", "EXTENDED", "skip", "N/A(no log sink, sunset M5)")
    add("retry-policy-gate", "RESILIENCE", "EXTENDED", "retry")
    add("breaker-config-gate", "RESILIENCE", "EXTENDED", "skip", "N/A(no breaker)")
    add("error-budget-gate", "RESILIENCE", "EXTENDED", "skip", "N/A(no SLO)")
    add("async-safety-gate", "CONCURRENCY", "EXTENDED", "async_safety")
    add("webhook-signature-gate", "BACKEND INTAKE", "EXTENDED", "skip", "N/A(no webhooks)")
    add("upload-safety-gate", "BACKEND INTAKE", "EXTENDED", "upload_safety")
    add("notification-safety-gate", "BACKEND INTAKE", "EXTENDED", "skip", "N/A(no notifications)")
    add("pii-inventory-gate", "BACKEND INTAKE", "EXTENDED", "pii_inventory")
    add("retention-gate", "BACKEND INTAKE", "EXTENDED", "retention")
    add("load-test-gate", "BACKEND INTAKE", "EXTENDED", "skip", "N/A(no load harness, sunset M8)")
    add("graphql-hygiene-gate", "PLATFORM", "EXTENDED", "skip", "N/A(no GraphQL)")
    add("websocket-lifecycle-gate", "PLATFORM", "EXTENDED", "websocket_lifecycle")
    add("search-hygiene-gate", "PLATFORM", "EXTENDED", "skip", "N/A(no search)")
    add("i18n-gate", "PLATFORM", "EXTENDED", "skip", "N/A(no i18n)")
    add("pci-gate", "PLATFORM", "EXTENDED", "skip", "N/A(no payment)")
    add("tls-min-version", "INFRA", "EXTENDED", "skip", "N/A(no TLS server)")
    add("clang-tidy/cppcheck/clippy-deny", "SAFETY", "EXTENDED", "skip", "N/A(no native)")
    add("cert-forbidden-gate", "SAFETY", "EXTENDED", "skip", "N/A(no certificate surface)")
    add("dep-isolation-gate", "HARDENING", "EXTENDED", "dep_isolation")
    add("spec-parity-gate", "HARDENING", "EXTENDED", "spec_parity")
    add("reasoning-gate", "DEPTH", "EXTENDED", "reasoning")
    add("adversarial-gate", "DEPTH", "EXTENDED", "adversarial")
    add("decision-log-gate", "DEPTH", "EXTENDED", "decision_log")
    add("mutation-critical", "OUTPUT", "EXTENDED", "skip", "N/A(no mutation tool, sunset M8)")


CHECKS: dict[str, Callable[[], Result]] = {
    "stack": check_stack,
    "config": check_config,
    "ci": check_ci,
    "lint": check_lint,
    "typecheck": check_typecheck,
    "format": check_format,
    "import_graph": check_import_graph,
    "port_surface": check_port_surface,
    "package": check_package,
    "taxonomy": check_taxonomy,
    "intent": check_intent,
    "tdd": check_tdd,
    "test_quality": check_test_quality,
    "regression": check_regression,
    "pytest_unit": check_pytest_unit,
    "no_secrets": check_no_secrets,
    "dependency_audit": check_dependency_audit,
    "no_debug": check_no_debug,
    "param_bounds": check_param_bounds,
    "evidence": check_evidence,
    "coverage_critical": check_coverage_critical,
    "coverage_rest": check_coverage_rest,
    "coverage_ratchet": check_coverage_ratchet,
    "dead_code": check_dead_code,
    "file_size": check_file_size,
    "cyclomatic": check_cyclomatic,
    "import_boundaries": check_import_boundaries,
    "deterministic": check_deterministic,
    "anti_null": check_anti_null,
    "anemic": check_anemic,
    "di_purity": check_di_purity,
    "composition_root": check_composition_root,
    "no_string_sql": check_no_string_sql,
    "no_ddl": check_no_ddl,
    "migration_path": check_migration_path,
    "schema_drift": check_schema_drift,
    "crypto_params": check_crypto_params,
    "static_security": check_static_security,
    "pii_log": check_pii_log,
    "ci_harden": check_ci_harden,
    "trust_pipeline": check_trust_pipeline,
    "session_token": check_session_token,
    "live_surface": check_live_surface,
    "no_swallow": check_no_swallow,
    "checker_integrity": check_checker_integrity,
    "ignored_test": check_ignored_test,
    "err_variant": check_err_variant,
    "pytest_integration": check_pytest_integration,
    "pytest_contract": check_pytest_contract,
    "pytest_property": check_pytest_property,
    "test_matrix": check_test_matrix,
    "boundary": check_boundary,
    "negative": check_negative,
    "fsm": check_fsm,
    "tx_isolation": check_tx_isolation,
    "no_pragma": check_no_pragma,
    "api_contract": check_api_contract,
    "snapshot_contract": check_snapshot_contract,
    "health": check_health,
    "prod_guard": check_prod_guard,
    "immutability": check_immutability,
    "context_leak": check_context_leak,
    "error_context": check_error_context,
    "no_transport": check_no_transport,
    "di_graph": check_di_graph,
    "port_double": check_port_double,
    "dto_boundary": check_dto_boundary,
    "handler_purity": check_handler_purity,
    "event_contract": check_event_contract,
    "anti_fork": check_anti_fork,
    "behavior_ssot": check_behavior_ssot,
    "sbom": check_sbom,
    "channel_secret": check_channel_secret,
    "flaky": check_flaky,
    "exclude_honesty": check_exclude_honesty,
    "e2e_only": check_e2e_only,
    "ttl": check_ttl,
    "concurrency": check_concurrency,
    "crash_recovery": check_crash_recovery,
    "scenario_matrix": check_scenario_matrix,
    "secret_validation": check_secret_validation,
    "pagination": check_pagination,
    "perf_budget": check_perf_budget,
    "resource_bounds": check_resource_bounds,
    "cache_policy": check_cache_policy,
    "retry": check_retry,
    "rate_limit": check_rate_limit,
    "async_safety": check_async_safety,
    "websocket_lifecycle": check_websocket_lifecycle,
    "dep_isolation": check_dep_isolation,
    "api_hygiene": check_api_hygiene,
    "spec_parity": check_spec_parity,
    "reasoning": check_reasoning,
    "adversarial": check_adversarial,
    "decision_log": check_decision_log,
    "standards_map": check_standards_map,
    "mass_assign": check_mass_assign,
    "path_escape": check_path_escape,
    "ffi_safety": check_ffi_safety,
    "pii_inventory": check_pii_inventory,
    "retention": check_retention,
    "upload_safety": check_upload_safety,
    "ssrf": check_ssrf,
    "atomicity": check_atomicity,
    "idempotency_matrix": check_idempotency_matrix,
    "injection_fuzz": check_injection_fuzz,
}


def _imports(path: Path) -> list[str]:
    tree = _ast(path)
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def _safe_stdout() -> None:
    """Evidence contains non-ASCII (arrows); never crash on a cp1251 console."""
    stream = sys.stdout
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    _safe_stdout()
    build_registry()
    ids = [gate.id for gate in GATES]
    if len(ids) != 139:
        print(f"registry error: expected 139 gates, got {len(ids)}")
        return 2
    if len(set(ids)) != len(ids):
        print("registry error: duplicate gate id")
        return 2

    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--only")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--evidence", action="store_true")
    parser.add_argument("--diff", action="store_true")
    parser.add_argument("--report")
    args = parser.parse_args()

    if args.evidence:
        print(EVIDENCE.read_text(encoding="utf-8"))
        return 0

    if args.diff and not (ROOT / ".git").exists():
        print("diff: no git baseline in this workspace; running FULL (coverage-diff=N/A)")

    if args.list:
        for gate in GATES:
            mode = "ACTIVE" if gate.check != "skip" else f"SKIP({gate.reason})"
            print(f"{gate.tier:<8} {gate.id:<34} {mode}")
        return 0

    selected = GATES
    if args.only:
        selected = [gate for gate in GATES if gate.id == args.only]
        if not selected:
            print(f"unknown gate: {args.only}")
            return 2
    # Trace/output gates observe the whole run, so they execute last even
    # though the registry keeps their canonical FOCUS positions (139 intact).
    order = {"standards-map-gate": 1, "evidence-block": 2}
    selected = sorted(selected, key=lambda gate: order.get(gate.id, 0))

    report: list[dict[str, object]] = []
    failures = 0
    pending = 0
    RESULTS.clear()
    for gate in selected:
        if gate.check == "skip":
            report.append(
                {"id": gate.id, "tier": gate.tier, "status": "SKIP", "detail": gate.reason}
            )
            RESULTS[gate.id] = "SKIP"
            pending += 1
            continue
        runner = CHECKS.get(gate.check)
        if runner is None:
            report.append(
                {"id": gate.id, "tier": gate.tier, "status": "FAIL", "detail": "no runner"}
            )
            RESULTS[gate.id] = "FAIL"
            failures += 1
            continue
        try:
            result = runner()
        except Exception as exc:  # checker failure, not product failure
            result = fail(f"checker crashed: {type(exc).__name__}: {exc}")
        report.append(
            {"id": gate.id, "tier": gate.tier, "status": result.status, "detail": result.detail}
        )
        RESULTS[gate.id] = result.status
        if result.status == "FAIL":
            failures += 1

    passes = sum(1 for item in report if item["status"] == "PASS")
    skips = sum(1 for item in report if item["status"] == "SKIP")
    failed = [item for item in report if item["status"] == "FAIL"]
    tiers: dict[str, dict[str, int]] = {}
    for item in report:
        tier = str(item["tier"])
        bucket = tiers.setdefault(tier, {"pass": 0, "fail": 0, "skip": 0})
        key = str(item["status"]).lower()
        bucket[key] = bucket.get(key, 0) + 1
    if args.json:
        print(
            json.dumps(
                {
                    "summary": {
                        "pass": passes,
                        "fail": failures,
                        "skip": skips,
                        "total": len(report),
                    },
                    "tiers": tiers,
                    "gates": report,
                },
                indent=2,
            )
        )
    else:
        for item in report:
            print(
                f"{item['status']:<5} {item['tier']:<8} {item['id']:<34} {str(item['detail'])[:160]}"
            )
        print(f"SUMMARY pass={passes} fail={failures} skip={skips} total={len(report)}")
        for tier, counts in tiers.items():
            label = "CORE-40" if tier == "CORE" else tier
            print(
                f"  {label}: pass={counts.get('pass', 0)} "
                f"fail={counts.get('fail', 0)} skip={counts.get('skip', 0)}"
            )

    if args.report:
        target = Path(args.report)
        target.mkdir(parents=True, exist_ok=True)
        payload = {
            "summary": {"pass": passes, "fail": failures, "skip": skips},
            "tiers": tiers,
            "gates": report,
        }
        (target / "prime-check.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        lines = [
            f"{item['status']:<5} {item['tier']:<8} {item['id']:<34} {str(item['detail'])[:160]}"
            for item in report
        ]
        lines.append(f"SUMMARY pass={passes} fail={failures} skip={skips} total={len(report)}")
        (target / "prime-check.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    if not args.only and not args.list:
        _publish_full_summary(report=report, passes=passes, skips=skips, failed=failed)

    if failures:
        return 1
    if args.strict:
        non_na = [
            item
            for item in report
            if item["status"] == "SKIP" and not str(item["detail"]).startswith(("N/A", "ADR"))
        ]
        if non_na:
            print(f"STRICT: {len(non_na)} non-N/A skips remain")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

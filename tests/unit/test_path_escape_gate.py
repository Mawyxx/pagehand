"""Path-escape gate mutation tests — the AST detector must fail on real defects.

The gate is a deterministic AST scan (A22), not a token search: a bypass writer
that mentions ``SecureFile`` in a docstring/comment but never calls
``harden``/``verify`` is still red, and every mode/ACL mutation outside the one
owner is red regardless of the module's name.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts import prime_check as pc

OWNER = "src/pagehand/adapters/fs/secure_file.py"


def _hit_text(hits: list[str]) -> str:
    return "\n".join(hits)


# --------------------------------------------------------------- mode mutations
@pytest.mark.parametrize(
    "body",
    [
        "os.chmod(path, 0o600)",
        "os.fchmod(descriptor, 0o600)",
        "os.lchmod(path, 0o600)",
        "shutil.copymode(source, target)",
        "os.umask(0o077)",
        "advapi.SetNamedSecurityInfoW(path)",
        "subprocess.run(['icacls', str(path), '/inheritance:r'])",
    ],
)
def test_every_mode_or_acl_mutation_outside_the_owner_fails(body: str) -> None:
    hits = pc.mode_mutation_hits(
        {"src/pagehand/adapters/fs/rogue.py": f"def f(path):\n    {body}\n"}
    )
    assert hits, body
    assert hits[0].startswith("src/pagehand/adapters/fs/rogue.py:2")


def test_mode_mutations_in_the_owner_are_exempt() -> None:
    sources = {OWNER: "def f(path):\n    os.chmod(path, 0o600)\n"}
    assert pc.mode_mutation_hits(sources) == []


def test_icacls_in_prose_is_not_a_mutation() -> None:
    sources = {"src/pagehand/domain/note.py": 'COMMENT = "we never call icacls"\n'}
    assert pc.mode_mutation_hits(sources) == []


# ------------------------------------------------------------------- fs writers
@pytest.mark.parametrize(
    "body",
    [
        "path.write_text('x')",
        "path.write_bytes(b'x')",
        "tempfile.NamedTemporaryFile(dir=root)",
        "tempfile.mkstemp(dir=root)",
        "os.open(path, os.O_CREAT)",
        "path.open('w')",
        "builtins.open(path, 'ab')",
        "open(path, 'r+')",
        "open(path, 'r+b')",
        "open(path, mode='a+')",
        "root.mkdir(parents=True, exist_ok=True)",
        "path.touch()",
    ],
)
def test_every_creator_without_a_harden_call_fails(body: str) -> None:
    hits = pc.fs_writer_hits(
        {"src/pagehand/adapters/fs/rogue.py": f"def f(path, root):\n    {body}\n"}
    )
    assert hits, body
    assert "rogue.py" in hits[0]


def test_non_literal_open_mode_is_a_finding() -> None:
    """F-007: a mode the gate cannot read is not assumed to be read-only."""
    hits = pc.fs_writer_hits({"src/pagehand/x.py": "def f(path, mode):\n    open(path, mode)\n"})
    assert hits, "non-literal open mode must be a finding"
    assert "non-literal" in hits[0]


def test_creator_guarded_by_a_sibling_module_token_fails() -> None:
    """F-007: a harden call elsewhere in the module is not proof for this creator."""
    text = (
        "def guarded(path, secure):\n"
        "    path.write_bytes(b'x')\n"
        "    secure.harden(path, kind)\n"
        "def leak(path):\n"
        "    path.write_text('secret')\n"
    )
    hits = pc.fs_writer_hits({"src/pagehand/adapters/fs/split.py": text})
    assert hits and "leak" in hits[0]


def test_creator_guarded_by_its_in_module_caller_is_green() -> None:
    text = (
        "def _leaf(path):\n"
        "    return path.write_text('x')\n"
        "def append(path, secure):\n"
        "    secure.harden(path, kind)\n"
        "    _leaf(path)\n"
    )
    assert pc.fs_writer_hits({"src/pagehand/adapters/fs/ok.py": text}) == []


def test_creator_with_a_real_harden_call_is_green() -> None:
    text = (
        "def f(path, secure):\n"
        "    path.write_bytes(b'x')\n"
        "    secure.harden(path, kind)\n"
        "    secure.verify(path)\n"
    )
    assert pc.fs_writer_hits({"src/pagehand/adapters/fs/ok.py": text}) == []


def test_token_or_comment_mention_is_not_enough() -> None:
    text = (
        '"""SecureFile.harden and verify are mentioned here only as prose."""\n'
        "def f(path):\n"
        "    # secure.harden(path) / secure.verify(path) live in a comment\n"
        "    path.write_text('leak')\n"
        "    token = 'SecureFile'\n"
    )
    hits = pc.fs_writer_hits({"src/pagehand/adapters/fs/rogue.py": text})
    assert hits and "write_text" in hits[0]


def test_read_only_open_and_domain_touch_are_not_creators() -> None:
    text = (
        "def f(path, session):\n"
        "    data = path.open('rb').read()\n"
        "    text = path.read_text()\n"
        "    session.touch(1234)\n"
    )
    assert pc.fs_writer_hits({"src/pagehand/application/x.py": text}) == []


# ---------------------------------------------------------------- gate mutation
def test_the_repository_gate_is_green() -> None:
    assert pc.check_path_escape().status == "PASS"


COMMENT_ONLY_JAIL = (
    '"""The tokens target.parent != root, _NAME.fullmatch and .resolve() are prose."""\n'
    "\n"
    "\n"
    "def _target(name):\n"
    "    # return (root / name).resolve() after checking target.parent != root\n"
    "    return name\n"
)


def test_comment_only_tokens_do_not_prove_the_jail(monkeypatch: pytest.MonkeyPatch) -> None:
    """F-002: the six old substring assertions passed a comment-only adapter."""
    real = pc.check_source

    def fake(path: Path) -> str:
        return COMMENT_ONLY_JAIL if path.name == "artifacts.py" else real(path)

    monkeypatch.setattr(pc, "check_source", fake)
    result = pc.check_path_escape()
    assert result.status == "FAIL"
    assert "artifact path jail is not a real jail" in result.detail
    assert ".resolve()" in result.detail


def test_a_jail_without_the_resolved_parent_compare_fails() -> None:
    text = (
        "def _target(name):\n"
        "    root = Path(name).resolve()\n"
        "    target = (root / name).resolve()\n"
        "    return target\n"
    )
    problems = pc.jail_problems(text)
    assert any("resolved-parent" in problem for problem in problems)


def test_a_jail_that_returns_unresolved_paths_fails() -> None:
    text = (
        "def _target(name, root):\n"
        "    target = root / name\n"
        "    if target.parent != root:\n"
        "        raise ValueError('escape')\n"
        "    return target\n"
    )
    problems = pc.jail_problems(text)
    assert any("resolve()" in problem for problem in problems)


def test_returned_operand_must_be_resolved_even_when_the_root_is() -> None:
    """F-011: ``root = ...resolve()`` is not proof for an unresolved ``target``."""
    text = (
        "def _target(name, root):\n"
        "    root = root.resolve()\n"
        "    target = root / name\n"
        "    if target.parent != root:\n"
        "        raise ValueError('escape')\n"
        "    return target\n"
    )
    problems = pc.jail_problems(text)
    assert any("resolved-parent" in problem for problem in problems)


def test_a_target_resolved_at_the_comparison_site_is_green() -> None:
    text = (
        "def _leaf(name, root):\n"
        "    if _NAME.fullmatch(name) is None:\n"
        "        raise ValueError('leaf')\n"
        "    root = root.resolve()\n"
        "    candidate = root / name\n"
        "    if candidate.resolve().parent != root:\n"
        "        raise ValueError('escape')\n"
        "    return candidate\n"
    )
    assert pc.jail_problems(text) == []


def test_dropping_target_resolve_from_the_real_adapter_fails_the_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F-011 mutation: ``target = (root / name).resolve()`` → ``root / name``."""
    real = pc.check_source
    original = (pc.SRC / "adapters" / "fs" / "artifacts.py").read_text(encoding="utf-8")
    mutated = original.replace(
        "target = (root / name).resolve()",
        "target = root / name",
    )
    assert mutated != original, "the mutation target must still exist in the adapter"

    def fake(path: Path) -> str:
        return mutated if path.name == "artifacts.py" else real(path)

    monkeypatch.setattr(pc, "check_source", fake)
    result = pc.check_path_escape()
    assert result.status == "FAIL"
    assert "artifact path jail is not a real jail" in result.detail
    assert "resolved-parent" in result.detail


def test_escape_test_must_provoke_dotdot_and_assert_the_named_error() -> None:
    no_error = 'def test_x(store):\n    store.write("../x")\n'
    assert pc.escape_test_problems(no_error, "ARTIFACT_WRITE_FAILED")
    doc_only = (
        "def test_x(store):\n"
        '    """../ is mentioned in the docstring only."""\n'
        "    store.write('safe.ndjson')\n"
        "    assert exc.value.code is ErrorCode.ARTIFACT_WRITE_FAILED\n"
    )
    assert pc.escape_test_problems(doc_only, "ARTIFACT_WRITE_FAILED")
    real = (
        "def test_x(store):\n"
        "    with pytest.raises(PageHandError) as exc:\n"
        '        store.write("../x")\n'
        "    assert exc.value.code is ErrorCode.ARTIFACT_WRITE_FAILED\n"
    )
    assert pc.escape_test_problems(real, "ARTIFACT_WRITE_FAILED") == []


def test_adding_a_bypass_writer_fails_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    real = pc._src_sources()
    real["src/pagehand/adapters/fs/bypass.py"] = "def leak(path):\n    path.write_text('secret')\n"
    monkeypatch.setattr(pc, "_src_sources", lambda: real)
    result = pc.check_path_escape()
    assert result.status == "FAIL"
    assert "bypass.py" in result.detail


def test_adding_a_mode_mutation_fails_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    real = pc._src_sources()
    real["src/pagehand/application/loosen.py"] = "def f(path):\n    os.chmod(path, 0o644)\n"
    monkeypatch.setattr(pc, "_src_sources", lambda: real)
    result = pc.check_path_escape()
    assert result.status == "FAIL"
    assert "loosen.py" in result.detail


def test_gate_reads_the_repository_map_by_default() -> None:
    sources = pc._src_sources()
    assert "src/pagehand/adapters/fs/network_disk.py" in sources
    assert Path("src/pagehand/adapters/fs/secure_file.py").as_posix() in sources

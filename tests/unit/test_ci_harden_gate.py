"""CI-harden gate mutation tests — semantic YAML, not a substring search (A22).

The gate must reject an unpinned action, a write scope, a job without explicit
permissions and a secret reference in the Windows job. A green run proves the
real workflow parses and satisfies all four rules.
"""

from __future__ import annotations

import pytest
from scripts import prime_check as pc

PINNED = "actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683"


def _workflow(**overrides: object) -> dict[str, object]:
    job: dict[str, object] = {
        "runs-on": "ubuntu-latest",
        "permissions": {"contents": "read"},
        "steps": [{"uses": PINNED}, {"run": "python -m pytest -q"}],
    }
    job.update(overrides.pop("job", {}))
    workflow: dict[str, object] = {
        "permissions": {"contents": "read"},
        "jobs": {"check": job},
    }
    workflow.update(overrides)
    return workflow


def test_repository_workflow_is_green() -> None:
    assert pc.check_ci_harden().status == "PASS"


def test_valid_workflow_has_no_problems() -> None:
    assert pc.ci_harden_problems(_workflow()) == []


def test_unpinned_action_fails_the_gate() -> None:
    workflow = _workflow(
        job={"steps": [{"uses": "actions/checkout@v4"}]},
    )
    problems = pc.ci_harden_problems(workflow)
    assert any("40-hex" in problem for problem in problems)


def test_missing_sha_suffix_fails_the_gate() -> None:
    workflow = _workflow(job={"steps": [{"uses": "actions/checkout"}]})
    assert any("no ref" in problem for problem in pc.ci_harden_problems(workflow))


def test_local_action_is_allowed() -> None:
    workflow = _workflow(job={"steps": [{"uses": "./.github/actions/local"}]})
    assert pc.ci_harden_problems(workflow) == []


def test_write_scope_in_a_job_fails_the_gate() -> None:
    workflow = _workflow(job={"permissions": {"contents": "read", "packages": "write"}})
    problems = pc.ci_harden_problems(workflow)
    assert any("packages" in problem and "write" in problem for problem in problems)


def test_top_level_write_all_fails_the_gate() -> None:
    workflow = _workflow(permissions="write-all")
    assert any("least privilege" in problem for problem in pc.ci_harden_problems(workflow))


def test_job_without_explicit_permissions_fails_the_gate() -> None:
    workflow = _workflow()
    job = workflow["jobs"]["check"]
    assert isinstance(job, dict)
    job.pop("permissions")
    problems = pc.ci_harden_problems(workflow)
    assert any(problem == "job check: permissions are not declared" for problem in problems)


def test_secret_reference_in_windows_job_fails_the_gate() -> None:
    workflow = _workflow(
        permissions={"contents": "read"},
        jobs={
            "windows-secure-file": {
                "runs-on": "windows-latest",
                "permissions": {"contents": "read"},
                "steps": [
                    {"uses": PINNED},
                    {"run": "echo ${{ secrets.TOKEN }}"},
                ],
            }
        },
    )
    problems = pc.ci_harden_problems(workflow)
    assert any("secrets" in problem for problem in problems)


def test_unparseable_permissions_shape_fails_the_gate() -> None:
    workflow = _workflow(job={"permissions": ["contents"]})
    assert any("mapping" in problem for problem in pc.ci_harden_problems(workflow))


def test_repository_workflow_runs_the_same_strict_command_as_local() -> None:
    workflow = pc._ci_workflow()
    check = workflow["jobs"]["check"]  # type: ignore[index]
    runs = [step.get("run") for step in check["steps"] if "run" in step]  # type: ignore[index]
    assert "python -m scripts.prime_check --strict" in runs


@pytest.mark.parametrize("name", ["check", "windows-secure-file"])
def test_every_job_declares_read_only_permissions(name: str) -> None:
    workflow = pc._ci_workflow()
    job = workflow["jobs"][name]  # type: ignore[index]
    assert job["permissions"] == {"contents": "read"}

# ADR 0039 — gitleaks-history runs outside the CI image; explicit sunset

**Status:** accepted · **Date:** 2026-11-07 · **Sunset:** M8

## CONTEXT

`gitleaks-history` needs the `gitleaks` binary and a full git history. This
workspace has no git baseline and the CI image does not install the binary, so
the gate cannot honestly run. `no-secrets` and `channel-secret-gate` scan the
working tree, but they do not replace a history scan.

## OPTIONS

1. **Install gitleaks in CI and scan the full history now.** Rejected for this
   fix: no git history exists in the workspace; a scan of a shallow/absent
   history would be a false green.
2. **Keep the gate enabled and fail the run.** Rejected: it would block every
   change on a tool the environment cannot provide, not on a product defect.
3. **Register the step as SKIPPED with an explicit reason and sunset.**
   Chosen: the honest status is visible in `--list`, evidence `skip_reasons`
   and `prime_check.config.yaml`; it must be revisited at M8.

## CHOICE

`gitleaks-history` stays a registered gate with status `SKIPPED(ADR 0039, sunset M8)`.
`no-secrets` and `channel-secret-gate` remain green and cover the working tree.

## REASON

A green gate that never ran is worse than a visible skip (A22 no-theatre). The
reason and the sunset are machine-readable, so M8 cannot forget it.

## TRADE-OFF

A secret that exists only in git history is not detected until M8. Working-tree
and channel scans still catch new leaks.

## REVISIT-IF

- the repo gains a real git baseline with full history, or
- a release pipeline can install gitleaks, or
- M8 arrives: implement the history scan and remove the skip.

## What changed

Describe the behavior, not the file list.

## Why

What problem does this solve, and which requirement or bug does it address?

## Verification

- [ ] Locked test added or updated with an observable oracle.
- [ ] `ruff check src tests scripts`
- [ ] `ruff format --check src tests scripts`
- [ ] `mypy src scripts`
- [ ] `python -m pytest -q -o addopts=`
- [ ] `python -m scripts.prime_check --strict`
- [ ] Evidence refreshed from the measured run.

Paste the gate result or the failing output. Do not mark a box that did not run.

## Risk and rollback

What can break, who is affected, and how do we undo it? Note any migration, retention change, or new secret.

## Scope check

- [ ] No trace or video, screenshots or PDF, permissions, dialogs, source dumps, scenario recording, schema registry, eval, corporate SSO, multi-tab recovery, native console, or upload expansion.
- [ ] `full=30` is still reported as UNMET unless a scope ADR says otherwise.
- [ ] No secret, cookie, token, or private key is included.

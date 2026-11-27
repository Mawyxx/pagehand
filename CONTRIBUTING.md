# Contributing to PageHand

PageHand is a Python 3.12 project built around Playwright, the Model Context Protocol, and a strict local checker. The rules are in `Mawyxx Prime V7.0.md`. Read the parts that apply to your change before you edit code.

## Setup

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`.

## Checks

Run these before a pull request:

```bash
ruff check src tests scripts
ruff format --check src tests scripts
mypy src scripts
python -m pytest -q -o addopts=
python -m scripts.prime_check --strict
```

A red gate blocks the change. Fix the cause, then run the same gate again. Do not relax a threshold, delete a test, or edit evidence to make a run green.

## Change process

1. Describe the behavior and its observable oracle first. For a PRIME+ change, add the entry to the matching `design/TDD-LOCK-*.md` before production code.
2. Write the failing test and confirm it fails because the behavior is missing, not because of an import or syntax error.
3. Implement the smallest change that satisfies the locked behavior. Keep the layers in order: domain, application, ports, adapters, composition.
4. Record a trade-off in `docs/adr/` when there are at least two real options and the choice is not obvious.
5. Add `docs/reasoning/<date>-<task>.md` and `docs/reviews/<date>-<task>.md` for PRIME+ work.
6. Refresh `reports/evidence.md` from a measured full run. Never copy an old counter forward.

## Scope

The current product scope is the implemented browser, state, network, and download surface. Do not add trace or video, screenshots or PDF, permissions, dialogs, source dumps, scenario recording, an extraction schema registry, JavaScript eval, corporate SSO, multi-tab recovery, a native console, or upload expansion without an explicit scope decision and an ADR. `full=30` stays UNMET until that decision is recorded.

## Style

- Follow the package layout and naming already in the repository.
- Keep a file under 300 lines and a function under 40 lines unless the checker allows an exception.
- Use the existing ports for I/O. Domain code has no filesystem, Playwright, clock, or random imports.
- Raise a named error from `domain/errors.py`. Do not swallow an I/O failure or return a silent null.
- Keep agent-visible network and download values complete. Keep logs, audit, traces, and evidence free of file names, URLs, bodies, and secrets.
- Use straight quotes and plain punctuation in docs. Avoid em dashes and en dashes.

## Commits and pull requests

Use a short imperative subject. Explain the behavior and the verification in the body. A pull request should contain one capability or one fix, not a mix of unrelated refactors.

The pull request template asks for the behavior, the tests, the gates, and the risk. Fill it in. Link the ADR, reasoning note, and review when they exist.

## Secrets

Never commit a key, token, cookie, client certificate, or `.env` file. Do not paste one into a pull request, an issue, a chat, or a test fixture. If a secret leaks, stop, rotate it, and report the leak through the private channel in `SECURITY.md`.

## License

By contributing, you agree that your contribution is licensed under the MIT license in `LICENSE`.

# ADR 0036 — `regex` package with a wall-clock match timeout

## CONTEXT

The deterministic `SafeRegex` validator rejects the classic nested-quantifier family, but
residual ambiguous constructs (a bounded quantifier inside a repetition, or many ambiguous
groups concatenated) can still make a backtracking engine spend seconds on an 8000-character
cell. `re` has no match timeout, so the guard could not bound the engine itself. Guardian
measured `(a{1,3})+$` at 0.67 s and stacked `(a|a?)(a|a?)…` at 4.8 s.

## OPTIONS

1. **Reject every alternation under repetition.** Safe but rejects legitimate `(a|b)+` /
   `(cat|dog)+` patterns that users need for extraction. Rejected.
2. **Run `re` in a worker thread/process and kill it on timeout.** The engine does not release
   the GIL reliably during catastrophic backtracking and a process-per-match is excessive for
   a cell transform. Rejected.
3. **Use the installed `regex` package with a per-match `timeout` (chosen).** `regex` accepts a
   wall-clock timeout on `search`/`finditer`; the deterministic validator still rejects the
   obviously unsafe subset quickly, and every residual pattern becomes a named
   `EXTRACT_REGEX_TIMEOUT` instead of a hang.

## CHOICE

- Dependency pinned: `regex==2026.2.28` in `pyproject.toml` and `requirements-check.txt`.
- `MATCH_TIMEOUT_S = 0.05` per match; `TimeoutError` maps to `EXTRACT_REGEX_TIMEOUT` with a
  non-retryable error and `reason=timeout`.
- `(a|b)+` and `(cat|dog)+` are allowed only when every branch is a plain literal and first
  characters are pairwise disjoint; `(a|a?)+`, `(a|ab)+` and `(a{1,3})+` stay deterministic
  `SCHEMA_INVALID`.

## REASON

AX6/A42: a failure must be honest and bounded. The engine timeout is the only guard that
survives an unforeseen ambiguous pattern; the validator keeps the common case cheap and gives
a better error. The dependency is already present in the environment and pinned for supply
chain integrity (A19).

## TRADE-OFF

- One new runtime dependency and a 50 ms worst-case CPU spend per hostile cell (bounded per
  match; `find_all` also bounded by `MAX_MATCHES`).
- The validator is conservative for exotic-but-safe alternations (character classes inside a
  repeated group are rejected); users can rewrite them as separate literal branches.
- `regex` is untyped; mypy uses a module override with `ignore_missing_imports`.

## REVISIT-IF

- `re` gains a match timeout, or the adapter moves extraction transforms to a process sandbox
  with a hard kill; then the extra dependency can be dropped.

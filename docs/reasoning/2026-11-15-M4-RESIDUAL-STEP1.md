# Reasoning — 2026-11-15 · M4-RESIDUAL-STEP1

## CONTEXT
Eight writers requested privacy with an ad-hoc `chmod(0o600)` / `mkdir(0o700)`: artifacts,
network bodies, exports, the durable NDJSON mirror, profile homes, bundles, the encrypted-file
key and the Playwright profile dir. On Windows `chmod` only toggles the read-only bit, so the
tools exposed `applied_mode == 0o600` while the real DACL still granted `Users` read. A failed
chmod was silently ignored, so an agent-visible path could be unprotected with no named error.
The repo now needs native Windows ACL code, which triggers A16's FFI profile and the
`ffi-safety-gate` that was honestly skipped as N/A(no FFI).

## INTENT
One outbound `SecureFile` port, one pure policy owner, two adapters that apply and then read
back the protection, and one application publish gate. Every writer migrates to the port; a
path is returned only when `FileSecurity.verified is True`. Windows uses a protected DACL
(owner + SYSTEM + Administrators) instead of pretending `0600` exists; non-NTFS and every
unreadable/unparseable ACL fail closed with `ARTIFACT_PERMISSION_UNVERIFIED`. No change to
WS/SSE/crash/perf/critical-scope scope, no frozen TDD-LOCK entry is edited.

## RULE
A16 (FFI `SAFETY:` + fail closed), A39/K3 (one owner; no chmod copies), A34/A27 (observable
oracle: read-back facts, not a requested mode), A10 (named error, no swallow), A35/A36 (port
constructed and called), A25 (security policy at 100% line+branch), A12a/A24 (negative,
boundary, property tests). K1 forbids adapters importing application, so the pure policy lives
in `domain/secure_file.py`; `application/secure_file.py` re-exports that single owner and adds
the gate — a reference, not a copy.

## WHY
A request is not a fact. `chmod(0o600)` on NTFS proves nothing, and a silent `except OSError:
return` makes the lie invisible. The read-back is the only honest oracle, and the second,
independent application read-back closes the boundary where a path becomes agent-visible.
The Windows floor must be stated as it is: NTFS has no owner-only mode bit, so owner + LOCAL
SYSTEM + Administrators is the platform floor, not "0600 equivalence"; an administrator can
always take ownership. Pretending otherwise would be security theatre (A22).

## FIT
Both adapters can import `domain`/`ports` and neither imports `application`, so the layer law
holds. The Windows native code is one module that imports ctypes, satisfying A16's single FFI
composition point; the fake `NativeAcl` facade lets the policy branches run on every OS, and the
real DACL test runs on the Windows CI job. SQLite hardens the DB file and its WAL/SHM sidecars;
it hardens its parent directory only when it creates it, so a pre-existing shared temp directory
is not rewritten. Writers keep an optional port argument for direct construction and the
composition root passes one shared backend.

## ALT
1. Keep `chmod` and document Windows as best-effort — rejected: it is the defect.
2. Shell out to `icacls` — rejected: second parser, locale output, path in argv, no structured
   read-back (A16/CWE-78).
3. Encrypt every artifact instead — rejected for this step: does not remove key protection and
   changes the on-disk contract (different ADR).
4. Put `AclPlan`/`acl_is_private` only in `application/secure_file.py` and let the Windows
   adapter import it — rejected: the import-boundaries gate forbids adapters importing
   application. The domain owner plus application re-export keeps one definition.

## CHOICE
`ports/secure_file.py` (FileSecurity/BackendFacts/SecureFile) · `domain/secure_file.py`
(0600/0700, AclPlan allowlist, `acl_is_private`, `permission_unverified`) ·
`application/secure_file.py` (re-export + `SecureFileGuard.prove`) ·
`adapters/fs/secure_file.py` (POSIX modes, `fchmod` before replace, exact stat) ·
`adapters/win/acl_native.py` (ctypes, `SAFETY:` per native block, `LocalFree` in `finally`) ·
`adapters/win/acl_backend.py` (NTFS-only protected DACL, re-read). `ffi_profile: true` and a
real AST `ffi-safety-gate`; `path-escape-gate` now rejects `chmod` outside the owner and any
file/dir writer without a `SecureFile` dependency.

## VERIFY
- `tests/unit/test_secure_file_policy.py` — every `acl_is_private` branch (present/protected,
  inherited, deny, stranger, partial/missing grant), mode policy, error mapping, guard.
- `tests/unit/test_secure_file_posix.py` — real 0600/0700 or a named fail-closed fact; append
  preserves bytes; a no-op `fchmod` is detected and rejected on POSIX.
- `tests/unit/test_secure_file_windows_fake.py` — set/verify, inherited removal, unexpected
  allow, deny, unprotected/absent DACL, partial grant, SID lookup failure, non-NTFS, unreadable
  descriptor, ownerless file, volume probe failure.
- `tests/security/test_secure_file_real.py` — real host mechanism and a real inheritance
  negative (Windows reads the actual DACL; POSIX asserts exact bits).
- `tests/unit/test_ffi_safety.py` — missing SAFETY, `LocalFree` outside `finally`, duplicate
  composition point all fail the gate.
- Commands: `pytest` 1591 passed/10 skipped, `ruff`, `mypy`, `prime_check --only
  path-escape-gate`, `--only ffi-safety-gate`, `--only coverage-critical-100` (99 files at
  100%), `prime_check --strict` exit 0 (106 pass / 33 skipped / 139 registered).

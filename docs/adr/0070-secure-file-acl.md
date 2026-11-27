# ADR 0070 — SecureFile: verified at-rest protection (POSIX mode · Windows DACL)

## CONTEXT

Every PageHand writer used to request privacy with an ad-hoc `chmod(0o600)` /
`mkdir(0o700)` pair: artifacts, network bodies, exports, the durable NDJSON mirror,
profile homes, bundles, SQLite, the encrypted-file key and the Playwright profile
directory. On POSIX that request is the mechanism; on Windows `chmod` only toggles the
read-only bit, so the tools reported `applied_mode == 0o600` while the file's real DACL
still granted `Users`/`Authenticated Users` read access. There was no read-back: a failed
or silently ignored mode change still produced an agent-visible path. The M4 security
review asked for one owner with a proven fact, and the repo now ships native Windows ACL
code (ctypes), which also triggers A16's FFI profile.

Constraints: adapters may not import `application` (K1/import-boundaries), the FFI
composition point must be unique (A16/CWE-416), and every writer must fail closed before
returning a path whose protection is unproven.

## OPTIONS

1. **Keep `chmod` and document Windows as best-effort.** Rejected: it is the current
   defect — `0600` is not enforceable by `chmod` on NTFS, and a request is not a fact.
2. **Shell out to `icacls` on Windows.** Rejected: a subprocess is a second parser, has
   locale-dependent output, leaks the path through argv, and gives no structured
   read-back. A16/CWE-78 prefers the API.
3. **One `SecureFile` port + a pure policy owner + two adapters (chosen).** POSIX
   applies real mode bits and reads `os.stat` back; Windows writes a *protected DACL*
   (owner + `S-1-5-18` LOCAL SYSTEM + `S-1-5-32-544` Administrators, `FILE_ALL_ACCESS`,
   no inheritance) through `GetNamedSecurityInfoW`/`SetNamedSecurityInfoW` and re-reads
   every ACE. `application/secure_file.py` re-exports the one policy owner and adds the
   publish gate; `domain/secure_file.py` holds the pure rules so both adapters can call
   them without violating the layer law.
4. **Encrypt every artifact instead of private files.** Rejected for this step: it does
   not remove the need to protect the key, changes the on-disk format, and is a
   different risk decision (see ADR 0038 and SECURITY-M4 §"residual risks").

## CHOICE

- `ports/secure_file.py`: `FileSecurity {mechanism, requested, verified, mode, aces,
  reason}`, `BackendFacts`, and `SecureFile.harden/verify/facts`.
- `domain/secure_file.py`: 0600/0700 policy, `AclPlan`/`AclAce`, `acl_is_private`,
  `private_acl`, `permission_unverified` → `ARTIFACT_PERMISSION_UNVERIFIED`. No I/O.
- `application/secure_file.py`: policy re-export + `SecureFileGuard.prove`, the one
  application cut that refuses an unverified path before it reaches a tool result.
- `adapters/fs/secure_file.py`: POSIX backend (`O_CREAT|O_EXCL` 0600, `mkdir` 0700,
  `fchmod` before replace, exact `stat` read-back) and the platform selector.
- `adapters/win/acl_native.py`: the single ctypes composition point, every native block
  carries `SAFETY:`, every `LocalFree` sits in `finally`.
- `adapters/win/acl_backend.py`: injectable `NativeAcl` facade; NTFS-only; writes the
  protected DACL, then re-reads; inherited/extra/deny/partial ACEs are failures.
- Every writer depends on the port; `chmod` exists only in `adapters/fs/secure_file.py`.
  `ffi_profile: true` and `ffi-safety-gate` becomes a real AST gate (SAFETY per native
  call, `finally` for `LocalFree`/handles, one composition point).

**POSIX `0600`/`0700` and a Windows protected DACL are not "0600 equivalence".** NTFS
has no owner-only mode bit. The Windows floor is therefore stated explicitly:
owner + LOCAL SYSTEM + Administrators, and it is only accepted after a read-back proves
the DACL is protected from inheritance and names no other trustee. Administrators and
SYSTEM are the platform floor (an administrator can always take ownership); this is not
a claim that an administrator cannot read the file. A non-NTFS volume, an unavailable
ACL API, an unreadable descriptor or a SID lookup failure **fails closed** with
`ARTIFACT_PERMISSION_UNVERIFIED`, and the temp/partial leaf is removed.

## REASON

A request is not a fact. The read-back is the oracle (A34) and the single owner removes
the eight drifting `chmod` copies (A39). The Windows branch is honest about the
platform's floor instead of pretending a POSIX mode exists. The application gate adds a
second, independent proof at the exact boundary where a path becomes agent-visible.

## TRADE-OFF

- Two extra metadata operations per write (harden + verify, plus the application
  re-verify for artifacts). Measured as OS metadata cost, not payload size; acceptable
  because writes are not a hot path.
- Hardening a directory on Windows rewrites its inheritable DACL; existing children
  keep the owner/SYSTEM/Administrators floor, but unrelated pre-existing children get a
  new inherited ACE (the previous inherited groups are dropped). Writers therefore only
  harden roots they own, and SQLite hardens its parent only when it creates it.
- Windows coverage runs only on `windows-latest`; the rest of CI cannot execute the
  native branch. The fake-facade tests cover the policy branches everywhere, and the
  real DACL test runs on the Windows job.
- The pure policy lives in `domain/secure_file.py` (not only `application/...`) because
  adapters are forbidden to import application. `application/secure_file.py` re-exports
  it, so there is still one definition, not a copy.
- Administrators/SYSTEM can read the file by design; this is a floor, not
  owner-exclusive encryption.

## REVISIT-IF

- A supported non-NTFS deployment appears (FAT/exFAT/network share): decide whether to
  refuse the write (current behavior) or require an encrypted container.
- Windows CI cannot run a real DACL assertion for a release: the claim must be reduced
  to fake-facade evidence, not silently kept.
- DPAPI or EFS becomes a runtime dependency for state; then the DACL stops being the
  only Windows at-rest control and this ADR must link the successor.
- The application re-verify becomes measurable overhead or is bypassed by a new writer;
  then move the proof to one aspect at the tool-result boundary.
- A second FFI surface is required; then this ADR's single-composition-point rule must
  be re-decided, not stretched.

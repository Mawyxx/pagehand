# ADR 0069 — Recording supervisor: one OS lock, an atomic marker, a bounded tail repair

**Status:** accepted. Amends T-903 to a recovery-report/health oracle and closes the
crash-mid-record half of ADR 0061 for M4. **Scope: process-crash safety only** — power-loss
safety is not claimed.

## CONTEXT

`design/TDD-LOCK-M4.md` T-903 asked for a crash-safe durable journal. ADR 0061 deferred the
transition (`stats.recording='interrupted'` plus "an incomplete record is absent or
`failed=true`") to M5 because the M4 slice had no supervisor: the only way to produce the
value would have been a test hook, and a hook proves nothing (A22/A27). M4-RESIDUAL-STEP4
now owns that supervisor, so the value can be produced by a real killed child.

The durable mirror is one append-only NDJSON file per disk root. Three facts were missing:

1. **One writer.** Nothing stopped a second process from appending to (or truncating) a
   segment another process was still writing.
2. **A durable crash fact.** A kill left the file in an unknown state and no marker saying
   the previous run never closed.
3. **Tail honesty.** A kill between two writes can leave a half line; the contract says one
   complete JSON object per line, so startup must repair it — and only after the last
   complete line.

## OPTIONS

1. **PID liveness via a marker only** (write `pid`, treat a dead pid as crashed; no OS lock).
   Rejected: pids are reused, `kill(pid, 0)` is racy, and nothing prevents a *live* second
   writer; a lock file that anyone may overwrite is decoration (A36).
2. **In-process lock / thread lock** (`threading.Lock`, `asyncio.Lock`). Rejected: the risk
   is a second *process* (a crashed MCP server restarted while the old one is dying); an
   in-process primitive cannot see it.
3. **OS advisory lock held for the process lifetime** (`fcntl.flock(LOCK_EX|LOCK_NB)` on
   POSIX, `msvcrt.locking(LK_NBLCK)` on Windows) + an atomic marker + bounded tail repair
   **(chosen)**. The kernel releases the lock when the process dies, so "held" is a truthful
   liveness fact and "acquired + marker not clean" is a truthful crash fact.
4. **A sequence-numbered segment per run** (never touch an old file; let retention expire it).
   Rejected for this step: it multiplies files and moves recovery into the retention owner,
   while the current contract is one root, one journal, one retention sweep. It is a valid
   evolution if multi-process recording is ever required.

## CHOICE

- **Port** `ports/recording.py::RecordingSupervisor` (`recover`, `claim`, `heartbeat`,
  `release(clean)`, `status`, `recount`). The pure machine is
  `application/recording.py::RecordingMachine` (states `clean_start | running | crashed |
  recovered | degraded`, an explicit transition table, one recovery decision, no I/O); the
  adapter `adapters/fs/recording_state.py::FsRecordingSupervisor` owns the OS lock, the
  marker and the scan. The adapter depends on the machine through
  `ports/recording.py::RecordingLifecycle`, so it never imports application code (K1).
- **Lock:** `<disk_root>/recording.lock`, exclusive, non-blocking, held for the process
  lifetime, never unlinked. OS releases it on death.
- **Marker:** `<disk_root>/recording.state.json` (`owner_id · pid · started_ms ·
  heartbeat_ms · clean_close · interrupted_at_ms · interrupted_records ·
  interrupted_count · tail_repaired · scan_truncated · phase`), written temp + `fsync` +
  `replace` (and the directory fsynced on POSIX). `release(clean=True)` writes
  `clean_close=true` and fsyncs before the lock is released; that is the one close hook
  (`App.close`).
- **Startup:** try the lock. Held → phase `degraded`, `recording="degraded"`, **no writes at
  all** (no marker, no segment, no sweep). Acquired + `clean_close != true` (or a corrupt
  marker) → phase `recovered`, `interrupted_at_ms` = the last liveness fact of the dead
  owner; scan at most `recovery_scan_max_bytes` of the segment tail, truncate to the last
  `\n` through temp+`replace` (`tail_repaired`), and count last-wins records whose last line
  has `status=null` and `failed=false` (`interrupted_records`, bounded to
  `interrupted_ids_max`, plus the exact `interrupted_count`). An incomplete record stays
  **absent**; it is never synthesized as `failed=true`.
- **Read surface:** `page_net(action=stats)` adds `recording_owner`,
  `interrupted_records`, `interrupted_at_ms` and `recovery{tail_repaired,scan_truncated}`;
  `recording` is read from the supervisor (no hardcoded `"on"`).
  `page_meta(mode=health).network` reports the same global fact even with zero live
  sessions: after a process death no session survives to carry it, which is exactly why the
  oracle moved from a per-session field to the health projection (T-903 amendment).
- **Config:** `PAGEHAND_NETWORK_RECORD_TO_DISK` (off by default; previously unreachable),
  `PAGEHAND_NETWORK_RECOVERY_SCAN_MAX_BYTES` (1 MiB), `PAGEHAND_NETWORK_INTERRUPTED_IDS_MAX`
  (100). Invalid values are `CONFIG_INVALID`, never clamped.
- **T-903** now reads: a killed child → `page_meta(health).network.recording="interrupted"`
  with the exact `interrupted_records`, `interrupted_at_ms`, `tail_repaired`, plus
  `page_net(stats)` for a rehydrated session. Lock entries **T-961…T-967** carry the seven
  concrete oracles (killed child, torn tail, clean shutdown, second writer, idempotent
  recovery, health after crash, durable config on/off).

## REASON

A crash guarantee is only meaningful if the crash is real. The OS lock is the only liveness
signal that cannot lie: the kernel drops it when the process dies, so "I acquired it" proves
the previous owner is gone, and "I could not" proves a live writer exists. Combining that
with an atomic marker gives both halves the old deferral was missing — a truthful
`interrupted` transition produced by production code, and a bounded repair that is the only
truncation in the journal's life. `recovered` deliberately stays reported for the rest of
the run: the crash is a fact about the durable root, not about the new process's health, so
`page_meta(health)` — which outlives sessions — is the honest home for it.

## TRADE-OFF

- A heartbeat is written on each runtime sweep (`App.sweep`), i.e. one small fsync every
  `sweep_interval_ms` (30 s default) per durable root. That is the price of a crash
  timestamp that is not the process start time.
- `recovered` is sticky until a clean close, so a long run that started after a crash keeps
  reporting `interrupted`; operators must read `interrupted_at_ms`, not "now".
- The recovery scan is bounded: with a 1 MiB window and a very long segment, in-flight
  records older than the window are not named (the count is then an undercount). The
  alternative — reading an arbitrarily large file at startup — trades a bounded, disclosed
  gap for an unbounded startup cost.
- Process-crash safety is not power-loss safety. The marker and repaired tail are fsynced,
  but the segment appends are not fsynced per line, so an OS/power failure can lose recent
  lines or leave a tail the next start repairs. Do not claim durability beyond a dead
  process.
- One writer per disk root means two apps cannot share `artifact_root` with disk recording
  on; the second one is `degraded` (honest, not silent).

## REVISIT-IF

- Multi-process recording becomes a real requirement (several MCP servers on one root):
  move to a per-run segment or a broker, and re-derive T-903 against that owner.
- A rotation/export writer takes over the journal (then the crash boundary moves there and
  this ADR is superseded).
- The heartbeat cost matters on a slow disk, or `sweep_interval_ms` grows beyond the crash
  timestamp's usefulness: switch to a coarse heartbeat (e.g. every N sweeps) and state the
  timestamp precision in `NETWORK.md` §7.
- Power-loss durability is required: add per-line fsync (or a WAL) and write a successor ADR;
  do not extend this one silently.

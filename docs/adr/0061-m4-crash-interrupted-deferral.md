# ADR 0061 — Defer the M4 crash-mid-record half of T-903 to M5

**Status:** superseded for the M4 half by
[`0069-recording-supervisor.md`](0069-recording-supervisor.md): the supervisor exists, T-903
now carries the real killed-child oracle and the `deferred: M5` marker is removed. The
line-atomicity proof below remains valid and is covered by T-961/T-962.

## CONTEXT
`design/TDD-LOCK-M4.md` T-903 asks for two facts: (a) a crash mid-record leaves no half
NDJSON line, and (b) after a browser/process crash `page_net(stats).recording` reports
`interrupted` and an incomplete record is either `failed=true` or absent. The M4 ingest
slice has a durable append-only mirror and `test_t903_started_request_leaves_a_complete_ndjson_line`
already proves that a request start writes one complete JSON line ending in `\n`. What is
missing is a crash oracle: the slice has no subprocess/supervisor that can kill the owner
between `record()` and a flush, so an `interrupted` value would be set by a test hook, not
by a production transition. Writing that hook now would be a vanity counter and would put a
second lifecycle owner beside `InMemoryNetworkRecorder`.

## OPTIONS
1. **Ship `stats.recording='interrupted'` with a test that injects the value.** Rejected:
   the transition would have no production producer, so the oracle would only mirror the
   hook — exactly the fake-green pattern A22 and A27 forbid.
2. **Build a crash harness now (subprocess worker, kill between append and flush, restart
   and read the tail).** Rejected for M4: it is a process-supervision concern (M5 capture /
   export slice already owns export writers and retention), it would add a second writer
   path, and it widens this ingest-fix blast radius beyond network ingest.
3. **Keep T-903 as an unqualified pass.** Rejected: that silently claims a crash guarantee
   the current code cannot demonstrate.
4. **Record the deferral in this ADR, mark T-903 `deferred: M5`, and keep the proven
   line-atomicity oracle (chosen).** The lock stays frozen except for the explicit
   `deferred`/`deferral_note` fields, the hash is regenerated after this ADR, and the
   evidence states the residual instead of hiding it.

## CHOICE
- T-903 carries `deferred: M5` plus a note pointing here; `test_t903_started_request_leaves_a_complete_ndjson_line`
  remains the line-atomicity proof.
- `JournalStats.recording` stays `'on'` for a live recorder. No `'interrupted'` value is
  emitted until M5 can produce it from a real crash boundary.
- The durable mirror is append-only and **last-wins by `request_id`**: an update writes a
  second complete line with the same `request_id`/`seq`, so a crash can lose an update but
  can never leave a half line.
- M5 must add: a supervised writer, the `interrupted` transition, a kill-mid-record test
  (incomplete record absent or `failed=true`; tail line complete JSON), and its own ADR
  closing this deferral.

## REASON
A crash guarantee is only meaningful if the crash is real. The current slice can prove
line-atomicity with a deterministic filesystem oracle; it cannot prove crash transition
without a supervisor it does not own. Deferring the half that needs that supervisor keeps
the lock honest and keeps one writer per journal (A39), while the append-update change means
the already-proven half also covers response/failure updates.

## TRADE-OFF
- Between M4 and M5, an operator cannot distinguish "recording still on" from "the previous
  process died mid-record" through `stats.recording`; they can still detect it from the
  append-only tail and the process lifecycle.
- The M4 evidence carries an explicit residual instead of a green T-903. That is more text
  and a visible gap, which is the point.
- M5 inherits a test debt with a fixed sunset; if M5 slips, this ADR must be revisited
  rather than silently extended.

## REVISIT-IF
- A supervisor/crash harness exists in M5; implement the `interrupted` transition and the
  kill-mid-record oracle, then remove the `deferred` marker from T-903.
- The durable mirror becomes an export writer with its own fsync/rotation owner; move the
  crash boundary there and cite that owner in the new ADR.
- M5 slips past its sunset; re-open this ADR with a new date and an explicit remaining
  risk, do not extend it silently.

# 04 — Execution Flows

**Derives:** `ARCH-pagehand.md` §3, §7, §9 · `STABILITY.md` §3–§7 · `RUNTIME.md` §4–§7
**Purpose:** one canonical wiring per operation, so every developer implements the same
sequence and the same response contract.

All flows:

- validate at the MCP boundary (`schemas.py`, `bounds.validate`);
- check session/tab/lease;
- run the readiness gate before touching page JS;
- dispatch once; never auto-retry a write after dispatch;
- return the standard envelope with navigation/console/page_errors/trace_seq;
- redact before any outbound sink.

---

## 1. Bootstrap / composition

```
main()
  → config.load_config()            # typed, validated, fail closed
  → composition.build_app(config)   # construct adapters + fakes
  → interfaces/mcp/server.start()   # stdio MCP
  → SessionRegistry.scan_manifests() # mark suspended/interrupted
```

Owner: `config.py`, `composition.py`, `interfaces/mcp/server.py`, `application/session.py`.
Errors: `CONFIG_INVALID`, `BROWSER_UNAVAILABLE`, `KEY_BACKEND_UNAVAILABLE`.
Tests: T-268.

## 2. Open session

```
page_session(action=open, profile_name|profile_id)
  → schema.validate
  → bounds.validate
  → ProfileStore.get/ensure
  → LeaseManager.claim_write(owner)
  → BrowserDriver.new_context(profile, engine, locale, tz, device)
  → PageEvents.subscribe
  → SessionRegistry.register(session, tab)
  → StateUseCase.restore_if_suspended
  → readiness.wait_body
  → snapshot.observe
  → response {session_id, tab_id, state, page}
```

One live session per profile; parallel work uses `page_profile(action=clone)`.
Suspended session → `page_session(action=resume)` or open with attach.
Errors: `PROFILE_NOT_FOUND`, `PROFILE_BUSY`, `ORIGIN_NOT_ALLOWED`, `BROWSER_UNAVAILABLE`,
`SESSION_BUSY`, `SESSION_LEASED`.
Tests: T-123…T-126.

## 3. Read — observe / snapshot / text

```
page_read(mode=observe|snapshot|text|...)
  → schema.validate
  → bounds.validate
  → session/tab resolve + read lease
  → readiness.ensure_ready(wait_policy)
  → cache lookup(page_revision)
  → PageExtractor.extract(tab, options)   # one pass per frame
  → domain.model + identity + forms + text blocks
  → AX merge only when needed
  → redact/render
  → response {page, navigation, console, page_errors, trace_seq}
```

Reads auto-retry on `EXECUTION_CONTEXT_DESTROYED` / `NAVIGATION_IN_PROGRESS` up to the
shared retry budget. Empty page is typed (`TEXT_UNAVAILABLE` / `empty=true`), never a silent
empty string.
Errors: `PAGE_NOT_READY`, `NAVIGATION_IN_PROGRESS`, `TEXT_UNAVAILABLE`, `SNAPSHOT_STALE`,
`CURSOR_INVALID`, `FRAME_UNAVAILABLE`, `SHADOW_ROOT_CLOSED`.
Tests: T-100…T-120, T-200…T-209.

## 4. Act — batch

```
page_act(actions[])
  → schema.validate; exactly one target per action
  → bounds.validate (count, timeout, chars, upload)
  → session/tab + write lease
  → readiness.ensure_ready(auto); stable=false → UNSTABLE_PAGE
  → resolve element_id/ref; ref bound to snapshot_id
  → capture navigation_id_before + url_before + dom_revision_before
  → for each action:
       dispatch exactly once (Playwright → CDP fallback)
       record dispatch_id
       wait_for policy (navigation|mutation|response|...)
       if navigation and stop_on_navigation: break
  → post-action snapshot (observe auto/full/compact/none)
  → response {results[], partial, navigation, page, diff, next_actions, timings}
```

Post-dispatch failure → `ACTION_OUTCOME_UNKNOWN` with `dispatched=true`,
`safe_to_retry_action=false`, fresh snapshot if available.
Errors: `ELEMENT_NOT_FOUND`, `ELEMENT_NOT_ACTIONABLE`, `SNAPSHOT_STALE`, `UNSTABLE_PAGE`,
`ACTION_TIMEOUT`, `NAVIGATION_NOT_OBSERVED`, `DIALOG_PENDING`, `DOWNLOAD_BLOCKED`,
`UPLOAD_BLOCKED`.
Tests: T-030…T-045, T-109…T-115, T-348…T-354.

## 5. Invoke — semantic form/link

```
page_invoke(element_id, values?, wait?, idempotency_key?, dry_run?)
  → resolve element + form binding
  → plan(element, form, values):
       map by field name/element_id
       reject unknown fields
       validate required/constraints
       refuse hidden/readonly unless allow
       choose submit | navigate | click
  → dry_run? return plan
  → idempotency check (keyed hash + status, no values)
  → fill in DOM order (native fill; input/change)
  → submit/click exactly once
  → wait policy (navigation for submit/navigate; mutation for click)
  → post-action page/diff/next_actions
```

Never submit fields the caller did not provide; never replay hidden CSRF into HTTP.
Errors: `FIELD_UNKNOWN`, `FORM_INVALID`, `FIELD_HIDDEN`, `FORM_NOT_BOUND`,
`ELEMENT_NOT_ACTIONABLE`, `SNAPSHOT_STALE`, `ACTION_OUTCOME_UNKNOWN`.
Tests: T-030…T-045, T-300…T-307, T-348…T-354.

## 6. Extract — schema-driven

```
page_extract(schema|schema_name, options?)
  → validate schema; unknown key → SCHEMA_INVALID
  → bounds.validate (rows/cells/chars/regex)
  → readiness gate
  → PageExtractor.extract_schema(tab, schema)
  → domain.extraction: coerce types, apply server-side transforms
  → map row/cell links to element ids
  → response {rows, warnings, coverage, truncated, schema_hash}
```

No full page text; no `eval`; regex runs server-side with timeout.
Errors: `SCHEMA_INVALID`, `SCHEMA_NOT_FOUND`, `EXTRACT_ROOT_NOT_FOUND`,
`EXTRACT_ROW_NOT_FOUND`, `EXTRACT_TYPE_INVALID`, `EXTRACT_LIMIT`, `EXTRACT_REGEX_TIMEOUT`,
`EXTRACT_SENSITIVE_BLOCKED`.
Tests: T-355…T-366.

## 7. Act + extract (one call)

```
page_act(..., extract={schema_name})
  → execute action flow
  → build post-action page
  → run extract flow on the new page
  → response {page, extracted}
```

One click → page + rows; no second tool call. Tests: T-367…T-378.

## 8. Task / foreach

```
page_task(action=start, goal, plan)
  → TaskManifest create + ledger
page_foreach(task_id, items[], step, ...)
  → for each item in cursor order:
       idempotency_key = template
       execute step (invoke/act/extract)
       record done|failed|skipped
       checkpoint_every
  → result {done, failed[], skipped[], cursor, artifact}
```

`concurrency=1` for writes; read-only extraction may use 2–4. Failed items are never hidden.
Tests: T-367…T-378, T-399.

## 9. Handoff — pause/resume

```
page_handoff(action=request, reason, instructions, wait=true)
  → HandoffCoordinator.request()
  → pin write lease
  → create one-time token + console
  → SESSION_PAUSED for all other tools
  → human return | timeout | abort | cancel
  → forced checkpoint (auth cookies survive)
  → snapshot + diff + console/errors
  → terminal response
```

Client disconnect → `detached`, handoff continues; `page_handoff(action=attach)` returns the
stored terminal result. One pause owner; no duplicate state machine.
Tests: T-312…T-319, T-335…T-339, T-388.

## 10. Checkpoint / idle suspension / resume

```
idle_timeout reached
  → checkpoint barrier: no new dispatch; await in-flight settle
  → encrypted checkpoint {storage_state, tabs, last_url, checkpoint_seq, consistent}
  → state=suspended; runtime may release context
page_session(action=resume)
  → verify profile/manifest
  → decrypt state
  → new context + tabs at last_url
  → readiness gate
  → response {resumed_from=suspended, tabs, page}
```

No default hard lifetime. `max_lifetime_s=0`; an operator cap is recoverable.
Tests: T-300…T-303, T-386, T-072.

## 11. Crash recovery

```
crash detected
  → session state=interrupted
  → supervisor relaunch/backoff
  → page_session(action=recover)
  → verify profile/manifest
  → decrypt last checkpoint
  → reopen tabs/last_url
  → warnings: form/scroll/JS heap not durable (AC-046)
```

Recovery never resurrects a deleted profile and never claims form-state durability.
Tests: T-302, T-303, T-304, T-305.

## 12. Close / shutdown

```
page_session(action=close, save=true)
  → checkpoint (atomic)
  → merge live → disk
  → close tabs/context
  → release lease
  → SessionRegistry.unregister
App.close()
  → drain sessions, save checkpoints, close browser/stores
  → no zombie processes
```

Tests: T-241, T-242, T-247, T-274.

---

## 13. Downloads — observe → save → delete / wait (`page_capture`)

```
browser page emits download (attachment / file nav / blob / JS)
  → DownloadBridge.on_observed(scope, facts, transfer)         [sync]
  → DownloadService allocates download_id, state=observed
  → on_completed(facts{bytes, staging_path}) → sha256, mime, state=completed (or blocked/failed)
page_capture(action=downloads, session_id, state?, since_seq?, limit?, cursor?)
  → this session's bounded records, newest first + short policy
page_capture(action=download_save, download_id, name?, overwrite?)
  → require completed → publish: temp → harden 0600/DACL → sha256 → replace → verify
  → state=saved; returns absolute path + bytes + sha256 + security(verified)
page_capture(action=download_delete, download_id | all=true)
  → delete published bytes under this jail only; second delete is idempotent
page_capture(action=download_policy)
  → effective caps/quota/retention + usage; no bytes are written
page_wait_for(condition=download, ...)
  → resolves on a new terminal download or times out honestly (no sleep)
```

Invariants (ADR 0072): browser-initiated only (no URL/path/tab input); any extension
is accepted but never opened/executed/uploaded; every path is resolved under
`<download_root>/<profile_key>/<session_id>/`; a publish failure returns a named
error and no path; `all=true` never crosses a profile; a second delete frees nothing
it did not free.

Tests: T-1000…T-1056; `tests/contract/test_m5_capture_toolset.py`,
`tests/unit/test_m5_downloads.py`, `test_m5_download_store.py`,
`tests/integration/test_m5_downloads.py`.

---

## Response invariants (all flows)

- `ok: true|false`, `data`, `meta{session_id,snapshot_id,duration_ms,untrusted}`.
- `navigation`: id/from/to/status/redirects/ready_state/duration.
- `console`: errors/warnings counts; `page_errors` list.
- `trace_seq`; `context_chars`/`context_budget` for reads.
- `partial`, `dispatched`, `dispatch_id`, `safe_to_retry_action` for writes.
- No raw page text as instructions; `untrusted: true` always.

*End of 04-FLOWS.*

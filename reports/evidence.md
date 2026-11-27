# Evidence — PageHand

**Status:** M5-DOWNLOADS D0–D6 green · FULL `--strict` saved to `reports/prime-check-strict-m5-final.txt` · **Standard:** Mawyxx Prime V7.0 · **Tier:** PRIME+ · **Checker:** FULL (139 registered)

> No milestone is done without `prime_check` exit 0 and a filled evidence block.

## PRIME_CHECK

```
command: python -m scripts.prime_check --strict
exit: 0
mode: FULL
counter: 106 pass / 33 skipped / 139 registered
strict: exit 0
tests: 2146 passed / 15 skipped / 2161 collected
flaky: profile=pr ok=true runs=10 distinct_pairs=10 elapsed=see reports/flaky.json timeouts=0 ·
  profile=nightly ok=true runs=10 distinct_pairs=10 elapsed=see reports/flaky-nightly.json timeouts=0
real_browser_smoke: M4-RESIDUAL-STEP2 + M4-RESIDUAL-STEP3 (+Step 3/4 fixes) ran
  tests/integration/test_m4_ws_transmit.py with PAGEHAND_BROWSER_SMOKE=1 (1/1 passed:
  exact bytes reached the stdlib WS server, close reached it with code 1000, a later
  send was NETWORK_STREAM_CLOSED).
  tests/integration/test_m4_sse_capture.py with PAGEHAND_BROWSER_SMOKE=1 (1/1 passed,
  repeated 15x after removing the fixture handshake pause: a real Chromium EventSource
  against a loopback text/event-stream produced exact id/event/data frames through
  page_ws with the first event replayed from the early buffer, the stream closed with
  stream_end, send was TOOL_ACTION_INVALID). The remaining smoke tests were NOT re-run
  in this pass and stay skipped in the default run (skipped_steps rows,
  ADR 0037/0067/0068).
```

## COVERAGE

```
run: coverage run --branch
critical: 100% line+branch on the EXACT critical_scope from prime_check.config.yaml (126 files;
  109 through M4, +the 17 M5-DOWNLOADS owners for ADR 0072/T-1000…T-1056:
  domain/{download,download_name,download_state}.py,
  application/{downloads,download_audit,download_views,download_mime,download_session,
  download_sinks,download_reads,download_ops,download_delete,download_wait}.py,
  adapters/fs/{downloads,download_jail,download_publish,download_scan}.py — 100% line+branch,
  no exclusion; the Playwright bridge and MCP transport/routes stay in rest scope):
  auth/session/trust: domain/auth.py, application/auth.py, interfaces/mcp/tools.py,
                      interfaces/mcp/extract_tool.py, application/session.py
  FSM/lifecycle:      domain/job.py, domain/task.py, domain/invoke.py,
                      application/job.py, application/task.py
  parsers/bounds:     domain/actions.py, domain/action_fields.py, domain/extraction*.py,
                      domain/coerce.py, domain/regex.py, domain/bounds.py,
                      domain/errors.py, application/extract*.py
  secrecy/security:   domain/redact.py, domain/safety.py, domain/signature.py,
                      adapters/fs/artifacts.py
  dispatch state:     application/action.py, application/act_batch.py,
                      application/act_dispatch.py, application/act_exec.py,
                      application/act_helpers.py, application/act_result.py,
                      application/invoke_service.py, application/task_sweep.py,
                      application/collect.py
  idempotency/isolation: application/idempotency.py, application/dispatch.py,
                      application/cache.py, application/job_store.py,
                      application/task_store.py, application/reconcile.py
  M3-FIX1 additions: application/handoff*.py, secrets.py, bundles.py,
                      bundle_support.py, storage*.py, adapters/crypto/backends.py,
                      adapters/sqlite/*.py, domain/secret.py (masking owner)
  M3-FIX3 additions: domain/config_guard.py, application/envelope.py, state_reload.py
  M3-FIX4 additions: domain/redact.py query deny-list, application/profile_rotation.py,
                      application/bundle_support.py import guard, interfaces/mcp/tools.py meta
                      from cleaned data, adapters/playwright/{state,driver}.py opaque/teardown
  M3 profiles/keys:  domain/profile.py, domain/keys.py, application/profiles.py,
                      application/keys.py, adapters/crypto/aead.py
  M3-S4 handoff/egress: domain/handoff.py, domain/egress.py, domain/auth_epoch.py,
                      domain/dispatch.py, application/egress.py
  M3 state/checkpoint/lease: domain/state.py, domain/checkpoint.py, domain/lease.py,
                      application/state.py, application/checkpoint.py, application/leases.py
  M4 network:        domain/network.py, network_ingest.py, network_filter.py, network_page.py,
                      network_body.py, adapters/fs/network_bodies.py,
                      adapters/memory/network.py, application/network.py, network_views.py,
                      adapters/playwright/recorder.py (ports/network.py is declarations-only and
                      now measured in rest scope, not claimed at 100%)
rest: 93.18% line+branch = runtime_scope minus critical_scope (checker subtracts, no second list; 210 files)
combined runtime total: 96.67% line+branch / 97.17% line (ratchet baseline 95.87; precise JSON)
sse slice: adapters/playwright/{cdp_events,sse_correlator,sse_join,sse_offers,sse_frames,
            sse_capture}.py + domain/stream.py + adapters/memory/streams.py = 100%
            line+branch (critical, no residual); the ws bridge residuals
            (network_map/socket_bridge/recorder_tasks) stay disclosed below.
diff: N/A(no git baseline)
exclusions: none; coverage omit/include is empty on greenfield (exclude-honesty-gate)
act_result: 45 stmts / 8 branches / 100% — the `events is None` branch is executed by
            test_record_action_without_event_sink_is_a_silent_noop.
state/checkpoint/lease: 739 stmts / 208 branches / 100% (T-210…T-225, T-300…T-324,
            T-386…T-397, T-393/T-394 locked).
```

## TAXONOMY

```
APPLIED: unit, integration, contract, negative, state_transition (profile + session phase
         graph), concurrency, idempotency (checkpoint seq + attach), boundary, security
         (path jail + upload jail + nav scheme + ReDoS + AAD/tamper), observability (error
         ids), property, TTL (lease expiry via FakeClock), crash-recovery (failed write keeps
         seq), soak (fake-clock 24 h rebuild)
SKIPPED(ADR/N-A): browser E2E (10 real_browser smoke tests behind PAGEHAND_BROWSER_SMOKE=1;
                  10 skipped in this run, green 10/10 when enabled),
                  load/soak measurement (ADR 0037, sunset M8)
```

## M3-S4 EVIDENCE

```
handoff: request(wait=true) terminal-only; attach/status/cancel; detached + result_ttl;
         handoff token fragment-only; resume token console-only/single-use; lease pinned;
         tests/unit/test_m3_handoff.py + test_m3_handoff_admin.py (T-625…T-630)
egress:  http/https only; userinfo denied; every A/AAAA checked; loopback/private/
         link-local/ULA/metadata denied; DNS failure closed; tests/unit/test_m3_egress.py
redact:  query + fragment code/state/SAMLResponse/access_token/id_token/refresh_token;
         trace/events/nav/observe/errors/handoff snapshot; tests/unit/test_m3_redaction.py
auth:    profile auth_epoch + checkpoint epoch; AUTH_STALE then AUTH_CONFLICT; rotating
         clone refused; tests/unit/test_m3_auth_rotation.py
dispatch: dispatch_log key/digest/status only; partial unique index; restart replay
         EXISTING; released tombstone -> not_applied; test_m3_dispatch_sqlite.py
gates:   session-token, trust-pipeline, ssrf, path-escape, coverage-critical-100,
         coverage-ratchet, decision-log, FULL + --strict
adrs:    docs/adr/0049-m3-handoff-fsm-tokens.md, docs/adr/0050-m3-egress-redaction-auth-epoch-dispatch.md
locks:   design/TDD-LOCK-M3.md extended T-625…T-632; reports/tdd-lock-m3.sha256 refreshed
```

## M3-FIX4 EVIDENCE

```
wire:    meta is derived from the cleaned payload (url/final_url/navigation); the oracle
         inspects json.dumps(result.to_dict()) for read observe/snapshot, act, invoke, nav
         (test_m3_fix4_redaction.py). Query masking uses is_sensitive + explicit OAuth/SAML
         keys: accessToken/user_token/refreshToken/client_secret/SAMLResponse/assertion/ticket.
rotate:  live session -> PROFILE_BUSY; otherwise the persistent home is removed BEFORE the
         epoch save (persistent_home_cleared). OSError -> STATE_WRITE_FAILED with epoch 0.
         Fake oracles: test_rotate_auth_wipes_the_persistent_home,
         test_rotate_auth_aborts_when_the_home_cannot_be_cleared. Real browser:
         test_real_persistent_rotation_revokes_cookies (cookie absent after rotate+restart).
import:  BundleService.assert_importable covers page_storage(state_import) AND
         page_profile(import): PROFILE_BUSY unless allow_persisted. The imported checkpoint
         uses allocate_seq(stored, live); oracle 2 -> 11 -> 12 (test_m3_fix4_import.py).
args:    unknown keys rejected on page_wait_for/page_tabs/page_meta/page_capabilities/
         page_job/page_task/page_profile; documented keys still accepted
         (test_m3_fix4_args.py). Already strict: page_session/page_nav/page_read/page_act/
         page_storage/page_handoff. Not strict: page_invoke/page_extract/page_foreach/
         page_collect/page_reconcile (no claim made here).
runtime: about:blank/data: origins skip sessionStorage/IDB/caches probes; App.close no
         longer raises for a fresh blank page. Real browser:
         test_real_fresh_blank_close_is_clean (seq 1 recoverable after close).
         PlaywrightDriver.close closes context -> browser -> playwright (persistent mode
         context only) and is idempotent. FakePage.reload applies pending localStorage;
         TOOLS["page_profile"] names rotate_auth.
gates:   ruff · mypy(src+scripts) · pytest 1162/10/1172 (M3-FIX4 run) · real smoke 10/10 · FULL · --strict
adr:     docs/adr/0057-m3-fix4-rotation-revocation-import-guard.md
lock:    design/TDD-LOCK-M3-FIX4.md (F4-401…F4-412)
```

## SKIP_REASONS

```
skip_reasons:
  no_IaC: [iac-scan-gate, docker-security, compose-security, prod-config, tls-min-version]
  no_FFI: [cert-forbidden-gate, clang-tidy/cppcheck/clippy-deny]
  no_UI: [e2e-ui]
  no_auth: [zta-matrix-gate, idor-ownership-gate, security-headers-gate, cors-csrf-gate]
  no_HTTP: [route-matrix-gate]
  no_DB: [lock-order-gate, backfill-gate, query-hygiene-gate]
  no_git: [coverage-diff-100, blast-radius-gate]
  no_multi_entry: [inbound-port-gate]
  no_plugins: [plugin-boundary-gate]
  no_metrics: [metrics-cardinality-gate, log-sampling-gate]
  no_breaker: [breaker-config-gate]
  no_SLO: [error-budget-gate]
  no_webhook: [webhook-signature-gate]
  no_notifications: [notification-safety-gate]
  no_load: [load-test-gate]
  no_graphql: [graphql-hygiene-gate]
  no_search: [search-hygiene-gate]
  no_i18n: [i18n-gate]
  no_PCI: [pci-gate]
  M8: [gitleaks-history, mutation-critical]
```

## SURFACE

```
ports constructed: 25/25
ports called: 25/25
adapters outside composition: 0
tools: core=16, state=19, network=23 implemented; capture=26, trace=27, scenario=29 and full=30 are design targets (M5+, ADR 0059; AC-043 UNMET)
contract: docs/API-M2.md + docs/API-M3.md + docs/API-M4.md + openapi/mcp-tools.yaml; 23/23 names, groups partition, 8 groups
tool args/results/errors/examples: present for all 23 (spec-parity-gate; network inputs are per-action strict with no additionalProperties)
trust boundary: one aspect for page_act/page_collect/page_extract/page_foreach/page_invoke/page_task/page_job
  page_read is intentionally ungated (observation primitive; T-209 idle watch no work, ADR 0042)
  re-checked before every action/item by signature; frames/attributes/title/alt/class included
upload: jailed to PAGEHAND_UPLOAD_ROOT + extension allowlist + size cap
navigation: scheme allowlist http/https/data:text/html/about:blank (file/javascript rejected)
isolation: page_reconcile requires session_id + owning session; task/job purged on close
action DSL: ACTION_KEYS allowlist; RESERVED_KEYS (button/count/modifiers/x/y/delta_x/to/
  prompt_text/secret_ref/secret_handle/extract) rejected with TOOL_ACTION_INVALID pre-claim;
  dialog.value allowlist accept|dismiss; click accepts ready=load|interactive|complete
profiles: profile_name/profile_id resolution; PROFILE_BUSY{session_id,attachable}; attach lease;
  derived status active|created|suspended (no persisted active); audited force delete
keys: keyring -> encrypted_file -> dev env (prod panic) -> KEY_BACKEND_UNAVAILABLE; AES-256-GCM;
  per-profile DEK wrapped; rotate rewraps only; AAD excludes key_id
sqlite: migration 001 + schema_migrations checksum; WAL/FULL/FK/busy_timeout; 0600/0700;
  profile_state is ciphertext-only; newer user_version -> DB_SCHEMA_UNSUPPORTED
state: storage_state cookies+localStorage; sessionStorage live-only (never persisted);
  IDB/CacheStorage carrier=persistent|unsupported; bounds 2000 keys/1 MB value/1000 names;
  zlib(PHZ1)+AES-256-GCM(state_aad); live-wins merge with deletion propagation;
  STORAGE_TOO_LARGE{breakdown}; explicit prune; STATE_CORRUPT on tamper/AAD
checkpoint: pure 10-action/60 s policy + explicit tick; seq monotonic; failed write keeps n-1;
  recover last_url/tabs/lag warning; consistent=in_flight==0; idle suspend/resume;
  max_lifetime=0 default with recoverable SESSION_EXPIRED when configured
leases: many read/one write; TTL 60 s/30 s (cap 5 min); heartbeat; SESSION_LEASED{owner,
  expires_at}; audited force; in-flight pin returns SESSION_BUSY
persistent: per-profile dir 0700, jailed; ephemeral + existing persistent dir -> CONFIG_INVALID
state-tools: Toolset.STATE adds page_profile/page_storage/page_secret (core stays 16; state 19);
  disabled -> TOOL_DISABLED{group,hint}; server registers enabled names only
profiles: ensure/get/list(limit<=200,offset)/archive/delete(force audited)/clone/rotate_key;
  archived never auto-deleted; deleted hidden; live delete refused without force
bundles: PHB1 + salt + value-free manifest + AES-256-GCM; key = scrypt(passphrase_ref);
  manifest is AAD; 0600 jail; merge=union, replace=authoritative; no master key; one write
storage-tools: cookie_* / storage_* (local persisted, session live-only) / idb_* / cache_*;
  ephemeral IDB -> IDB_EXPORT_UNSUPPORTED; budget -> STORAGE_TOO_LARGE{breakdown}
secrets: memory-only handle from env/file ref (never an argument); TTL<=1h; single use;
  allowed_origins exact + allowed_fields; mismatch -> SECRET_ORIGIN_MISMATCH + metadata audit;
  zeroized on use/revoke/expiry; value absent from audit/trace/DB/result
```

## SECRETS

```
gitleaks-history: SKIPPED(no gitleaks binary; ADR 0039, sunset M8)
no-secrets: GREEN
channel-secret-gate: GREEN
PAGEHAND_MASTER_KEY: read only when PAGEHAND_KEY_BACKEND != none; seals the key file and
  enables the dev env backend. Dev keys are refused in production/staging.
```

## PERF

```
M2 P-200..P-205: N/A(deferred-perf, ADR 0037/0034, sunset M8) — no measured claim.
structural oracle: test_p204_batch_act_one_extract_100_actions proves 100 actions -> one extract
                           on the fake fixture; NO wall-clock/p95 number is claimed.
T-209: N/A(deferred-perf, ADR 0034, sunset M8); behavior oracle test_watch_idle_does_no_work
M4 P-400..P-409: Deferred(ADR 0065, M8) — no p95/p99/soak/spike claim.
M4 P-410: test_p410_inline_body_budget_2000x2mb -> 2 000 × 2 MB generated bodies,
  inline_bytes=4194304 ≤ body_bytes_max=4194304, spilled=1998, body_truncated=0.
M4 P-411: test_p411_durable_cap_ends_on_a_complete_line -> disk_bytes_max=4096,
  file_bytes=3888, lines=6, disk_truncated=true, file ends at a complete line.
baseline: reports/perf-m4.json (first-green, env Windows 11 / Python 3.12.10 / AMD64).
perf-budget-gate now reads PERF-LOCK-M2 AND PERF-LOCK-M4 (30 ids mapped; an unmapped M4 row fails).
```

## ARTIFACTS

```
path: runtime/artifacts (configurable PAGEHAND_ARTIFACT_ROOT)
size: 8 MB cap; manifest {path,bytes,sha256,rows}
mode: 0600
retention: artifact_retention_ms (default 7 days) via ArtifactService.purge on App.close;
  purge now includes network_exports/ and network_bodies/ (no top-level-only scan)
network retention: application/network_retention.py — 7 days/cap 30 + byte caps over
  exports, body artifacts and the durable NDJSON; automatic purge on App.sweep (timer tick)
  and on App.close
deletion: ArtifactService.delete(name); one network export id or one session
  (exports + body refs + journal segment + ring); audit rows are ids/counts only
media: network export 0600 path jail; durable NDJSON 0600 with per-session segment id
PII: inventory in design/SECURITY-M2.md; non-secret PII may remain in an artifact (ADR 0038)
runbook: docs/RUNBOOK-M2.md §4 (manual purge/delete commands)
```

## M4-FINAL-STORAGE EVIDENCE (T-893 + journal byte budgets)

```
retention: application/network_retention.py owns purge (age + total-bytes cap) over
  network_exports/, network_bodies/ and <disk_root>/network.ndjson. Age purge uses the
  domain plan (domain/network_retention.py), never a top-level-only directory scan.
  FsArtifactStore.purge now walks one level into both network directories.
delete:    delete_export(id) deletes one jailed leaf; delete_session(s) removes exports,
  body refs, the session journal segment and the ring. A second call is a no-op.
  Audit: tool=page_net action=retention|retention_delete, target_id=id, count=total;
  no URL/header/body value can be passed to the audit helper (network_audit.py).
clear:     page_net(action=clear, disk=true) removes memory + only the selected
  session/tab lines from the durable NDJSON. Tab B and a foreign session's lines stay.
  Second clear: cleared=0, disk_removed=0. disk must be boolean (SCHEMA_INVALID).
body budget: NetworkBounds.body_bytes_max=64 MB, cap 512 MB; per-session inline bytes are
  charged on append/update; overflow spills oldest bodies to BodyStore and reports
  stats.spilled, or (no store) marks truncated + unavailable_reason=budget_evicted and
  reports stats.body_truncated. stats.inline_bytes never exceeds body_bytes_max.
durable:   NetworkBounds.disk_bytes_max=64 MB, cap 512 MB; overflow stops at a complete
  line and reports stats.disk_truncated=true; no half line, no silent drop.
tests:     tests/unit/test_m4_net_retention.py (17 tests) and
  tests/perf/test_m4_net_perf.py (3 tests); P1 volume test = 2 000 × 2 MB with a counting
  body store; durable cap test asserts complete lines + exact disk_bytes.
gates:     retention-gate (purge owner + composition call + network oracle tokens)
  path-escape-gate (export/body delete jails + ../ or absolute-path tests)
  perf-budget-gate (reads both locks; P-400..P-409 -> ADR 0065; P-410/P-411 -> tests)
changed_files: 33 (21 src + 2 tests + 10 config/docs/design/report)
  src: domain/bounds.py, domain/network_retention.py(new), domain/network_page.py,
       adapters/fs/network_disk.py(new), adapters/fs/network_bodies.py,
       adapters/fs/network_export.py, adapters/fs/artifacts.py,
       adapters/memory/network.py, adapters/memory/network_storage.py(new),
       application/network.py, application/network_retention.py(new),
       application/network_health.py(new), application/network_audit.py(new),
       application/network_export.py, ports/network.py, ports/network_export.py,
       interfaces/mcp/routes_network.py, interfaces/mcp/server_network.py,
       composition_network.py, composition.py, app.py
  tests: tests/unit/test_m4_net_retention.py(new), tests/perf/test_m4_net_perf.py(new)
tests_added: 20
residual:  adapters/fs/network_disk.py 99.07% line/branch (measured, was 78% at the
  M4-RESIDUAL re-audit). Added tests cover first-append creation/verification order,
  pre-existing segment preservation, cap, purge/clear/rewrite error paths. Remaining
  uncovered: lines 172-173 (`except OSError` around `stat` after `is_file()`); pathlib
  `is_file()` already swallows stat OSError, so this is a defensive TOCTOU branch, not a
  reachable behaviour. No coverage exclusion was added; the file stays in rest scope.
```

## M4-FINAL-WS-SSE EVIDENCE (T-857/T-859/T-862/T-866 + ADR 0063/0064)

```
scope:  page_ws send/close honesty and SSE connection registration. No new tool,
        storage, retention, transport or route.
send:   recorded=true, transmitted=false, socket_closed=false, delivery="local_only";
        exactly one stored frame (direction=sent) and one metadata-only audit row.
        M4 exposes no Playwright/CDP WebSocket transmit, so no wire delivery is claimed
        (ADR 0063). The local frame count is republished to the linked
        NetworkRecord.frames, so page_net(kind=ws) and page_ws(frames) agree (T-866).
close:  local terminal tombstone only; socket_closed=false, delivery="local_only"; a
        later send is NETWORK_STREAM_CLOSED and a second close is
        already_closed=true (ADR 0063).
sse:    a response whose stored Content-Type is text/event-stream registers kind="sse"
        with capture="unavailable" and capture_reason="no_event_source_producer";
        frames/events stay empty, send -> TOOL_ACTION_INVALID, a duplicate response is
        idempotent, and a non-SSE response never registers (ADR 0064).
tests:  unit/test_m4_streams.py (T-857 production path, T-859 local-only flags, T-862
        closed send, SSE event-row shape, MIME detection); unit/test_m4_runtime_links.py
        (T-866 + local send count); contract/test_m4_toolset.py (page_ws flags, SSE
        response registration).
adrs:   docs/adr/0063-m4-ws-transmit-deferral.md,
        docs/adr/0064-m4-sse-capture-deferral.md; docs/architecture/08-ADR-MAP.md rows.
lock:   design/TDD-LOCK-M4.md T-857 deferred M5 (readable half) with T-859/T-862 notes;
        reports/tdd-lock-m4.sha256 regenerated after the ADRs. SUPERSEDED: the readable
        half landed in M4-RESIDUAL-STEP3 (ADR 0068, section I of this file) — T-857 is no
        longer deferred.
changed_files: src/pagehand/{domain/stream.py,domain/network_ingest_types.py,
        application/network_ingest.py,application/network_sse.py,
        application/stream_write.py,application/stream_views.py,application/streams.py,
        ports/streams.py,composition_network.py}; tests/unit/{test_m4_streams.py,
        test_m4_runtime_links.py}; tests/contract/test_m4_toolset.py;
        docs/{API-M4.md,NETWORK.md,TOOLSETS.md,architecture/08-ADR-MAP.md,
        adr/0063-m4-ws-transmit-deferral.md,adr/0064-m4-sse-capture-deferral.md};
        design/TDD-LOCK-M4.md; openapi/mcp-tools.yaml;
        reports/{tdd-lock-m4.sha256,evidence.md,prime-check-strict.txt}
tests_added: 4
gates:  websocket-lifecycle-gate PASS; prime_check --strict below.
```

## §3.4 EVIDENCE KEYS

```
tier: PRIME
adoption_mode: greenfield
stack: python
prime_check: exit 0
checker_maturity: full
steps_registered: 139
steps_green: 106
steps_skipped: 33
steps_failed: 0
coverage_critical: 100.00% (line+branch; 126 files in the CONFIGURED critical_scope, floor=126; +the 17 M5 download owners, no exclusion)
coverage_rest: 93.18% (line+branch; runtime_scope minus critical_scope, 210 files; combined runtime 96.67% line+branch / 97.17% line)
coverage_delta_vs_main: N/A(no git baseline)
perf: P-200..P-205 N/A(deferred-perf, ADR 0037/0034, sunset M8); no p95 claimed
taxonomy_families: unit=APPLIED · integration=APPLIED · contract=APPLIED · negative=APPLIED · access_control=APPLIED · security=APPLIED(crypto/key backend + download jail) · state_transition=APPLIED(profile lifecycle + download FSM) · concurrency=APPLIED · idempotency=APPLIED(delete replay) · boundary=APPLIED(caps/quota/retention) · property=APPLIED · soak=APPLIED(fake-clock 24h rebuild) · performance=APPLIED(call-count/bytes; timing deferred) · regression=APPLIED · crash_recovery=APPLIED(download staging sweep)
contract_surface: outbound=APPLIED:ports(28 incl. DownloadTransfer/DownloadSink/DownloadStore; ports/downloads.py) · inbound=APPLIED:MCP router · api=APPLIED:24 tools + openapi · events=APPLIED:trace/events + download
acceptance_criteria: AC-DL-01→test_t_1017_list_is_newest_first_with_exact_cursor_pages + test_t_1018_state_and_since_seq_filters_are_exact · AC-DL-02→test_t_1021_publish_is_exact_and_verified + test_t_1052_platform_backend_verifies_a_real_leaf · AC-DL-03→test_event_states_exact + test_page_capture_values_are_complete_agent_visible_values · AC-DL-04→test_t_1026_traversal_absolute_and_separator_names_never_escape + test_t_1026_symlinked_target_is_refused_not_followed · AC-DL-05→test_t_1032_store_byte_cap_boundary + test_t_1037_sweep_is_bounded_and_reports_truncation · AC-DL-06→test_t_1044_another_session_cannot_list_save_or_delete + test_t_1045_delete_all_is_profile_scoped_and_idempotent · AC-DL-07→test_t_1036_retention_boundary_is_exact + test_t_1038_delete_is_idempotent · AC-DL-08→test_t_1048_wait_resolves_on_a_terminal_record_without_a_sleeper + test_t_1049_download_wait_times_out_honestly · AC-DL-09→test_t_1001_foreign_and_unknown_fields_fail_before_any_claim + test_t_1003_disabled_core_toolset_cannot_touch_the_jail · AC-DL-10→test_t_1016_one_event_per_terminal_state_with_metadata_only + test_t_1046_audit_rows_are_value_free_and_one_per_transition · AC-DL-11→test_t_1000_capture_is_opt_in_and_exposes_only_page_capture + test_t_1054_spec_parity_across_openapi_docs_and_registry + test_t_1056_network_and_state_surfaces_are_unchanged · AC-DL-12→test_sweep_removes_stale_part_leaves + test_t_1036_staging_ttl_boundary_is_exact · AC-043=UNMET(full=30 INVESTIGATE; ADR 0059) · AC-048…AC-063 traced to the M4 lock · AC-023/024/025/026/027 mapped in TDD-LOCK-M3 · all other ACs have oracles in ARCH-pagehand.md
error_split: expected=named Err · unexpected=ToolRouter boundary handler
parameter_bounds: APPLIED:param-bounds-gate (timeout/batch/resume/cursor/action fields/profile name)
atomicity: APPLIED:dispatch claim/release/commit + unique profile name + one DEK row + migration transaction
dep_isolation: APPLIED:dep-isolation-gate (no external service in hot read path; keyring is cold/probed)
config_guard: APPLIED:prod-guard-gate + dev-key prod refusal
spec_parity: APPLIED:core=16/16, state=19/19, network=23/23, capture=24/26, groups partition, openapi=24, full=30 UNMET(AC-043)
reasoning: docs/reasoning/2026-11-26-M5-DOWNLOADS-FINAL.md
adversarial: docs/reviews/2026-11-26-M5-FINAL-VERIFIER.md
decisions_logged: docs/adr/0072-download-quarantine-jail.md, docs/adr/0071-flaky-detector-n10.md, docs/adr/0066a-m4-critical-scope-narrowing.md, docs/adr/0066b-m4-transport-guard-redirect-egress.md, docs/adr/0063-m4-ws-transmit-deferral.md, docs/adr/0064-m4-sse-capture-deferral.md, docs/adr/0061-m4-crash-interrupted-deferral.md, docs/adr/0057-m3-fix4-rotation-revocation-import-guard.md, docs/adr/0043-m3-sqlite-schema-ciphertext.md, docs/adr/0044-m3-key-backend-aad-rotation.md, docs/adr/0045-m3-state-vault-merge-carrier.md, docs/adr/0046-m3-checkpoint-lease-idle.md, docs/adr/0047-m3-state-toolset-bundles.md, docs/adr/0048-m3-secret-handles-origin.md, docs/adr/0041-m2-explicit-dispatch-state.md, docs/adr/0042-page-read-ungated.md, docs/adr/0037-m2-perf-deferral.md, docs/adr/0038-artifact-pii-retention.md, docs/adr/0039-gitleaks-history-skip.md, docs/adr/0040-mutation-critical-skip.md
secure_continuum: APPLIED:ci-harden(pinned SHA), channel-secret(no secrets), upload-safety, ssrf
trust_pipeline: APPLIED:auth gate, session isolation, profile-id scoping, attach lease, upload path, nav scheme, mass-assign, action allowlist, dialog value allowlist
cross_cutting: APPLIED:auth gate + per-page recheck (one aspect) · N/A(rate limit, HTTP headers: stdio MCP)
live_surface: APPLIED:live-surface-gate (ports live=28; downloads wired in composition_downloads.py)
no_swallow: APPLIED:no-swallow-gate
checker_integrity: APPLIED:checker-integrity-gate
behavior_ssot: APPLIED:behavior-ssot-gate
blast_radius: capabilities=[mcp-surface, act, extract, task, job, artifacts, profiles, keys, durable-store, state, checkpoint, leases, capture-downloads, download-jail] files=[src/pagehand/domain/download*.py, src/pagehand/application/download*.py, src/pagehand/adapters/fs/download*.py, src/pagehand/ports/downloads.py, src/pagehand/composition_downloads.py, tests/unit/test_m5_*.py, tests/contract/test_m5_capture_toolset.py, tests/integration/test_m5_downloads.py, design/{TDD-LOCK-DOWNLOADS.md,ARCH-DOWNLOADS.md}, docs/**, prime_check.config.yaml, scripts/prime_check.py, reports/evidence.md]
subagents: Builder(D0–D5 downloads) ✓ · Guardian(D0–D5 findings) → fix-until-green · Builder(D6 evidence/docs/gates) ✓ · fresh Verifier (M5-FINAL) → adversarial review
changed_files: M5-D6 prime_check.config.yaml (+17 download owners in coverage.critical_scope, critical_file_floor 109→126); src/pagehand/domain/download.py (DownloadRecord/DownloadDiagnostics are explicit mutable __slots__ lifecycle entities — immutability-gate green, coverage still 100%); scripts/prime_check.py (M5_TDD/M5_LOCK_HASH/M5_LOCK_ENTRIES + _m5_entries/_m5_lock_problems in check_tdd, ARCH_DOWNLOADS/_M5_DL_ACS/_m5_dl_intent_problems in check_intent); reports/tdd-lock-m5.sha256 (new); reports/prime-check-strict-m5-final.txt (new); tests/unit/test_m5_checker.py (new, 8) + tests/unit/test_m5_download_coverage.py (new, 33); design/TDD-LOCK-DOWNLOADS.md unchanged (hash recorded); docs/{API-DOWNLOADS.md,CAPTURE.md,EVENTS.md,TOOLSETS.md,README.md,REQUIREMENTS-TRACE.md,ROADMAP-M4-DOWNLOADS.md,RUNBOOK-M4.md,RUNBOOK-M5.md(new),architecture/{03-PORTS.md,04-FLOWS.md,08-ADR-MAP.md}}, docs/reasoning/2026-11-26-M5-DOWNLOADS-FINAL.md (new), docs/reviews/2026-11-26-M5-FINAL.md (new), openapi/mcp-tools.yaml unchanged (already tool_count 24), reports/evidence.md. M4 historical reports untouched.
tests_added: 41 (2103 → 2144 collected; 2129 passed / 15 skipped): 8 checker-depth tests (valid lock, missing oracle, unknown kind, hash mismatch, out-of-range id, real lock complete, real AC table traced, missing AC row) and 33 download defensive/coverage tests (scandir/entry errors, walk limits and skips, usage skips, delete truncation and child skips, sweep staging/session false-unlink and truncation, jail revalidation/guard/quiet-discard, publish collision exhaustion/fallback/suffix, release/delete races, name truncation and >255-byte refusal).
uncovered: NONE in critical_scope (126/126 files at 100% line+branch, including the 17 M5 download owners). Disclosed rest-scope residuals (not critical, not hidden): adapters/playwright/download_bridge.py 77% (Playwright callback glue: download object acquisition/cancel/delete failure mapping, injected-OSError branches), interfaces/mcp/routes_capture.py 71% + server_capture.py 82% (MCP transport/route validation; the contract tests drive the success paths), composition_downloads.py 87% (startup config-refusal branches), network_map 87.05%, socket_bridge 82.52%, recorder_tasks 87.34%, adapters/fs/network_disk.py 99.07%, adapters/fs/secure_file.py 90.99% (POSIX-only branches on Windows), adapters/win/acl_native.py 87.57% + acl_backend.py 93.1% (Win32 API failure branches; success paths exercised by the real DACL test on Windows)
risks: downloads are ephemeral temp state (runtime/downloads/; a crash may leave a staging .part removed by the startup/TTL sweep — copy out anything that must survive); full=30 is UNMET (AC-043); per-profile download policy is deferred (global config only, ADR 0072); the Windows DACL CI job is NOT_RUN in this workspace (local real-DACL test passes); perf timing unmeasured until M8 (ADR 0037); artifacts may contain non-secret PII until retention (ADR 0038); durable profile/state are opt-in; handoff pause/auth-epoch producers remain S4 and IDB export S5; leases are in-process (TTL reclaims after a crash); dev env key is forbidden in prod; bundle passphrase is an operator secret
rollback: no git in this workspace — restore the listed files (RUNBOOK-M2.md §5/§9/§10), delete runtime/pagehand.db + runtime/profiles if the new state must not be kept, restore the key file, then re-run ruff/mypy/pytest/prime_check/--strict
durability: sqlite (profile_state ciphertext-only; 24 h rebuild proven by T-404 with FakeClock + same db_path)
standards: owasp=A03,A06,A08,A09,A10 · cwe=20,22,78,89,94,200,259,269,326,327,362,434,476,532,829,863,915,918,1104 · asvs=V3,V5,V7 · iso25010=N/A(no fully green mapped gate) · cisq=Maintainability · cert=N/A(no native)
data: APPLIED:SQLite migration 001 + schema_migrations + FK/WAL (no plaintext state) · api: APPLIED:24 tools · observability: APPLIED:error ids/audit
retry: APPLIED:read-only retry budget · concurrency: APPLIED:task one-writer + unique profile ensure
budgets: N/A(no SLO) · webhook: N/A(no webhook) · upload: APPLIED · privacy: APPLIED(inventory+retention) · notifications: N/A(no outbound) · load: N/A(deferred ADR 0037)
last_cmd: python -m scripts.prime_check --strict
m3_fix3: redaction owner extended to href/action + router envelope; rotate_auth refuses live; one seq allocator; localStorage first-goto restore; shared sensitive tokens; central config guard; busy expire; reload_state live/allow_persisted documented + OpenAPI; evidence validates tests/coverage lines; mypy covers scripts
m3_fix4: meta built from the cleaned payload (wire oracle); query deny-list uses is_sensitive + OAuth/SAML; rotate_auth wipes the persistent home before the epoch (real-browser oracle); both import routes guarded in BundleService with allow_persisted and allocate_seq; opaque about:blank is a no-op storage result; driver closes context/browser/playwright; strict args on 7 more routes; FakePage.reload applies pending localStorage; help names rotate_auth
m4_register: four tools wired (page_net→NetworkService/NetworkExport, page_route→RouteService, page_ws→StreamService, page_transport→TransportService); per-action strict args; network results bypass URL-query masking (ADR 0060) while audit stays value-free; capability/conformance/test fixes for the new 23rd tool; no live route enforcement, no proxy context plumbing, no new waits
m4_ws_sse: send/close were local-only (recorded=true, transmitted=false, socket_closed=false, delivery=local_only; ADR 0063, superseded by ADR 0067) and republished the one ring count to the linked ws record (T-866); an observed text/event-stream response registered kind=sse with capture=unavailable/capture_reason=no_event_source_producer (ADR 0064, superseded by ADR 0068). SUPERSEDED: real SSE capture landed in M4-RESIDUAL-STEP3 (readable events through CDP; T-857 is not deferred); ws transmit landed in M4-RESIDUAL-STEP2. No new tool/storage/retention/transport/route in this slice
```

## M4-DESIGN — network toolset (design only)

```
design_only: true
reasoning: docs/reasoning/2026-11-11-M4-FULL-VALUES.md
adversarial: docs/reviews/2026-11-11-M4-FULL-VALUES.md
decisions_logged: docs/adr/0059-network-toolset-split.md, docs/adr/0060-agent-visible-network-values.md
surface_target: core=16, state=19, network=23, capture=26, trace=27, scenario=29, full=30
agent_visible: complete headers/bodies/frame payloads/HAR/NDJSON; no *** masking
network_export: dedicated writer, 0600 path jail, bypasses extraction redactor (ADR 0060)
operator_artifacts: logs/audit/trace/evidence value-free (SEC-001)
implemented: superseded by M4-REGISTER (openapi=23; the four tools are registered); kept as the PHASE 0.5 record
acceptance_criteria: AC-043=UNMET(full=30 INVESTIGATE; ADR 0031/0047/0059)
```

## M4-NETCORE EVIDENCE (foundation slice)

```
scope: records list/get/summary/stats/clear + filter/paging/body capture (no route/stream/
       transport/export/MCP registration)
epoch: Session.network_seq is the single owner; navigation ticks it, the recorder accepts
       the session allocation and never returns a private counter; clear never resets it
status: explicit status filter never matches status=null; failed_only is additive for a
       failed record with null or in-range status; failed 500 excluded from 4xx
clear:  tab-scoped; primary tab idempotent (second clear cleared=0), secondary tab resolved
       through the recorder, unknown tab -> SESSION_NOT_FOUND{tab_id}
bodies: request and response page with the same body_limit/body_offset contract; spilled
       bodies are read with BodyStore.read_range (no whole-artifact read)
capture: BodyStore.write_stream enforces the cap while streaming; FsBodyStore verifies
       length+sha256 once per (path, size, mtime_ns) and read_range then seeks/reads only
       [offset, offset+limit); a failed chmod leaves no .bin target
m4-fix2: 64 MB paged at 256 KB is proven byte-counted (one hash pass, then one 256 KB read
       and one seek per page); request_body gets the same inline/artifact/truncated policy
       (12 MB spills to the store); NetworkRecorder.release is called from
       SessionRegistry.close/close_all and the known set is bounded by ring capacity + a
       64-id evicted window; a known-but-empty secondary clear is success with cleared=0;
       truncated follows the per-session lost floor, so a fresh navigated session is not
       "lossy"; record_url_max=8000=SafeRegex.MAX_INPUT and an over-limit URL is a network
       LIMIT_EXCEEDED; status/method/kind/resource_type/counters/timing/redirect_chain are
       validated at ingest; list/get/summary/stats/clear snapshot the epoch once;
       evidence-block no longer self-heals a stale prime-check-full.json
tests:  tests/unit/test_m4_net_records.py (T-800…T-833, frozen) ·
        tests/unit/test_m4_net_fixes.py (M4-FIX-P0P1 regressions) ·
        tests/unit/test_m4_net_coverage.py ·
        tests/unit/test_m4_net_guardian.py (M4-FIX2 regressions)
gates:  coverage-critical-100 (94 files) · param-bounds · path-escape · live-surface ·
        websocket-lifecycle (browser bridge) · behavior-ssot · FULL --strict
```

## M4-NET2a/NET2b EVIDENCE (ingest + Playwright bridge)

```
scope: application.network_ingest (request/response/failure/stream lifecycle) +
       adapters.playwright.{recorder,recorder_tasks,network_map,socket_bridge} +
       adapters.memory.network durable mirror. No export/routes/streams API/transport/MCP.
ordering: the request gate is created before the request task is scheduled
       (TaskScope.begin -> future) and is settled in finally on success/failure.
       A response emitted while headers_array() is gated waits, then records
       status/body/response event after the request lands
       (test_response_emitted_while_the_request_gate_is_blocked_is_not_dropped;
       it fails with the previous inert guard, verified by removing begin()).
duplicate: request_started treats lookup.known as terminal. An evicted or cleared id
       returns None with no append, no seq tick and no second event
       (test_evicted_duplicate_request_cannot_resurrect_a_record,
        test_cleared_duplicate_request_is_terminal). A deliberate recorder-level
       re-append for a new fact remains allowed and tested
       (test_recorder_appends_an_evicted_duplicate_id_again), but an ingest duplicate
       never reaches it.
streams: per-session map keyed by session_id then connection_id; a frame/close from
       another session is NETWORK_STREAM_NOT_FOUND; release(session_id) runs from a
       SessionRegistry close hook; closed tombstones are bounded at 128 per session
       without dropping live connections
       (test_cross_session_stream_callbacks_are_rejected,
        test_release_drops_streams_and_network_binding,
        test_session_close_hook_releases_stream_ownership,
        test_closed_stream_tombstones_are_bounded_per_session).
start:  the record and request event are created synchronously at request start
       (status=null) from Playwright properties; Request.sizes() is never awaited on
       the request path, so an in-flight/long-poll request is visible, a failed POST
       keeps its body, and start tab/navigation attribution survives a later
       navigation
       (test_in_flight_request_is_visible_with_status_none_before_any_response,
        test_failed_post_keeps_its_request_body,
        test_request_spanning_a_navigation_keeps_its_start_navigation_and_tab).
bodies: request_body reads post_data_buffer (a property) with the cap applied at
       storage and an honest unavailable_reason when it cannot be read
       (test_oversized_request_body_is_capped_at_storage,
        test_unreadable_request_buffer_is_an_honest_unavailable_body).
       response_body keeps the wire/transfer size (response_bytes from
       sizes().responseBodySize or Content-Length) apart from the decoded payload
       size (response_body_bytes on the record, body_bytes on get); decoded bytes are
       truncated only above body_artifact_max, so gzip encoded 10/decoded 100 is
       stored, reported 0 or unknown with a body is stored, and decoded>cap is
       truncated
       (test_encoded_size_below_the_decoded_body_is_stored_not_capped,
        test_reported_zero_with_a_body_is_stored_not_capped,
        test_unknown_wire_size_with_a_body_is_stored_not_capped,
        test_response_body_that_exceeds_the_cap_despite_the_report_is_not_sliced,
        test_body_above_artifact_max_is_not_read_and_reports_capture_cap).
frames: the configured frame_payload_max (default 64 KiB) is clamped by the absolute
       512 KiB frame_payload_cap; a cap hit is capped/dropped, not an adapter
       failure (test_websocket_frame_above_the_payload_cap_is_rejected,
       test_configured_frame_limit_never_exceeds_the_absolute_cap,
       test_frame_at_the_cap_is_accepted_and_above_it_is_capped_not_failed).
headers: ordered duplicate headers enrich the start record in place through
       request_headers (same record/seq/event)
       (test_ordered_duplicate_headers_and_values_stay_in_the_record_only,
        test_request_header_enrichment_keeps_one_record_and_one_event).
durable: the NDJSON mirror appends a second complete line with the same request_id/seq
       on update; replay is last-wins by request_id, stated in docs/NETWORK.md §7
       (test_durable_update_appends_a_second_line_and_last_wins).
components: request/response availability is per session (network_ingest wired and
       network_signal bridged are separate keys); a direct EventService with no
       session keeps the unavailable value (test_network_components_are_per_session,
       test_components_mark_request_and_response_unavailable).
waits:  docs/NETWORK.md §6 now states network_idle still uses Playwright and the
       response condition is not landed; the waits slice owns it.
ws-gate: websocket-lifecycle-gate is active and AST-based for the browser-side bridge:
       open→stream_open, frame→stream_frame, close→stream_close, drop_listener cleanup,
       closed guard, closed/foreign rejection, frame cap clamp and capped/dropped
       classification; A56 server concerns are N/A(no server WS endpoint), not "no
       WebSocket" (scripts/prime_check.py check_websocket_lifecycle).
per-file residuals (rest scope, disclosed not hidden):
       adapters/playwright/network_map.py    87.05% (18 lines / 12 partial branches:
         PlaywrightError fallbacks, missing body/header reader, non-bytes paths,
         libcall guards)
       adapters/playwright/socket_bridge.py  82.52% (12 lines / 6 partial branches:
         _drop/_note_error and close failure paths)
       adapters/playwright/recorder_tasks.py 87.34% (7 lines / 3 partial branches:
         cancel/close/drain edge paths)
       100%: application/network_ingest.py, adapters/playwright/recorder.py,
             domain/network_ingest_types.py, adapters/memory/network.py,
             ports/network.py (rest scope; no critical claim)
T-903: CLOSED by ADR 0069 (supersedes the M5 deferral). Line atomicity is proven by
       test_t903_started_request_leaves_a_complete_ndjson_line; the crash-mid-record
       half is proven by the real killed-child oracle (tests/support/crash_worker.py +
       tests/integration/test_m4_recording_crash.py) and reports
       recording="interrupted" with interrupted_records/interrupted_at_ms through
       page_net(stats) and page_meta(health). The lock no longer carries `deferred: M5`.
gates: coverage-critical-100 (101 files) · coverage-rest-90 · param-bounds ·
       websocket-lifecycle · crash-recovery · behavior-ssot · live-surface ·
       evidence-block · FULL --strict
```

## M4-RESIDUAL-STEP4 EVIDENCE (crash supervisor)

```
ADR: docs/adr/0069-recording-supervisor.md (supersedes the T-903 M5 deferral)
owners: ports/recording.py, application/recording.py, adapters/fs/recording_state.py
lock: design/TDD-LOCK-M4.md T-903 amended + T-961…T-967; 172 entries; hash recorded
oracle: real killed child (tests/support/crash_worker.py, own interpreter, Popen.kill)
        -> recording="interrupted", interrupted_records exact, tail ends with \n,
        page_meta(health).network reports previous_crash with zero sessions
targeted: tests/unit/test_recording_state.py (40) + tests/integration/test_m4_recording_crash.py (5)
          -> 45 passed
gates: crash-recovery-gate PASS; retention-gate PASS; tdd-lock-gate PASS
honesty: process-crash safe, not power-loss safe; no per-line fsync claimed

GUARDIAN STEP 3/4 FIXES (2026-11-16)
f006:   the stale "T-903 deferred to M5" reading is marked superseded in the M4-NET2B and
        M4-REGISTER sections; T-903 is closed by ADR 0069 and the lock no longer carries
        `deferred: M5`. This section now records the measured unit/smoke counts.
f007:   crash-recovery-gate inspects the real Step 4 owners now: RecordingMachine
        (begin/claim/release/attach_recovery + RECORDING_STATE_INVALID),
        FsRecordingSupervisor (recover/claim/heartbeat/release/recount +
        _scan_segment/_truncate/LOCK_NAME/STATE_NAME), the real killed-child mechanism
        (Popen/kill/READY/crash_worker) and the three locked oracle names with an
        assertion each. A renamed/deleted owner now turns the gate red.
f008:   `record_missing` removed from domain.stream, ADR 0068, API-M4, NETWORK and the
        websocket gate; the orphan offer is counted as `missing` instead.
f009:   openapi page_net result declares recording (enum on|interrupted|degraded),
        recording_owner, interrupted_records, interrupted_at_ms,
        recovery{tail_repaired,scan_truncated} and the previously undeclared disk_path;
        spec-parity-gate checks the shape and
        tests/contract/test_m4_toolset.py::test_net_stats_result_matches_the_declared_schema
        checks the live payload is a subset of it.
f015:   NetworkRetention.delete_session recounts the supervisor after clearing the
        segment (stale interrupted_records removed);
        oracles: test_delete_session_recounts_a_recovered_marker + the T-961 flow.
f016:   heartbeat/no-lock/injected-OSError tests
        (test_heartbeat_before_recover_and_after_release_writes_nothing,
        test_a_heartbeat_never_writes_for_a_degraded_supervisor,
        test_a_marker_write_failure_is_a_named_artifact_error,
        test_a_tail_repair_fsync_failure_is_a_named_artifact_error,
        test_a_lock_release_failure_is_a_named_artifact_error) and ADR 0069 has its row in
        docs/architecture/08-ADR-MAP.md.
fix_files: src/pagehand/{application/{recording,network_retention}.py,
        domain/{recording,recording_bounds}.py,
        adapters/fs/{recording_state,recording_disk}.py,composition_services.py,
        composition_network.py}; tests/integration/test_m4_recording_crash.py,
        tests/unit/{test_recording_state,test_m4_net_retention,test_m4_checker}.py,
        tests/contract/test_m4_toolset.py;
        {scripts/prime_check.py,docs/{API-M4.md,architecture/08-ADR-MAP.md,
        reasoning/2026-11-16-M4-RESIDUAL-STEP4.md,
        reviews/2026-11-16-M4-RESIDUAL-STEP4.md},openapi/mcp-tools.yaml,
        reports/evidence.md}.
gates:  crash-recovery-gate (extended) PASS · spec-parity-gate PASS · coverage-critical-100
        (109 files) PASS · evidence-block PASS ·
        tests/unit/test_m4_net_retention.py + tests/unit/test_recording_state.py +
        tests/integration/test_m4_recording_crash.py all green.
```

## M4-REGISTER EVIDENCE (MCP surface, 23 tools)

```
scope: four tools registered and wired — no new network feature behaviour
net:    page_net list/get/summary/stats/clear/export -> NetworkService/NetworkExport;
        filters are the domain allowlist, body paging is get-only, export is the
        dedicated HAR/NDJSON writer under runtime/artifacts/network_exports (0600,
        local_only, never uploaded); clear is tab-scoped and never resets the epoch
route:  page_route add/list/remove/clear -> RouteService; ranked precedence,
        scope isolation, ROUTE_HEADER_FORBIDDEN, ROUTE_SCOPE_INVALID, ROUTE_NOT_FOUND;
        audit carries rule id/mode/scope only. Rules are stored, not enforced on the
        live Playwright route (no live enforcement in this slice)
ws:     page_ws connections/frames/send/close -> StreamService; payloads complete and
        paged, SSE read-only, NETWORK_STREAM_NOT_FOUND/CLOSED, send/close audit is
        metadata-only (no payload, no reason text)
transport: page_transport status/set_proxy/clear_proxy/set_client_cert/set_basic_auth/
        clear_basic_auth -> TransportService; resolved proxy/Basic values are returned
        (ADR 0060), key material stays key_ref, userinfo/file proxy + remote PAC +
        expired cert + NTLM fail closed. No proxy context recreation and no waits.
value boundary: ToolRouter skips URL-query masking only for the four network tools
        (page_net keeps "?code=SECRET123"; the M3 page_read events path still masks it).
        Audit rows were asserted to contain no proxy/Basic/frame values.
schemas: per-action argument sets; unknown action -> TOOL_ACTION_INVALID{allowed};
        unknown/foreign-action field -> TOOL_ACTION_INVALID{unknown,allowed}; network
        openapi entries declare additionalProperties:false
counts: core=16, state=19, network=23 implemented; full=30 remains INVESTIGATE/UNMET
        (AC-043); page_capabilities reports both statuses; the network profile registers
        23 names, core/state still 16/19
checker: spec-parity reads the network count from TOOLSETS and requires len(TOOLS)=23;
        intent-lock now verifies ARCH-M4 AC-048…AC-063 oracles, lock traceability and
        the two ACs landed here (AC-061/AC-062), with a tmp-file regression test
tests:  tests/contract/test_m4_toolset.py (18) · test_m3_toolset.py (count authority
        moved to T-898) · tests/unit/test_fix6_spec_parity.py (network count drift)
gates:  spec-parity · intent-lock · live-surface · file-size · cyclomatic ·
        coverage-critical-100 · coverage-rest-90 · FULL --strict
```

## M5-DOWNLOADS EVIDENCE (D0–D6, ADR 0072)

```
surface: page_capture(downloads|download_save|download_delete|download_policy) under the
         opt-in `capture` profile (24 of 26) + page_wait_for(condition=download);
         core 16 · state 19 · network 23 · capture 24 · full 24 of 30 (UNMET)
contract: docs/API-DOWNLOADS.md; structure design/ARCH-DOWNLOADS.md; security
          design/SECURITY-DOWNLOADS.md; lock design/TDD-LOCK-DOWNLOADS.md
lock:    57 entries T-1000…T-1056, hash reports/tdd-lock-m5.sha256; tdd-lock-gate checks
         ids/fields/oracle kinds/unique ids/hash; intent-lock-gate parses AC-DL-01…12
jail:    <root>/<profile_key>/<session_id>/<leaf>; strict caller name, total browser-name
         sanitizer, symlink/.. refusal, temp→harden→sha256→replace→verify, caps/quota/
         retention/staging TTL, idempotent delete, startup+TTL sweep
coverage: 126 critical files at 100% line+branch (17 download owners added), floor 126
tests:   unit test_m5_downloads (53) · test_m5_download_store (61) · test_m5_download_bridge
         (12) · test_m5_download_name (10) · test_m5_download_state (7) · test_m5_session_downloads
         (13) · test_m5_composition_downloads (9) · test_m5_checker (8) · test_m5_download_coverage
         (33) · contract test_m5_capture_toolset (8) · integration test_m5_downloads (1)
gate:    coverage-critical-100 (126/126) · coverage-rest-90 · tdd-lock-gate · intent-lock-gate ·
         spec-parity-gate · evidence-block · decision-log-gate · reasoning-gate ·
         adversarial-gate · flaky-detector · FULL --strict
residual: downloads are ephemeral temp state (runtime/downloads/; staging .part removed by
          sweep); full=30 UNMET (AC-043); per-profile policy deferred; Windows DACL CI job
          NOT_RUN in this workspace
```

## NOTES

- M3-S3: `Toolset.STATE` adds `page_profile`/`page_storage`/`page_secret` (core remains
  16, state 19); `TOOLSET_TOOLS` + router/server filtering return
  `TOOL_DISABLED{group,hint}` outside the profile. Bundles are passphrase-encrypted with a
  value-free manifest as AAD and never contain the master key. Secret handles are
  memory-only, origin/field bound, single use and zeroized; their values are absent from
  args, audit, trace, snapshots, DB and results. Evidence: `test_m3_toolset`,
  `test_m3_export`, `test_m3_secrets`, `test_m3_state_tools`, `test_m3_profile_tools`.

- M2-FIX6 (P1 closed): `critical_scope` now lists the complete `act_*` family
  (`act_batch`, `act_dispatch`, `act_exec`, `act_helpers`, `act_result` + `action`).
  `test_rest_scope_is_runtime_minus_critical` derives the `act_*.py` set from the
  filesystem and fails if any module is missing from the critical list, so a new act module
  cannot be silently excluded.
- The last uncovered critical branch (`act_result.record_action` with `events is None`) is
  executed by `test_record_action_without_event_sink_is_a_silent_noop`; `act_result.py` is
  45 statements / 8 branches / 100%.
- P2 closed: `ACTION_KEYS` is the single action allowlist; `RESERVED_KEYS` rejects
  `button/count/modifiers/x/y/delta_x/to/prompt_text/secret_ref/secret_handle/extract` with
  `TOOL_ACTION_INVALID` before any claim. `docs/ACTION-DSL.md` now matches `ActionSpec`
  (`type` needs a target; `observe` uses `snapshot`, not `full`; no per-call page budget; no
  per-action extraction). `test_unimplemented_click_options_are_rejected_not_silently_ignored`
  proves a right-click request never becomes a left click.
- P3 closed: `reports/prime-check-full.json/.txt`, `prime-check.json/.txt`,
  `prime-check-strict.txt` and `coverage-baseline.txt` are regenerated from the live run
  (99/0/40, 42 ADRs, baseline 95.0). No 91/48 counters remain.
- API/MCP spec: `docs/API-M2.md` + `openapi/mcp-tools.yaml` document all 16 tools with
  args/results/errors/examples; `spec-parity-gate` now compares openapi names, `tool_count`,
  per-tool sections and the API doc against `contract.TOOLS`.
- HLD: `design/ARCH-M2.md` §Data flow describes revision→cache→delta, the events ring, observe
  projection, extraction pipeline and task/dispatch/artifact flow; `09-ROADMAP.md` publishes
  the M2 state and evidence; `08-ADR-MAP.md` maps 0029–0042.
- Review truth: the 2026-11-07 reasoning/reviews are marked historical with the ADR 0034/0037
  perf deferral; `docs/reviews/2026-11-08-M2-final.md` answers the 8 adversarial questions
  with concrete tests/gates.
- M3-S2: the state vault, merge, checkpoint, idle/lease and 24 h paths are covered by
  `tests/unit/test_m3_{state,checkpoint,leases}.py` and
  `tests/integration/test_m3_{state_sqlite,resume_24h}.py`; T-393/T-394 are activated in
  `design/TDD-LOCK-M3.md` (hash regenerated). `tx-isolation-gate` is now an active gate for
  the SQLite state write + one-writer lease, not a skip.
- Runbook: `docs/RUNBOOK-M2.md` covers `page_meta` health, test/gate commands, rollback without
  git, artifact retention/purge, rotate/revoke and the `durability=process` limits.
- decision-log-gate parses every ADR (6 fields, OPTIONS>=2, one disposition per option);
  42 ADRs, all green.
- coverage denominator uses rglob('*.py'); rest_scope is runtime minus critical and every
  runtime file must appear in the report.
- Adapters may attach `dispatched=False` to an error; `_perform` resets the mark so the batch
  keeps a safe retry, while an ambiguous timeout stays unknown.
- page_invoke re-checks the auth challenge before submit/click; a pre-dispatch
  AUTH_REQUIRED releases the claim (nothing is marked unknown).
- EventCursor.decode rejects non-string and oversized values with CURSOR_INVALID.
- M2-FIX4: auth evidence is re-derived from a fresh full-page signature (child frames,
  attributes, rows) before every gated operation and before every batch action/item;
  a mid-batch challenge aborts with AUTH_REQUIRED. page_read stays ungated by decision.
- pre-dispatch: POLICY_BLOCKED, LIMIT_EXCEEDED, TOOL_ACTION_INVALID and boundary validation
  codes release the claim with dispatched=false, never "unknown".
- standards-map-gate is bidirectional over standards.yaml (claims -> green gates, green
  security gates -> claimed IDs); unsupported IDs were removed from evidence.
- `prime_check --evidence` reconfigures stdout to UTF-8, so a cp1251 console cannot crash.
- ADR 0039/0040 record the gitleaks-history and mutation-critical skips with sunsets.
- M2-FIX3: critical_scope moved into prime_check.config.yaml and expanded to
  auth/parsers/FSM/idempotency/isolation; rest coverage now measures all src/pagehand.
- bounds: ms= waits capped by timeout/max_timeout; batch and resume items capped by
  Bounds.max_actions; cursor block/char offsets range-checked -> CURSOR_INVALID.
- auth: one trust-boundary aspect for act/extract/foreach/invoke/task/job.
- isolation: reconcile requires session_id and matches DispatchRecord.session_id; task/job
  stores purge on session close (post-close reads are SESSION_NOT_FOUND/TASK_NOT_FOUND).
- perf: fake p95 claim removed; every PERF-LOCK id is an explicit deferral (ADR 0037).
- upload/nav: upload path jail + nav scheme allowlist are APPLIED (no hidden N/A).
- artifacts: retention/purge/delete added; PII inventory + ADR 0038.
- T-375/AC-043 stay INVESTIGATE/UNMET; spec-parity compares core/full counts and groups.
- next milestone: M3 durable SQLite for task/schema/dispatch.

## S4 changed files

```
src/pagehand/domain/handoff.py · domain/egress.py · domain/auth_epoch.py · domain/dispatch.py
src/pagehand/application/handoff.py · handoff_support.py · handoff_return.py ·
  handoff_ops.py · handoff_admin.py · handoff_result.py · egress.py
src/pagehand/application/session.py · leases.py · checkpoint.py · state.py ·
  dispatch.py · profiles.py · profile_admin.py · bundles.py · bundle_support.py ·
  navigation.py · plan_exec.py · observe.py · snapshot.py · tabs.py · wait.py
src/pagehand/ports/handoff.py · tokens.py · timer.py · net.py · dispatch.py
src/pagehand/adapters/handoff/loopback.py · system/tokens.py · system/dns.py ·
  system/timer.py · sqlite/dispatch.py · sqlite/migrations/002_dispatch.sql ·
  003_auth_epoch.sql · sqlite/profiles.py · sqlite/migrate.py
src/pagehand/config.py · composition.py · composition_services.py · app.py ·
  interfaces/mcp/{app_protocol,tools,routes,aux_tools,routes_profile,payloads}.py
design/{ARCH-M3,SECURITY-M3,M3-ERROR-OWNERSHIP,TDD-LOCK-M3} · docs/{STATE,API-M3,TOOLSETS,RUNBOOK-M2}
openapi/mcp-tools.yaml · prime_check.config.yaml · scripts/prime_check.py
```

## S4 risks / rollback

```
risks: process-local handoff/result TTL (M3); native console pixels + origin allowlist
       deferred to M7/M4; egress resolver active only when I/O or an injected resolver exists
rollback: restore a pre-S4 database backup (S1 guard refuses a newer user_version) and
          revert the files above; migrations 002/003 are additive. Handoff tokens are
          memory-only, so closing the process revokes them. Rotate any exported passphrase.
```

## M4-RESIDUAL-STEP1 — secure file + Windows ACL + FFI gate

```
change: one SecureFile port; every writer migrated; chmod exists only in the adapter
owners: ports/secure_file.py · domain/secure_file.py (pure policy) ·
        application/secure_file.py (SecureFileGuard.prove) ·
        adapters/fs/secure_file.py (POSIX) · adapters/win/acl_native.py (single ctypes
        composition point) + adapters/win/acl_backend.py (protected DACL)
windows: owner + S-1-5-18 + S-1-5-32-544, PROTECTED_DACL, re-read; non-NTFS/unreadable
        descriptor/SID lookup failure -> ARTIFACT_PERMISSION_UNVERIFIED and temp removal
ffi:    ffi_profile: true; ffi-safety-gate moved from SKIP(N/A) to PASS (AST: one
        composition point, SAFETY per native block, LocalFree only in finally)
path:   path-escape-gate extended: chmod outside the owner fails; every file/dir writer
        must depend on SecureFile
adr:    docs/adr/0070-secure-file-acl.md
ci:     windows-secure-file job on windows-latest (pinned SHAs, contents: read, no secrets)
tests:  policy branches, POSIX real modes/append/fail-closed, Windows fake facade branches,
        real DACL + inheritance negative, ffi gate mutations, artifact/bundle/DB failure paths
gate:   106 pass / 33 skipped / 139 registered; steps_failed 0
```

## M4-RESIDUAL-STEP1-FIX — Guardian P1/P2/P3 closure

```
scope:  Step 1 only (SecureFile/ACL/FFI). No WS/SSE/crash/flaky work; frozen
        design/TDD-LOCK-M4.md untouched (sha256 unchanged).
p1 path-escape: AST, not tokens — mode/ACL mutations (chmod · fchmod · lchmod ·
        copymode · umask · SetNamedSecurityInfoW · icacls) are red outside the three
        owner modules; every creator call (open w/a/x/+ · write_text · write_bytes ·
        NamedTemporaryFile · mkstemp · os.open · mkdir · touch()) requires a real AST
        harden/verify call in the same function or its in-module caller (F-007; the
        earlier module-scoped rule is superseded). Mutation tests: bypass writer, token/
        comment-only mention, fchmod/copymode/write_text/NamedTemporaryFile.
p2 disk: first append creates the leaf with os.open(O_APPEND|O_CREAT|O_EXCL, 0600) and
        hardens+verifies before the first byte; created-by-this-call is removed on
        failure, a pre-existing verified segment is preserved (also after a failed
        rewrite; temp is verified before replace). No-data-loss tests for both.
p2 export: result carries security{mechanism, verified, mode|aces} from
        sink.security_facts(); the constant "mode":"0600" oracle is gone from the unit
        and contract tests (platform-honest asserts).
p2 reads: master key and secret files verify the leaf before read
        (adapters/fs/secure_file.verify_private_leaf -> ARTIFACT_PERMISSION_UNVERIFIED).
        Documented owner: secret read propagates that code; the key backend maps the
        refusal to its KEY_BACKEND_UNAVAILABLE availability contract and never decrypts.
p2 copy: profile-home copytree is removed and the error re-raised when harden/verify
        fails (both the raising and the unverified-return backends tested).
p2 win: fake write() failure -> ARTIFACT_PERMISSION_UNVERIFIED + leaf removal (and a
        pre-existing leaf kept); real ctypes unparsable SID / denied path -> AclError;
        real facade -> named error + created leaf removed.
p3:     SecureFileGuard.prove asserts the requested kind; SQLite pre-creates
        -wal/-shm/-journal private and closes the connection on post-connect failure;
        ffi-safety-gate asserts ffi_profile iff ctypes/cffi/winreg importers exist;
        secondary docs use "POSIX 0600/0700; Windows protected DACL (verified)".
ci:     Ubuntu job == local: python -m scripts.prime_check --strict; ci-harden-gate is
        semantic (parsed YAML, explicit per-job permissions, no write scope, 40-hex pins,
        no secrets. in the windows job) with an unpinned-action mutation test.
coverage: network_disk 99.07% (was 78% at re-audit); only lines 172-173 disclosed — a
        defensive stat-after-is_file TOCTOU branch that pathlib already swallows.
gates:  path-escape · ffi-safety · ci-harden · coverage-critical-100 GREEN;
        pytest exit 0; ruff check/format clean; mypy clean;
        prime_check --strict exit 0 (106 pass / 33 skipped / 139).
```

## M4-RESIDUAL-STEP1-FIX2 — Guardian re-review of FIX (F-001…F-008)

```
scope:  Step 1 only. No WS/SSE/crash/flaky/critical-scope expansion; frozen
        design/TDD-LOCK-M4.md untouched (hash still matches reports/tdd-lock-m4.sha256).
f001 evidence: run_log() returns the WHOLE pytest log and _collected_tests() parses it, so
        "1690 tests collected" is no longer displaced by pytest-asyncio stderr (the old
        run() tail of 600 chars). _evidence_tests() now RED when the live count is
        unavailable (was a silent skip) and RED on a stale line. reports/evidence.md
        refreshed from a real run: 1697 passed / 10 skipped / 1707 collected = the 1690
        baseline + 17 tests added here; no hand-edited counter.
f002 jail:  AST proof replaces the six substring assertions — a module must contain a
        .resolve() call, a regex fullmatch call, and a resolved-parent compare
        (target.parent != root, or candidate.resolve().parent != root) INSIDE a function
        that returns that target; and a named test body must provoke ../ through a call
        and assert the named error. Mutation: a comment-only artifacts.py carrying all
        six old tokens now FAILS (test_comment_only_tokens_do_not_prove_the_jail).
f003 spec:  openapi page_net result publishes security{mechanism,verified,mode|aces,reason}
        and drops the bare top-level mode; export-only since_seq/until_seq/include_bodies/
        max_bytes declared. spec-parity-gate asserts the security schema (and that a bare
        mode never returns); contract tests assert the runtime export keys ⊆ declared keys
        and that mode XOR aces is present.
f004 error: ARTIFACT_PERMISSION_UNVERIFIED added to the page_secret and page_transport
        error lists (docs/API-M3.md, docs/API-M4.md §4 + §6, openapi) plus page_net
        export (an export leaf can fail the same read-back). spec-parity-gate ties the
        code to both docs; contract tests drive page_secret(add, source=file) and
        page_transport(set_basic_auth password_ref) with a non-private file and assert
        the code (no value in the result).
f005 adr:   08-ADR-MAP gains 0065, 0066a/0066b (number duplicated on disk; the row
        disambiguates, no renumbering ADR needed) and 0070, which is linked to
        SecureFile/FFI (owner modules + path-escape-gate/ffi-safety-gate + tests).
f006 ci:    windows-secure-file now also runs test_secure_file_disk.py,
        test_secure_file_profile_home.py, test_m4_net_export.py and
        test_m3_fix1_coverage.py, so DACL/aces/first-append branches get a real Windows
        oracle. Pinned SHAs, contents: read unchanged.
f007 writers: creator association is per function (or its in-module caller), not per
        module; a sibling harden call no longer covers an unguarded writer. Non-literal
        open() modes are findings and r+/r+b/a+ are writers. Method calls like
        store.open(x) stay out of scope by design (not a file open). Mutation tests for
        both directions; network_disk._create_leaf is covered by append, which hardens.
f008 arch:  docs/ARCH-pagehand.md artifacts/profile/bundles now read
        "POSIX 0600/0700; Windows protected DACL (verified)".
tests_added: 17 (see the tests_added line above).
files:  scripts/prime_check.py · openapi/mcp-tools.yaml · docs/{API-M3.md,API-M4.md,
        ARCH-pagehand.md,architecture/08-ADR-MAP.md} · .github/workflows/ci.yml ·
        tests/unit/{test_path_escape_gate.py,test_m4_checker.py} ·
        tests/contract/{test_m4_toolset.py,test_fix7_security_errors.py} ·
        reports/evidence.md. No frozen lock edits (M3/M4 sha256 files untouched).
gates:  path-escape · evidence-block · spec-parity · coverage-critical-100 · test-matrix GREEN;
        pytest 1697 passed / 10 skipped; ruff check+format clean; mypy clean.
```

## M4-RESIDUAL-STEP1-FIX3 — Guardian Step 1 review 3 (F-009…F-011)

```
scope:  three P2 findings only. No WS/SSE/crash/flaky/critical-scope work; frozen
        design/TDD-LOCK-M4.md untouched (hash still matches reports/tdd-lock-m4.sha256).
f009 spec: page_net.errors gains ARTIFACT_PERMISSION_UNVERIFIED (the export sink raises it
        from network_export.py:73) and page_collect.errors does too (an overflowing
        collection publishes through FsArtifactStore, whose read-back also fails closed);
        page_read was audited and has no artifact writer. docs/API-M2.md §3.10 and
        docs/API-M4.md §1 already/naturally carry the code. spec-parity-gate now parses each
        tool's documented "Errors:" sentence per page_* section and fails when a documented
        ARTIFACT_* code is missing from that tool's openapi errors set; mutation test drops
        the code from openapi/page_net and asserts FAIL.
f010 test: the unverified export branch had no test. tests/unit/test_m4_net_export.py drives
        NetworkExport.export through FsNetworkExportSink with an injected unverified
        SecureFile: ARTIFACT_PERMISSION_UNVERIFIED, security_facts().verified is False, and
        neither the leaves nor the .export-* temp survive. docs/API-M4.md §6 no longer claims
        a blanket "service tests" provenance without naming this branch, and the openapi
        security.reason description now states the raise-based behaviour (no result is ever
        returned with verified=false).
f011 jail: _jail_guard() required only "compared parent name ∈ returned" and "root name ∈
        resolved", so `target = root / name` stayed green while `root` was resolved. Now the
        returned operand itself must be canonical: assigned from .resolve() or compared as
        X.resolve().parent. Exact mutation test rewrites artifacts.py:89 to drop .resolve(),
        keeps `root = self._root.resolve()`, and asserts the gate FAILs.
gates:  path-escape (revised message: resolved returned target vs resolved root) ·
        spec-parity (docs sentence ↔ openapi ARTIFACT_* set) · evidence-block ·
        coverage-critical-100 GREEN; pytest 1705 passed / 10 skipped / 1715 collected;
        ruff check+format clean; mypy src+scripts clean.
tests_added: 8 (1707 → 1715 collected): 3 path-escape (unresolved returned operand, site-
        resolved comparison green, real-adapter .resolve() mutation) · 3 spec-parity (docs
        parsing, openapi omission mutation, docs-driven comparison) · 1 export service
        fail-closed leaf · 1 M4 contract error-list/description agreement.
changed_files_fix3: openapi/mcp-tools.yaml · docs/{API-M2.md,API-M4.md} ·
        scripts/prime_check.py · tests/unit/{test_path_escape_gate.py,test_fix6_spec_parity.py,
        test_m4_net_export.py} · tests/contract/test_m4_toolset.py · reports/evidence.md.
open_items_fix3: page_profile/page_storage can reach ARTIFACT_PERMISSION_UNVERIFIED through
        FsBundleStore.write (same fail-closed owner) but neither list names it; recorded for
        the next spec pass, not changed here (outside the three findings).
```

## M4-RESIDUAL-STEP2 EVIDENCE — routed WS transmit and socket close (ADR 0067)

```
scope:  page_ws send/close cross the Playwright 1.61 route_web_socket edge. No SSE
        producer, no crash marker, no flaky detector, no critical-scope change.
port:   ports/streams.py::StreamTransmitter (transmit/close/capabilities) +
        TransmitResult/CloseResult; one application call site each
        (application/stream_transmit.transmit_frame/close_socket) — live-surface-gate
        constructs the adapter and finds the call sites.
owner:  application/stream_transmit.py::TransmitterRegistry (session_id -> transmitter,
        id-only, bound by the network binder at open/resume, released by a session close
        hook). No frame and no payload is kept there (no second buffer).
adapter: s adapters/playwright/socket_bridge.py::RouteWebSocketBridge installs
        context.route_web_socket("**/*") from the now-async PlaywrightNetworkBridge.attach
        (awaited by both SessionRegistry bind points, open and resume); socket_sink.py
        owns the ordinal connection id (…:ws1, never id(socket)) and drop accounting;
        socket_wire.py owns transmit/close on the resolved handles.
order:  page→server: route.on_message → server.send → record "sent"; server→page:
        server.on_message → route.send → record "received"; agent: transmit → server.send
        then StreamService appends one frame + one metadata-only audit row. Forward
        before record: a refused forward records nothing (T-949); an accepted agent
        frame is never stored twice (T-948).
close:  server.close(code, reason) then the page-side close, then the store transition;
        socket_closed=true only when the engine accepted it; an already-gone wire still
        tombstones once with delivery="socket_already_closed" (T-945/T-946).
errors: NETWORK_TRANSMIT_UNAVAILABLE (new; no routed handle or observe-only engine, no
        frame, no audit) and NETWORK_STREAM_CLOSED with details.cause
        (wire_closed | send_refused). OpenAPI page_ws, API-M4, NETWORK §4, TOOLSETS
        carry both.
engine: verified in the installed package and by a real run. Playwright 1.61's
        WebSocketRoute.on_close cannot be used: its own listener indexes event["code"]
        and raises KeyError('code') on an abrupt close, which then breaks
        BrowserContext.close(). A wire close initiated by the peer is therefore
        discovered by the next refused write (tombstone reason "wire_closed") or at
        session close. Stated in ADR 0067 TRADE-OFF, not hidden.
tests:  unit/test_m4_ws_transmit.py — T-942 transmit exact bytes/one record, T-943
        refused transmit (named, no frame, no audit), T-944 no routed handle →
        NETWORK_TRANSMIT_UNAVAILABLE (both engine fallbacks) + capabilities, T-945 close
        accepted/refused, T-946 wire close tombstones once + late send refused, T-947
        1000-frame forward/store order, T-948 one wire frame recorded exactly once,
        T-949 refused forward counts one failure and records nothing, T-950 late
        callbacks after teardown dropped/counted, install-failure observe fallback.
        unit/test_m4_streams.py T-859/T-862 now assert the real-transmit contract;
        unit/test_m4_runtime_links.py T-866 keeps the one count; contract/test_m4_toolset
        proves the MCP surface (transmitted/socket_closed/delivery/transport, one frame +
        one audit, and the SS E/closed/missing order).
wire:   integration/test_m4_ws_transmit.py (PAGEHAND_BROWSER_SMOKE=1, 1/1 green): a
        stdlib WebSocket server (tests/fixtures/ws_server.py, RFC 6455 handshake + masked
        frames) receives exactly b"ping" and b"\x00\x01\xff", sees the close code 1000,
        and a later send is NETWORK_STREAM_CLOSED. The default run skips it with the
        skipped_steps row (adr 0067) instead of faking the wire.
lock:   design/TDD-LOCK-M4.md section H — T-942…T-950 added; T-859/T-862 un-deferred by
        the ADR supersession; 151 entries; reports/tdd-lock-m4.sha256 regenerated;
        M4_LOCK_ENTRIES 151.
adrs:   docs/adr/0067-ws-route-transmit.md (new) · docs/adr/0063-m4-ws-transmit-deferral.md
        marked superseded · docs/architecture/08-ADR-MAP.md rows updated.
changed_files: src/pagehand/{domain/errors.py,ports/streams.py,
        application/{streams,stream_views,stream_write,stream_transmit,stream_audit,
        session,session_admin}.py,
        adapters/playwright/{socket_bridge,socket_wire,socket_sink,recorder,page_routes}.py,
        composition_network.py,composition.py,app.py,
        interfaces/mcp/app_protocol.py};
        tests/{unit/test_m4_ws_transmit.py,unit/test_m4_streams.py,
        unit/test_m4_playwright_bridge.py,unit/test_m4_runtime_wiring.py,
        unit/test_m4_runtime_links.py,unit/test_m4_checker.py,
        contract/test_m4_toolset.py,integration/test_m4_ws_transmit.py,
        fixtures/ws_server.py,fakes/streams.py};
        {prime_check.config.yaml,scripts/prime_check.py,design/TDD-LOCK-M4.md,
        docs/{NETWORK.md,API-M4.md,TOOLSETS.md,adr/0063-m4-ws-transmit-deferral.md,
        adr/0067-ws-route-transmit.md,architecture/08-ADR-MAP.md},design/ARCH-M4.md,
        openapi/mcp-tools.yaml,reports/{evidence.md,tdd-lock-m4.sha256}}
residual: no on_close (engine defect, documented); peer-initiated close is discovered
        lazily; a server ignoring closeServer is not observable. None of these is
        claimed as solved.
```

## M4-RESIDUAL-STEP3 EVIDENCE — real SSE capture through CDP `eventSourceMessageReceived` (ADR 0068)

```
scope:  the readable half of T-857 only. No crash marker, no flaky detector, no
        critical-scope change, no new tool/storage/retention/transport/route.
adr:    docs/adr/0068-sse-cdp-producer.md (new, 6 fields, 4 options); ADR 0064 marked
        superseded with a link to 0068; docs/architecture/08-ADR-MAP.md row updated.
producer: adapters/playwright/cdp_events.py::CdpNetworkSource — one CDP session per page
        target created at bridge attach, `Network.enable`, listeners for
        Network.responseReceived / eventSourceMessageReceived / loadingFinished /
        loadingFailed, listener removal + CDPSession.detach on teardown. A refused
        session or enable reports the bounded engine text and the sink names
        capture_reason="cdp_unavailable"; no event is invented.
join:   adapters/playwright/sse_correlator.py::SseCorrelator — exact URL equality with the
        fragment dropped, text/event-stream on both sides, ≤64 pending offers per side,
        10 s TTL relative to the newest observation, 1:1 pairing, per-link dedupe by
        SHA-256 of (event, id, data). Ambiguity -> correlation_ambiguous; an orphan CDP
        offer -> record_missing; an orphan record -> no_event_observed. Messages route
        only by their CDP requestId; a reconnect is a new link (no cross-stream dedupe).
edge:   adapters/playwright/sse_capture.py::SseCaptureBridge — registers the recorder's
        SSE response at header time (a live body is never buffered; record body reason
        "streaming"), builds one IngestFrame per callback (wire="sse",
        direction="received", opcode="text", event=eventName or "message",
        event_id=eventId, payload=data.encode("utf-8"), uid="sse:<request_id>:<n>",
        at_ms normalized once onto the session clock) and owns the close causes
        (loadingFinished -> stream_end, loadingFailed -> network_error, unexpected CDP
        detach -> capture_detached, page/session close -> the existing session_close).
store:  StreamStore.promote_capture / NetworkIngestPort.stream_capture are additive and
        sse-only (a ws or closed connection is refused with a named error); capture is
        promoted to available only by a verified link. StreamFrame gains wire,
        payload_cap_exceeded and uid; frame rows expose them; total_frames is sent +
        received (received == events for SSE, so the old sum double-counted) and
        frames(page) reports has_more. No second frame buffer/store exists.
caps:   per-kind SSE payload cap 512 KiB (frame_payload_cap, not the 64 KiB ws acceptance
        limit): an oversized event is dropped once as an id-bearing metadata row
        (payload=None, payload_cap_exceeded=true, capped++) — never sliced.
lock:   design/TDD-LOCK-M4.md section I — T-951…T-960, T-971 plus T-972…T-974 (promote
        legality, ambiguity/record_missing, timeout/detach); T-857 un-deferred by ADR
        0068 (oracle restored: exact event/id/data + send rejection). 165 entries;
        reports/tdd-lock-m4.sha256 regenerated; M4_LOCK_ENTRIES 165.
tests:  unit/test_m4_sse_cdp.py (T-951 shape, T-952 callback order, T-953 multiline/
        unicode, T-954 loadingFinished + counted late event, T-955 reconnect/Last-Event-ID,
        T-956 empty stream, T-957 producer failure, T-958 512 KiB cap + duplicate,
        T-959 ring eviction, T-960 unknown requestId, T-971 total_frames/has_more,
        promote legality, ambiguity/missing, timeout/no_event_observed, detach,
        session_close, no-CDP engine, listener removal). unit/test_m4_streams.py T-857
        rewritten to the readable-event oracle and T-867 covers honest unavailability.
        contract/test_m4_toolset.py proves the MCP shape (capture/available, wire, uid,
        has_more, total_frames, events index).
wire:   integration/test_m4_sse_capture.py (PAGEHAND_BROWSER_SMOKE=1, 1/1 green): a real
        Chromium EventSource against the loopback fixture
        (tests/fixtures/server.py `/events`, `/events-page`) produced exactly
        ("1","update",'{"n":1}'), ("2","message","line1\nline2"),
        ("3","done","Привет 🌍") in row order, capture=available, closed with
        stream_end, and page_ws(send) was TOOL_ACTION_INVALID. Default runs skip it with
        the skipped_steps row (adr 0068), never faking the wire.
gates:  tdd-lock-gate (165 entries, hash) · websocket-lifecycle-gate (extended with the
        SSE producer/join/close rules and the T-951…T-974 oracle names) ·
        param-bounds-gate · coverage-critical-100 · spec-parity-gate · evidence-block.
changed_files: src/pagehand/{domain/{stream,stream_types,stream_bounds,
        network_ingest_types}.py, ports/{network,streams}.py,
        adapters/memory/{streams,stream_state}.py,
        adapters/playwright/{cdp_events,sse_correlator,sse_capture,recorder}.py,
        application/{network_ingest,network_sse,streams,stream_views}.py,
        composition_network.py};
        tests/{unit/test_m4_sse_cdp.py,unit/test_m4_streams.py,
        unit/test_m4_checker.py,contract/test_m4_toolset.py,
        integration/test_m4_sse_capture.py,fixtures/server.py};
        {prime_check.config.yaml,scripts/prime_check.py,design/TDD-LOCK-M4.md,
        design/ARCH-M4.md,docs/{NETWORK.md,API-M4.md,TOOLSETS.md,
        adr/0064-m4-sse-capture-deferral.md,adr/0068-sse-cdp-producer.md,
        architecture/08-ADR-MAP.md},openapi/mcp-tools.yaml,
        reports/{evidence.md,tdd-lock-m4.sha256}}
residual: two simultaneous SSE connections to one URL are ambiguous (reported, never
        guessed); an event after loadingFinished is counted, not stored; the SSE response
        body is not captured; a producer failure demotes capture but keeps already
        captured frames readable; CDP is Chromium-only (Firefox/WebKit keep the honest
        no_event_source_producer reason). None of these is claimed as solved.

GUARDIAN STEP 3/4 FIXES (same slice, 2026-11-16)
f002:   the event->link race is closed both ways. `SseOfferQueue.can_buffer` accepts an
        event while a record is still pending or its CDP candidate exists; the bounded
        buffer (64 events / 64 ids) is replayed in arrival order by
        `SseCaptureBridge._replay` once the link is verified. The fixture's 0.3 s
        handshake pause is REMOVED (only the stream tail is paced so the last event does
        not race the socket close) and the real smoke stayed green 15/15.
        oracles: test_early_event_before_the_record_offer_is_replayed_in_order,
        test_event_that_races_the_cdp_offer_is_replayed_on_link,
        test_the_early_buffer_is_bounded_by_the_candidate_slots.
f003:   `CdpNetworkSource` subscribes to the CDPSession `close` event
        (`EVENT_CLOSE = "close"`) and calls `sink.on_detached()` →
        `SseCaptureBridge.detach()`: capture `unavailable`/`capture_detached`, the stream
        closes once with `capture_detached`, captured frames stay readable, no second
        `session.detach()` is issued. The websocket-lifecycle gate now requires the close
        listener and `on_detached`.
        oracles: test_cdp_session_close_event_marks_capture_detached,
        test_a_repeated_close_event_is_ignored.
f004:   arrival fence + supersede. A record is linkable only inside a 2 s observation
        window (250 ms skew tolerance for the two clocks); a newer record for the same URL
        supersedes an older expired one; stale offers are dropped and counted. The ADR
        0068 TRADE-OFF states the cost.
        oracles: test_stale_pending_record_never_links_a_later_connection,
        test_newer_record_supersedes_an_expired_pending_record,
        test_candidate_outside_the_record_window_is_dropped_as_stale.
f005:   duplicate offers are deduped by request id on both sides and counted
        (`duplicates`), so a repeated `responseReceived` can never create ambiguity or a
        double link.
        oracles: test_duplicate_pre_link_response_offer_is_counted_once,
        test_repeated_candidate_offer_counts_one_duplicate_and_keeps_one_offer.
f008:   the dead `record_missing` reason is removed (constant, ADR, API-M4, NETWORK, gate
        list). A CDP offer that never finds a record is counted by `note_missing()` as
        `missing` — there is no connection to name, so no reason is emitted.
f010:   sse_capture/sse_correlator/sse_join/sse_offers/sse_frames/cdp_events and the
        capture/close transition owners (domain/stream.py + adapters/memory/streams.py)
        are in coverage.critical_scope at 100% line+branch (109 critical files).
f011:   bounds are locked: 64/65 offers per side, 256/257 digests and closed ids, 64/65
        early events — every eviction is counted (`overflow`, `early_dropped`).
f013:   dedupe applies only to an id-bearing event; an id-less repeat (heartbeat) is a new
        frame. oracles include test_idless_repeat_is_a_new_event_and_id_bearing_repeat_is_a_duplicate.
fix_files: src/pagehand/adapters/playwright/{sse_offers,sse_join,sse_frames}.py (new),
        {cdp_events,sse_correlator,sse_capture}.py, domain/{stream,recording}.py;
        tests/unit/{test_m4_sse_join,test_m4_sse_edges}.py (new), test_m4_sse_cdp.py,
        test_m4_streams.py, fixtures/server.py;
        {prime_check.config.yaml,scripts/prime_check.py,design/TDD-LOCK-M4.md,
        docs/{NETWORK.md,API-M4.md,adr/0068-sse-cdp-producer.md,
        architecture/08-ADR-MAP.md,reasoning/2026-11-16-M4-RESIDUAL-STEP3.md,
        reviews/2026-11-16-M4-RESIDUAL-STEP3.md},openapi/mcp-tools.yaml,
        reports/{evidence.md,tdd-lock-m4.sha256}}.
lock:   design/TDD-LOCK-M4.md section I gains T-975…T-980 (178 entries; hash regenerated).
unit:   26 in unit/test_m4_sse_cdp.py (19 original + 4 fix locks + 3 race/duplicate
        oracles), 25 in unit/test_m4_sse_join.py, 23 in unit/test_m4_sse_edges.py
        -> 74 passed.
wire:   integration/test_m4_sse_capture.py with PAGEHAND_BROWSER_SMOKE=1 -> 1/1 passed
        after the fixture pause removal (15 consecutive repeats, 0 flakes).
gates:  websocket-lifecycle-gate (close listener, window, early replay, duplicate counting
        + the new oracle names) · coverage-critical-100 (109 files) · spec-parity-gate ·
        evidence-block.
```

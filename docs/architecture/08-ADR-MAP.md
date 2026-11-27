# 08 — ADR Map

**Purpose:** connect each architecture decision to the module it constrains and the tests
that prove it. ADRs are historical records; code uses the canonical names in
`TOOLSETS.md` §1.1.

---

| ADR | Decision | Primary modules | Locked tests |
|---|---|---|---|
| 0001 | Text-first page model | `domain/model`, `application/snapshot` | T-001…T-023, T-200…T-209 |
| 0002 | Stable IDs + ephemeral refs | `domain/identity`, `domain/model` | T-001…T-005, T-114, T-115 |
| 0003 | Forms first-class + semantic invoke | `domain/forms`, `domain/invoke` | T-030…T-045 |
| 0004 | MCP surface read/find/invoke/act/source | `interfaces/mcp` | T-340…T-347 |
| 0005 | Navigation-aware execution | `domain/readiness`, `application/navigation` | T-100…T-108, T-119 |
| 0006 | Action DSL, batch, native-first | `domain/actions`, `application/action` | T-109…T-115, T-348…T-354 |
| 0007 | Error taxonomy | `domain/errors` | all `err-variant` tests |
| 0008 | Profile ensure/name/attach | `application/session`, `domain/state` | T-123…T-126 |
| 0009 | Persistent runtime, warm pool, leases | `application/session`, `ports/browser` | T-240…T-247 |
| 0010 | Tabs and multi-origin | `application/session`, `domain/state` | T-210, T-211, T-274 |
| 0011 | Revisions, watch, delta | `domain/events`, `application/snapshot` | T-200…T-209 |
| 0012 | Network routes, fulfill, HAR, WS (tool split by 0059) | `application/network`, `ports/network` | T-220…T-228 |
| 0013 | Auth handoff, never bypass | `domain/handoff`, `application/handoff` | T-312…T-319 |
| 0014 | Observability artifacts | `application/observability`, `ports/trace` | T-230…T-236 |
| 0015 | Engine/device/locale + AX | `adapters/playwright`, `domain/model` | T-249, T-251…T-253 |
| 0016 | Observe, hints, scenario | `application/snapshot`, `application/extract` | T-250…T-255, T-270…T-273 |
| 0017 | Checkpoint, keepalive, lifetime | `application/session`, `application/state` | T-300…T-303, T-386 |
| 0018 | Portable profiles, key backends | `domain/state`, `adapters/keyring` | T-306, T-307, T-330, T-332 |
| 0019 | Native handoff console | `ports/handoff`, `adapters/handoff` | T-312…T-319, T-335…T-339 |
| 0020 | Live vs persisted merge | `domain/state`, `application/state` | T-308, T-309 |
| 0021 | Transport proxy/cert/auth/politeness | `domain/transport`, `adapters/transport` | T-320…T-326 |
| 0022 | Ephemeral secret handles | `domain/state`, `application/action` | T-329, T-392 |
| 0023 | Python core + Tauri companion | `composition.py`, `companion/` | T-346, T-347 |
| 0024 | Schema-driven extraction | `domain/extraction`, `application/extract` | T-355…T-366 |
| 0025 | Task runtime | `domain/task`, `application/task`, `application/job` | T-367…T-378, T-399 |
| 0026 | Consolidated 27-tool surface (30 after 0059) | `interfaces/mcp/tools`, `TOOLSETS.md` | T-340, T-341, T-375, T-376 |
| 0027 | Implementation architecture package | `docs/architecture/**`, `CODE-MAP.md` | all module cards/gates |
| 0028 | Frames, shadow DOM and CDP fallback | `adapters/playwright`, `adapters/extractor`, `domain/model` | T-033…T-035, T-122 |
| 0029–0057 | M2/M3 implementation decisions | `docs/adr/0029…0057` | see each ADR |
| 0058 | Adopt Mawyxx Prime V7.0 | repository governance / docs | `decision-log-gate`, FULL |
| 0059 | Split network into `page_net`/`page_route`/`page_ws`/`page_transport`; full=30 | `interfaces/mcp/routes_{net,route,ws,transport}`, `application/network*`, `domain/route`, `domain/stream`, `domain/transport` | T-116, T-117, T-220…T-228, T-320…T-327, T-375 |
| 0060 | Agent-visible network data is complete; logs/audit/evidence stay value-free | `application/network*`, `interfaces/mcp/routes_{net,ws,transport}`, `domain/redact` | T-061, T-225, T-334, T-393, T-394 |
| 0061 | **Superseded by 0069** — M4 deferred the crash-interrupted NDJSON marker to M5 | `adapters/memory/network.py`, `reports/evidence.md` | T-903 (historical; closed by 0069) |
| 0062 | Route precedence erratum: stable (-priority, insertion) | `domain/route.py`, `design/TDD-LOCK-M4.md` | T-840 |
| 0065 | M4 wall-clock perf P-400…P-409 deferred to M8 | `design/PERF-LOCK-M4.md`, `reports/perf-m4.json` | P-410/P-411 applied; P-400…P-409 deferred |
| 0066a | M4 critical-scope residual narrowing; M5 raises the security/parser files to 100% | `prime_check.config.yaml`, `reports/m4.md`, `reports/evidence.md` | coverage-critical-100 + targeted M4 tests |
| 0066b | M4 transport policy reaches traffic; redirects resolve before egress | `application/transport*.py`, `application/route_lifecycle.py`, `adapters/playwright/*`, `domain/route_policy.py` | T-868…T-871, T-895 |
| 0063 | **Superseded by 0067** — `page_ws(send/close)` was a local-only write with real transmit deferred to M5 | `application/streams.py`, `application/network_ingest.py`, `docs/API-M4.md`, `docs/NETWORK.md`, `openapi/mcp-tools.yaml` | T-859, T-862 (historical) |
| 0067 | Real `page_ws` transmit/close through Playwright 1.61 `route_web_socket`: one producer per direction, forward-before-record, `NETWORK_TRANSMIT_UNAVAILABLE` instead of a local frame; `on_close` unusable (engine `KeyError('code')`), wire close detected on the next write | `ports/streams.py`, `application/stream_transmit.py`, `application/streams.py`, `adapters/playwright/{socket_bridge,socket_wire,socket_sink,recorder,page_routes}.py`, `application/session*.py`, `composition_network.py`, `docs/{NETWORK.md,API-M4.md,TOOLSETS.md}`, `openapi/mcp-tools.yaml` | T-859, T-862, T-942…T-950, `test_real_ws_transmit_and_close_reach_the_server` |
| 0064 | **Superseded by 0068** — SSE event capture (`eventSourceMessageReceived`) was deferred to M5; the connection registered capture=unavailable | `application/network_ingest.py`, `domain/network_ingest_types.py`, `application/streams.py` | T-857, T-867 (historical) |
| 0068 | Real SSE capture through CDP `Network.eventSourceMessageReceived`: one CDP session per page target, bounded exact-URL+mime 1:1 join (64/side, 10 s TTL), `promote_capture` to available only on a verified link, named unavailability otherwise, 512 KiB per-event cap, close causes `stream_end`/`network_error`/`capture_detached`/`session_close` | `adapters/playwright/{cdp_events,sse_correlator,sse_capture,recorder}.py`, `domain/{stream,stream_types,stream_bounds,network_ingest_types}.py`, `adapters/memory/{streams,stream_state}.py`, `ports/{network,streams}.py`, `application/{network_ingest,network_sse,streams,stream_views}.py`, `composition_network.py`, `docs/{NETWORK.md,API-M4.md,TOOLSETS.md}`, `openapi/mcp-tools.yaml` | T-857, T-951…T-960, T-971, `test_real_sse_events_are_readable_and_close_on_stream_end` |
| 0069 | Recording supervisor: one OS lock per disk root, atomic `recording.state.json` marker, bounded tail repair after the last newline, recovered in-flight ids in `page_net(stats)`/`page_meta(health)`; process-crash safe, not power-loss safe | `ports/recording.py`, `application/recording.py`, `adapters/fs/recording_state.py`, `application/{network,network_health,network_retention}.py`, `composition_recording.py`, `docs/{NETWORK.md,API-M4.md}`, `openapi/mcp-tools.yaml` | T-903, T-961…T-967, `test_m4_recording_crash.py`, `test_recording_state.py` |
| 0070 | SecureFile is the one at-rest protection owner: verified POSIX mode · verified Windows protected DACL, read-back after every write, fail closed | `adapters/fs/secure_file.py`, `adapters/win/acl_backend.py`, `adapters/win/acl_native.py`, `domain/secure_file.py`; gates `path-escape-gate` (one mode/ACL owner + harden/verify per writer) and `ffi-safety-gate` (Win32 handles/RAII) | `test_secure_file_policy`, `test_secure_file_posix`, `test_secure_file_disk`, `test_secure_file_windows_fake`, `test_secure_file_profile_home`, `tests/security/test_secure_file_real` |
| 0071 | Flaky detector N=10 separate processes with two bounded profiles: `pr` = the whole `tests/unit` (180 s per run / 720 s total), `nightly` = unit+integration+contract+security (600 s / 2400 s); `PAGEHAND_FLAKY_PROFILE` replaces the free-form suite env, budget floor `waves × per_run + slack` rejects zero-slack configs, headroom FAILs above 0.9 × per_run, reports are `flaky.json` / `flaky-nightly.json` | `prime_check.config.yaml` (`flaky_detector`), `scripts/prime_check.py` (`_flaky_settings`, `_flaky_settings_problems`, `_flaky_waves`, `_flaky_min_total_budget`, `_flaky_report_path`, `check_flaky`), `.github/workflows/ci.yml` (flaky job), `.github/workflows/nightly.yml` | `test_flaky_runner` (profiles, budget floor, headroom, legacy fallback), `test_m4_checker` (`on:`/`True` trigger parser, headroom gate), `flaky-detector` gate |
| 0072 | Downloads are browser-initiated and land in a quarantine jail: `page_capture(downloads/download_save/download_delete/download_policy)` + `page_wait_for(download)`; any extension, no URL fetch, no execution/upload, caps/quota/retention, verified `0600`/DACL; `capture` becomes 24 of 26 implemented, `full=30` stays UNMET | `domain/download*.py`, `ports/downloads.py`, `application/downloads.py`, `application/download_audit.py`, `adapters/playwright/download_bridge.py`, `adapters/fs/downloads.py`, `interfaces/mcp/{contract_capture,routes_capture,server_capture}.py`, `composition_capture.py`, `docs/{CAPTURE,API-DOWNLOADS,TOOLSETS,EVENTS}.md`, `openapi/mcp-tools.yaml` | T-1000…T-1056, T-325/T-238 (amended by 0072), `test_m5_capture_toolset`, `test_m5_downloads`, `test_m5_download_store`, `test_m5_download_bridge`, `test_m5_download_name`, `test_m5_download_state`, `test_m5_session_downloads`, `test_m5_composition_downloads`, `test_m5_checker` |
| 0029 | M2 revision, snapshot cache and delta window | `domain/events`, `domain/revision`, `application/revision`, `cache`, `delta`, `snapshot` | T-200…T-209 |
| 0030 | M2 typed extraction + schema registry | `domain/extraction*`, `application/extract*`, `application/schemas` | T-355…T-366, T-398 |
| 0031 | M2 task, dispatch, artifacts and fixed surface | `domain/task`, `application/task*`, `job*`, `dispatch`, `artifacts` | T-367…T-378, T-399 |
| 0032 | M2 events omit request/response until adapter signal | `application/events`, `ports/events`, `domain/events` | T-204, T-206 |
| 0033 | M2-FIX1 view-independent revision + canonical cache | `application/revision`, `application/snapshot`, `application/cache` | T-200…T-205 |
| 0034 | M2 perf oracle deferral (P-203/T-209) | `design/PERF-LOCK-M2.md`, `application/snapshot` | P-203, T-209 |
| 0035 | Post-claim fatal errors commit "unknown" | `application/task_sweep`, `application/invoke_service`, `application/dispatch` | T-369, T-370 |
| 0036 | `regex` engine with wall-clock match timeout | `domain/regex`, `domain/extraction_parse` | T-355…T-366 (regex cases) |
| 0037 | M2 performance entries deferred, not fake-measured | `design/PERF-LOCK-M2.md`, `reports/evidence.md` | P-200…P-205 |
| 0038 | Artifacts may hold PII; retention + explicit delete | `application/artifacts`, `adapters/fs/artifacts` | T-398, `test_m2_artifacts` |
| 0039 | gitleaks-history outside CI image; sunset M8 | `.github/workflows/ci.yml`, `reports/evidence.md` | `gitleaks-history` skip row |
| 0040 | mutation-critical deferred; invariants are the oracle | `tests/`, `design/TDD-LOCK-M2.md` | `mutation-critical` skip row |
| 0041 | Dispatch is explicit state, never inferred from an error code | `application/act_exec`, `act_batch`, `act_result`, `act_dispatch`, `dispatch` | T-369, T-370, `test_fix5_dispatch`, `test_concurrency` |
| 0042 | `page_read` stays ungated by the auth aspect | `application/auth`, `interfaces/mcp/tools` | T-209, `test_fix4_auth_gate` |
| 0043 | SQLite schema versioned; profile state is ciphertext-only | `adapters/sqlite/*`, `domain/profile`, `application/profiles` | T-312…T-339, `test_m3_profile_sqlite` |
| 0044 | Key chain keyring→file→dev env; AAD excludes key_id; rewrap rotation | `adapters/crypto/*`, `application/keys` | T-300…T-309, `test_m3_keys` |
| 0045 | Encrypted state vault; live-wins merge; carrier `persistent\|unsupported` | `domain/state`, `application/state`, `adapters/playwright/state`, `adapters/sqlite/state` | T-210…T-218, T-308/T-309, T-333, `test_m3_state`, `test_m3_state_sqlite` |
| 0046 | Pure checkpoint policy + explicit tick; session phase graph; read/write leases | `domain/checkpoint`, `domain/lease`, `application/checkpoint`, `application/leases`, `application/session` | T-300…T-303, T-386…T-389, `test_m3_checkpoint`, `test_m3_leases` |
| 0047 | State toolset (`core` 16 + 3), filtered router/server, passphrase bundle | `interfaces/mcp/{contract,tools,server,server_state,routes_profile,routes_state}`, `application/{bundles,storage,profile_admin}`, `domain/bundle` | T-618…T-622, T-624, `test_m3_toolset`, `test_m3_export` |
| 0048 | Memory-only secret handles; origin/field bound, single use | `domain/secret`, `application/secrets`, `ports/secret_source`, `interfaces/mcp/routes_state` | T-391/T-392, T-623, `test_m3_secrets` |

## Rules

- An architecture change that contradicts an ADR requires a new ADR + update to this table.
- An ADR may name legacy per-verb tools; code uses canonical names.
- A module touched by an ADR must have at least one locked test linked to it.
- Adding a new ADR updates `docs/design/README.md`, this table and the owning module card.

---

*End of 08-ADR-MAP.*

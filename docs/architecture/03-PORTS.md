# 03 — Ports, Adapters, Composition

**Derives:** `A06` DI and Ports · `A35` Contract Surface · `A36` Live Surface
**Enforced by:** `port-surface-gate` · `composition-root-gate` · `port-test-double-gate` ·
`live-surface-gate` · `dto-boundary-gate`

A port exists only when a use case performs I/O and needs a test double. One implementation
is not a reason to skip a port. A port without a Fake and a call site is decoration.

---

## 1. Port laws

- Port signatures use domain DTOs only; no Playwright, SQLite, keyring, MCP or `Any`.
- Application depends on the port; adapters implement it.
- Concrete adapters are constructed only in `composition.py`.
- Every outbound port has a Fake in `tests/fakes/`.
- Every port is constructed once and called from application code (`live-surface-gate`).
- Adapters translate infrastructure failures into `PageHandError`; they never decide
  `retryable`.
- Adapters contain no business policy: no retry, no validation, no redaction decisions.

## 2. Port card format

```
### PortName
- Purpose: one sentence
- Methods: names + DTOs
- Fake: tests/fakes/...
- Adapter: adapters/...
- Called from: application/...
- Errors: which PageHandError codes
- Gate: port-surface / live-surface
```

## 3. Outbound ports

### BrowserDriver
- Purpose: own the browser process, contexts, pages and native actions.
- Methods: `launch`, `close`, `new_context`, `new_page`, `goto`, `act`, `evaluate`,
  `screenshot`, `pdf`, `start_trace`, `stop_trace`, `start_video`, `stop_video`.
- Fake: `FakeBrowserDriver` with scripted pages/navigation/errors.
- Adapter: `adapters/playwright/driver.py` (+ `cdp.py` fallback).
- Called from: `application/session.py`, `action.py`, `navigation.py`, `observability.py`.
- Errors: `BROWSER_UNAVAILABLE`, `BROWSER_CRASHED`, `BROWSER_DEGRADED`, `CDP_DISCONNECTED`,
  `PAGE_NAVIGATION_FAILED`, `ACTION_FAILED`.
- Gate: `live-surface-gate`.

### PageEvents
- Purpose: navigation, DOM, console, pageerror, request/response, dialog, download, crash.
- Methods: `subscribe`, `unsubscribe`, `drain`.
- Fake: `FakePageEvents`.
- Adapter: `adapters/playwright/recorder.py`.
- Called from: `application/navigation.py`, `snapshot.py`, `observability.py`.
- Errors: `CDP_DISCONNECTED`, `BROWSER_CRASHED`.

### PageExtractor
- Purpose: inject the versioned extractor and return raw page data.
- Methods: `extract(tab, options)`, `ax(tab)`, `extract_schema(tab, schema)`.
- Fake: `FakePageExtractor`.
- Adapter: `adapters/extractor/js.py`, `schema.py`, `bundle/`.
- Called from: `application/snapshot.py`, `extract.py`.
- Errors: `PAGE_SNAPSHOT_FAILED`, `FRAME_UNAVAILABLE`, `SHADOW_ROOT_CLOSED`,
  `EXTRACT_*`, `EVAL_BLOCKED` (eval only).
- Gate: extractor hash + version test.

### ProfileStore
- Purpose: profile metadata and encrypted state lifecycle.
- Methods: `ensure`, `get`, `list`, `clone`, `reset`, `delete`, `manifest`, `export`, `import`.
- Fake: `InMemoryProfileStore`.
- Adapter: `adapters/sqlite/profiles.py` + `adapters/keyring/secrets.py`.
- Called from: `application/session.py`, `state.py`.
- Errors: `PROFILE_NOT_FOUND`, `PROFILE_BUSY`, `PROFILE_EXISTS`, `STATE_CORRUPT`.

### SecretStore
- Purpose: keyring/encrypted-file/KMS/dev secrets and ephemeral handle table.
- Methods: `get`, `put`, `delete`, `create_handle`, `resolve_handle`, `delete_handle`.
- Fake: `InMemorySecretStore`.
- Adapter: `adapters/keyring/secrets.py`.
- Called from: `application/state.py`, `action.py`.
- Errors: `KEYRING_UNAVAILABLE`, `KEY_BACKEND_UNAVAILABLE`, `SECRET_ORIGIN_MISMATCH`.

### ArtifactStore
- Purpose: bounded, path-jailed artifacts with `0600`.
- Methods: `write`, `read`, `list`, `delete`, `stat`.
- Fake: `InMemoryArtifactStore`.
- Adapter: `adapters/fs/artifacts.py`.
- Called from: `application/capture.py`, `observability.py`, `extract.py`, `task.py`.
- Errors: `ARTIFACT_TOO_LARGE`, `LIMIT_EXCEEDED`, `POLICY_BLOCKED`.

### TraceStore
- Purpose: trace/video/timeline/failure bundles and retention.
- Methods: `start_trace`, `stop_trace`, `start_video`, `stop_video`, `timeline`, `failure_bundle`, `retain`.
- Fake: `InMemoryTraceStore`.
- Adapter: `adapters/fs/trace.py`.
- Called from: `application/observability.py`.
- Errors: `ARTIFACT_TOO_LARGE`, `RETENTION_EXPIRED` (mapped).

### HandoffConsole
- Purpose: native/loopback console, one-time tokens, return/timeout.
- Methods: `open`, `attach`, `return_control`, `abort`, `events`, `status`.
- Fake: `FakeHandoffConsole`.
- Adapter: `adapters/handoff/console.py`, `tokens.py`.
- Called from: `application/handoff.py`.
- Errors: `HANDOFF_UNAVAILABLE`, `HANDOFF_DENIED`, `HANDOFF_TOKEN_INVALID`,
  `HANDOFF_FAILED`, `HANDOFF_RESULT_EXPIRED`.

### TransportProvider
- Purpose: per-profile proxy, TLS client cert, Basic/NTLM, politeness.
- Methods: `apply(context, policy)`, `classify(response)`, `retry_after(response)`.
- Fake: `FakeTransportProvider`.
- Adapter: `adapters/transport/proxy.py`, `certs.py`, `http_auth.py`.
- Called from: `application/transport.py`.
- Errors: `PROXY_UNAVAILABLE`, `TLS_CLIENT_CERT_INVALID`, `HTTP_AUTH_UNSUPPORTED`,
  `RATE_LIMITED`, `ROBOTS_DISALLOWED`.

### NetworkRecorder
- Purpose: request/response/WS/SSE rings, filters, complete HAR/NDJSON export.
- Methods: `record`, `query`, `clear`, `export`.
- Fake: `InMemoryNetworkRecorder`.
- Adapter: `adapters/playwright/recorder.py`.
- Called from: `application/network.py`, `application/network_export.py`,
  `application/routes.py`, `application/streams.py`.
- Errors: `LIMIT_EXCEEDED`, `ARTIFACT_TOO_LARGE`.

### DownloadTransfer / DownloadSink / DownloadStore
- Purpose: browser-initiated downloads — one transfer object, the lifecycle sink the
  Playwright bridge calls, and the quarantine jail that is the only writer of published
  bytes (ADR 0072).
- Methods: `DownloadTransfer.suggested_filename/url/path/failure/save_as/delete/cancel`;
  `DownloadSink.on_observed/on_completed/on_failed/on_aborted`;
  `DownloadStore.prepare_staging/release_staging/temp_path/publish/discard/probe/delete/
  delete_all/usage/sweep`.
- Fake: scripted transfers and a fake sink in `tests/unit/test_m5_download_bridge.py`;
  the jail is exercised against a real temporary directory (`tests/unit/test_m5_download_store.py`).
- Adapter: `adapters/playwright/download_bridge.py` (transfer), `adapters/fs/downloads.py`
  (`FsDownloadStore`), `adapters/fs/download_{jail,publish,scan}.py` (name/hash/protection).
- Called from: `application/downloads.py`, `download_ops.py`, `download_delete.py`,
  `download_wait.py`, `download_sinks.py`.
- Errors: `DOWNLOAD_BLOCKED`, `DOWNLOAD_LIMIT`, `DOWNLOAD_EXPIRED`, `DOWNLOAD_NOT_FOUND`,
  `DOWNLOAD_FAILED`, `PATH_ESCAPE`, `CONFIG_INVALID`.
- Gate: `live-surface-gate` (the three Protocols are constructed once in
  `composition_downloads.py` and called from the application mixins).

### EventBus
- Purpose: in-process event delivery for watch/subscriptions.
- Methods: `publish`, `subscribe`, `unsubscribe`, `drain`.
- Fake: `InMemoryEventBus`.
- Adapter: in-process implementation.
- Called from: `application/snapshot.py`, `network.py`, `observability.py`.
- Errors: `LIMIT_EXCEEDED`.

### Clock / Sleeper / IdGenerator
- `Clock.now()`, `Clock.monotonic()`.
- `Sleeper.sleep_ms(ms)`.
- `IdGenerator.session()`, `tab()`, `snapshot()`, `request()`, `watch()`, `scenario()`,
  `task()`, `job()`, `handoff()`.
- Fakes: `FakeClock`, `FakeSleeper`, `SeqIdGenerator`.
- Adapters: `adapters/system/clock.py`, `ids.py`.
- Called from: all application modules; domain never sees them.

## 4. Inbound port

### McpTools
- Purpose: the only inbound transport adapter.
- Methods: one per canonical group tool; `action`/`mode` dispatch validated before use case.
- Fake: not needed; contract tests call the real server with a fake `App`.
- Implementation: `interfaces/mcp/tools.py`.
- Rules: strict schema, annotations, example, `TOOL_DISABLED`, `TOOL_ACTION_INVALID`.

## 5. Fakes

Required in `tests/fakes/`:

- `FakeBrowserDriver` — scripted navigation, DOM snapshots, action outcomes, crash/timeout.
- `FakePageEvents` — deterministic event sequence.
- `FakePageExtractor` — fixed model per fixture; supports unavailable frame/shadow.
- `InMemoryProfileStore` — profiles/state, clone/reset/delete.
- `InMemorySecretStore` — refs/handles/TTL.
- `InMemoryArtifactStore` — path jail + size cap.
- `InMemoryTraceStore` — trace/video/timeline metadata.
- `FakeHandoffConsole` — return/timeout/abort/detach.
- `FakeTransportProvider` — proxy/cert/auth/politeness.
- `InMemoryNetworkRecorder` — rings, filters, HAR.
- Download doubles — a scripted `DownloadTransfer`/sink in `tests/unit/test_m5_download_bridge.py`
  and a real temporary-directory `FsDownloadStore` (the jail is the unit under test, not a fake).
- `InMemoryEventBus` — deterministic delivery.
- `FakeClock`, `FakeSleeper`, `SeqIdGenerator`.

Fakes implement ports, not concrete adapters. A fake that reimplements business rules is a
defect (`A39`).

## 6. Composition root

`composition.py` is the only wiring point:

```
build_app(config) -> App:
  config = load_config()
  clock = SystemClock() or FakeClock()
  ids = SystemIdGenerator() or SeqIdGenerator()
  profiles = SqliteProfileStore(...) or InMemoryProfileStore()
  secrets = KeyringSecretStore(...) or InMemorySecretStore()
  artifacts = FsArtifactStore(...) or InMemoryArtifactStore()
  trace = FsTraceStore(...) or InMemoryTraceStore()
  handoff = ConsoleBridge(...) or FakeHandoffConsole()
  transport = TransportProvider(...) or FakeTransportProvider()
  driver = PlaywrightDriver(...) or FakeBrowserDriver()
  events = PlaywrightRecorder(...) or FakePageEvents()
  extractor = InjectedExtractor(...) or FakePageExtractor()
  bus = InProcessEventBus(...) or InMemoryEventBus()
  use_cases = build_use_cases(...)
  mcp = build_mcp_server(use_cases, config)
  return App(mcp=mcp, close=...)
```

Rules:

- no module outside `composition.py` constructs an adapter;
- production and test differ only by injected fakes;
- `App.close()` drains sessions, saves checkpoints, closes browser and stores;
- composition validates config and fails closed (`CONFIG_INVALID`);
- composition never reads page content or secrets for policy.

## 7. Error translation

Adapters catch known infrastructure exceptions and immediately raise a domain
`PageHandError` with context. They never:

- retry a write;
- decide `retryable`;
- log raw values;
- return `None` on failure;
- swallow an exception.

Application maps domain errors to the response envelope through `domain/errors.py`.

## 8. Live-surface checklist

For every port:

- [ ] declared in `ports/`;
- [ ] constructed in `composition.py`;
- [ ] called from at least one application module;
- [ ] has a Fake;
- [ ] has a contract test;
- [ ] has an error-translation test;
- [ ] has a “not constructed outside composition” gate.

---

*End of 03-PORTS.*

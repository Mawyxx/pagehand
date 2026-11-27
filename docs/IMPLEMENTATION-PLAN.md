# IMPLEMENTATION PLAN — milestones, gates, exit criteria

**Status:** design · **Tier:** PRIME+ · **SSOT for:** delivery order, milestone exits,
gate mapping. `TDD-LOCK-pagehand.md` owns the tests; this file owns sequencing.

**Rule:** no feature work before the runtime + readiness gates are green. No milestone is
"done" without `prime_check` exit 0 and an evidence block.

---

## 1. Critical path

```
M0 runtime + readiness
  → M1 model + identity + forms + invoke/act
    → M2 events/watch/diff/observe + task runtime/foreach/collect/jobs
      → M3 state/profiles/storage/checkpoint/auth/key backends
        → M4 network/routes/HAR/WS/transport/politeness
          → M5 observability/capture/durable export
            → M6 tabs/multi-origin/leases/recovery/engine
              → M7 ergonomics/AX/health/handoff
                → M8 hardening/perf/evidence
```

M0 and M1 are sequential. M2–M5 may overlap only after M1 is green. M6 depends on M0
(runtime) and M3 (profiles). M7 depends on M2 (observe) and M5 (capture).

---

## 2. Milestones

### M0 — Runtime, readiness, text

**Scope:** BrowserSupervisor, SessionRegistry, Session/Tab, NavigationSupervisor,
ReadinessGate, OperationRunner (read/write classes), `page_session(action=open|close|list)`,
`page_read(mode=snapshot)`, `page_read(mode=text)`, `page_wait_for`, error taxonomy, trace journal,
`page_capabilities` + `PAGEHAND_TOOLSET=core` exposure.

**Exit:**
- FOCUS gates green (`ARCH` §16);
- `STABILITY.md` S1–S8 hold on fixtures;
- no `Execution context destroyed` reaches the agent;
- no `TEXT: (empty)` while loading;
- `T-100…T-108`, `T-119`, `T-127`, `T-128`, `T-130`, `T-340`, `T-341`, `T-346`, `T-347` green;
- evidence block with coverage 100% on readiness/errors.

### M1 — Model, identity, forms, invoke

**Scope:** stable `element_id`, structured attributes, text blocks, forms, `page_read(mode=form)`,
`page_invoke`, `page_act` DSL, click-and-wait, batch/partial, native-first actions.

**Exit:**
- `T-001…T-023`, `T-030…T-045`, `T-109…T-115`, `T-348…T-354`, `T-400…T-402`,
  `T-405` green;
- AC-001…AC-007 green;
- `tdd-lock-gate`, `intent-lock-gate`, `err-variant-gate` green;
- no eval needed for click/fill/select/check/press.

### M2 — Events, watch, diff, observe

**Scope:** `page_revision`, cache, delta, `page_read(mode=watch)`, `page_read(mode=events)`, `page_read(mode=diff)`,
`page_read(mode=observe)`, `page_read(mode=find)`, `page_read(mode=outline)`, subscriptions, **schema-driven
`page_extract` + schema registry + action+extract**, **task runtime (`page_task`,
`page_foreach`, `page_collect`, `page_job`, `page_reconcile`)**, context budget, artifacts.

**Exit:**
- `T-103`, `T-105`, `T-116…T-120`, `T-200…T-209`, `T-355…T-378`, `T-398` green;
- 50-item task ≤3 calls; resume/ledger correct;
- `page_read(mode=observe)` p95 ≤ 300 ms cached, ≤ 800 ms cold;
- table extraction 1k rows p95 ≤ 500 ms; no full text returned;
- context budget enforced; large results artifacts;
- watch overhead ≤ 5% CPU on idle page;
- MCP subscription and pull delivery agree.

### M3 — State, profiles, storage, auth handoff

**Scope:** `page_profile(action=ensure|get|clone)`, multi-origin/SSO cookie scope, cookies,
localStorage/sessionStorage, **IndexedDB/CacheStorage via persistent context only**,
key backends, state export/import/portability, encryption, live↔disk merge,
**checkpoint/keepalive API + barrier**, **handoff protocol + `url_fallback` console**,
secret handles (origin-bound), OAuth token-rotation policy.

**Explicit boundary:** M3 ships the pause/resume **API**, blocking/deferred handoff and
the loopback `url_fallback` page. The Tauri native console is M7.

**Exit:**
- `T-123…T-126`, `T-132`, `T-210…T-219`, `T-300…T-312`, `T-329…T-334`, T-342…T-344,
  T-389…T-392 green;
- no plaintext state; tamper fails closed; no keyring still works via encrypted_file;
- checkpoint/keepalive API records last URL; merge deterministic;
- SSO/partitioned cookies follow policy; profile export/import/clone works;
- blocking handoff + url_fallback works for a local login fixture; no credential storage;
- profile status derived and consistent.

### M4 — Network toolset

**Scope:** `page_net` records/filters/bodies/summary/stats/clear/export, `page_route`
add/list/remove/clear with block/fulfill/redirect/header/delay, `page_ws`
connections/frames/send/close for WS and SSE, `page_transport`
status/set_proxy/clear_proxy/set_client_cert/set_basic_auth/clear_basic_auth, HAR/NDJSON,
durable recording, `network_seq` in `page_act`/`page_invoke`, real `request`/`response`
events, politeness/429, robots, per-profile proxy/client cert/HTTP auth. The M3 SSO/origin
allowlist is preserved and cannot be widened by a route rule. Agent-visible network data is
complete and unmasked (headers, bodies, frame payloads, HAR/NDJSON); logs/audit/trace/evidence
remain value-free (ADR 0060). Network is a separate toolset: core stays 16, state 19, network
adds four (23), full 30.

**Explicit boundary:** no replay, no raw HTTP client, no scope guard, no identity matrix, no
findings, no fuzz. Arbitrary HTTP calls stay in the agent's terminal. `page_net` is not a
`page_read` mode.

**Exit:**
- `T-116`, `T-117`, `T-220…T-228`, `T-320…T-324`, `T-326`, `T-345` green;
  (`T-325` downloads and `T-327` history/timeline export are M5 owners and are not claimed by M4.)
- `page_net` filters and `since_seq` are exact; headers and bodies are complete, bodies are
  paged and bounded per page;
- block/fulfill/redirect/header proven by fixture and audited;
- `page_ws` frames are bounded but payloads are returned by default, drops reported;
- HAR/NDJSON contains complete headers/bodies, is local-only and protected (POSIX `0600` / Windows protected DACL, verified); no upload;
- `page_transport(status)` returns proxy/Basic-auth values, never private key material;
- logs/audit/trace/evidence contain no secret value even though the tool result does;
- 429 retries reads only; writes not retried; robots opt-in;
- `page_act`/`page_invoke` return `network_seq` only; events `request`/`response` are real;
- `network` profile exposes 23 tools and `full` exposes 30;
- no secrets in logs/trace/audit/evidence.

### M5 — Observability and capture

**Scope:** trace/video/timeline, failure artifacts, metrics, screenshot/PDF, downloads,
uploads, permissions.

**Exit:**
- `T-135`, `T-230…T-239` green;
- artifacts protected (POSIX `0600` / Windows protected DACL, verified), bounded, retention works;
- failure bundle excludes bodies/storage by default;
- download quarantine and upload jail proven.

### M6 — Tabs, multi-origin, leases, recovery, engine

**Scope:** tabs, popups, leases, **recovery integration of the M3 checkpoint API**, crash
classes, engine/device/locale, persistent context, health.

**Explicit boundary:** M3 owns the checkpoint/keepalive API and state merge; M6 owns crash
recovery, manifest restore and persistent-context integration.

**Exit:**
- `T-240…T-249`, `T-274`, `T-300…T-305`, `T-386…T-388` green;
- browser crash → sessions interrupted → recover;
- recovery restores the last checkpoint (last URL/tabs); persistent context keeps IndexedDB;
- lease conflict returns `SESSION_LEASED`; force audited; lease pinned during action/handoff;
- no default hard lifetime kill; idle suspension checkpoints and resumes; active tasks are
  never suspended mid-item; an optional operator cap is recoverable (`SESSION_EXPIRED`);
- tabs isolated; popups explicit;
- recovery restores tabs/cookies, not form state.

### M7 — Ergonomics, AX, health

**Scope:** `page_read(mode=ax)`, `page_meta(mode=health)`, `page_meta(mode=metrics)`, error hints, tool descriptions,
structuredContent, progress, cancellation, resources, **Tauri native handoff console**
(M3 already shipped blocking protocol + `url_fallback`).

**Exit:**
- `T-250…T-255`, `T-270…T-273`, `T-312…T-319`, `T-335…T-339` green;
- every tool has an example;
- every error has `hint` + `suggested_tool`;
- handoff is blocking, returns only terminally, detach/attach safe, native button not spoofable;
- scenario record/replay works and fails closed on drift;
- cancellation aborts within grace; no zombie state.

### M8 — Hardening and evidence

**Scope:** perf/load/soak, security sweep, e2e flows, packaging, docs, evidence.

**Exit:**
- `T-080…T-082`, `T-260…T-269`, `T-327`, `T-328`, `T-379…T-385`, `T-393…T-397`,
  `T-399` green;
- snapshot p95 budgets met on 1k/10k elements; context budget enforced;
- 2h task with crash/handoff/429 resumes without duplicate writes;
- soak 1 h no leak; spike recovers;
- full security suite green; prompt-injection fixture inert; egress/SSRF blocked;
- `prime_check` FULL exit 0 + evidence block;
- package installs and runs from a clean environment.

---

## 3. Gate mapping

| Milestone | Mandatory gates |
|---|---|
| M0 | `lint` · `typecheck` · `import-graph-gate` · `port-surface-gate` · `composition-root-gate` · `err-variant-gate` · `no-swallow-gate` · `param-bounds-gate` · `coverage-critical-100` |
| M1 | + `tdd-lock-gate` · `intent-lock-gate` · `test-taxonomy-gate` · `behavior-ssot-gate` · `live-surface-gate` |
| M2 | + `test-quality-gate` · perf smoke |
| M3 | + `gitleaks-history` · `no-secrets` · `path-escape-gate` · `upload-safety-gate` |
| M4 | + `retry-policy-gate` · `metrics-cardinality-gate` · `log-sampling-gate` |
| M5 | + `secret-validation-gate` · artifact retention test |
| M6 | + `async-safety-gate` · `immutability-gate` · recovery tests |
| M7 | + `checker-integrity-gate` · contract snapshots |
| M8 | + `perf-budget-gate` · `load-test-gate` · `mutation-critical` (invariants) |

---

## 4. Definition of Done (per milestone)

- TDD-LOCK entries green; failures were for the right reason.
- `prime_check --diff` and FULL exit 0.
- Coverage: critical scope 100% line+branch; rest ≥90%.
- `taxonomy_families` complete or honest `N/A(absent-trigger)`.
- `surface` live (ports constructed + called).
- No swallowed errors; every named error provoked by a test.
- No secrets in logs/audit/evidence.
- Trace/history bounded; artifact caps enforced.
- Evidence block pasted; `steps_green = registered − skipped`.
- Docs updated in the same change set (SSOT, no duplicate rules).

---

## 5. Risk register

| Risk | Impact | Mitigation |
|---|---|---|
| Navigation races still leak | P0 | readiness gate + fixtures; no raw evaluate |
| Write double-submit | P0 | dispatch-once; `ACTION_OUTCOME_UNKNOWN`; no auto-retry |
| Huge DOM blows memory | P1 | CDP DOMSnapshot + caps + pagination + cache |
| Event/watch overhead | P1 | coalescing; bounded rings; perf test |
| Secret leakage via trace/video | P1 | protected leaf, sensitive marker, retention, no upload |
| Auth/human handoff deadlocks or spoofed UI | P0 | native console, one-time token, timeout, paused state |
| Companion delivery/signing/maintenance | P1 | M3 ships `url_fallback`; M7 ships signed Tauri bundles; no untrusted auto-update |
| Multi-agent lease bugs | P1 | lease TTL, force audit, conflict tests |
| Browser crash loses sessions | P1 | checkpoint/manifest, recover, interrupted marking |
| Hard session lifetime kills long work | P0 | no default hard lifetime; idle suspends; active task/job pin |
| TTL auto-delete removes a live profile | P0 | auto-purge off by default; explicit delete only |
| No keyring on CI/Docker | P1 | encrypted_file backend, no plaintext fallback |
| Persistent context plaintext on disk | P1 | POSIX `0700` / Windows protected DACL (verified), explicit opt-in, delete/export policy |
| Live/disk merge conflict | P1 | live-wins merge, checkpoint_seq, atomic |
| Proxy/cert/auth secrets leak | P1 | secret store, no logs, TLS always on |
| 429/Retry-After or accidental DoS | P1 | per-origin politeness, reads-only retry |
| Schema extraction ReDoS/type errors | P1 | declarative schema, server-side regex timeout, typed validation |
| Tool sprawl | P2 | groups, defaults, `page_read(mode=observe)` |
| Gate theatre | P0 | `checker-integrity-gate`, no `return GREEN` |

---

## 6. Explicit non-goals (for now)

- CAPTCHA/MFA solving or bypass.
- Hidden CSRF token replay into HTTP.
- Multi-tenant isolation / SaaS control plane.
- Mobile native app automation.
- Arbitrary JS execution by default.
- Full HTML as primary representation.
- LLM/ML inference inside the server; the agent is the only source of intelligence.

Revisit only with an ADR and a trigger.

---

*End of IMPLEMENTATION PLAN.*

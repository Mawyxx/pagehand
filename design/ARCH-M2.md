# ARCH — M2 (events, extract, tasks)

**Tier:** PRIME+ · **adoption_mode:** greenfield · **Status:** accepted (PHASE 0.5) ·
M2 implemented and re-verified by M2-FIX6

## Context map
- Capability slices (logical, layer-first Skin preserved): `read-model` · `extraction` ·
  `task-runtime` · `jobs-reconcile`.
- Dependency direction stays `presentation → application → domain`; `application → ports`;
  adapters implement ports; `composition.py` is the only wiring root. No package-tree move.

## Modules and owners
| Concern | Owner | Layer |
|---|---|---|
| revision | `RevisionService` + `PageSignature` (`ports.browser`) | application/domain |
| cache | `SnapshotCache` | application |
| delta | `DeltaService` | application |
| events/watch | `EventService` + `domain.events` | application/domain |
| observe projection | `ObserveProjector` + `ContextBudget` | application/domain |
| find/outline/ax | `domain.find` / `domain.outline` / extractor `ax()` | domain/ports |
| schema registry | `SchemaRegistry` + `ports.schemas` | application/ports |
| typed extraction | `ExtractionPipeline` + `ExtractionIndex` | application |
| task/resume | `domain.task.Task` + `TaskLedger` + `TaskStore` | domain/application |
| task sweep | `TaskRunner` + `run_sweep` + `task_item` | application |
| collect | `CollectService` | application |
| job | `domain.job.Job` + `JobStore` + `JobService` runner | domain/application |
| dispatch/idempotency | `DispatchLedger` + `claim_batch` | application |
| reconcile | `ReconcileService` | application |
| artifacts | `ArtifactService` + `ports.artifacts` + `FsArtifactStore` | application/ports/adapters |
| act response | `build_payload` + `act_result`/`act_helpers` | application |
| act batch state | `act_batch` + `act_dispatch` | application |
| read modes | `ReadRouter` | application |
| safe regex | `SafeRegex` | domain |
| error hints | `ErrorHints` | interfaces |

## Public API (MCP, 16 tools fixed)
- Contract: `docs/API-M2.md` + machine-readable `openapi/mcp-tools.yaml` (spec-parity-gate).
- `page_read(mode): observe|snapshot|text|find|outline|ax|events`, `since_revision`, `cursor`.
- `page_act(observe=auto|compact|snapshot|none)`; one-call post-action page; the action
  allowlist is `domain/action_fields.ACTION_KEYS` and reserved M3+ fields are rejected.
- `page_extract(action=run|save|get|list|delete, schema|schema_name, action_spec, frame_id)`.
- `page_collect(max_pages, max_items, dedupe_by, next)`.
- `page_task(..., resume, retry_failed)`, `page_foreach`, `page_job`, `page_reconcile`.

## Data flow (changed layers, M2)

```
read path
  adapter PageHandle.page_signature()
    → RevisionService (monotonic ordinal + signature + event counters)
      → SnapshotCache key(session, tab, revision, viewport, scroll, include_hidden, policy)
        → SnapshotService.observe(PageModel)
          → ObservationProjector.compact|snapshot_page (context budget)
            → ReadRouter mode projection (text/find/outline/ax/events)

delta path
  SnapshotService(current) + since_revision
    → DeltaService (added/removed/changed + text deltas, never a second extract)
      → page_read(mode=observe|snapshot, since_revision=…)

events path
  adapter signal / EventService.record_* (bounded ring per tab, seq assigned once)
    → EventSink (push) and page_read(mode=events) (pull) read the same ring
      → revision folds event counters, so push and pull cannot disagree

act path
  domain parse_action/parse_batch (allowlist, bounds, wait DSL)  [before any claim]
    → ActionService.act → act_dispatch.claim_batch (DispatchLedger)
      → act_exec.ActionExecutor per action, DispatchMark flipped at the side effect
        → act_batch/act_result (per-action envelope, partial, stop_reason)
          → settle_failed_claim / unknown_after_dispatch → commit or release
            → page_reconcile classifies applied|not_applied|unknown (never re-clicks)

extraction path
  ExtractService: schema validate → readiness → frame scope → one in-page rows pass
    → coerce/bound → extract_result (rows, warnings, coverage, byte budget)
      → ExtractionCache keyed by revision+schema hash; index verifies cached element ids

task/dispatch/artifact path
  Task (FSM) + TaskLedger + TaskStore (process) + one-writer claim
    → TaskRunner/run_sweep: item action_spec + stable idempotency key per index
      → per item: dispatch claim → act/invoke/extract → ledger advance (resume cursor)
        → CollectService inline rows or ArtifactService.manifest (redacted NDJSON, 0600)
          → jobs: JobStore/JobService (process) status/progress/result/cancel/purge
```

Layer rule stays K1: domain has no I/O; application owns orchestration and talks to ports;
adapters are constructed only in `composition.py`; `interfaces/mcp` validates and maps.

## Aggregates / consistency
- One revision owner per `(session, tab)`; monotonic ordinal; never reused. The revision folds
  the adapter-owned `PageHandle.page_signature()` (whole page, independent of the view budget)
  plus event counters; it never derives identity from a truncated model (ADR 0033).
- Cache stores immutable `RawPage` keyed by `(session, tab, revision.key, viewport, scroll,
  include_hidden, text_policy_hash)`; extraction runs at the configured canonical bound and the
  requested `max_elements`/`max_chars` clip the response, so a view change is a cache hit.
- Events: one bounded ring per tab, `seq` assigned once; push and pull read the same ring.
- Task/job status/note/finish/cancel/result/list are session-scoped: another session's id is
  `TASK_NOT_FOUND`/`JOB_NOT_FOUND`.
- Task: transaction boundary = ledger entry; claim-before-dispatch; cursor monotonic.
- Artifacts: written before inline summary; path-jailed; `0600`; manifest with sha256; row
  mapping treats an absent `root_found` as not-proven and keeps `unavailable` reasons.

## Dependency rules
- Domain has no I/O, clock, uuid, random; no imports from application/adapters.
- Application depends on ports only; no concrete adapter construction.
- Only composition constructs services/adapters; tools route and map.

## Quality scenarios
| Stimulus | Source | Response | Measure |
|---|---|---|---|
| unchanged page read | client | cache hit, same revision | 0 extra extracts, p95 ≤300 ms |
| 50 rapid mutations | page | ≤2 `dom_mutation` per settle | event count |
| 2000-row extract | client | typed rows or honest truncation | ≤500 ms, no OOM |
| crash after item 25 | process | resume cursor=25, no re-dispatch | 1 POST/item |
| 1000-row artifact | client | manifest + summary | context ≤ budget |

## Evolution plan
M2 stores are process-only (`durability=process`), reported in every task/job/
artifact summary. M3 adds SQLite for task/schema/dispatch. M4 adds network events
to the revision components. No dual-write.

## M2 evidence (live, not aspirational)

| Item | Value | Source |
|---|---|---|
| tests | 614 passed / 7 skipped (621 collected) | `python -m pytest tests` |
| gates | 99 PASS / 0 FAIL / 40 SKIP / 139 registered | `python -m scripts.prime_check` |
| coverage critical | 100% line+branch on the exact `critical_scope` (incl. `act_*`) | `coverage-critical-100` |
| coverage rest | ≥90% line+branch = `runtime_scope` minus `critical_scope` | `coverage-rest-90` |
| perf | P-200…P-205 explicitly deferred, no measured p95 claim | ADR 0034/0037 |
| ADRs | 0001…0042; index `docs/architecture/08-ADR-MAP.md` | `decision-log-gate` |
| API spec | 16/16 tools; `docs/API-M2.md` + `openapi/mcp-tools.yaml` | `spec-parity-gate` |
| ops | health/readiness/rollback/retention/rotation | `docs/RUNBOOK-M2.md` |

## Decisions (ADR)
- `docs/adr/0029-m2-revision-cache-events.md` — revision/cache/event model.
- `docs/adr/0030-m2-extraction-registry.md` — typed extraction + registry surface.
- `docs/adr/0031-m2-task-dispatch-artifacts.md` — claim-before-dispatch, artifacts,
  job cancel semantics and the fixed-surface exception.

## Exceptions
- `T-375`: `core=16` is satisfied. The pre-0059 design said `full=27`; after ADR 0059 the
  canonical target is `full=30` (network split into four tools). No tool was added by M2;
  the entry remains `INVESTIGATE` (`docs/adr/0031-m2-task-dispatch-artifacts.md`).

## Anti-patterns avoided
God `SnapshotService`; second revision formula; second event buffer; `update(**body)`
extraction; LLM parsing; SQLite in M2; new 17th tool; fake resume.

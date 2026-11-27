# design/ — pointers to canonical artifacts

This folder exists for the Mawyxx Prime design-artifact layout. To avoid duplicated
documents that drift, the canonical files live one level up:

| Artifact | Canonical file | Status |
|---|---|---|
| Architecture (`design/ARCH-<task>.md`) | [`../ARCH-pagehand.md`](../ARCH-pagehand.md) | present |
| Stability (`design/STABILITY-<task>.md`) | [`../STABILITY.md`](../STABILITY.md) | present |
| Runtime (`design/RUNTIME-<task>.md`) | [`../RUNTIME.md`](../RUNTIME.md) | present |
| Events (`design/EVENTS-<task>.md`) | [`../EVENTS.md`](../EVENTS.md) | present |
| Network (`design/NETWORK-<task>.md`) | [`../NETWORK.md`](../NETWORK.md) | present |
| State/auth (`design/STATE-<task>.md`) | [`../STATE.md`](../STATE.md) | present |
| Autonomy (`design/AUTONOMY-<task>.md`) | [`../AUTONOMY.md`](../AUTONOMY.md) | present |
| Human handoff (`design/HANDOFF-<task>.md`) | [`../HANDOFF.md`](../HANDOFF.md) | present (optional fallback) |
| Transport (`design/TRANSPORT-<task>.md`) | [`../TRANSPORT.md`](../TRANSPORT.md) | present |
| Observability (`design/OBSERVABILITY-<task>.md`) | [`../OBSERVABILITY.md`](../OBSERVABILITY.md) | present |
| Capture (`design/CAPTURE-<task>.md`) | [`../CAPTURE.md`](../CAPTURE.md) | present |
| Ergonomics (`design/ERGONOMICS-<task>.md`) | [`../ERGONOMICS.md`](../ERGONOMICS.md) | present |
| Toolsets (`design/TOOLSETS-<task>.md`) | [`../TOOLSETS.md`](../TOOLSETS.md) | present |
| Tool aliases / canonical names | [`../TOOLSETS.md`](../TOOLSETS.md) §1.1 | present |
| Extraction (`design/EXTRACT-<task>.md`) | [`../EXTRACT.md`](../EXTRACT.md) | present |
| Tasks (`design/TASKS-<task>.md`) | [`../TASKS.md`](../TASKS.md) | present |
| Code map (`design/CODE-MAP-<task>.md`) | [`../CODE-MAP.md`](../CODE-MAP.md) | present |
| Implementation architecture | [`../architecture/`](../architecture/) | present |
| Plan (`design/IMPLEMENTATION-PLAN-<task>.md`) | [`../IMPLEMENTATION-PLAN.md`](../IMPLEMENTATION-PLAN.md) | present |
| Action DSL (`design/ACTION-DSL-<task>.md`) | [`../ACTION-DSL.md`](../ACTION-DSL.md) | present |
| Security (`design/SECURITY-<task>.md`) | [`../THREAT-MODEL.md`](../THREAT-MODEL.md) | present |
| TDD-LOCK (`design/TDD-LOCK-<task>.md`) | [`../TDD-LOCK-pagehand.md`](../TDD-LOCK-pagehand.md) | present |
| Field-report + continuous-use trace | [`../REQUIREMENTS-TRACE.md`](../REQUIREMENTS-TRACE.md) | present |
| PERF-LOCK (`design/PERF-LOCK-<task>.md`) | not yet split; perf entries are in TDD-LOCK §9 | planned |
| Reasoning (`docs/reasoning/…`) | `../reasoning/` | planned |
| Reviews (`docs/reviews/…`) | `../reviews/` | planned |

**Rule:** one owner, one document. A file here must be a pointer, never a copy
(`A39`, Mawyxx Prime §0.0 No-rule-loss).

# ADR 0014 — Observability artifacts: trace, video, timeline, retention

## CONTEXT
When a browser flow fails, the agent and the operator need to see what happened. Logs and
screenshots are not enough for multi-step, multi-tab, network-heavy flows. Trace/video are
sensitive and expensive.

## OPTIONS
1. **No artifacts.** Rejected: debugging is guesswork.
2. **Always-on trace/video.** Rejected: cost, secrets, storage.
3. **Always-on lightweight journal + opt-in heavy artifacts (chosen).** Action journal,
   console/network rings and timeline are always on; trace/video/failure bundles are
   explicit or policy-driven.

## CHOICE
- Always on: action journal (`page_history`), console/pageerror ring, network ring (bodies
  off), navigation timeline.
- Opt-in: Playwright trace (`page_trace_start/stop`), video per tab, failure bundles.
- `page_timeline` merges navigation/action/network/console by `seq`.
- `page_metrics` provides workload percentiles without unbounded labels.
- Artifacts: `0600`, local-only, size caps, retention 24 h default, explicit clear.
- Redaction applies to logs/timeline; trace/video are marked sensitive by design.

## REASON
A cheap journal answers most "what happened" questions; heavy artifacts are reserved for
cases that need pixel/timing detail. This keeps continuous use affordable.

## TRADE-OFF
Trace/video may contain secrets/PII; they are local-only and retention-bound, not
redacted. Failure bundles exclude bodies/storage by default.

## REVISIT-IF
Programs require always-on recording for compliance; then add an explicit profile setting
with encryption and retention ADR.

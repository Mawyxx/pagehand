# ADR 0023 — Language/runtime: Python core + Rust companion

## CONTEXT
PageHand is a long-running MCP browser server. The browser is Playwright/Chromium; page
extraction is JavaScript executed in the page. The question is whether to rewrite the
server from Python to Rust for determinism, stability, distribution and performance.

## OPTIONS
1. **All Python (current design).** Rejected as the whole system: mature Playwright, MCP SDK
   and fast iteration, but it leaves the native console as a Python-scripted gap and needs a
   Python runtime for every install.
2. **All Rust server.** Rejected: single binary and memory safety, but no first-class
   Playwright, so it means raw CDP/WebDriver and reimplementing auto-wait, frames, contexts,
   tracing, video and storage state.
3. **TypeScript/Node server.** Rejected: best Playwright parity and MCP SDK, but still a
   runtime, weaker long-run supervision than Rust, and a full rewrite of the existing Python
   surface.
4. **Python core + Rust native companion (chosen).** Keep Playwright/Python for browser
   semantics; use Rust/Tauri for the native handoff console; optionally add a Rust
   supervisor sidecar later if process isolation becomes the bottleneck.

## CHOICE
- **Python 3.12** owns MCP surface, domain, extraction orchestration, action planning,
  profiles/state, network/observability and the browser driver via Playwright.
- **Rust/Tauri 2** owns `PageHand Console` (native window, tray, always-on-top, deep links,
  signed bundles).
- Stable JSON contracts between server and console; no shared in-process types.
- Strict typing and tooling: `mypy --strict`, `ruff`, `pytest`, `uv`, `msgspec`/`orjson`
  for hot JSON, async Playwright.
- Rust sidecar is **not** in MVP; revisit only with profiling/scale evidence.

## REASON
- The page operation latency is dominated by Chromium/DOM/network, not Python. A Rust
  rewrite does not make pages faster.
- Playwright is the decisive dependency: reimplementing its semantics in Rust is months of
  brittle work; the JS extractor remains either way.
- Python gives the fastest iteration for the large tool/action/state surface (198 tests,
  many schemas) and has the mature MCP ecosystem.
- Rust already earns its place in the native companion, where binary size, OS integration,
  memory safety and no runtime matter most.
- Pure Rust would be justified by single-binary/multi-tenant/CPU-bound needs, which are not
  the current product constraints.

## TRADE-OFF
- Two runtimes to package and ship (Python server + signed Rust console); mitigated by
  `uv`/PyOxidizer-style bundling and a Rust launcher.
- Python long-run memory/leaks need discipline (watchdog, caps, profiling); mitigated by
  `RUNTIME.md` supervision and `page_health`.
- Python GIL is not a bottleneck for I/O-bound browser work; JS extraction runs in the
  browser.

## REVISIT-IF
- Single-binary/air-gapped install becomes mandatory → package Python or move hot modules
  to Rust behind the same JSON contracts.
- Multi-tenant SaaS with thousands of sessions → evaluate a Rust supervisor/sidecar for
  process isolation and resource control.
- Profiling shows >10% of tool latency in Python (not browser) → port only that module.
- Playwright ships a mature Rust binding with feature parity → re-evaluate all-Rust.

## Decision matrix (weights for this product)

| Criterion | Python | Rust | TypeScript |
|---|---|---|---|
| Playwright maturity | 9 | 4 | 10 |
| MCP SDK maturity | 9 | 7 | 9 |
| Iteration speed | 10 | 5 | 9 |
| Long-run memory/stability | 7 | 10 | 7 |
| Single-binary distribution | 5 | 10 | 6 |
| Type safety | 7 | 10 | 8 |
| Native OS/console | separate | 10 | separate |
| Ecosystem (crypto, keyring, image) | 9 | 7 | 8 |

**Conclusion:** Python wins for the browser server; Rust wins for the native companion.
A full Rust rewrite is a future option, not a present improvement.

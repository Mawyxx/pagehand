# PageHand — docs

**PageHand** — MCP-сервер, который даёт агенту полноценный текстовый браузер:
страница превращается в машиночитаемую модель (`PageModel`) с полным текстом,
интерактивными элементами, формами и **стабильными ID**, а действия выполняются
по ID, а не по эфемерным координатам.

**No LLM inside the server.** PageHand — детерминированная программа (Python +
Playwright/CDP). LLM — это внешний MCP-клиент, который выбирает инструменты; сервер не
вызывает модели, не делает inference и не «рассуждает». См. `ARCH-pagehand.md` §2.1.

| Документ | Что внутри |
|---|---|
| [`ARCH-pagehand.md`](ARCH-pagehand.md) | Главный дизайн: scope, tier, архитектура, `PageModel`, ID, extraction, invoke, MCP surface, security, limits, tests, roadmap |
| [`STABILITY.md`](STABILITY.md) | **SSOT стабильности:** navigation supervisor, readiness gate, retry-политика, waits, click-and-wait, error taxonomy |
| [`RUNTIME.md`](RUNTIME.md) | **SSOT runtime:** browser supervisor, warm pool, sessions, tabs, leases, recovery, health, engine/device, cancellation |
| [`EVENTS.md`](EVENTS.md) | **SSOT событий:** `page_revision`, cache, delta, `page_read(mode=watch)`, subscriptions, `page_read(mode=observe)` |
| [`NETWORK.md`](NETWORK.md) | **SSOT сети:** filters, route/block/fulfill/redirect, HAR, WebSocket/SSE |
| [`STATE.md`](STATE.md) | **SSOT состояния:** profiles, multi-origin/SSO, cookies, localStorage/sessionStorage/IndexedDB/CacheStorage, key backends, checkpoints, merge, portable state, auth handoff |
| [`AUTONOMY.md`](AUTONOMY.md) | **SSOT автономности:** режимы `full/assisted/supervised`, старт без человека, секреты из env/keyring, handoff только как fallback |
| [`HANDOFF.md`](HANDOFF.md) | **SSOT human-in-the-loop:** native console, instructions, big "Return control", tokens, pause/resume, timeout/abort, remote display (optional fallback) |
| [`TRANSPORT.md`](TRANSPORT.md) | **SSOT транспорта:** per-profile proxy, TLS client cert, Basic/NTLM, per-origin politeness, 429/Retry-After |
| [`OBSERVABILITY.md`](OBSERVABILITY.md) | **SSOT наблюдаемости:** trace, video, timeline, failure artifacts, metrics, retention |
| [`CAPTURE.md`](CAPTURE.md) | **SSOT захвата:** downloads implemented (M5); screenshot/PDF/uploads/permissions/dialogs — historical design, out of scope |
| [`API-DOWNLOADS.md`](API-DOWNLOADS.md) | **Downloads tool contract:** `page_capture` actions, `page_wait_for(download)`, errors, counts (implemented M5) |
| [`ERGONOMICS.md`](ERGONOMICS.md) | **SSOT UX:** `page_read(mode=observe)`, `page_read(mode=find)`, `page_read(mode=outline)`, `page_read(mode=ax)`, hints, MCP ergonomics |
| [`TOOLSETS.md`](TOOLSETS.md) | **SSOT tool exposure:** `core/state/network/capture/trace/scenario/full/custom`, groups, aliases, lazy discovery, `page_capabilities` |
| [`EXTRACT.md`](EXTRACT.md) | **SSOT structured extraction:** schema-driven tables/lists/grids/forms, typed JSON, element links, one-call action+extract |
| [`TASKS.md`](TASKS.md) | **SSOT long tasks:** `page_task`, `page_foreach`, `page_collect`, `page_job`, ledger, resume, context budget |
| [`CODE-MAP.md`](CODE-MAP.md) | **SSOT кода:** package tree, ownership, ports/adapters, extractor bundle, standards, tests, packaging |
| [`architecture/`](architecture/) | **Implementation-архитектура:** контракт слоёв, module map, ports, flows, тесты, порядок поставки, шаблоны |
| [`IMPLEMENTATION-PLAN.md`](IMPLEMENTATION-PLAN.md) | M0–M8, critical path, gates, exit criteria, risk register |
| [`API-M2.md`](API-M2.md) | **M2 tool contract:** 16 tools, args/results/errors/examples; twin of `openapi/mcp-tools.yaml` |
| [`RUNBOOK-M2.md`](RUNBOOK-M2.md) | **M2 operations:** health/readiness, gates, rollback (no git), artifact retention, rotate/revoke, process durability |
| [`RUNBOOK-M4.md`](RUNBOOK-M4.md) | **M4 operations:** network/WS/SSE/recording health, flaky profiles, critical floor, rollback, rotate/revoke, incident notes |
| [`RUNBOOK-M5.md`](RUNBOOK-M5.md) | **M5 downloads operations:** jail, caps/quota/retention, publish/delete, staging sweep, 126-file critical floor, rollback, incident notes |
| [`ACTION-DSL.md`](ACTION-DSL.md) | Action schema, цели (`element_id`/`ref`), реализованные и M3+-reserved поля, примеры, `page_invoke`, native-тиры, таймауты |
| [`REQUIREMENTS-TRACE.md`](REQUIREMENTS-TRACE.md) | Field report + continuous-use gaps → design control → locked test |
| [`THREAT-MODEL.md`](THREAT-MODEL.md) | Threat Model 10Q, STRIDE по границам, abuse cases, ответы → гейты |
| [`TDD-LOCK-pagehand.md`](TDD-LOCK-pagehand.md) | Замороженный план тестов (fails-first, oracles, families) |
| [`design/`](design/) | Указатели на канонические артефакты (без дублей) |
| [`adr/`](adr/) | Architecture Decision Records |

**Статус:** M2 реализован (16 tools, process-only stores); M3 — durable state/profiles;
M4 — network/WS/SSE/recording; M5 — `page_capture` downloads (quarantine jail, 24 of 30
tools; `full=30` UNMET).
Tier: **PRIME+**. Adoption: **greenfield**.

**Долгоживучесть:** профили не удаляются автоматически (только явный
`page_profile(action=delete)`); у сессии нет дефолтного hard lifetime — idle переводит её
в `suspended` после checkpoint, следующая команда возобновляет.

**Стандарт:** проект ведётся по `Mawyxx Prime V7.0` (Design Artifact → TDD-LOCK →
ports/adapters → гейты → evidence). Нормативные атомы — EN, объяснения — RU.
Канон имён MCP-инструментов — `TOOLSETS.md` §1.1; legacy per-verb имена — алиасы.

**Одна фраза:** *page as a typed, addressable document; action by stable identity.*

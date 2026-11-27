# 07 — Standard Templates

**Derives:** `A05` · `A06` · `A10` · `A11` · `A35` · `A39`
**Purpose:** every new module starts from one of these shapes. Copy the shape, not the policy.

---

## 1. Domain value object / entity

```python
# domain/model.py
from __future__ import annotations
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True, slots=True)
class Element:
    id: str
    ref: int
    kind: str
    role: str | None
    name: str | None
    state: ElementState
    # ... DTO fields only

    def is_actionable(self) -> bool:
        """Why: actionability is a domain invariant, not a browser detail."""
        return self.state.visible and self.state.enabled
```

Rules: frozen, no I/O, no framework types, behavior methods for invariants.

## 2. Domain policy function

```python
# domain/identity.py
def element_id(desc: ElementDescriptor) -> str:
    """Why: identity must survive DOM reorder; render order is not identity."""
    canonical = canonical_anchor(desc)
    return "el_" + sha256(canonical).hexdigest()[:12]
```

Rules: pure, deterministic, one owner, named error on invalid input.

## 3. Domain error

```python
# domain/errors.py
class PageHandError(Exception):
    def __init__(self, code: ErrorCode, message: str, *, retryable: bool = False,
                 details: dict | None = None, hint: str | None = None,
                 suggested_tool: str | None = None, context: dict | None = None):
        ...
```

Rules: stable `ErrorCode`; no dynamic strings; context fields per `STABILITY.md` §8.

## 4. Port (Protocol)

```python
# ports/browser.py
from typing import Protocol
from pagehand.domain.model import PageHandle

class BrowserDriver(Protocol):
    async def launch(self, options: LaunchOptions) -> BrowserHandle: ...
    async def new_context(self, profile: Profile, options: ContextOptions) -> ContextHandle: ...
    async def new_page(self, context: ContextHandle) -> PageHandle: ...
    async def goto(self, page: PageHandle, url: str, *, wait: WaitPolicy) -> Navigation: ...
    async def act(self, page: PageHandle, action: Action) -> ActionResult: ...
    async def close(self) -> None: ...
```

Rules: domain DTOs only; no Playwright types; every method has a Fake.

## 5. Adapter

```python
# adapters/playwright/driver.py
class PlaywrightDriver:
    def __init__(self, playwright: Playwright, clock: Clock) -> None:
        self._pw = playwright
        self._clock = clock

    async def goto(self, page, url, *, wait):
        try:
            response = await page.goto(url, wait_until=wait.until, timeout=wait.timeout_ms)
            return map_navigation(response)
        except PlaywrightTimeoutError as exc:
            raise map_exception(exc, url=url) from exc
```

Rules: translate errors once, no retry policy, no redaction decisions, no business rules.

## 6. Use case (thin orchestrator)

```python
# application/snapshot.py
class SnapshotUseCase:
    def __init__(self, sessions: SessionRegistry, extractor: PageExtractor,
                 bounds: Bounds, clock: Clock) -> None:
        ...

    async def observe(self, cmd: ObserveCommand) -> ObserveResult:
        self._bounds.validate_observe(cmd)
        session, tab = self._sessions.resolve(cmd.session_id, cmd.tab_id)
        await session.readiness.ensure_ready(cmd.wait)
        raw = await self._extractor.extract(tab, cmd.extract_options)
        return build_observe_result(raw, cmd)
```

Rules: validate → resolve → call owner/port → map → return; 10–15 lines per operation.

## 7. Composition wiring

```python
# composition.py
def build_app(config: Config) -> App:
    clock = SystemClock() if config.real_time else FakeClock()
    ids = SystemIdGenerator() if config.real_ids else SeqIdGenerator()
    profiles = SqliteProfileStore(config.db_path) if config.real_io else InMemoryProfileStore()
    driver = PlaywrightDriver(...) if config.real_io else FakeBrowserDriver()
    sessions = SessionRegistry(profiles, driver, clock, ids)
    use_cases = build_use_cases(sessions, ...)
    mcp = build_mcp_server(use_cases, config)
    return App(mcp=mcp, close=lambda: shutdown(...))
```

Rules: only here concrete adapters are named; tests swap at this root.

## 8. MCP tool

```python
# interfaces/mcp/tools.py
async def page_read(arguments: dict) -> ToolResult:
    mode = require_action(arguments, "mode", READ_MODES)
    cmd = parse_read_command(arguments, mode)
    result = await app.read.dispatch(mode, cmd)
    return to_tool_result(result)
```

Rules: strict schema, `TOOL_ACTION_INVALID`, `TOOL_DISABLED`, bounded response, example.

## 9. Fake port

```python
# tests/fakes/browser.py
class FakeBrowserDriver:
    def __init__(self) -> None:
        self.pages: dict[str, FakePage] = {}
        self.calls: list[str] = []

    async def goto(self, page, url, *, wait):
        self.calls.append(f"goto:{url}")
        return self.pages[url].navigation
```

Rules: implement the port; script outcomes; do not copy adapter/business logic.

## 10. Locked test

```python
# tests/unit/test_identity.py
def test_element_id__same_anchor_same_id():
    # T-001 / AC-002
    a = element_id(descriptor(id="signup", testid="register"))
    b = element_id(descriptor(id="signup", testid="register"))
    assert a == b
    assert a.startswith("el_")
    assert stability(descriptor(...)) == "high"
```

Rules: assert the oracle, not the name; red first for the right reason.

## 11. Config

```python
# config.py
@dataclass(frozen=True, slots=True)
class Config:
    toolset: Toolset = Toolset.CORE
    autonomy: Autonomy = Autonomy.FULL
    real_io: bool = True
    db_path: Path = Path("runtime/pagehand.db")
    # validated in load_config(); secrets are refs, never values
```

Rules: typed, validated, fail closed; no module reads env directly.

## 12. Docstring style

```python
def plan_invoke(...) -> ActionPlan:
    """Why: submit is one semantic operation; the agent must not reconstruct the form.

    Preconditions: element resolved, form bound, values validated.
    Postconditions: plan is executable or PageHandError is raised.
    """
```

Rules: Why + pre/post; do not restate the function name.

## 13. File skeleton

```
module.py
  1. imports (stdlib → domain → ports)
  2. constants/types
  3. public functions/classes
  4. private helpers
  5. __all__
```

Rules: ≤120 lines SHOULD, >200 decompose, >300 block; no `utils.py` owner.

---

*End of 07-TEMPLATES.*

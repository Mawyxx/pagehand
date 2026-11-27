"""Per-action execution — the only place page_act issues a side effect.

Why: "was this action dispatched?" must be an explicit fact. Inferring it from
an error code is wrong in both directions: TOOL_ACTION_INVALID can be raised
before or after a click, and ACTION_TIMEOUT says nothing about whether the click
landed. Each handler sets `DispatchMark` immediately before the page call that
is the side effect (ADR 0041).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from pagehand.application.act_helpers import required, wait_condition
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.resolve import ElementResolver
from pagehand.application.session import Session
from pagehand.application.wait import WaitService
from pagehand.domain.actions import ActionSpec
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Navigation
from pagehand.domain.readiness import WaitPolicy
from pagehand.domain.safety import check_upload_path, upload_extensions

T = TypeVar("T")


@dataclass(slots=True)
class DispatchMark:
    """Mutable per-action truth: flipped exactly once, at the side effect."""

    dispatched: bool = False

    def mark(self) -> None:
        self.dispatched = True

    def unmark(self) -> None:
        self.dispatched = False


class ActionExecutor:
    def __init__(
        self,
        resolver: ElementResolver,
        navigation: NavigationSupervisor,
        waits: WaitService,
        *,
        upload_root: Path | None = None,
        upload_max_bytes: int = 25_000_000,
        upload_allowed: frozenset[str] | None = None,
    ) -> None:
        self._resolver = resolver
        self._navigation = navigation
        self._waits = waits
        self._upload_root = upload_root or Path("runtime/uploads")
        self._upload_max_bytes = upload_max_bytes
        self._upload_allowed = upload_allowed or upload_extensions()

    async def execute(
        self,
        session: Session,
        spec: ActionSpec,
        mark: DispatchMark | None = None,
    ) -> Navigation | None:
        tracker = mark or DispatchMark()
        handlers = {
            "press": self._press,
            "scroll": self._scroll,
            "wait": self._wait,
            "navigate": self._goto,
            "back": self._back,
            "forward": self._forward,
            "reload": self._reload,
            "dialog": self._dialog,
        }
        handler = handlers.get(spec.type.value, self._element_action)
        return await handler(session, spec, tracker)

    async def _perform(self, mark: DispatchMark, call: Callable[[], Awaitable[T]]) -> T:
        """Run one side effect; an adapter's explicit "not dispatched" resets the mark."""
        try:
            return await call()
        except PageHandError as exc:
            if exc.dispatched is False:
                mark.unmark()
            raise

    async def _press(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        key = required(spec.key, "key")
        mark.mark()
        await self._perform(mark, lambda: session.page.press(key))
        return None

    async def _scroll(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        mark.mark()
        await self._perform(mark, lambda: session.page.scroll(spec.delta_y or 600))
        return None

    async def _wait(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        condition = wait_condition(spec)
        timeout = spec.timeout_ms or 10_000
        mark.mark()
        await self._perform(mark, lambda: self._waits.wait(session, condition, timeout))
        return None

    async def _goto(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        url = required(spec.url, "url")
        timeout = spec.timeout_ms or 8_000
        self._navigation.check_url(url)
        mark.mark()
        return await self._perform(
            mark, lambda: self._navigation.goto(session, url, WaitPolicy.auto(timeout))
        )

    async def _back(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        mark.mark()
        return await self._perform(mark, lambda: self._navigation.back(session, WaitPolicy.auto()))

    async def _forward(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        mark.mark()
        return await self._perform(
            mark, lambda: self._navigation.forward(session, WaitPolicy.auto())
        )

    async def _reload(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        mark.mark()
        return await self._perform(
            mark, lambda: self._navigation.reload(session, WaitPolicy.auto())
        )

    async def _dialog(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        action = required(spec.value, "value")
        prompt = spec.values[0] if spec.values else None
        mark.mark()
        await self._perform(mark, lambda: session.page.dialog(action, prompt))
        return None

    async def _element_action(
        self, session: Session, spec: ActionSpec, mark: DispatchMark
    ) -> Navigation | None:
        element = await self._resolver.resolve_spec(session, spec)
        selector = element.selector
        if selector is None:
            raise PageHandError(
                ErrorCode.ELEMENT_NOT_ACTIONABLE,
                "element has no selector",
                details={"element_id": element.id},
            )
        if spec.type.value == "click":
            return await self._click(session, spec, selector, element.frame_id, mark)
        if spec.type.value in {"fill", "type"}:
            value = required(spec.value, "value")
            mark.mark()
            await self._perform(
                mark, lambda: session.page.fill(selector, value, frame_id=element.frame_id)
            )
            return None
        if spec.type.value == "select":
            value = required(spec.value, "value")
            mark.mark()
            await self._perform(
                mark,
                lambda: session.page.select(selector, value, frame_id=element.frame_id),
            )
            return None
        if spec.type.value == "check":
            mark.mark()
            await self._perform(
                mark, lambda: session.page.check(selector, frame_id=element.frame_id)
            )
            return None
        if spec.type.value == "uncheck":
            mark.mark()
            await self._perform(
                mark, lambda: session.page.uncheck(selector, frame_id=element.frame_id)
            )
            return None
        if spec.type.value == "hover":
            mark.mark()
            await self._perform(
                mark, lambda: session.page.hover(selector, frame_id=element.frame_id)
            )
            return None
        if spec.type.value == "upload":
            safe_path = check_upload_path(
                required(spec.file_ref, "file_ref"),
                root=self._upload_root,
                extensions=self._upload_allowed,
                max_bytes=self._upload_max_bytes,
            )
            mark.mark()
            await self._perform(
                mark,
                lambda: session.page.upload(selector, safe_path, frame_id=element.frame_id),
            )
            return None
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"action type not enabled: {spec.type.value}",
        )

    async def _click(
        self,
        session: Session,
        spec: ActionSpec,
        selector: str,
        frame_id: str,
        mark: DispatchMark,
    ) -> Navigation | None:
        timeout = spec.timeout_ms or 10_000
        wait_for = spec.wait_for
        mark.mark()
        nav = await self._perform(
            mark,
            lambda: session.page.click(
                selector,
                wait_for_navigation=wait_for == "navigation",
                frame_id=frame_id,
            ),
        )
        if wait_for and wait_for not in {"navigation", "none"}:
            await self._waits.wait(session, wait_for, timeout)
        return nav

"""Execution of a validated invoke plan (act once, no retry)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.resolve import ElementResolver
from pagehand.application.session import Session
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.invoke import InvokePlan
from pagehand.domain.model import Element, Navigation
from pagehand.domain.readiness import WaitPolicy


class InvokePlanExecutor:
    def __init__(
        self,
        resolver: ElementResolver,
        navigation: NavigationSupervisor,
    ) -> None:
        self._resolver = resolver
        self._navigation = navigation

    async def execute(
        self,
        session: Session,
        element: Element,
        plan: InvokePlan,
        *,
        recheck: Callable[[], Awaitable[None]] | None = None,
    ) -> Navigation | None:
        if plan.operation == "navigate":
            href = element.attributes.href
            if not href:
                raise PageHandError(ErrorCode.ELEMENT_NOT_ACTIONABLE, "link has no href")
            if element.frame_id in {"", "f0"}:
                return await self._navigation.goto(session, href, WaitPolicy.auto())
            if element.selector is None:
                raise PageHandError(
                    ErrorCode.ELEMENT_NOT_ACTIONABLE,
                    "frame link has no selector",
                    details={"element_id": element.id},
                )
            await self._navigation.check_egress(href, action="link_invoke")
            if recheck is not None:
                await recheck()
            await session.page.click(
                element.selector, wait_for_navigation=True, frame_id=element.frame_id
            )
            return None
        navigation: Navigation | None = None
        for step in plan.steps:
            if step.element_id is None:
                continue
            target = await self._resolver.resolve_id(session, step.element_id)
            if target.selector is None:
                raise PageHandError(
                    ErrorCode.ELEMENT_NOT_ACTIONABLE,
                    "field has no selector",
                    details={"element_id": target.id},
                )
            if step.op == "fill":
                await session.page.fill(target.selector, step.value or "", frame_id=target.frame_id)
            elif step.op in {"submit", "click"}:
                if recheck is not None:
                    # A challenge that appeared during the plan must stop before
                    # the side-effect step (A41); nothing is dispatched.
                    await recheck()
                navigation = await session.page.click(
                    target.selector, wait_for_navigation=True, frame_id=target.frame_id
                )
        return navigation

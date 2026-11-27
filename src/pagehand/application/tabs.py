"""Single-tab registry for the core surface."""

from __future__ import annotations

from pagehand.application.session import Session
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.redact import redact_url


class TabService:
    def handle(self, action: str, session: Session, args: dict[str, object]) -> dict[str, object]:
        if action == "list":
            return {
                "tabs": [
                    {"tab_id": session.tab_id, "url": redact_url(session.page.url), "active": True}
                ]
            }
        if action == "switch":
            target = str(args.get("tab_id", ""))
            if target != session.tab_id:
                raise PageHandError(
                    ErrorCode.SESSION_NOT_FOUND, "tab not found", details={"tab_id": target}
                )
            return {"tab_id": session.tab_id, "active": True}
        if action == "close":
            raise PageHandError(ErrorCode.POLICY_BLOCKED, "cannot close the last tab")
        if action == "open":
            raise PageHandError(
                ErrorCode.TOOL_DISABLED,
                "multi-tab is M6",
                details={"hint": "one tab per session in M0"},
            )
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "unknown tabs action",
            details={"allowed": ["list", "open", "switch", "close"]},
        )

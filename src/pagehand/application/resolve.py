"""Element resolution against the current snapshot (application helper)."""

from __future__ import annotations

from pagehand.application.session import Session
from pagehand.application.snapshot import SnapshotService
from pagehand.domain.actions import ActionSpec
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Element


class ElementResolver:
    def __init__(self, snapshots: SnapshotService) -> None:
        self._snapshots = snapshots

    async def resolve_spec(self, session: Session, spec: ActionSpec) -> Element:
        if spec.element_id:
            return await self.resolve_id(session, spec.element_id)
        if spec.ref is not None:
            return await self.resolve_ref(session, spec.ref, spec.snapshot_id)
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "target required")

    async def resolve_dict(self, session: Session, args: dict[str, object]) -> Element:
        element_id = args.get("element_id")
        if isinstance(element_id, str) and element_id:
            return await self.resolve_id(session, element_id)
        ref = args.get("ref")
        if isinstance(ref, int) and not isinstance(ref, bool):
            return await self.resolve_ref(session, ref)
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "element_id or ref required")

    async def resolve_id(self, session: Session, element_id: str) -> Element:
        model = self._snapshots.last_model_for(session)
        if model is None:
            model = await self._snapshots.observe(session)
        for element in model.elements:
            if element.id == element_id:
                return element
        raise PageHandError(
            ErrorCode.ELEMENT_NOT_FOUND,
            "element not found",
            details={"element_id": element_id},
        )

    async def resolve_ref(
        self, session: Session, ref: int, snapshot_id: str | None = None
    ) -> Element:
        model = self._snapshots.last_model_for(session)
        if model is None:
            model = await self._snapshots.observe(session)
        if snapshot_id is not None and snapshot_id != model.snapshot_id:
            raise PageHandError(
                ErrorCode.SNAPSHOT_STALE,
                "ref belongs to an older snapshot",
                details={"ref": ref, "snapshot_id": snapshot_id, "current": model.snapshot_id},
            )
        for element in model.elements:
            if element.ref == ref:
                return element
        raise PageHandError(ErrorCode.ELEMENT_NOT_FOUND, "ref not found", details={"ref": ref})

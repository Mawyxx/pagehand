"""Frame path registry — stable `f0` / `f0.1` / `f0.1.2` names for Playwright frames."""

from __future__ import annotations

from typing import Any

from pagehand.domain.errors import ErrorCode, PageHandError


class FrameRegistry:
    def __init__(self, page: Any) -> None:
        self._page = page

    def entries(self) -> dict[str, Any]:
        frames = list(getattr(self._page, "frames", []) or [])
        main = getattr(self._page, "main_frame", None)
        if main is not None:
            frames = [main] + [frame for frame in frames if frame is not main]
        result: dict[str, Any] = {}
        for frame in frames:
            path = self._path(frame, main)
            if path in result:
                path = f"{path}~{len(result)}"
            result[path] = frame
        return result

    def _path(self, frame: Any, main: Any) -> str:
        parent = getattr(frame, "parent_frame", None)
        if frame is main or parent is None:
            return "f0"
        siblings = list(getattr(parent, "child_frames", []) or [])
        index = siblings.index(frame) + 1 if frame in siblings else 1
        return f"{self._path(parent, main)}.{index}"

    def parent_id(self, frame_id: str) -> str | None:
        head, _, _ = frame_id.rpartition(".")
        return head or None

    def frame_id(self, frame: Any) -> str | None:
        """Reverse lookup for a browser callback's frame; ``None`` when unknown."""
        if frame is None:
            return None
        try:
            main = getattr(self._page, "main_frame", None)
            return self._path(frame, main)
        except (AttributeError, ValueError):
            return None

    def get(self, frame_id: str) -> Any:
        if frame_id in {"", "f0"}:
            return self._page
        entries = self.entries()
        frame = entries.get(frame_id)
        if frame is None:
            raise PageHandError(
                ErrorCode.FRAME_UNAVAILABLE,
                "frame is not available",
                details={"frame_id": frame_id, "available": sorted(entries)},
            )
        return frame

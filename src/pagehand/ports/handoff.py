"""Handoff console port — one transport for the loopback/native/remote console."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pagehand.domain.handoff import HandoffSpec


@dataclass(frozen=True, slots=True)
class ConsoleOpen:
    console_url: str
    transport: str


class HandoffConsole(Protocol):
    def open(
        self,
        spec: HandoffSpec,
        *,
        handoff_token: str,
        resume_token: str,
    ) -> ConsoleOpen:
        """Start the console and return the agent-visible URL (token in fragment)."""
        ...

    def close(self, handoff_id: str) -> None:
        """Tear the console down; must be safe to call twice."""
        ...


__all__ = ["ConsoleOpen", "HandoffConsole"]

"""Network health projection — the metadata-only counters `page_meta` reads.

Kept separate from `network.py` so the service stays under the file-size law.
The projection reads only integers and labels from the service's own ``stats``:
no URL, body or header can reach `page_meta` (T-911, ADR 0060). When a durable
supervisor is wired the global recording fact is reported even with no live
session, because the previous process's crash outlives its sessions (ADR 0069).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from pagehand.application.session import SessionRegistry
from pagehand.domain.recording import RecordingState
from pagehand.ports.recording import RecordingSupervisor


def recovery_facts(state: RecordingState | None) -> dict[str, bool]:
    """``{tail_repaired, scan_truncated}``; false when durable recording is off."""
    if state is None:
        return {"tail_repaired": False, "scan_truncated": False}
    return {"tail_repaired": state.tail_repaired, "scan_truncated": state.scan_truncated}


def network_health(
    sessions: SessionRegistry,
    stats: Callable[[str], dict[str, object]],
    supervisor: RecordingSupervisor | None = None,
) -> dict[str, object]:
    """The same counters ``page_net(action=stats)`` reports (T-911)."""
    ring_size = capacity = appended = evicted = 0
    oldest: list[int] = []
    recording = "on"
    live = sessions.live()
    for session in live:
        row = stats(session.session_id)
        ring_size += cast(int, row["ring_size"])
        capacity += cast(int, row["capacity"])
        appended += cast(int, row["appended"])
        evicted += cast(int, row["evicted"])
        oldest.append(cast(int, row["oldest_seq"]))
        if supervisor is None and row["recording"] != "on":
            recording = str(row["recording"])
    payload: dict[str, object] = {
        "sessions": len(live),
        "ring_size": ring_size,
        "capacity": capacity,
        "appended": appended,
        "evicted": evicted,
        "oldest_seq": min(oldest) if oldest else 0,
        "recording": recording,
        "pointer": "page_net(action=stats)",
    }
    if supervisor is not None:
        state = supervisor.status()
        payload.update(
            {
                "recording": state.label,
                "recording_owner": state.owner_id,
                "interrupted_records": list(state.interrupted_records),
                "interrupted_at_ms": state.interrupted_at_ms,
                "recovery": recovery_facts(state),
            }
        )
    return payload


__all__ = ["network_health", "recovery_facts"]

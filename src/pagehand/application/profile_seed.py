"""Profile open seeding — persisted seq without installing stale credentials.

Why separate from `ProfilesService`: the open path stays readable and the module
stays under the size cap. A stale auth epoch keeps the seq but refuses to install
old credentials (M3-FIX2/T-390).
"""

from __future__ import annotations

from pagehand.application.session import Session
from pagehand.application.state import StateService
from pagehand.domain.profile import Profile


async def seed_state(
    state: StateService | None,
    session: Session,
    profile: Profile,
    *,
    now_ms: int,
) -> None:
    if state is None or session.checkpoint_seq > 0:
        return
    loaded = state.load_checkpoint(profile.profile_id, now_ms=now_ms)
    if loaded is None:
        return
    session.checkpoint_seq = loaded.checkpoint.seq
    session.last_checkpoint_ms = loaded.checkpoint.at_ms
    if loaded.checkpoint.auth_epoch != profile.auth_epoch:
        return
    await state.restore(session, loaded.state, navigate=False)
    session.hydrated = True


__all__ = ["seed_state"]

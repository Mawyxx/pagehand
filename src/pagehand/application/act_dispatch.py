"""Batch dispatch claim — one guarded side effect for page_act.

Why: two concurrent identical batches must produce one click. The ledger keeps
one in-flight record per (session, digest); the loser never reaches the page.
A sequential repeat of the same batch after commit is a new user action and gets
a new key (no silent dedupe of deliberate repeats).
"""

from __future__ import annotations

from dataclasses import asdict

from pagehand.application.dispatch import DispatchLedger, digest_payload
from pagehand.domain.actions import ActionSpec
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import PageModel


def claim_batch(
    dispatch: DispatchLedger,
    session_id: str,
    specs: tuple[ActionSpec, ...],
    before: PageModel | None,
    *,
    opaque: str | None = None,
) -> tuple[str, str]:
    """Claim one batch; a secret fill digests its opaque handle, never the value."""
    payload: object = {"opaque": opaque} if opaque is not None else [asdict(spec) for spec in specs]
    digest = digest_payload(payload)
    in_flight = dispatch.find_in_flight(session_id, digest)
    if in_flight is not None:
        raise PageHandError(
            ErrorCode.ACTION_OUTCOME_UNKNOWN,
            "an identical batch is already in flight",
            details={
                "dispatched": True,
                "safe_to_retry_action": False,
                "dispatch_id": in_flight.dispatch_id,
                "reason": "in_flight",
            },
        )
    key = dispatch.next_key(f"act:{session_id}")
    claim = dispatch.claim(
        key,
        digest,
        session_id=session_id,
        revision_before=None if before is None else before.page_revision,
    )
    return key, claim.record.dispatch_id

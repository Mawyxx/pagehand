"""Auth gate — full autonomy surfaces CAPTCHA/MFA as AUTH_REQUIRED, no hang."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from pagehand.application.session import Session, SessionRegistry
from pagehand.application.snapshot import SnapshotService
from pagehand.config import Autonomy
from pagehand.domain.auth import detect_auth_challenge
from pagehand.domain.errors import ErrorCode, PageHandError

# The trust-boundary set: every tool that acts on or persists through the page.
# Applying this in one place (ToolRouter.dispatch) means no per-handler copy can
# be forgotten (K3/A65). `page_read` is deliberately excluded: it is the pure
# observation primitive the gate itself uses, and gating it would both recurse
# and change read cache truth (T-209 idle watch must not touch the page).
# `page_collect` stays gated because it can click "next" and persists rows.
GATED_TOOLS = frozenset(
    {
        "page_act",
        "page_collect",
        "page_extract",
        "page_foreach",
        "page_invoke",
        "page_job",
        "page_task",
    }
)

# State tools mix reads and writes; only the writing actions cross the auth
# boundary. A read of cookies on a challenge page must stay available.
GATED_ACTIONS = {
    "page_storage": frozenset(
        {
            "cookie_set",
            "cookie_delete",
            "cookie_clear",
            "cookie_import",
            "storage_set",
            "storage_delete",
            "storage_clear",
            "idb_put",
            "idb_delete",
            "cache_delete",
            "state_import",
            "state_prune",
        }
    ),
    "page_secret": frozenset({"fill"}),
    # Capture writes durable bytes; the read actions (downloads/download_policy)
    # stay available on an auth-challenge page (T-209 spirit, ADR 0072).
    "page_capture": frozenset({"download_save", "download_delete"}),
}


def _auth_required(challenge: str) -> PageHandError:
    return PageHandError(
        ErrorCode.AUTH_REQUIRED,
        "page requires human authentication; full autonomy cannot bypass it",
        details={"challenge": challenge, "handoff": "enabled_in_assisted_mode"},
    )


@dataclass(frozen=True, slots=True)
class AuthGate:
    """Signature-checked auth evidence, re-evaluated at every gated boundary.

    Why: a model captured before a challenge appeared is not evidence about the
    current page. The gate compares the live full-page signature (frames and
    attributes included) with the stored revision and re-observes on any change.
    """

    snapshots: SnapshotService
    autonomy: Autonomy

    async def check(self, session: Session) -> None:
        if self.autonomy is not Autonomy.FULL:
            return
        signature = await session.page.page_signature()
        model = self.snapshots.last_model_for(session)
        components = model.revision.get("components") if model is not None else None
        stored = components.get("dom_signature") if isinstance(components, Mapping) else None
        if model is None or stored != signature.digest():
            model = await self.snapshots.observe(session)
        challenge = detect_auth_challenge(model)
        if challenge is not None:
            raise _auth_required(challenge)


async def enforce_full_mode_gate(
    snapshots: SnapshotService,
    autonomy: Autonomy,
    session: Session,
) -> None:
    await AuthGate(snapshots, autonomy).check(session)


async def enforce_tool_gate(
    tool: str,
    args: Mapping[str, object],
    *,
    sessions: SessionRegistry,
    snapshots: SnapshotService,
    autonomy: Autonomy,
) -> None:
    """One aspect at the trust boundary; bypass is only autonomy != full."""
    guarded = tool in GATED_TOOLS or _gated_action(tool, args)
    if not guarded:
        return
    session_id = args.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        params = args.get("params")
        nested = params.get("session_id") if isinstance(params, Mapping) else None
        session_id = nested if isinstance(nested, str) else ""
    if not session_id:
        return
    session = sessions.get(session_id)
    await enforce_full_mode_gate(snapshots, autonomy, session)


def _gated_action(tool: str, args: Mapping[str, object]) -> bool:
    actions = GATED_ACTIONS.get(tool)
    if actions is None:
        return False
    action = args.get("action") or args.get("mode")
    return isinstance(action, str) and action in actions

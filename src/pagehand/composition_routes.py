"""Route-slice composition — per-context enforcement installed after the network bridge.

Split out of `composition_network.py` so that module stays under the file-size
law; it is composition-root code and listed in ``composition_root_scope``.
"""

from __future__ import annotations

from collections.abc import Sequence

from pagehand.adapters.playwright.route_bridge import PlaywrightRouteBridge
from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.network_ingest import NetworkIngest
from pagehand.application.route_egress import RouteTargetGuard
from pagehand.application.routes import RouteService
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.ports.clock import Sleeper


def _wire_routes(
    sessions: SessionRegistry,
    routes: RouteService,
    ingest: NetworkIngest,
    sleeper: Sleeper,
    *,
    targets: RouteTargetGuard | None = None,
    audit: AuditLog | None = None,
    allowed_origins: Sequence[str] = (),
) -> None:
    """Install per-context route enforcement after the network bridge (T-853).

    The binder is async because Playwright installs a route with an awaited
    ``context.route`` call; it runs after ``bind_network`` so the route bridge
    shares the network bridge's request ids and writes into the same record.
    """

    async def bind(session: Session) -> None:
        page = session.page
        attach = getattr(page, "bind_routes", None)
        identify = getattr(page, "request_id_of", None)
        if not callable(attach) or not callable(identify):
            return
        frame_id = getattr(page, "frame_id_of", None)

        async def check_target(target: str, current_url: str | None) -> None:
            if targets is not None:
                await targets.check(target, current_url=current_url, action="route_apply")

        def note_block(origin: str, code: str) -> None:
            if audit is None:
                return
            audit.record(
                AuditRecord(
                    seq=0,
                    tool="page_route",
                    action="egress_block",
                    session_id=session.session_id,
                    element_id=None,
                    snapshot_id=None,
                    duration_ms=0,
                    result="blocked",
                    target_id=origin,
                    mode=code,
                    scope="redirect",
                )
            )

        await attach(
            PlaywrightRouteBridge(
                routes,
                ingest,
                session,
                identify,
                sleeper=sleeper,
                frame_id=frame_id if callable(frame_id) else None,
                bounds=NetworkBounds(),
                allowed_origins=allowed_origins,
                target_check=check_target if targets is not None else None,
                on_blocked=note_block,
            )
        )

    sessions.set_route_binder(bind)


__all__ = ["_wire_routes"]

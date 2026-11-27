"""Network-slice composition — part of the composition root (M4).

Kept separate so both the root and this helper stay under the 300-line cap; the
module is listed in ``architecture.composition_root_scope``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pagehand.adapters.fs.network_bodies import FsBodyStore
from pagehand.adapters.fs.network_export import FsNetworkExportSink
from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.adapters.memory.routes import InMemoryRouteStore
from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.adapters.playwright.recorder import PlaywrightNetworkBridge
from pagehand.application.audit import AuditLog
from pagehand.application.egress import EgressGuard
from pagehand.application.events import EventService
from pagehand.application.network import NetworkService
from pagehand.application.network_export import NetworkExport
from pagehand.application.network_ingest import NetworkIngest
from pagehand.application.network_retention import NetworkRetention
from pagehand.application.network_stream_link import StreamLink
from pagehand.application.network_wait import NetworkWait
from pagehand.application.route_egress import RouteTargetGuard
from pagehand.application.routes import RouteService
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.stream_transmit import TransmitterRegistry
from pagehand.application.streams import StreamService
from pagehand.application.transport import TransportService
from pagehand.application.transport_guard import TransportGuard
from pagehand.application.wait import WaitService
from pagehand.composition_recording import recording_supervisor
from pagehand.composition_routes import _wire_routes
from pagehand.composition_transport import _transport_service
from pagehand.config import Config
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.stream import StreamBounds
from pagehand.ports.clock import Clock, Sleeper
from pagehand.ports.ids import IdGenerator
from pagehand.ports.recording import RecordingSupervisor
from pagehand.ports.secure_file import SecureFile


@dataclass(frozen=True, slots=True)
class NetworkRuntime:
    """The network slice's constructed owners, wired into one bundle."""

    network: NetworkService
    network_ingest: NetworkIngest
    streams: StreamService
    network_export: NetworkExport
    retention: NetworkRetention
    routes: RouteService
    transport: TransportService
    transport_guard: TransportGuard
    waits: WaitService
    transmitters: TransmitterRegistry
    recording: RecordingSupervisor | None


def _network_runtime(
    config: Config,
    sessions: SessionRegistry,
    audit: AuditLog,
    events: EventService,
    ids: IdGenerator,
    clock: Clock,
    sleeper: Sleeper,
    egress: EgressGuard | None,
    *,
    secure: SecureFile | None = None,
) -> NetworkRuntime:
    """Construct and wire the four M4 tools plus the network-backed waits."""
    network, ingest, streams, export, retention, recorder, transmitters, recording = (
        _network_service(config, sessions, audit, events, ids, clock, secure=secure)
    )
    targets = RouteTargetGuard(egress, allowed_origins=config.route_allowed_origins)
    routes = _route_service(sessions, audit, targets, config.route_allowed_origins)
    sessions.add_close_hook(routes.release_session)
    transport = _transport_service(config, sessions, audit, clock, secure=secure)
    guard = TransportGuard(
        transport.policy_for,
        clock,
        sleeper,
        audit=audit,
    )
    # Context creation consults the profile transport plan; a live context only
    # reports ``requires_new_context`` (TRANSPORT §1–§3).
    sessions.set_transport_options(transport.plan_for_profile)
    _wire_routes(
        sessions,
        routes,
        ingest,
        sleeper,
        targets=targets,
        audit=audit,
        allowed_origins=config.route_allowed_origins,
    )
    waits = WaitService(
        clock,
        sleeper,
        config.bounds,
        network=NetworkWait(recorder, sessions, clock, sleeper, bounds=config.bounds),
    )
    return NetworkRuntime(
        network=network,
        network_ingest=ingest,
        streams=streams,
        network_export=export,
        retention=retention,
        routes=routes,
        transport=transport,
        transport_guard=guard,
        waits=waits,
        transmitters=transmitters,
        recording=recording,
    )


def _network_service(
    config: Config,
    sessions: SessionRegistry,
    audit: AuditLog,
    events: EventService,
    ids: IdGenerator,
    clock: Clock,
    *,
    secure: SecureFile | None = None,
) -> tuple[
    NetworkService,
    NetworkIngest,
    StreamService,
    NetworkExport,
    NetworkRetention,
    InMemoryNetworkRecorder,
    TransmitterRegistry,
    RecordingSupervisor | None,
]:
    """Construct the one journal + body store + stream store + export quartet."""
    bounds = NetworkBounds()
    stream_bounds = StreamBounds()
    streams = InMemoryStreamStore(bounds=stream_bounds)
    transmitters = TransmitterRegistry()
    recording = recording_supervisor(config, ids, clock)
    bodies = FsBodyStore(
        config.artifact_root / "network_bodies",
        max_bytes=bounds.body_artifact_max,
        secure=secure,
    )
    recorder = InMemoryNetworkRecorder(
        bounds=bounds,
        bodies=bodies,
        record_to_disk=recording is not None,
        disk_root=config.artifact_root / "network",
        clock=clock,
        secure=secure,
        recording=recording,
    )
    sessions.add_close_hook(recorder.release)
    service = NetworkService(
        recorder, sessions, bounds=bounds, audit=audit, body_store=bodies, recording=recording
    )
    link = StreamLink(streams, recorder, sessions)
    ingest = NetworkIngest(recorder, sessions, events, streams, bounds=bounds, links=link)
    stream_service = StreamService(
        streams,
        sessions,
        clock,
        audit=audit,
        bounds=stream_bounds,
        links=link,
        transmitters=transmitters,
    )
    # Export is a consumer of the same journal, jailed under the artifact root;
    # it is local-only and never uploads (ADR 0060).
    export_sink = FsNetworkExportSink(config.artifact_root / "network_exports", secure=secure)
    export = NetworkExport(recorder, sessions, sink=export_sink, bounds=bounds, body_store=bodies)
    retention = NetworkRetention(
        recorder,
        sessions,
        sink=export_sink,
        export=export,
        bodies=bodies,
        clock=clock,
        audit=audit,
        bounds=bounds,
        recording=recording,
    )
    sessions.add_close_hook(ingest.release)
    # ADR 0067: the outbound edge is bound per session and released with it.
    sessions.add_close_hook(transmitters.release)

    async def bind(session: Session) -> None:
        """Wire the per-session ingest claim and attach the Playwright bridge."""
        # The ingest writer exists for every composed session, so request and
        # response are honest claims from the start; the browser signal is a
        # separate per-session fact.
        events.bind_network_ingest(session.session_id)
        attach = getattr(session.page, "bind_network", None)
        if callable(attach):
            bridge = PlaywrightNetworkBridge(
                ingest, session, ids, bounds=bounds, now_ms=clock.now_ms
            )
            await attach(bridge)
            # The bridge is the session's StreamTransmitter: page_ws asks it
            # first and records only what the wire accepted (ADR 0067).
            transmitters.bind(session.session_id, bridge.sockets)
            events.bind_network_signal(session.session_id)

    sessions.set_network_binder(bind)
    return (
        service,
        ingest,
        stream_service,
        export,
        retention,
        recorder,
        transmitters,
        recording,
    )


def _route_service(
    sessions: SessionRegistry,
    audit: AuditLog,
    targets: RouteTargetGuard,
    allowed_origins: Sequence[str],
) -> RouteService:
    """One RouteSet per composed app; redirect targets obey DNS + origin policy."""
    return RouteService(
        InMemoryRouteStore(),
        sessions,
        audit=audit,
        allowed_origins=allowed_origins,
        targets=targets,
    )


__all__ = [
    "NetworkRuntime",
    "_network_runtime",
    "_network_service",
    "_route_service",
    "_wire_routes",
]

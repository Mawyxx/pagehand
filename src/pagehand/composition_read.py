"""Read-stack composition — revisions, navigation, snapshots and routing (M2+M4).

Part of the composition root: kept in its own module so ``build_app`` stays under the
file-size law and keeps the same wiring order the tests exercise.
"""

from __future__ import annotations

from dataclasses import dataclass

from pagehand.application.ax import AxService
from pagehand.application.cache import SnapshotCache
from pagehand.application.delta import DeltaService
from pagehand.application.egress import EgressGuard
from pagehand.application.events import EventService
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.observe import ObservationProjector
from pagehand.application.read import ReadRouter
from pagehand.application.revision import RevisionService
from pagehand.application.snapshot import SnapshotService
from pagehand.application.transport_guard import TransportGuard
from pagehand.config import Config
from pagehand.ports.clock import Clock, Sleeper
from pagehand.ports.extractor import PageExtractor
from pagehand.ports.ids import IdGenerator


@dataclass(frozen=True, slots=True)
class ReadRuntime:
    revisions: RevisionService
    navigation: NavigationSupervisor
    cache: SnapshotCache
    deltas: DeltaService
    snapshots: SnapshotService
    projector: ObservationProjector
    ax: AxService
    reads: ReadRouter


def _read_runtime(
    config: Config,
    extractor: PageExtractor,
    ids: IdGenerator,
    clock: Clock,
    sleeper: Sleeper,
    events: EventService,
    egress: EgressGuard | None,
    guard: TransportGuard,
) -> ReadRuntime:
    """Construct the one snapshot/read chain; nothing here performs browser I/O."""
    revisions = RevisionService()
    navigation = NavigationSupervisor(clock, config.bounds, sleeper, events, egress, guard)
    cache = SnapshotCache(
        clock,
        ttl_ms=config.bounds.cache_ttl_ms,
        max_entries=config.bounds.cache_entries,
    )
    deltas = DeltaService(
        config.bounds.delta_window,
        max_revision_chars=config.bounds.max_revision_chars,
    )
    snapshots = SnapshotService(
        extractor,
        clock,
        ids,
        config.bounds,
        sleeper,
        revisions=revisions,
        cache=cache,
        deltas=deltas,
        events=events,
    )
    projector = ObservationProjector(config.bounds)
    ax = AxService(config.bounds)
    reads = ReadRouter(snapshots, deltas, events, ax, config.bounds, projector=projector)
    return ReadRuntime(
        revisions=revisions,
        navigation=navigation,
        cache=cache,
        deltas=deltas,
        snapshots=snapshots,
        projector=projector,
        ax=ax,
        reads=reads,
    )


__all__ = ["ReadRuntime", "_read_runtime"]

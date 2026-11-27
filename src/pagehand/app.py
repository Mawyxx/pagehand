"""App container — lifecycle and health; adapters are wired by `composition`."""

from __future__ import annotations

from dataclasses import dataclass, field

from pagehand.application.action import ActionService
from pagehand.application.artifacts import ArtifactService
from pagehand.application.audit import AuditLog
from pagehand.application.ax import AxService
from pagehand.application.bundles import BundleService
from pagehand.application.cache import SnapshotCache
from pagehand.application.checkpoint import CheckpointService
from pagehand.application.collect import CollectService
from pagehand.application.delta import DeltaService
from pagehand.application.dispatch import DispatchLedger
from pagehand.application.downloads import DownloadService
from pagehand.application.events import EventService
from pagehand.application.extract import ExtractService
from pagehand.application.handoff import HandoffCoordinator
from pagehand.application.job import JobService
from pagehand.application.keys import KeyService
from pagehand.application.leases import LeaseRegistry
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.network import NetworkService
from pagehand.application.network_export import NetworkExport
from pagehand.application.network_ingest import NetworkIngest
from pagehand.application.network_retention import NetworkRetention
from pagehand.application.profiles import ProfilesService
from pagehand.application.read import ReadRouter
from pagehand.application.reconcile import ReconcileService
from pagehand.application.revision import RevisionService
from pagehand.application.routes import RouteService
from pagehand.application.schemas import SchemaRegistry
from pagehand.application.secrets import SecretService
from pagehand.application.session import SessionRegistry
from pagehand.application.snapshot import SnapshotService
from pagehand.application.state import StateService
from pagehand.application.storage import StorageService
from pagehand.application.stream_transmit import TransmitterRegistry
from pagehand.application.streams import StreamService
from pagehand.application.tabs import TabService
from pagehand.application.task import TaskService
from pagehand.application.transport import TransportService
from pagehand.application.wait import WaitService
from pagehand.config import Config
from pagehand.domain.errors import PageHandError
from pagehand.interfaces.mcp.tools import ToolRouter
from pagehand.ports.browser import BrowserDriver
from pagehand.ports.clock import Clock, Sleeper
from pagehand.ports.extractor import PageExtractor
from pagehand.ports.home import ProfileHome
from pagehand.ports.recording import RecordingSupervisor


@dataclass(slots=True)
class App:
    config: Config
    clock: Clock
    sleeper: Sleeper
    driver: BrowserDriver
    extractor: PageExtractor
    sessions: SessionRegistry
    navigation: NavigationSupervisor
    network: NetworkService
    network_export: NetworkExport
    network_ingest: NetworkIngest
    network_retention: NetworkRetention
    streams: StreamService
    transmitters: TransmitterRegistry
    transport: TransportService
    routes: RouteService
    snapshots: SnapshotService
    waits: WaitService
    actions: ActionService
    reads: ReadRouter
    extracts: ExtractService
    schemas: SchemaRegistry
    revisions: RevisionService
    cache: SnapshotCache
    deltas: DeltaService
    events: EventService
    ax: AxService
    tasks: TaskService
    jobs: JobService
    collects: CollectService
    downloads: DownloadService
    artifacts: ArtifactService
    dispatch: DispatchLedger
    reconcile: ReconcileService
    tabs: TabService
    handoff: HandoffCoordinator
    profiles: ProfilesService
    keys: KeyService | None
    state: StateService | None
    storage: StorageService
    secrets: SecretService
    bundles: BundleService
    checkpoints: CheckpointService
    leases: LeaseRegistry
    home: ProfileHome
    audit: AuditLog
    toolset: str
    autonomy: str
    recording: RecordingSupervisor | None = None
    tools: ToolRouter = field(init=False)

    def __post_init__(self) -> None:
        self.tools = ToolRouter(self)

    async def close(self) -> None:
        failure: PageHandError | None = None
        try:
            await self.checkpoints.checkpoint_all(
                self.sessions, reason="close", now_ms=self.clock.now_ms()
            )
        except PageHandError as exc:
            failure = exc
        self.artifacts.purge(
            now_ms=self.clock.now_ms(), retention_ms=self.config.artifact_retention_ms
        )
        self.network_retention.purge(now_ms=self.clock.now_ms())
        self.handoff.close()
        await self.sessions.close_all()
        # ADR 0069: the one clean-close hook writes clean_close=true and fsyncs
        # the marker before the OS lock is released with the process.
        if self.recording is not None:
            self.recording.release(clean=True)
        self.profiles.close()
        await self.driver.close()
        if failure is not None:
            raise failure

    async def sweep(self, *, now_ms: int | None = None) -> dict[str, object]:
        """Runtime idle/lifetime sweep — one call per timer tick, no threads."""
        now = self.clock.now_ms() if now_ms is None else now_ms
        if self.recording is not None:
            self.recording.heartbeat()
        suspended: list[str] = []
        if self.checkpoints.enabled:
            suspended = await self.checkpoints.suspend_idle(self.sessions, now_ms=now)
        expired = await self.checkpoints.expire_due(self.sessions, now_ms=now)
        await self.handoff.expire(now)
        self.network_retention.purge(now_ms=now)
        return {"suspended": suspended, "expired": expired}

    def health(self) -> dict[str, object]:
        return {
            "toolset": self.toolset,
            "engine": self.config.engine,
            "sessions": self.sessions.list(),
            "degraded": False,
        }

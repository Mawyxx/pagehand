"""App protocol for the MCP boundary — no adapter imports, no page access."""

from __future__ import annotations

from typing import Protocol

from pagehand.application.action import ActionService
from pagehand.application.audit import AuditLog
from pagehand.application.bundles import BundleService
from pagehand.application.checkpoint import CheckpointService
from pagehand.application.collect import CollectService
from pagehand.application.delta import DeltaService
from pagehand.application.downloads import DownloadService
from pagehand.application.extract import ExtractService
from pagehand.application.handoff import HandoffCoordinator
from pagehand.application.job import JobService
from pagehand.application.leases import LeaseRegistry
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.network import NetworkService
from pagehand.application.network_export import NetworkExport
from pagehand.application.profiles import ProfilesService
from pagehand.application.read import ReadRouter
from pagehand.application.reconcile import ReconcileService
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
from pagehand.ports.clock import Clock


class AppLike(Protocol):
    sessions: SessionRegistry
    navigation: NavigationSupervisor
    network: NetworkService
    network_export: NetworkExport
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
    deltas: DeltaService
    tasks: TaskService
    jobs: JobService
    collects: CollectService
    downloads: DownloadService
    reconcile: ReconcileService
    tabs: TabService
    handoff: HandoffCoordinator
    profiles: ProfilesService
    storage: StorageService
    secrets: SecretService
    bundles: BundleService
    checkpoints: CheckpointService
    state: StateService | None
    leases: LeaseRegistry
    audit: AuditLog
    clock: Clock
    toolset: str
    autonomy: str

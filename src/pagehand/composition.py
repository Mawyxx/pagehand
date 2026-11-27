"""Composition root — the only place concrete adapters are constructed."""

from __future__ import annotations

import secrets

from pagehand.adapters.extractor.js import PlaywrightExtractor
from pagehand.adapters.fs.artifacts import FsArtifactStore
from pagehand.adapters.fs.profile_home import FsProfileHome
from pagehand.adapters.fs.secure_file import open_secure_file
from pagehand.adapters.memory.schemas import MemorySchemaStore
from pagehand.adapters.playwright.driver import PlaywrightDriver
from pagehand.adapters.system.clock import SystemClock, SystemSleeper
from pagehand.adapters.system.ids import SystemIdGenerator
from pagehand.adapters.unavailable import (
    UnavailableBrowserDriver as UnavailableBrowserDriver,
)
from pagehand.adapters.unavailable import UnavailableExtractor
from pagehand.app import App as App
from pagehand.application.action import ActionService
from pagehand.application.artifacts import ArtifactService
from pagehand.application.audit import AuditLog
from pagehand.application.auth import AuthGate
from pagehand.application.collect import CollectService
from pagehand.application.events import EventService
from pagehand.application.extract import ExtractService
from pagehand.application.idempotency import IdempotencyStore
from pagehand.application.job import JobService
from pagehand.application.job_store import JobStore
from pagehand.application.leases import LeaseRegistry
from pagehand.application.reconcile import ReconcileService
from pagehand.application.schemas import SchemaRegistry
from pagehand.application.secure_file import SecureFileGuard
from pagehand.application.session import SessionRegistry
from pagehand.application.tabs import TabService
from pagehand.application.task import TaskService
from pagehand.application.task_store import TaskStore
from pagehand.composition_capture import _bundle_service, _secret_service
from pagehand.composition_downloads import _downloads, downloads_exposed
from pagehand.composition_network import _network_runtime
from pagehand.composition_read import _read_runtime
from pagehand.composition_services import (
    _checkpoint_service,
    _dispatch_ledger,
    _handoff_coordinator,
    _profile_service,
    _profile_store,
    _resolver_and_egress,
    _storage_service,
    _wire_busy_probe,
)
from pagehand.config import Config
from pagehand.domain.auth_epoch import AuthEpochGuard
from pagehand.ports.artifacts import ArtifactStore
from pagehand.ports.browser import BrowserDriver, BrowserOptions
from pagehand.ports.bundles import BundleStore
from pagehand.ports.clock import Clock, Sleeper
from pagehand.ports.extractor import PageExtractor
from pagehand.ports.handoff import HandoffConsole
from pagehand.ports.keys import KeyBackend
from pagehand.ports.net import HostResolver
from pagehand.ports.passphrase import PassphraseSource
from pagehand.ports.profiles import ProfileStore
from pagehand.ports.schemas import SchemaStore
from pagehand.ports.secret_source import SecretSource
from pagehand.ports.storage import StorageOps
from pagehand.ports.timer import Timer
from pagehand.ports.tokens import TokenSource


async def build_app(
    config: Config,
    *,
    driver: BrowserDriver | None = None,
    extractor: PageExtractor | None = None,
    clock: Clock | None = None,
    sleeper: Sleeper | None = None,
    key_backend: KeyBackend | None = None,
    storage_ops: StorageOps | None = None,
    passphrase: PassphraseSource | None = None,
    secret_source: SecretSource | None = None,
    bundle_store: BundleStore | None = None,
    resolver: HostResolver | None = None,
    timer: Timer | None = None,
    tokens: TokenSource | None = None,
    console: HandoffConsole | None = None,
) -> App:
    resolved_clock, resolved_sleeper = clock or SystemClock(), sleeper or SystemSleeper()
    ids = SystemIdGenerator()
    audit = AuditLog()
    secure = open_secure_file()
    store: ProfileStore = _profile_store(config, resolved_clock)
    home = FsProfileHome(config.persistent_root, secure=secure)
    auth_guard = AuthEpochGuard()
    leases = LeaseRegistry(
        resolved_clock,
        ids,
        audit=audit,
        read_ttl_ms=config.read_lease_ttl_ms,
        write_ttl_ms=config.write_lease_ttl_ms,
    )
    resolved_driver = driver or (
        PlaywrightDriver(resolved_clock, SystemIdGenerator(), secure=secure)
        if config.real_io
        else UnavailableBrowserDriver()
    )
    resolved_extractor = extractor or (
        PlaywrightExtractor() if config.real_io else UnavailableExtractor()
    )
    sessions = SessionRegistry(
        resolved_driver,
        resolved_clock,
        ids,
        default_options=BrowserOptions(
            engine=config.engine,
            headless=config.headless,
            viewport=config.viewport,
            locale=config.locale,
            timezone=config.timezone,
            cdp_fallback=config.cdp_fallback,
            # Engine default is true; only a profile exposing page_capture accepts (ADR 0072).
            accept_downloads=downloads_exposed(config),
        ),
        leases=leases,
        audit=audit,
        idle_timeout_ms=config.idle_timeout_ms,
    )
    events = EventService(resolved_clock, config.bounds, sinks=())
    _resolved_resolver, egress = _resolver_and_egress(config, resolver, audit)
    runtime = _network_runtime(
        config,
        sessions,
        audit,
        events,
        ids,
        resolved_clock,
        resolved_sleeper,
        egress,
        secure=secure,
    )
    read_runtime = _read_runtime(
        config,
        resolved_extractor,
        ids,
        resolved_clock,
        resolved_sleeper,
        events,
        egress,
        runtime.transport_guard,
    )
    downloads = _downloads(config, sessions, resolved_clock, ids, audit, events, secure=secure)
    runtime.waits.set_downloads(downloads)
    dispatch = _dispatch_ledger(config, store, resolved_clock, ids)
    auth = AuthGate(read_runtime.snapshots, config.autonomy)
    actions = ActionService(
        read_runtime.snapshots,
        runtime.waits,
        read_runtime.navigation,
        IdempotencyStore(secrets.token_bytes(32)),
        projector=read_runtime.projector,
        events=events,
        dispatch=dispatch,
        bounds=config.bounds,
        upload_root=config.upload_root,
        upload_max_bytes=config.upload_max_bytes,
        auth=auth,
        guard=runtime.transport_guard,
    )
    schema_store: SchemaStore = MemorySchemaStore()
    schemas = SchemaRegistry(schema_store, resolved_clock)
    extracts = ExtractService(
        read_runtime.snapshots,
        read_runtime.navigation,
        schemas,
        actions=actions,
        bounds=config.bounds,
        audit=audit,
        auth=auth,
    )
    artifact_store: ArtifactStore = FsArtifactStore(
        config.artifact_root,
        max_bytes=config.bounds.artifact_max_bytes,
        secure=secure,
    )
    artifacts = ArtifactService(artifact_store, config.bounds, guard=SecureFileGuard(secure))
    tasks = TaskService(
        TaskStore(SystemIdGenerator(), resolved_clock),
        actions,
        clock=resolved_clock,
        bounds=config.bounds,
        extracts=extracts,
        artifacts=artifacts,
        dispatch=dispatch,
        auth=auth,
    )
    collects = CollectService(extracts, actions, artifacts, bounds=config.bounds, auth=auth)
    jobs = JobService(
        JobStore(SystemIdGenerator(), resolved_clock), tasks, collects, sessions, resolved_clock
    )
    _wire_busy_probe(sessions, tasks, jobs)
    reconcile = ReconcileService(dispatch, sessions, read_runtime.snapshots)
    profiles, key_service, state = _profile_service(
        config,
        store,
        sessions,
        resolved_clock,
        ids,
        audit,
        key_backend,
        home,
        auth_guard,
        secure=secure,
    )
    checkpoints = _checkpoint_service(config, state, resolved_clock, store, audit, auth_guard)
    storage = _storage_service(
        config, profiles, sessions, state, resolved_clock, audit, storage_ops
    )
    secret_service = _secret_service(
        config, sessions, actions, resolved_clock, ids, audit, secret_source, secure=secure
    )
    bundles = _bundle_service(
        config,
        profiles,
        state,
        resolved_clock,
        ids,
        audit,
        passphrase,
        bundle_store,
        secure=secure,
    )
    handoff = _handoff_coordinator(
        config,
        sessions,
        read_runtime.snapshots,
        checkpoints,
        leases,
        resolved_clock,
        ids,
        audit,
        tokens,
        console,
        timer,
    )
    app = App(
        config=config,
        clock=resolved_clock,
        sleeper=resolved_sleeper,
        driver=resolved_driver,
        extractor=resolved_extractor,
        sessions=sessions,
        navigation=read_runtime.navigation,
        network=runtime.network,
        network_export=runtime.network_export,
        network_ingest=runtime.network_ingest,
        network_retention=runtime.retention,
        streams=runtime.streams,
        transmitters=runtime.transmitters,
        transport=runtime.transport,
        routes=runtime.routes,
        snapshots=read_runtime.snapshots,
        waits=runtime.waits,
        actions=actions,
        extracts=extracts,
        reads=read_runtime.reads,
        schemas=schemas,
        revisions=read_runtime.revisions,
        cache=read_runtime.cache,
        deltas=read_runtime.deltas,
        events=events,
        ax=read_runtime.ax,
        tasks=tasks,
        jobs=jobs,
        collects=collects,
        downloads=downloads,
        artifacts=artifacts,
        dispatch=dispatch,
        reconcile=reconcile,
        tabs=TabService(),
        handoff=handoff,
        profiles=profiles,
        keys=key_service,
        state=state,
        storage=storage,
        secrets=secret_service,
        bundles=bundles,
        checkpoints=checkpoints,
        leases=leases,
        home=home,
        audit=audit,
        toolset=config.toolset.value,
        autonomy=config.autonomy.value,
        recording=runtime.recording,
    )
    return app

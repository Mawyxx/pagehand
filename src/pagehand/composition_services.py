"""Composition helpers — part of the composition root, kept under the 300-line cap.

These helpers construct adapters only from `build_app`; they are listed in
`architecture.composition_root_scope` so the composition-root gate treats them as
the root rather than as application code.
"""

from __future__ import annotations

import os

from pagehand.adapters.crypto.cipher import AesGcmCipher
from pagehand.adapters.crypto.keys import build_backend
from pagehand.adapters.handoff.loopback import LoopbackConsole
from pagehand.adapters.memory.profiles import InMemoryProfileStore
from pagehand.adapters.memory.state import InMemoryStateVault
from pagehand.adapters.playwright.state import PlaywrightStateCapture
from pagehand.adapters.playwright.storage import PlaywrightStorageOps
from pagehand.adapters.sqlite.dispatch import SqliteDispatchStore
from pagehand.adapters.sqlite.profiles import SqliteProfileStore
from pagehand.adapters.sqlite.state import SqliteStateVault
from pagehand.adapters.system.dns import SystemResolver
from pagehand.adapters.system.timer import AsyncioTimer
from pagehand.adapters.system.tokens import SecretsTokenSource
from pagehand.application.audit import AuditLog
from pagehand.application.checkpoint import CheckpointService
from pagehand.application.dispatch import DispatchLedger
from pagehand.application.egress import EgressGuard
from pagehand.application.handoff import HandoffCoordinator
from pagehand.application.job import JobService
from pagehand.application.keys import KeyService
from pagehand.application.leases import LeaseRegistry
from pagehand.application.profiles import ProfilesService
from pagehand.application.session import SessionRegistry
from pagehand.application.snapshot import SnapshotService
from pagehand.application.state import StateService
from pagehand.application.storage import StorageService
from pagehand.application.task import TaskService
from pagehand.config import Config
from pagehand.domain.auth_epoch import AuthEpochGuard
from pagehand.domain.checkpoint import CheckpointPolicy
from pagehand.domain.handoff import HandoffPolicy
from pagehand.domain.state_payload import StateBudget
from pagehand.ports.clock import Clock
from pagehand.ports.crypto import Cipher
from pagehand.ports.dispatch import DispatchStore
from pagehand.ports.handoff import HandoffConsole
from pagehand.ports.home import ProfileHome
from pagehand.ports.ids import IdGenerator
from pagehand.ports.keys import KeyBackend
from pagehand.ports.net import HostResolver
from pagehand.ports.profiles import ProfileStore
from pagehand.ports.secure_file import SecureFile
from pagehand.ports.state import StateCapture, StateVault
from pagehand.ports.storage import StorageOps
from pagehand.ports.timer import Timer
from pagehand.ports.tokens import TokenSource


def _resolve_backend(
    config: Config,
    key_backend: KeyBackend | None,
    *,
    secure: SecureFile | None = None,
) -> KeyBackend | None:
    if key_backend is not None:
        return key_backend
    if config.key_backend == "none":
        return None
    return build_backend(
        env=os.environ,
        key_root=config.key_root,
        prefer=config.key_backend,
        secure=secure,
    )


def _profile_service(
    config: Config,
    store: ProfileStore,
    sessions: SessionRegistry,
    clock: Clock,
    ids: IdGenerator,
    audit: AuditLog,
    key_backend: KeyBackend | None,
    home: ProfileHome,
    auth_guard: AuthEpochGuard,
    *,
    secure: SecureFile | None = None,
) -> tuple[ProfilesService, KeyService | None, StateService | None]:
    backend = _resolve_backend(config, key_backend, secure=secure)
    keys = None if backend is None else KeyService(backend, store)
    state = _state_service(config, store, keys, clock)
    service = ProfilesService(
        store,
        sessions,
        clock,
        ids,
        audit=audit,
        keys=keys,
        state=state,
        home=home,
        context_mode=config.context_mode,
        max_lifetime_ms=config.max_lifetime_ms,
        list_default=config.profile_list_default,
        list_max=config.profile_list_max,
        auth_guard=auth_guard,
    )
    return service, keys, state


def _state_service(
    config: Config,
    store: ProfileStore,
    keys: KeyService | None,
    clock: Clock,
) -> StateService | None:
    if keys is None:
        return None
    vault: StateVault = (
        SqliteStateVault(store.connection)
        if isinstance(store, SqliteProfileStore)
        else InMemoryStateVault()
    )
    capture: StateCapture = PlaywrightStateCapture()
    cipher: Cipher = AesGcmCipher()
    return StateService(
        capture,
        vault,
        cipher,
        keys,
        clock,
        budget=StateBudget(config.state_budget_bytes),
        auth_epoch=lambda profile_id: store.get(profile_id).auth_epoch,
    )


def _storage_service(
    config: Config,
    profiles: ProfilesService,
    sessions: SessionRegistry,
    state: StateService | None,
    clock: Clock,
    audit: AuditLog,
    ops: StorageOps | None,
) -> StorageService:
    resolved = ops or PlaywrightStorageOps()
    return StorageService(profiles, sessions, state, resolved, clock, audit=audit)


def _handoff_coordinator(
    config: Config,
    sessions: SessionRegistry,
    snapshots: SnapshotService,
    checkpoints: CheckpointService,
    leases: LeaseRegistry,
    clock: Clock,
    ids: IdGenerator,
    audit: AuditLog,
    tokens: TokenSource | None,
    console: HandoffConsole | None,
    timer: Timer | None,
) -> HandoffCoordinator:
    return HandoffCoordinator(
        sessions,
        snapshots,
        checkpoints,
        leases,
        clock,
        ids,
        tokens or SecretsTokenSource(),
        console
        or LoopbackConsole(
            base_url=config.handoff_console_url,
            remote_base=config.handoff_remote_url or None,
            allow_remote=config.handoff_allow_remote,
            allowlist=config.handoff_remote_allowlist,
        ),
        timer or AsyncioTimer(),
        policy=HandoffPolicy(
            timeout_ms=config.handoff_timeout_ms,
            max_timeout_ms=config.handoff_max_timeout_ms,
            result_ttl_ms=config.handoff_result_ttl_ms,
            max_result_ttl_ms=config.handoff_max_result_ttl_ms,
        ),
        audit=audit,
        autonomy=config.autonomy.value,
        allow_remote=config.handoff_allow_remote,
    )


def _dispatch_ledger(
    config: Config, store: ProfileStore, clock: Clock, ids: IdGenerator
) -> DispatchLedger:
    dispatch_store: DispatchStore | None = (
        SqliteDispatchStore(store.connection)
        if config.durable_profiles and isinstance(store, SqliteProfileStore)
        else None
    )
    return DispatchLedger(
        clock,
        ids,
        ttl_ms=config.bounds.dispatch_ttl_ms,
        store=dispatch_store,
    )


def _egress_guard(
    config: Config, resolver: HostResolver | None, audit: AuditLog
) -> EgressGuard | None:
    if resolver is None:
        return None
    return EgressGuard(
        resolver,
        audit=audit,
        allow_private=config.egress_allow_private,
        dns_timeout_ms=config.egress_dns_timeout_ms,
    )


def _resolver_and_egress(
    config: Config, resolver: HostResolver | None, audit: AuditLog
) -> tuple[HostResolver | None, EgressGuard | None]:
    """One construction point for the resolver and the egress guard it feeds."""
    resolved = resolver or (SystemResolver() if config.real_io else None)
    return resolved, _egress_guard(config, resolved, audit)


def _wire_busy_probe(sessions: SessionRegistry, tasks: TaskService, jobs: JobService) -> None:
    """One probe: the idle sweep must see the same task/job truth as the tools."""
    sessions.set_busy_probe(
        lambda session_id: tasks.is_busy(session_id) or jobs.is_busy(session_id)
    )


def _checkpoint_service(
    config: Config,
    state: StateService | None,
    clock: Clock,
    store: ProfileStore,
    audit: AuditLog,
    guard: AuthEpochGuard,
) -> CheckpointService:
    policy = CheckpointPolicy(
        every_actions=config.checkpoint_every_actions,
        every_ms=config.checkpoint_every_ms,
        idle_ms=config.idle_timeout_ms,
        max_lifetime_ms=config.max_lifetime_ms,
        pin_ms=config.pin_ttl_ms,
    )
    return CheckpointService(
        state,
        clock,
        policy=policy,
        audit=audit,
        auth_epoch=lambda profile_id: store.get(profile_id).auth_epoch,
        auth_guard=guard,
    )


def _profile_store(config: Config, clock: Clock) -> ProfileStore:
    """One construction point for the durable or in-memory profile store."""
    if config.durable_profiles:
        return SqliteProfileStore(config.db_path, now_ms=clock.now_ms())
    return InMemoryProfileStore()

"""Readiness policy and navigation epoch — pure, deterministic, no timers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError


class ReadinessLevel(StrEnum):
    ATTACHED = "attached"
    BODY_READY = "body_ready"
    DOM_READY = "dom_ready"
    LOADED = "loaded"
    NETWORK_QUIET = "network_quiet"
    DOM_QUIET = "dom_quiet"
    SETTLED = "settled"


class WaitKind(StrEnum):
    AUTO = "auto"
    DOMCONTENTLOADED = "domcontentloaded"
    LOAD = "load"
    NETWORKIDLE = "networkidle"
    SELECTOR = "selector"
    TEXT = "text"
    URL = "url"
    MUTATION = "mutation"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class WaitPolicy:
    kind: WaitKind = WaitKind.AUTO
    value: str | None = None
    timeout_ms: int = 8_000
    settle_ms: int = 400
    quiet_ms: int = 500

    @classmethod
    def auto(cls, timeout_ms: int = 8_000) -> WaitPolicy:
        return cls(kind=WaitKind.AUTO, timeout_ms=timeout_ms)

    @classmethod
    def selector(cls, value: str, timeout_ms: int = 8_000) -> WaitPolicy:
        return cls(kind=WaitKind.SELECTOR, value=value, timeout_ms=timeout_ms)

    @classmethod
    def text(cls, value: str, timeout_ms: int = 8_000) -> WaitPolicy:
        return cls(kind=WaitKind.TEXT, value=value, timeout_ms=timeout_ms)

    @classmethod
    def url(cls, value: str, timeout_ms: int = 8_000) -> WaitPolicy:
        return cls(kind=WaitKind.URL, value=value, timeout_ms=timeout_ms)


@dataclass(frozen=True, slots=True)
class NavigationEpoch:
    navigation_id: str
    url: str = ""
    final_url: str = ""
    http_status: int = 0
    ready_state: str = "loading"
    body_ready: bool = False
    pending_requests: int = 0
    dom_revision: int = 0
    last_mutation_ms: int = 0
    last_network_ms: int = 0
    started_at_ms: int = 0
    settled_at_ms: int = 0
    retry_count: int = 0
    settled_by: str = ""


@dataclass(frozen=True, slots=True)
class ReadinessState:
    level: ReadinessLevel
    ready_state: str
    body_ready: bool
    dom_quiet: bool
    network_quiet: bool
    stable: bool
    settled_by: str


def _dom_quiet(epoch: NavigationEpoch, now_ms: int, settle_ms: int) -> bool:
    return epoch.body_ready and (now_ms - epoch.last_mutation_ms) >= settle_ms


def _network_quiet(epoch: NavigationEpoch, now_ms: int, quiet_ms: int) -> bool:
    return epoch.pending_requests == 0 and (now_ms - epoch.last_network_ms) >= quiet_ms


def _state(
    epoch: NavigationEpoch,
    level: ReadinessLevel,
    *,
    dom_quiet: bool,
    net_quiet: bool,
    stable: bool,
    settled_by: str,
    body_ready: bool = True,
) -> ReadinessState:
    return ReadinessState(
        level, epoch.ready_state, body_ready, dom_quiet, net_quiet, stable, settled_by
    )


def _policy_state(
    epoch: NavigationEpoch,
    policy: WaitPolicy,
    *,
    dom_quiet: bool,
    net_quiet: bool,
    dom_ready: bool,
    loaded: bool,
) -> ReadinessState | None:
    if policy.kind is WaitKind.DOMCONTENTLOADED and dom_ready:
        return _state(
            epoch,
            ReadinessLevel.DOM_READY,
            dom_quiet=dom_quiet,
            net_quiet=net_quiet,
            stable=True,
            settled_by="dom_ready",
        )
    if policy.kind is WaitKind.LOAD and loaded:
        return _state(
            epoch,
            ReadinessLevel.LOADED,
            dom_quiet=dom_quiet,
            net_quiet=net_quiet,
            stable=True,
            settled_by="load",
        )
    if policy.kind is WaitKind.NETWORKIDLE and net_quiet:
        return _state(
            epoch,
            ReadinessLevel.NETWORK_QUIET,
            dom_quiet=dom_quiet,
            net_quiet=True,
            stable=True,
            settled_by="network_quiet",
        )
    if policy.kind is WaitKind.NONE:
        return _state(
            epoch,
            ReadinessLevel.ATTACHED,
            dom_quiet=dom_quiet,
            net_quiet=net_quiet,
            stable=True,
            settled_by="none",
        )
    return None


def _settle_state(
    epoch: NavigationEpoch,
    *,
    dom_quiet: bool,
    net_quiet: bool,
    dom_ready: bool,
    loaded: bool,
) -> ReadinessState:
    if loaded and net_quiet and dom_quiet:
        return _state(
            epoch,
            ReadinessLevel.SETTLED,
            dom_quiet=True,
            net_quiet=True,
            stable=True,
            settled_by="dom_quiet",
        )
    if loaded and net_quiet:
        return _state(
            epoch,
            ReadinessLevel.NETWORK_QUIET,
            dom_quiet=False,
            net_quiet=True,
            stable=True,
            settled_by="network_quiet",
        )
    if loaded:
        return _state(
            epoch,
            ReadinessLevel.LOADED,
            dom_quiet=dom_quiet,
            net_quiet=net_quiet,
            stable=False,
            settled_by="load",
        )
    if dom_ready:
        return _state(
            epoch,
            ReadinessLevel.DOM_READY,
            dom_quiet=dom_quiet,
            net_quiet=net_quiet,
            stable=False,
            settled_by="dom_ready",
        )
    return _state(
        epoch,
        ReadinessLevel.BODY_READY,
        dom_quiet=dom_quiet,
        net_quiet=net_quiet,
        stable=False,
        settled_by="",
    )


def evaluate(
    epoch: NavigationEpoch,
    policy: WaitPolicy,
    *,
    now_ms: int,
    bounds: Bounds | None = None,
) -> ReadinessState:
    """Why: one deterministic gate for every read/write; no scattered sleeps."""
    b = bounds or Bounds()
    settle = policy.settle_ms or b.settle_ms
    quiet = policy.quiet_ms or b.quiet_ms
    dom_quiet = _dom_quiet(epoch, now_ms, settle)
    net_quiet = _network_quiet(epoch, now_ms, quiet)
    loaded = epoch.ready_state == "complete"
    dom_ready = epoch.ready_state in {"interactive", "complete"}
    if not epoch.body_ready:
        return _state(
            epoch,
            ReadinessLevel.ATTACHED,
            dom_quiet=False,
            net_quiet=False,
            stable=False,
            settled_by="",
            body_ready=False,
        )
    policy_state = _policy_state(
        epoch,
        policy,
        dom_quiet=dom_quiet,
        net_quiet=net_quiet,
        dom_ready=dom_ready,
        loaded=loaded,
    )
    if policy_state is not None:
        return policy_state
    return _settle_state(
        epoch, dom_quiet=dom_quiet, net_quiet=net_quiet, dom_ready=dom_ready, loaded=loaded
    )


def ensure_settled(state: ReadinessState, *, write: bool = False) -> None:
    if write and not state.stable:
        raise PageHandError(
            ErrorCode.UNSTABLE_PAGE,
            "page is not stable for a write",
            details={"level": state.level.value, "settled_by": state.settled_by},
        )
    if not state.body_ready:
        raise PageHandError(
            ErrorCode.PAGE_NOT_READY,
            "document body is not ready",
            details={"ready_state": state.ready_state},
        )

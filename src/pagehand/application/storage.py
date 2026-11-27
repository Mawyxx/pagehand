"""State tools core — target resolution, cookies, prune and checkpoint writes.

Why: one service owns the live-vs-persisted direction for cookies and exposes the
shared persistence helper used by the web-storage and carrier mixins. Audit
records metadata only; cookie values appear only in explicit tool results.
"""

from __future__ import annotations

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.profiles import ProfilesService
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.state import LoadedCheckpoint, StateService
from pagehand.application.storage_carriers import StorageCarriersMixin
from pagehand.application.storage_support import (
    StorageTarget,
    cookie_input,
    no_state,
    require_key,
    validate_cookie,
    with_cookies,
)
from pagehand.application.storage_web import StorageWebMixin
from pagehand.domain.checkpoint import Checkpoint, allocate_seq
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import StorageState, cookie_payload
from pagehand.ports.clock import Clock
from pagehand.ports.storage import StorageOps


class StorageService(StorageWebMixin, StorageCarriersMixin):
    def __init__(
        self,
        profiles: ProfilesService,
        sessions: SessionRegistry,
        state: StateService | None,
        ops: StorageOps,
        clock: Clock,
        *,
        audit: AuditLog | None = None,
    ) -> None:
        self._profiles = profiles
        self._sessions = sessions
        self._state = state
        self._ops = ops
        self._clock = clock
        self._audit = audit

    def target(
        self,
        *,
        session_id: str | None,
        profile_id: str | None,
        profile_name: str | None,
        live: bool | None = None,
        allow_persisted: bool = False,
        write: bool = False,
    ) -> StorageTarget:
        """Resolve live-vs-persisted with one policy for reads and writes.

        A profile-scoped read defaults to the live context while a session is
        open. A profile-scoped write would be dropped by the live-authoritative
        merge, so it is refused unless `allow_persisted=true`. Both use one seq
        allocator on persist.
        """
        if session_id is not None:
            session = self._sessions.get(session_id)
            if live is False:
                return self._persisted_target(
                    session.profile_id, allow_persisted=allow_persisted, session=session
                )
            return StorageTarget(profile_id=session.profile_id, session=session)
        profile = self._profiles.resolve_existing(profile_name=profile_name, profile_id=profile_id)
        active = self._sessions.live_for(profile.profile_id)
        if active is not None:
            if live is True:
                return StorageTarget(profile_id=profile.profile_id, session=active)
            if allow_persisted:
                return self._persisted_target(
                    profile.profile_id, allow_persisted=True, session=active
                )
            if not write:
                return StorageTarget(profile_id=profile.profile_id, session=active)
            return self._persisted_target(profile.profile_id, allow_persisted=False, session=active)
        if live is True:
            raise PageHandError(
                ErrorCode.SESSION_NOT_FOUND,
                "live=true requires an open session for this profile",
                details={"profile_id": profile.profile_id, "recoverable": True},
            )
        return StorageTarget(profile_id=profile.profile_id, session=None)

    def _persisted_target(
        self, profile_id: str, *, allow_persisted: bool, session: Session | None
    ) -> StorageTarget:
        if session is not None and not allow_persisted:
            raise PageHandError(
                ErrorCode.PROFILE_BUSY,
                "persisted state while a live session is open requires allow_persisted=true",
                details={
                    "profile_id": profile_id,
                    "session_id": session.session_id,
                    "recoverable": True,
                    "hint": "use session_id for live state, or pass allow_persisted=true",
                },
            )
        return StorageTarget(profile_id=profile_id, session=None, live_override=session is not None)

    async def cookies(self, target: StorageTarget) -> dict[str, object]:
        if target.session is not None:
            cookies = await self._ops.cookies(target.session.page)
            source = "live"
        else:
            loaded = self._loaded(target.profile_id)
            cookies = () if loaded is None else loaded.state.cookies
            source = "persisted"
        return {
            "cookies": [cookie_payload(cookie) for cookie in cookies],
            "count": len(cookies),
            "live_source": source,
        }

    async def cookie_set(self, target: StorageTarget, raw: object) -> dict[str, object]:
        cookie = validate_cookie(raw)
        if target.session is not None:
            await self._ops.add_cookies(target.session.page, (cookie,))
            self.audit_state("cookie_set", target, f"cookie:{cookie.name}")
            return {"cookie": cookie_payload(cookie), "live_source": "live"}
        loaded = self._loaded(target.profile_id)
        state = StorageState() if loaded is None else loaded.state
        cookies = {item.key(): item for item in state.cookies}
        cookies[cookie.key()] = cookie
        saved = self.persist(target.profile_id, with_cookies(state, cookies.values()), loaded)
        self.audit_state("cookie_set", target, f"cookie:{cookie.name}")
        return {
            "cookie": cookie_payload(cookie),
            "checkpoint_seq": saved.seq,
            "live_source": "persisted",
        }

    async def cookie_delete(
        self,
        target: StorageTarget,
        *,
        name: str,
        domain: str | None = None,
        path: str | None = None,
    ) -> dict[str, object]:
        require_key(name)
        if target.session is not None:
            removed = await self._ops.delete_cookies(
                target.session.page, name=name, domain=domain, path=path
            )
            self.audit_state("cookie_delete", target, f"cookie:{name}")
            return {"deleted": removed, "live_source": "live"}
        loaded = self._loaded(target.profile_id)
        state = StorageState() if loaded is None else loaded.state
        kept = [
            cookie
            for cookie in state.cookies
            if not (
                cookie.name == name
                and (domain is None or cookie.domain == domain)
                and (path is None or cookie.path == path)
            )
        ]
        saved = self.persist(target.profile_id, with_cookies(state, kept), loaded)
        self.audit_state("cookie_delete", target, f"cookie:{name}")
        return {
            "deleted": len(state.cookies) - len(kept),
            "checkpoint_seq": saved.seq,
            "live_source": "persisted",
        }

    async def cookie_clear(self, target: StorageTarget) -> dict[str, object]:
        if target.session is not None:
            removed = await self._ops.clear_cookies(target.session.page)
            self.audit_state("cookie_clear", target, "cookies:all")
            return {"deleted": removed, "live_source": "live"}
        loaded = self._loaded(target.profile_id)
        state = StorageState() if loaded is None else loaded.state
        saved = self.persist(target.profile_id, with_cookies(state, ()), loaded)
        self.audit_state("cookie_clear", target, "cookies:all")
        return {
            "deleted": len(state.cookies),
            "checkpoint_seq": saved.seq,
            "live_source": "persisted",
        }

    async def cookie_import(self, target: StorageTarget, raw: object) -> dict[str, object]:
        cookies = cookie_input(raw)
        if target.session is not None:
            await self._ops.add_cookies(target.session.page, tuple(cookies))
            self.audit_state("cookie_import", target, f"cookies:{len(cookies)}")
            return {"imported": len(cookies), "live_source": "live"}
        loaded = self._loaded(target.profile_id)
        state = StorageState() if loaded is None else loaded.state
        merged = {item.key(): item for item in state.cookies}
        for cookie in cookies:
            merged[cookie.key()] = cookie
        saved = self.persist(target.profile_id, with_cookies(state, merged.values()), loaded)
        self.audit_state("cookie_import", target, f"cookies:{len(cookies)}")
        return {
            "imported": len(cookies),
            "checkpoint_seq": saved.seq,
            "live_source": "persisted",
        }

    async def cookie_export(self, target: StorageTarget) -> dict[str, object]:
        return await self.cookies(target)

    def ensure_persisted_view(self, target: StorageTarget) -> None:
        if target.session is not None and target.session.checkpoint_seq == 0:
            raise PageHandError(
                ErrorCode.PROFILE_BUSY,
                "live session must be checkpointed before persisted state is exported",
                details={
                    "profile_id": target.profile_id,
                    "session_id": target.session.session_id,
                    "reason": "checkpoint_required",
                },
            )

    def prune(
        self, target: StorageTarget, *, origins: list[str], carriers: list[str]
    ) -> dict[str, object]:
        state = self._state
        if state is None:
            no_state()
        checkpoint = state.prune(
            target.profile_id,
            origins=set(origins),
            carriers=set(carriers),
            now_ms=self._clock.now_ms(),
            session_seq=self._live_seq(target.profile_id),
        )
        self.audit_state("state_prune", target, f"origins:{len(origins)}:carriers:{len(carriers)}")
        return {
            "checkpoint_seq": checkpoint.seq,
            "bytes": checkpoint.bytes,
            "pruned_origins": origins,
            "pruned_carriers": carriers,
        }

    def _loaded(self, profile_id: str) -> LoadedCheckpoint | None:
        state = self._state
        if state is None:
            no_state()
        return state.load_trusted_checkpoint(profile_id, now_ms=self._clock.now_ms())

    def persist(
        self, profile_id: str, state_value: StorageState, loaded: LoadedCheckpoint | None
    ) -> Checkpoint:
        service = self._state
        if service is None:
            no_state()
        now = self._clock.now_ms()
        checkpoint = Checkpoint(
            seq=allocate_seq(
                stored_seq=0 if loaded is None else loaded.checkpoint.seq,
                session_seq=self._live_seq(profile_id),
            ),
            at_ms=now,
            last_url="" if loaded is None else loaded.checkpoint.last_url,
            tabs=() if loaded is None else loaded.checkpoint.tabs,
            consistent=True,
        )
        return service.persist(profile_id, state_value, checkpoint, now_ms=now)

    def _live_seq(self, profile_id: str) -> int:
        live = self._sessions.live_for(profile_id)
        return 0 if live is None else live.checkpoint_seq

    def audit_state(self, action: str, target: StorageTarget, result: str) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_storage",
                action=action,
                session_id=None if target.session is None else target.session.session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=result,
            )
        )

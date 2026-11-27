"""Revision owner — monotonic per session, one truth per observation."""

from __future__ import annotations

from dataclasses import dataclass

from pagehand.application.session import Session
from pagehand.domain.revision import (
    Revision,
    RevisionComponents,
    revision_key,
)
from pagehand.domain.signature import PageSignature


@dataclass(slots=True)
class _State:
    revision: Revision
    console: tuple[int, int, int]


class RevisionService:
    """The only place that mints or reuses a page revision."""

    def __init__(self) -> None:
        self._states: dict[str, _State] = {}

    def preview(self, session: Session, signature: PageSignature | None = None) -> Revision:
        """Cheap pre-extraction identity used to address the cache.

        A supplied signature describes the full page, so changing a view budget
        (max_elements/max_chars) can never mint a different revision.
        """
        state = self._states.get(session.session_id)
        if signature is not None:
            dom = signature.digest()
            console = signature.console_tuple()
        else:
            dom = state.revision.components.dom_signature if state else ""
            console = state.console if state else (0, 0, 0)
        console_seq = self._next_console_seq(state, console, initial=False)
        ordinal = state.revision.ordinal if state else 0
        components = self._components(session, dom, console_seq)
        return Revision(
            session_id=session.session_id,
            ordinal=ordinal,
            key=revision_key(components),
            components=components,
        )

    def last(self, session: Session) -> Revision | None:
        state = self._states.get(session.session_id)
        return state.revision if state is not None else None

    def commit(self, session: Session, signature: PageSignature) -> Revision:
        """Fold the full-page signature into the revision; never reuse an ordinal."""
        state = self._states.get(session.session_id)
        console = signature.console_tuple()
        console_seq = self._next_console_seq(state, console, initial=True)
        components = self._components(session, signature.digest(), console_seq)
        if state is not None and components == state.revision.components:
            return state.revision
        ordinal = state.revision.ordinal + 1 if state else 1
        revision = Revision(
            session_id=session.session_id,
            ordinal=ordinal,
            key=revision_key(components),
            components=components,
        )
        self._states[session.session_id] = _State(revision=revision, console=console)
        return revision

    @staticmethod
    def _next_console_seq(
        state: _State | None,
        console: tuple[int, int, int],
        *,
        initial: bool,
    ) -> int:
        if state is None:
            return 1 if initial else 0
        seq = state.revision.components.console_seq
        if console != state.console:
            return seq + 1
        return seq

    def _components(
        self,
        session: Session,
        dom: str,
        console_seq: int,
    ) -> RevisionComponents:
        return RevisionComponents(
            session_id=session.session_id,
            tab_id=session.tab_id,
            navigation_id=session.navigation_id,
            url=session.page.url,
            dom_signature=dom,
            network_seq=session.network_seq,
            console_seq=console_seq,
            trace_seq=session.trace.seq,
        )

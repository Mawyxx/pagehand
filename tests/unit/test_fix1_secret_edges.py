"""M3-FIX1 — secret fill failure and handle purge edges."""

from __future__ import annotations

from pathlib import Path

from pagehand.domain.errors import ErrorCode
from tests.unit.test_m3_secrets import _add, _app, _error, _open


async def test_fill_not_dispatched_and_audit_disabled_branches(tmp_path: Path) -> None:
    app, _clock, _page, _source = await _app(tmp_path)
    try:
        session_id = await _open(app)
        added = await _add(app)
        handle = str(added["handle"])
        app.secrets._audit = None  # noqa: SLF001
        original = app.actions.act

        async def empty(*_args: object, **_kwargs: object) -> dict[str, object]:
            return {"results": []}

        app.actions.act = empty  # type: ignore[method-assign]
        try:
            failed = await app.tools.dispatch(
                "page_secret",
                {
                    "action": "fill",
                    "handle": handle,
                    "session_id": session_id,
                    "element_id": "el_pw",
                },
            )
        finally:
            app.actions.act = original  # type: ignore[method-assign]
        assert _error(failed) == ErrorCode.INTERNAL_ERROR

        second = await _add(app)
        handle_two = str(second["handle"])

        async def typed(*_args: object, **_kwargs: object) -> dict[str, object]:
            return {"results": [{"status": "error", "code": "NOT_A_CODE"}]}

        app.actions.act = typed  # type: ignore[method-assign]
        try:
            bad_code = await app.tools.dispatch(
                "page_secret",
                {
                    "action": "fill",
                    "handle": handle_two,
                    "session_id": session_id,
                    "element_id": "el_pw",
                },
            )
        finally:
            app.actions.act = original  # type: ignore[method-assign]
        assert _error(bad_code) == ErrorCode.INTERNAL_ERROR
    finally:
        await app.close()


async def test_purge_keeps_live_handles(tmp_path: Path) -> None:
    app, _clock, _page, _source = await _app(tmp_path)
    try:
        first = await _add(app, ttl_ms=60_000)
        second = await _add(app, ttl_ms=60_000)
        third = await _add(app, ttl_ms=60_000)
        assert all(
            str(item["handle"]) in app.secrets._handles  # noqa: SLF001
            for item in (first, second, third)
        )
    finally:
        await app.close()

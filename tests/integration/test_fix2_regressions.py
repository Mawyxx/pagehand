"""M2-FIX2 regressions — stale revision, session isolation, noop, cancel, audit."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _element(index: int) -> Element:
    return Element(
        id=f"el_{index}",
        ref=index + 1,
        kind="button",
        role="button",
        tag="button",
        name=f"Item {index}",
        text=f"Item {index}",
        state=ElementState(),
        attributes=Attributes(),
        selector=f"#el_{index}",
    )


def _schema(**extra: object) -> dict[str, object]:
    schema: dict[str, object] = {
        "kind": "table",
        "root": "table",
        "row": "tr",
        "fields": [{"name": "title", "selector": "td"}],
    }
    schema.update(extra)
    return schema


async def _app(page: FakePage, *, root: Path | None = None) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=root or Path("runtime/artifacts")),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App, profile: str = "default") -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_extract_never_serves_rows_from_a_mutated_page() -> None:
    """A direct page change between two extracts must not return cached rows."""
    page = FakePage(
        url="https://example.com/table",
        elements=(_element(0),),
        rows_data=[{"title": "A"}],
    )
    app = await _app(page)
    try:
        session = await _open(app)
        first = await app.tools.dispatch(
            "page_extract", {"session_id": session, "schema": _schema()}
        )
        assert first.ok is True, first.error
        assert first.data is not None
        assert first.data["rows"][0]["values"]["title"] == "A"
        assert first.data["cached"] is False

        # Attribute-only mutation: no text/value/title change is involved.
        page.elements = (
            replace(_element(0), attributes=Attributes(href="https://example.com/changed")),
        )
        second = await app.tools.dispatch(
            "page_extract", {"session_id": session, "schema": _schema()}
        )
        assert second.ok is True, second.error
        assert second.data is not None
        assert second.data["page_revision"] != first.data["page_revision"]
        assert second.data["cached"] is False, "an attribute-only change cannot be a cache hit"
    finally:
        await app.close()


async def test_task_and_job_lookups_require_a_session_id() -> None:
    """Omitted session_id is NOT_FOUND for every per-id/list action."""
    app = await _app(FakePage(url="https://example.com/", elements=(_element(0),)))
    try:
        session = await _open(app)
        task = await app.tools.dispatch(
            "page_task", {"action": "start", "goal": "g", "session_id": session}
        )
        assert task.data is not None
        task_id = str(task.data["task"]["task_id"])
        task_payloads = [
            {"action": "status", "task_id": task_id},
            {"action": "note", "task_id": task_id, "text": "n"},
            {"action": "finish", "task_id": task_id},
            {"action": "cancel", "task_id": task_id},
            {"action": "resume", "task_id": task_id},
            {"action": "list"},
        ]
        for payload in task_payloads:
            missing = await app.tools.dispatch("page_task", payload)
            assert missing.ok is False, payload
            assert missing.error is not None
            assert missing.error["code"] == ErrorCode.TASK_NOT_FOUND, payload

        job = await app.tools.dispatch(
            "page_job", {"action": "start", "kind": "noop", "session_id": session}
        )
        assert job.data is not None
        job_id = str(job.data["job"]["job_id"])
        await app.jobs.wait(job_id)
        job_payloads = [
            {"action": "status", "job_id": job_id},
            {"action": "result", "job_id": job_id},
            {"action": "cancel", "job_id": job_id},
            {"action": "list"},
        ]
        for payload in job_payloads:
            missing = await app.tools.dispatch("page_job", payload)
            assert missing.ok is False, payload
            assert missing.error is not None
            assert missing.error["code"] == ErrorCode.JOB_NOT_FOUND, payload

        start_missing = await app.tools.dispatch("page_task", {"action": "start", "goal": "g"})
        assert start_missing.error is not None
        assert start_missing.error["code"] == ErrorCode.TASK_NOT_FOUND
    finally:
        await app.close()


async def test_noop_job_finishes_done() -> None:
    """ADR 0031: a noop job ends status=done, not failed."""
    app = await _app(FakePage())
    try:
        session = await _open(app)
        started = await app.tools.dispatch(
            "page_job", {"action": "start", "kind": "noop", "session_id": session}
        )
        assert started.data is not None
        job_id = str(started.data["job"]["job_id"])
        await app.jobs.wait(job_id)
        status = await app.tools.dispatch(
            "page_job", {"action": "status", "job_id": job_id, "session_id": session}
        )
        assert status.data is not None
        assert status.data["job"]["status"] == "done"
        result = await app.tools.dispatch(
            "page_job", {"action": "result", "job_id": job_id, "session_id": session}
        )
        assert result.data is not None
        assert result.data["result"]["ok"] is True
    finally:
        await app.close()


async def test_sensitive_audit_only_after_a_successful_build() -> None:
    """A failed extraction must not record include_sensitive as if it happened."""
    page = FakePage(url="https://example.com/table", rows_data=[{"title": "A"}], roots={"other"})
    app = await _app(page)
    try:
        session = await _open(app)
        failed = await app.tools.dispatch(
            "page_extract",
            {
                "session_id": session,
                "schema": _schema(
                    include_sensitive=True,
                    fields=[
                        {"name": "title", "selector": "td"},
                        {"name": "password", "selector": "td", "sensitive": True},
                    ],
                ),
            },
        )
        assert failed.ok is False
        history = await app.tools.dispatch("page_meta", {"mode": "history"})
        assert history.data is not None
        assert [
            record for record in history.data["history"] if record["action"] == "include_sensitive"
        ] == []
    finally:
        await app.close()


async def test_invoke_cancellation_post_claim_never_blocks_the_key() -> None:
    """A cancelled invoke commits unknown and re-raises; no CLAIMED key remains."""
    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page)
    try:
        session = await _open(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session})
        assert read.ok is True, read.error

        async def cancelled(*args: object, **kwargs: object) -> None:
            raise asyncio.CancelledError()

        page.click = cancelled  # type: ignore[method-assign]
        with pytest.raises(asyncio.CancelledError):
            await app.tools.dispatch(
                "page_invoke",
                {"session_id": session, "element_id": "el_0", "observe": "none"},
            )
        assert app.dispatch.pending() == 0, "cancellation must not leave CLAIMED"
    finally:
        await app.close()

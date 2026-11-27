"""M2-FIX1 regressions — P1/P2 fixes proven by observable oracles."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from pagehand.adapters.playwright.rows import to_rows_raw
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState, Navigation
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


class _CancelCollectPage(FakePage):
    """Blocks inside the next-page click until the test releases it."""

    def __init__(self, pages: list[list[dict[str, str]]], **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.pages = pages
        self.index = 0
        self.rows_data = pages[0]
        self.clicked: list[str] = []
        self.gate = asyncio.Event()
        self.entered = asyncio.Event()
        self.navigations = 0

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Navigation:
        self.entered.set()
        await self.gate.wait()
        self.clicked.append(selector)
        if self.index + 1 >= len(self.pages):
            raise PageHandError(ErrorCode.ELEMENT_NOT_FOUND, "no next link")
        self.index += 1
        self.rows_data = self.pages[self.index]
        before = self.url
        self.url = f"https://shop.example/catalog?page={self.index + 1}"
        self._nav += 1
        self.navigations += 1
        return Navigation(
            navigation_id=f"nav_{self._nav}",
            from_url=before,
            to_url=self.url,
            status=200,
            duration_ms=1,
        )


async def test_m2fix1_collect_job_cancel_stops_before_the_next_page() -> None:
    """A cancelled collect stops before another click/extract; the job is cancelled."""
    page = _CancelCollectPage(
        [
            [{"title": "one"}],
            [{"title": "two"}],
            [{"title": "three"}],
        ],
        url="https://shop.example/catalog?page=1",
    )
    app = await _app(page)
    try:
        session = await _open(app)
        started = await app.tools.dispatch(
            "page_job",
            {
                "action": "start",
                "kind": "collect",
                "session_id": session,
                "params": {
                    "session_id": session,
                    "schema": _schema(),
                    "next": {"selector": "a.next", "wait_for": "none"},
                    "max_pages": 5,
                },
            },
        )
        assert started.ok is True, started.error
        assert started.data is not None
        job_id = str(started.data["job"]["job_id"])
        await asyncio.wait_for(page.entered.wait(), timeout=2)
        cancelled = await app.tools.dispatch(
            "page_job", {"action": "cancel", "job_id": job_id, "session_id": session}
        )
        assert cancelled.ok is True, cancelled.error
        assert cancelled.data is not None
        assert cancelled.data["job"]["status"] == "cancelled"
        page.gate.set()
        await app.jobs.wait(job_id)
        status = await app.tools.dispatch(
            "page_job", {"action": "status", "job_id": job_id, "session_id": session}
        )
        assert status.data is not None
        assert status.data["job"]["status"] == "cancelled"
        assert page.clicked == ["a.next"], "no click after the cancel token is set"
        assert page.navigations == 1
    finally:
        await app.close()


async def test_m2fix1_failed_act_never_leaves_a_claim() -> None:
    """A pre-dispatch/ensure_ready failure releases the claim and stays retryable."""
    page = FakePage(url="https://example.com/", body=False, elements=(_element(0),))
    app = await _app(page)
    try:
        session = await _open(app)
        failed = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_0"}]},
        )
        assert failed.ok is False
        assert failed.error is not None
        assert failed.error["code"] == ErrorCode.PAGE_NOT_READY
        assert app.dispatch.pending() == 0, "a failed act must not leave CLAIMED"

        page.body = True
        retried = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_0"}]},
        )
        assert retried.ok is True, retried.error
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


async def test_m2fix1_cross_session_task_access_is_not_found() -> None:
    """Task status/note/finish/cancel/list are scoped to the session."""
    app = await _app(FakePage(url="https://example.com/"))
    try:
        owner = await _open(app, "owner")
        other = await _open(app, "other")
        started = await app.tools.dispatch(
            "page_task", {"action": "start", "goal": "own", "session_id": owner}
        )
        assert started.data is not None
        task_id = str(started.data["task"]["task_id"])
        payloads = [
            {"action": "status", "task_id": task_id, "session_id": other},
            {"action": "note", "task_id": task_id, "text": "x", "session_id": other},
            {"action": "finish", "task_id": task_id, "session_id": other},
            {"action": "cancel", "task_id": task_id, "session_id": other},
        ]
        for payload in payloads:
            leaked = await app.tools.dispatch("page_task", payload)
            assert leaked.ok is False, payload
            assert leaked.error is not None
            assert leaked.error["code"] == ErrorCode.TASK_NOT_FOUND
        listed_other = await app.tools.dispatch(
            "page_task", {"action": "list", "session_id": other}
        )
        assert listed_other.data is not None
        assert listed_other.data["tasks"] == []
        listed_owner = await app.tools.dispatch(
            "page_task", {"action": "list", "session_id": owner}
        )
        assert listed_owner.data is not None
        assert [item["task_id"] for item in listed_owner.data["tasks"]] == [task_id]
    finally:
        await app.close()


async def test_m2fix1_cross_session_job_access_is_not_found() -> None:
    """Job status/result/cancel/list are scoped to the session."""
    app = await _app(FakePage(url="https://example.com/"))
    try:
        owner = await _open(app, "job-owner")
        other = await _open(app, "job-other")
        started = await app.tools.dispatch(
            "page_job", {"action": "start", "kind": "noop", "session_id": owner}
        )
        assert started.data is not None
        job_id = str(started.data["job"]["job_id"])
        await app.jobs.wait(job_id)
        for action in ("status", "result", "cancel"):
            leaked = await app.tools.dispatch(
                "page_job", {"action": action, "job_id": job_id, "session_id": other}
            )
            assert leaked.ok is False, action
            assert leaked.error is not None
            assert leaked.error["code"] == ErrorCode.JOB_NOT_FOUND
        listed_other = await app.tools.dispatch("page_job", {"action": "list", "session_id": other})
        assert listed_other.data is not None
        assert listed_other.data["jobs"] == []
        listed_owner = await app.tools.dispatch("page_job", {"action": "list", "session_id": owner})
        assert listed_owner.data is not None
        assert [item["job_id"] for item in listed_owner.data["jobs"]] == [job_id]
    finally:
        await app.close()


async def test_m2fix1_sensitive_inclusion_is_audited_without_values() -> None:
    """include_sensitive=true writes a metadata-only AuditRecord event."""
    page = FakePage(
        url="https://example.com/sensitive",
        rows_data=[{"title": "row", "password": "hunter2"}],
    )
    app = await _app(page)
    try:
        session = await _open(app)
        result = await app.tools.dispatch(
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
        assert result.ok is True, result.error
        assert result.data is not None
        assert result.data["rows"][0]["values"]["password"] == "hunter2"
        history = await app.tools.dispatch("page_meta", {"mode": "history"})
        assert history.data is not None
        records = [
            record for record in history.data["history"] if record["action"] == "include_sensitive"
        ]
        assert records
        assert records[0]["session_id"] == session
        assert records[0]["tool"] == "page_extract"
        assert "hunter2" not in json.dumps(history.data)
    finally:
        await app.close()


def test_m2fix1_rows_mapping_is_honest_about_root_found() -> None:
    """Absent root_found is not proof; unavailable reasons are preserved."""
    absent = to_rows_raw({"rows": []})
    assert absent.root_found is False
    assert absent.unavailable == ()
    found = to_rows_raw({"rows": [], "root_found": True})
    assert found.root_found is True
    missing = to_rows_raw({"rows": [], "root_found": False, "unavailable": ["SHADOW_CLOSED"]})
    assert missing.root_found is False
    assert missing.unavailable == ("SHADOW_CLOSED",)

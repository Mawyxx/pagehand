"""M2 artifacts — path jail, 0600, byte cap, manifest and no inline fallback."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

import pytest

from pagehand.adapters.fs.artifacts import FsArtifactStore
from pagehand.application.artifacts import ArtifactService
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.artifacts import ArtifactRef
from tests.fakes.artifacts import InMemoryArtifactStore


def _rows(count: int = 3) -> list[dict[str, object]]:
    return [{"title": f"row-{index}", "token": "hunter2"} for index in range(count)]


def test_manifest_is_complete_and_ndjson_is_masked(tmp_path: Path) -> None:
    store = FsArtifactStore(tmp_path / "artifacts")
    service = ArtifactService(store)
    manifest = service.manifest("collect task/1", _rows(3))
    path = Path(str(manifest["path"]))
    assert path.is_file()
    assert path.parent == (tmp_path / "artifacts").resolve()
    body = path.read_bytes()
    assert manifest["bytes"] == len(body)
    assert manifest["rows"] == 3
    assert manifest["sha256"] == hashlib.sha256(body).hexdigest()
    lines = body.decode("utf-8").strip().splitlines()
    assert [json.loads(line)["title"] for line in lines] == ["row-0", "row-1", "row-2"]
    assert all(json.loads(line)["token"] == "***" for line in lines)
    assert b"hunter2" not in body


def test_mode_is_0600_intent_and_private_on_posix(tmp_path: Path) -> None:
    store = FsArtifactStore(tmp_path / "artifacts")
    manifest = store.write("a.ndjson", [{"x": 1}])
    mode = stat.S_IMODE(Path(manifest.path).stat().st_mode)
    facts = store.security_facts()
    assert facts.verified is True
    if os.name == "posix":
        assert facts.mechanism == "posix_mode"
        assert facts.mode == 0o600
        assert mode == 0o600
    else:
        assert facts.mechanism == "windows_acl"
        assert facts.mode is None
        assert any(label.startswith("S-1-5-18:") for label in facts.aces)
        assert any(label.startswith("S-1-5-32-544:") for label in facts.aces)
        assert mode & stat.S_IREAD
        assert not mode & stat.S_IEXEC


def test_path_traversal_is_rejected_before_any_write(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    store = FsArtifactStore(root)
    with pytest.raises(PageHandError) as caught:
        store.write("../escape.ndjson", [{"x": 1}])
    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert not (tmp_path / "escape.ndjson").exists()


def test_byte_cap_raises_and_leaves_no_partial_file(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    store = FsArtifactStore(root, max_bytes=80)
    with pytest.raises(PageHandError) as caught:
        store.write("big.ndjson", [{"title": "x" * 200}])
    assert caught.value.code is ErrorCode.ARTIFACT_TOO_LARGE
    assert not (root / "big.ndjson").exists()


def test_artifact_service_row_cap_and_store_failure_never_falls_back_inline() -> None:
    memory = InMemoryArtifactStore()
    service = ArtifactService(memory)
    manifest = service.manifest("rows", _rows(3))
    assert manifest["path"] == "memory://rows.ndjson"
    assert manifest["rows"] == 3
    assert memory.rows[0]["token"] == "***"
    assert memory.writes[0][0] == "rows.ndjson"

    failing = ArtifactService(_FailingStore())
    with pytest.raises(PageHandError) as caught:
        failing.manifest("rows", _rows(3))
    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED

    capped = ArtifactService(_FailingStore(), Bounds(collect_items_max=2))
    with pytest.raises(PageHandError) as too_big:
        capped.manifest("rows", _rows(3))
    assert too_big.value.code is ErrorCode.ARTIFACT_TOO_LARGE


class _FailingStore:
    def write(self, name: str, rows: list[dict[str, object]]) -> ArtifactRef:
        raise PageHandError(ErrorCode.ARTIFACT_WRITE_FAILED, "store unavailable")

    def delete(self, name: str) -> bool:
        return False

    def purge(self, *, older_than_ms: int, now_ms: int) -> int:
        return 0


def test_artifact_delete_and_retention_purge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "artifacts"
    store = FsArtifactStore(root)
    service = ArtifactService(store)
    first = service.manifest("first", _rows(2))
    second = service.manifest("second", _rows(2))
    assert service.delete("first.ndjson")["deleted"] is True
    assert not Path(str(first["path"])).exists()
    assert service.delete("first.ndjson")["deleted"] is False

    old_path = Path(str(second["path"]))
    old_ms = 1_000
    os.utime(old_path, (old_ms / 1_000, old_ms / 1_000))
    kept = service.purge(now_ms=2_000, retention_ms=10_000)
    assert kept["removed"] == 0
    assert old_path.exists()
    removed = service.purge(now_ms=20_000, retention_ms=10_000)
    assert removed["removed"] == 1
    assert not old_path.exists()

    with pytest.raises(PageHandError) as bad:
        store.purge(older_than_ms=-1, now_ms=0)
    assert bad.value.code is ErrorCode.CONFIG_INVALID
    assert FsArtifactStore(tmp_path / "empty").purge(older_than_ms=0, now_ms=0) == 0

    (root / "directory").mkdir()
    (root / "bad name.txt").write_text("x", encoding="utf-8")
    assert store.purge(older_than_ms=0, now_ms=10**15) == 0

    broken = root / "broken.ndjson"
    broken.write_text("x", encoding="utf-8")
    real_stat = Path.stat

    def broken_stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        if self.name == "broken.ndjson":
            raise OSError("gone")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", broken_stat)
    assert store.purge(older_than_ms=0, now_ms=10**15) == 0
    monkeypatch.setattr(Path, "stat", real_stat)

    boom = root / "boom.ndjson"
    boom.write_text("x", encoding="utf-8")
    old = 1_000
    os.utime(boom, (old / 1_000, old / 1_000))
    real_unlink = Path.unlink

    def broken_unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self.name == "boom.ndjson":
            raise OSError("locked")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", broken_unlink)
    with pytest.raises(PageHandError) as purge_failed:
        store.purge(older_than_ms=10_000, now_ms=20_000)
    assert purge_failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    with pytest.raises(PageHandError) as delete_failed:
        store.delete("boom.ndjson")
    assert delete_failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    monkeypatch.setattr(Path, "unlink", real_unlink)

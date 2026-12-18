from __future__ import annotations

import copy
import importlib.util
import io
import json
import tarfile
import urllib.error
from pathlib import Path
from types import ModuleType

import pytest

REPOSITORY = Path(__file__).parents[3]
SOURCE_LOCK = REPOSITORY / "infra" / "openhands" / "source.lock.json"
FETCH_SOURCE = REPOSITORY / "infra" / "openhands" / "fetch_source.py"


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("flowweave_openhands_fetch_source", FETCH_SOURCE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _lock() -> dict[str, object]:
    return json.loads(SOURCE_LOCK.read_text(encoding="utf-8"))


def _network_lock(tmp_path: Path) -> Path:
    """Use an HTTP URL so transport failures are testable outside the image."""

    lock = _lock()
    lock["archive_url"] = "https://example.test/openhands-source.tar.gz"
    path = tmp_path / "source.lock.json"
    path.write_text(json.dumps(lock), encoding="utf-8")
    return path


def test_source_lock_rejects_floating_archive(tmp_path: Path) -> None:
    module = _module()
    lock = copy.deepcopy(_lock())
    lock["archive_url"] = "https://github.com/OpenHands/software-agent-sdk/archive/main.tar.gz"
    lock_path = tmp_path / "source.lock.json"
    lock_path.write_text(json.dumps(lock), encoding="utf-8")

    with pytest.raises(RuntimeError, match="floating OpenHands archive URL"):
        module._load_lock(lock_path)


def test_source_fetch_rejects_archive_digest_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _module()

    class Response(io.BytesIO):
        def __enter__(self) -> Response:
            return self

        def __exit__(self, *_args: object) -> None:
            self.close()

    monkeypatch.setattr(
        module.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: Response(b"not-the-locked-archive"),
    )
    destination = tmp_path / "source"

    with pytest.raises(RuntimeError, match="source archive digest mismatch"):
        module.fetch_source(
            _network_lock(tmp_path),
            destination,
            tmp_path / "provenance.json",
            [],
        )

    assert not destination.exists()


def test_source_fetch_retries_transient_download_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _module()
    attempts = 0

    def _urlopen(*_args: object, **_kwargs: object) -> object:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise urllib.error.URLError("transient failure")
        return io.BytesIO(b"not-the-locked-archive")

    monkeypatch.setattr(module.urllib.request, "urlopen", _urlopen)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)

    with pytest.raises(RuntimeError, match="source archive digest mismatch"):
        module.fetch_source(
            _network_lock(tmp_path),
            tmp_path / "source",
            tmp_path / "provenance.json",
            [],
        )

    assert attempts == 2


def test_source_archive_rejects_path_traversal(tmp_path: Path) -> None:
    module = _module()
    archive_path = tmp_path / "unsafe.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        payload = b"escape"
        member = tarfile.TarInfo("source/../../outside")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

    with tarfile.open(archive_path, mode="r:gz") as archive:
        with pytest.raises(RuntimeError, match="unsafe archive member"):
            module._safe_members(archive)


def test_release_assets_follow_source_lock_and_detect_partial_upgrade(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SOURCE_LOCK.parent))
    import sync_baseline

    assert all(
        path.read_text() == content
        for path, content in sync_baseline.baseline_assets(REPOSITORY).items()
    )
    files = [
        "infra/openhands/source.lock.json",
        "infra/openhands/contract_check.py",
        "infra/openhands/Dockerfile",
        "infra/openhands/openhands-source-provenance.json",
        "services/platform/src/flowweave/shared/domain/openhands.py",
    ]
    for name in files:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((REPOSITORY / name).read_bytes())
    lock = _lock()
    archive_name = Path(lock["archive_url"]).name
    archive = tmp_path / "infra/openhands/vendor" / archive_name
    archive.parent.mkdir()
    archive.write_bytes((SOURCE_LOCK.parent / "vendor" / archive_name).read_bytes())
    # An upgrade must change all generated identities; old release assets cannot pass.
    lock["source_commit"] = lock["fork_commit"] = "a" * 40
    (tmp_path / "infra/openhands/source.lock.json").write_text(json.dumps(lock))
    changed = sync_baseline.baseline_assets(tmp_path)
    assert len([p for p, content in changed.items() if p.read_text() != content]) == 4
    for path, content in changed.items():
        path.write_text(content)
    assert all(
        path.read_text() == content
        for path, content in sync_baseline.baseline_assets(tmp_path).items()
    )
    archive.write_bytes(b"corrupt archive")
    with pytest.raises(RuntimeError, match="vendor archive digest mismatch"):
        sync_baseline.baseline_assets(tmp_path)

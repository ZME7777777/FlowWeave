from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from flowweave.modules.environments.infrastructure import docker as environment_docker
from flowweave.shared.domain.openhands import OPENHANDS_SOURCE_COMMIT
from flowweave.shared.errors import DomainError


@pytest.mark.parametrize("asset", ["contract_check.py", "openhands-source-provenance.json"])
def test_mixed_publish_assets_fail_before_touching_setup(monkeypatch, tmp_path, asset):
    directory = Path(__file__).parents[3] / "infra/openhands"
    for name in ("contract_check.py", "openhands-source-provenance.json"):
        (tmp_path / name).write_bytes((directory / name).read_bytes())
    path = tmp_path / asset
    path.write_text(path.read_text().replace(OPENHANDS_SOURCE_COMMIT, "0" * 40))
    monkeypatch.setattr(environment_docker, "Path", lambda value: tmp_path / Path(value).name)
    monkeypatch.setattr(
        environment_docker, "_run", lambda *_a, **_k: pytest.fail("must fail before Docker")
    )
    with pytest.raises(DomainError) as error:
        environment_docker._validate_publish_baseline_assets()
    assert error.value.code == "ENVIRONMENT_PUBLISH_BASELINE_MISMATCH"


@pytest.mark.parametrize("mismatch", [False, True])
def test_publish_checks_actual_builder_identity_before_export(monkeypatch, mismatch):
    directory = Path(__file__).parents[3] / "infra/openhands"
    provenance = json.loads((directory / "openhands-source-provenance.json").read_text())
    lock = provenance["build_input"]
    monkeypatch.setattr(environment_docker, "Path", lambda value: directory / Path(value).name)
    monkeypatch.setattr(
        environment_docker,
        "get_settings",
        lambda: SimpleNamespace(
            docker_binary="docker",
            openhands_runtime_builder_image="builder:fixed",
        ),
    )
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return json.dumps(
            {
                "source_commit": "0" * 40 if mismatch else lock["source_commit"],
                "archive_sha256": lock["archive_sha256"],
                "packages": {name: lock["package_version"] for name in lock["packages"]},
            }
        )

    monkeypatch.setattr(environment_docker, "_run", run)
    if mismatch:
        with pytest.raises(DomainError) as error:
            environment_docker._validate_publish_baseline_assets()
        assert error.value.code == "ENVIRONMENT_PUBLISH_BASELINE_MISMATCH"
    else:
        environment_docker._validate_publish_baseline_assets()
    assert commands[0][1:6] == ["run", "--rm", "--network", "none", "--entrypoint"]
    assert "docker.sock" not in " ".join(commands[0])


def test_contract_failure_is_safe_permanent_and_cleans_probe(monkeypatch):
    from flowweave.bootstrap.worker import _is_permanent_task_failure

    commands = []
    monkeypatch.setattr(
        environment_docker,
        "get_settings",
        lambda: SimpleNamespace(
            docker_binary="docker",
        ),
    )
    monkeypatch.setattr(environment_docker, "_inspect_commands", lambda _: {})
    monkeypatch.setattr(environment_docker, "_inspect_runtime_provenance", lambda _: {})

    def run(command, **kwargs):
        commands.append(command)
        if command[1] == "exec":
            raise DomainError(
                "ENVIRONMENT_DOCKER_FAILED", "failed", 502, {"detail": "private setup data"}
            )
        return ""

    monkeypatch.setattr(environment_docker, "_run", run)
    with pytest.raises(DomainError) as error:
        environment_docker._probe_runtime_image("sha256:test", probe_token="test")
    assert error.value.code == "ENVIRONMENT_RUNTIME_CONTRACT_FAILED"
    assert error.value.details == {}
    assert commands[-1] == ["docker", "rm", "--force", "fw-env-probe-test"]
    task = SimpleNamespace(task_type="PUBLISH_ENVIRONMENT_VERSION")
    assert _is_permanent_task_failure(task, error.value)
    assert _is_permanent_task_failure(
        task,
        DomainError(
            "ENVIRONMENT_PUBLISH_BASELINE_MISMATCH",
            "mixed release",
            409,
        ),
    )
    assert not _is_permanent_task_failure(
        task,
        DomainError(
            "ENVIRONMENT_BUILD_REGISTRY_UNAVAILABLE",
            "network",
            503,
        ),
    )


def test_ghcr_tls_timeout_has_stable_safe_diagnostic() -> None:
    error = environment_docker._docker_command_failed(
        'Head "https://ghcr.io/v2/astral-sh/uv/manifests/0.11.6": net/http: TLS handshake timeout'
    )

    assert error.code == "ENVIRONMENT_BUILD_REGISTRY_UNAVAILABLE"
    assert error.status == 503
    assert error.details == {"registry": "ghcr.io", "failure": "TLS_HANDSHAKE_TIMEOUT"}


def test_flatten_setup_container_only_pauses_live_setup(monkeypatch) -> None:
    commands: list[list[str]] = []
    exports: list[tuple[str, str, int]] = []
    normalized: list[tuple[str, int]] = []

    monkeypatch.setattr(
        environment_docker, "get_settings", lambda: SimpleNamespace(docker_binary="docker")
    )
    monkeypatch.setattr(
        environment_docker, "_run", lambda command, **_kwargs: commands.append(command) or ""
    )
    monkeypatch.setattr(
        environment_docker,
        "_export_container_as_single_layer",
        lambda container_id, reference, *, timeout: exports.append(
            (container_id, reference, timeout)
        )
        or "sha256:initial",
    )
    monkeypatch.setattr(
        environment_docker,
        "_normalize_imported_debian_sources",
        lambda reference, *, timeout: normalized.append((reference, timeout))
        or "sha256:normalized",
    )

    assert (
        environment_docker._flatten_setup_container(
            "setup-container", "flowweave/environment-base:test", timeout=60
        )
        == "sha256:normalized"
    )
    assert commands == [
        ["docker", "pause", "setup-container"],
        ["docker", "unpause", "setup-container"],
    ]
    assert exports == [("setup-container", "flowweave/environment-base:test", 60)]
    assert normalized == [("flowweave/environment-base:test", 60)]


def test_flatten_setup_container_unpauses_after_export_failure(monkeypatch) -> None:
    commands: list[list[str]] = []
    monkeypatch.setattr(
        environment_docker, "get_settings", lambda: SimpleNamespace(docker_binary="docker")
    )
    monkeypatch.setattr(
        environment_docker, "_run", lambda command, **_kwargs: commands.append(command) or ""
    )
    monkeypatch.setattr(
        environment_docker,
        "_export_container_as_single_layer",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            DomainError("ENVIRONMENT_DOCKER_FAILED", "failed", 502)
        ),
    )

    with pytest.raises(DomainError, match="ENVIRONMENT_DOCKER_FAILED"):
        environment_docker._flatten_setup_container(
            "setup-container", "flowweave/environment-base:test", timeout=60
        )

    assert commands == [
        ["docker", "pause", "setup-container"],
        ["docker", "unpause", "setup-container"],
    ]


def test_normalize_imported_debian_sources_uses_only_temp_container(monkeypatch) -> None:
    commands: list[list[str]] = []
    exports: list[tuple[str, str, int]] = []
    monkeypatch.setattr(
        environment_docker, "get_settings", lambda: SimpleNamespace(docker_binary="docker")
    )
    monkeypatch.setattr(
        environment_docker, "_run", lambda command, **_kwargs: commands.append(command) or ""
    )
    monkeypatch.setattr(
        environment_docker,
        "_export_container_as_single_layer",
        lambda container_id, reference, *, timeout: exports.append(
            (container_id, reference, timeout)
        )
        or "sha256:normalized",
    )

    assert (
        environment_docker._normalize_imported_debian_sources(
            "flowweave/environment-base:test", timeout=60
        )
        == "sha256:normalized"
    )

    name = "fw-env-source-normalize-947ecbcdd77aa3ce0c926762"
    assert commands[0][:7] == [
        "docker",
        "create",
        "--name",
        name,
        "--entrypoint",
        "sh",
        "flowweave/environment-base:test",
    ]
    assert "mirrors.tuna.tsinghua.edu.cn/debian" in commands[0][-1]
    assert "deb.debian.org/debian" in commands[0][-1]
    assert "rm -rf -- /agent-server" in commands[0][-1]
    assert "/workspace" not in commands[0][-1]
    assert "/home/openhands" not in commands[0][-1]
    assert commands[1] == ["docker", "start", "-a", name]
    assert exports == [(name, "flowweave/environment-base:test", 60)]
    assert commands[2] == ["docker", "rm", "--force", name]


def test_export_container_as_single_layer_sets_root_entrypoint(monkeypatch) -> None:
    class Process:
        def __init__(self, stdout: bytes = b"", stderr: bytes = b"") -> None:
            self.stdout = io.BytesIO(stdout)
            self.stderr = stderr
            self.returncode = 0

        def communicate(self, timeout=None):
            assert timeout == 60
            return b"sha256:flattened\n", self.stderr

        def wait(self, timeout=None):
            assert timeout == 30
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            pytest.fail("successful export/import must not kill Docker processes")

    exporter = Process(b"tar-stream")
    importer = Process()
    calls: list[tuple[list[str], object]] = []

    def fake_popen(command, **kwargs):
        calls.append((command, kwargs.get("stdin")))
        return exporter if command[1] == "export" else importer

    monkeypatch.setattr(
        environment_docker, "get_settings", lambda: SimpleNamespace(docker_binary="docker")
    )
    monkeypatch.setattr(environment_docker.subprocess, "Popen", fake_popen)

    assert (
        environment_docker._export_container_as_single_layer(
            "temporary-container", "flowweave/environment-base:test", timeout=60
        )
        == "sha256:flattened"
    )
    assert calls[0][0] == ["docker", "export", "temporary-container"]
    assert calls[1][0] == [
        "docker",
        "import",
        "--change",
        "ENTRYPOINT []",
        "--change",
        "USER 0:0",
        "-",
        "flowweave/environment-base:test",
    ]
    assert calls[1][1] is exporter.stdout


def test_runtime_probe_inherits_the_frozen_openhands_build_identity(monkeypatch) -> None:
    commands: list[list[str]] = []

    def fake_run(command, **_kwargs):
        commands.append(command)
        if command[1:3] == ["run", "--detach"]:
            return "probe-container"
        if command[1] == "rm":
            return ""
        raise AssertionError(command)

    monkeypatch.setattr(
        environment_docker, "get_settings", lambda: SimpleNamespace(docker_binary="docker")
    )
    monkeypatch.setattr(environment_docker, "_run", fake_run)
    monkeypatch.setattr(
        environment_docker, "_inspect_commands", lambda _container_id: {"python": "Python"}
    )
    monkeypatch.setattr(
        environment_docker,
        "_inspect_runtime_provenance",
        lambda _container_id: {"source_commit": OPENHANDS_SOURCE_COMMIT},
    )
    monkeypatch.setattr(
        environment_docker,
        "_run",
        lambda command, **_kwargs: commands.append(command)
        or ("contract passed" if command[1] == "exec" else "probe-container"),
    )

    environment_docker._probe_runtime_image("sha256:image", probe_token="version-token")

    probe_start = commands[0]
    assert probe_start[0:8] == [
        "docker",
        "run",
        "--detach",
        "--name",
        "fw-env-probe-version-token",
        "--entrypoint",
        "sh",
        "--tmpfs",
    ]
    assert probe_start[8] == "/runtime/state:uid=10001,gid=10001,mode=0700"
    assert "OPENHANDS_BUILD_GIT_SHA" not in " ".join(probe_start)
    assert commands[1] == [
        "docker",
        "cp",
        "/app/contract_check.py",
        "fw-env-probe-version-token:/tmp/flowweave-contract-check.py",
    ]
    contract_check = commands[2]
    assert contract_check[:6] == [
        "docker",
        "exec",
        "--env",
        "HOME=/tmp",
        "fw-env-probe-version-token",
        "/agent-server/.venv/bin/python",
    ]
    assert "OPENHANDS_BUILD_GIT_SHA" not in " ".join(contract_check)
    assert contract_check[-1] == "/tmp/flowweave-contract-check.py"


def test_runtime_provenance_stamp_uses_only_disposable_governance_container(monkeypatch) -> None:
    commands: list[list[str]] = []
    assets: list[tuple[str, str, str, int]] = []

    monkeypatch.setattr(
        environment_docker, "get_settings", lambda: SimpleNamespace(docker_binary="docker")
    )
    monkeypatch.setattr(
        environment_docker,
        "_run",
        lambda command, **_kwargs: commands.append(command) or "sha256:stamped",
    )
    monkeypatch.setattr(
        environment_docker,
        "_copy_fixed_runtime_asset",
        lambda container_id, asset_name, destination_dir, *, timeout: assets.append(
            (container_id, asset_name, destination_dir, timeout)
        ),
    )

    assert (
        environment_docker._stamp_fixed_runtime_provenance(
            "sha256:formal", "flowweave/environment:test", timeout=60
        )
        == "sha256:stamped"
    )

    name = (
        "fw-env-provenance-"
        + __import__("hashlib").sha256(b"flowweave/environment:test").hexdigest()[:24]
    )
    assert commands[0] == [
        "docker",
        "create",
        "--name",
        name,
        "--entrypoint",
        "sh",
        "sha256:formal",
        "-c",
        "true",
    ]
    assert assets == [
        (name, "openhands-source-provenance.json", "/runtime", 30),
    ]
    assert commands[1] == [
        "docker",
        "commit",
        "--change",
        f"ENV OPENHANDS_BUILD_GIT_SHA={OPENHANDS_SOURCE_COMMIT}",
        "--change",
        f"ENV OPENHANDS_BUILD_GIT_REF={OPENHANDS_SOURCE_COMMIT}",
        "--change",
        "ENTRYPOINT []",
        "--change",
        "CMD []",
        name,
        "flowweave/environment:test",
    ]
    assert commands[2] == ["docker", "rm", "--force", name]


def test_fixed_runtime_asset_copy_streams_provider_asset(monkeypatch, tmp_path) -> None:
    asset_name = "openhands-source-provenance.json"
    asset = tmp_path / asset_name
    asset.write_text('{"fixed": true}', encoding="utf-8")
    captured: dict[str, object] = {}

    class Result:
        returncode = 0
        stdout = b""
        stderr = b""

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["input"] = kwargs["input"]
        return Result()

    monkeypatch.setattr(
        environment_docker, "get_settings", lambda: SimpleNamespace(docker_binary="docker")
    )
    monkeypatch.setattr(environment_docker, "Path", lambda _path: tmp_path)
    monkeypatch.setattr(environment_docker.subprocess, "run", fake_run)

    environment_docker._copy_fixed_runtime_asset(
        "governance-container", asset_name, "/runtime", timeout=30
    )

    assert captured["command"] == [
        "docker",
        "cp",
        "-",
        "governance-container:/runtime",
    ]
    with tarfile.open(fileobj=io.BytesIO(captured["input"]), mode="r") as archive:
        member = archive.getmember(asset_name)
        assert member.mode == 0o644
        assert archive.extractfile(member).read() == b'{"fixed": true}'

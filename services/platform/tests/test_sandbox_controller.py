from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace

import anyio
import pytest
from fastapi.testclient import TestClient

from flowweave.bootstrap import runtime_provider as controller_module
from flowweave.bootstrap.runtime_provider import (
    RuntimeProviderSpec,
    TerminalStartWrite,
    create_app,
)
from flowweave.modules.environments.infrastructure import docker as environments_docker
from flowweave.modules.sandboxes.infrastructure.docker import (
    DockerObservation,
    DockerResourceUsage,
    DockerSandboxProvider,
    backend_name,
)
from flowweave.shared.errors import DomainError
from flowweave.shared.infrastructure import docker_controller as docker_controller_module

_API_KEY = "controller-api-test-key-with-at-least-32-bytes"
_WORKER_KEY = "controller-worker-test-key-with-at-least-32-bytes"
_SCOPE = "controller-test"
_RESOURCE_ID = "12345678-1234-4234-9234-123456789abc"
_OWNER_ID = "87654321-4321-4321-8321-cba987654321"
_ENVIRONMENT_ID = "11111111-1111-4111-8111-111111111111"
_ENVIRONMENT_VERSION_ID = "22222222-2222-4222-8222-222222222222"


def _settings(settings):
    return settings.model_copy(
        update={
            "terminal_environment_backend": "docker",
            "sandbox_manager_scope": _SCOPE,
            "docker_controller_api_key": _API_KEY,
            "docker_controller_worker_api_key": _WORKER_KEY,
        }
    )


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_WORKER_KEY}"}


def _api_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_API_KEY}"}


def test_runtime_provider_accepts_legacy_persistent_flow_run_spec() -> None:
    spec = RuntimeProviderSpec(
        port=8000,
        flow_run_id=_OWNER_ID,
        runtime_allocation_id=_ENVIRONMENT_ID,
        runtime_allocation_relative=".flow-run-runtimes/" + "a" * 32 + "/" + _OWNER_ID,
        runtime_secret_reference_id=_ENVIRONMENT_VERSION_ID,
        environment_id=_ENVIRONMENT_ID,
        environment_version_id=_ENVIRONMENT_VERSION_ID,
        environment_version_no=1,
    )

    assert spec.project_record_id is None


def test_runtime_provider_accepts_partial_legacy_server_identity_metadata() -> None:
    values = dict(
        port=8000,
        flow_run_id=_OWNER_ID,
        runtime_allocation_id=_ENVIRONMENT_ID,
        runtime_allocation_relative=".flow-run-runtimes/" + "a" * 32 + "/" + str(_OWNER_ID),
        runtime_secret_reference_id=_ENVIRONMENT_VERSION_ID,
        environment_id=_ENVIRONMENT_ID,
        environment_version_id=_ENVIRONMENT_VERSION_ID,
        environment_version_no=1,
    )
    spec = RuntimeProviderSpec(**values, runtime_openhands_version="1.44.0")
    assert spec.runtime_openhands_version == "1.44.0"


def test_runtime_provider_accepts_record_scoped_terminal_working_directory() -> None:
    record_id = "6311561c-06e4-41ad-8afe-aac35cfa83ec"
    payload = TerminalStartWrite(
        manager_scope=_SCOPE,
        resource_name="fw-sbx-record-runtime",
        resource_id=_RESOURCE_ID,
        working_dir=f"/runtime/workspace/project/{record_id}/deliverables",
    )

    assert payload.working_dir == f"/runtime/workspace/project/{record_id}/deliverables"


def test_runtime_provider_accepts_flow_run_global_project_terminal_working_directory() -> None:
    payload = TerminalStartWrite(
        manager_scope=_SCOPE,
        resource_name="fw-sbx-record-runtime",
        resource_id=_RESOURCE_ID,
        working_dir="/runtime/workspace/project",
    )

    assert payload.working_dir == "/runtime/workspace/project"


def test_runtime_provider_preserves_runtime_resource_limits() -> None:
    spec = RuntimeProviderSpec(
        port=8000,
        flow_run_id=_OWNER_ID,
        runtime_allocation_id=_ENVIRONMENT_ID,
        runtime_allocation_relative=".flow-run-runtimes/" + "a" * 32 + "/" + _OWNER_ID,
        runtime_secret_reference_id=_ENVIRONMENT_VERSION_ID,
        cpu_limit="2.0",
        memory_limit="2g",
        storage_limit="4g",
    )

    assert spec.model_dump(include={"cpu_limit", "memory_limit", "storage_limit"}) == {
        "cpu_limit": "2.0",
        "memory_limit": "2g",
        "storage_limit": "4g",
    }


def test_runtime_provider_returns_owned_runtime_usage(settings, monkeypatch) -> None:
    def usage(self, resource_name, expected_resource_id):
        assert resource_name == "fw-sbx-12345678123442349234123456789abc"
        assert expected_resource_id == _RESOURCE_ID
        return DockerResourceUsage(
            cpu_usage_percent=12.5,
            memory_usage_bytes=512 * 1024**2,
            storage_usage_bytes=16 * 1024**2,
            storage_limit=None,
        )

    monkeypatch.setattr(DockerSandboxProvider, "usage", usage)
    payload = {
        "manager_scope": _SCOPE,
        "resource_name": "fw-sbx-12345678123442349234123456789abc",
        "resource_id": _RESOURCE_ID,
    }

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post("/v1/sandboxes/usage", headers=_api_headers(), json=payload)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "usage": {
            "cpu_usage_percent": 12.5,
            "memory_usage_bytes": 512 * 1024**2,
            "storage_usage_bytes": 16 * 1024**2,
            "storage_limit": None,
        }
    }


def test_docker_usage_keeps_cpu_and_memory_when_writable_layer_size_is_unknown() -> None:
    usage = DockerSandboxProvider._usage_from_local(
        '{"CPUPerc":"12.50%","MemUsage":"512MiB / 4GiB"}',
        '{"HostConfig":{"StorageOpt":{}}}',
    )

    assert usage.cpu_usage_percent == 12.5
    assert usage.memory_usage_bytes == 512 * 1024**2
    assert usage.storage_usage_bytes is None
    assert usage.storage_limit is None


def test_docker_usage_accepts_compose_binary_storage_limit() -> None:
    usage = DockerSandboxProvider._usage_from_local(
        '{"CPUPerc":"3.87%","MemUsage":"3.821GiB / 4GiB"}',
        '{"SizeRw":77824,"HostConfig":{"StorageOpt":{"size":"4g"}}}',
    )

    assert usage.cpu_usage_percent == 3.87
    assert usage.storage_usage_bytes == 77824
    assert usage.storage_limit == "4g"


def test_admin_observability_samples_usage_concurrently(monkeypatch) -> None:
    barrier = threading.Barrier(4)

    class FakeProvider:
        def __init__(self, _configured) -> None:
            pass

        def _run(self, command, *, timeout):
            assert command[1] == "ps"
            assert timeout == 10
            return "\n".join(
                json.dumps(
                    {
                        "ID": f"service-{index}",
                        "Names": f"service-{index}",
                        "Image": "flowweave:test",
                        "State": "running",
                        "Status": "Up",
                    }
                )
                for index in range(3)
            )

        def list_managed(self):
            return [
                SimpleNamespace(
                    resource_id="managed-resource",
                    resource_name="managed-runtime",
                    resource_identifier="managed-container",
                    state="RUNNING",
                    labels={"flowweave.kind": "agent-runtime"},
                )
            ]

        def usage(self, resource_name, resource_id):
            assert (resource_name, resource_id) == ("managed-runtime", "managed-resource")
            barrier.wait(timeout=2)
            return DockerResourceUsage(
                cpu_usage_percent=4.0,
                memory_usage_bytes=5,
                storage_usage_bytes=6,
                storage_limit=None,
            )

    def service_usage(_provider, container_id):
        assert container_id.startswith("service-")
        barrier.wait(timeout=2)
        return {
            "cpu_usage_percent": 1.0,
            "memory_usage_bytes": 2,
            "storage_usage_bytes": 3,
            "storage_limit": None,
        }

    monkeypatch.setattr(controller_module, "DockerSandboxProvider", FakeProvider)
    monkeypatch.setattr(controller_module, "_admin_container_usage", service_usage)

    snapshot = controller_module._admin_observability_snapshot(
        SimpleNamespace(docker_binary="docker")
    )

    assert [item["usage"] for item in snapshot["services"]] == [
        {
            "cpu_usage_percent": 1.0,
            "memory_usage_bytes": 2,
            "storage_usage_bytes": 3,
            "storage_limit": None,
        }
    ] * 3
    assert snapshot["managed_resources"][0]["usage"] == {
        "cpu_usage_percent": 4.0,
        "memory_usage_bytes": 5,
        "storage_usage_bytes": 6,
        "storage_limit": None,
    }


def test_admin_observability_keeps_inventory_when_usage_sampling_times_out(monkeypatch) -> None:
    started = threading.Event()
    release = threading.Event()

    class FakeProvider:
        def __init__(self, _configured) -> None:
            pass

        def _run(self, command, *, timeout):
            assert command[1] == "ps"
            assert timeout == 10
            return json.dumps(
                {
                    "ID": "slow-service",
                    "Names": "slow-service",
                    "Image": "flowweave:test",
                    "State": "running",
                    "Status": "Up",
                }
            )

        def list_managed(self):
            return []

    def slow_service_usage(_provider, _container_id):
        started.set()
        assert release.wait(timeout=2)
        return None

    monkeypatch.setattr(controller_module, "DockerSandboxProvider", FakeProvider)
    monkeypatch.setattr(controller_module, "_admin_container_usage", slow_service_usage)
    monkeypatch.setattr(controller_module, "_ADMIN_OBSERVABILITY_USAGE_BUDGET_SECONDS", 0.01)

    started_at = time.monotonic()
    snapshot = controller_module._admin_observability_snapshot(
        SimpleNamespace(docker_binary="docker")
    )
    elapsed = time.monotonic() - started_at
    release.set()

    assert started.is_set()
    assert elapsed < 0.5
    assert snapshot["services"] == [
        {
            "service": "slow-service",
            "container_id": "slow-service",
            "image": "flowweave:test",
            "state": "RUNNING",
            "status": "Up",
            "usage": None,
        }
    ]


def test_admin_observability_keeps_inventory_when_sampling_threads_are_exhausted() -> None:
    class ExhaustedExecutor:
        def submit(self, _reader):
            raise RuntimeError("can't start new thread")

    row = {"usage": "not-sampled"}
    controller_module._populate_admin_usage([(row, lambda: None)], executor=ExhaustedExecutor())

    assert row["usage"] is None


def test_admin_observability_prioritizes_agent_workspace_usage(monkeypatch) -> None:
    class FakeProvider:
        def __init__(self, _configured) -> None:
            pass

        def _run(self, _command, *, timeout):
            assert timeout == 10
            return ""

        def list_managed(self):
            return [
                SimpleNamespace(
                    resource_id="flow-run-resource",
                    resource_name="flow-run-runtime",
                    resource_identifier="flow-run-container",
                    state="RUNNING",
                    labels={
                        "flowweave.kind": "agent-runtime",
                        "flowweave.owner-type": "FLOW_RUN",
                    },
                ),
                SimpleNamespace(
                    resource_id="workspace-resource",
                    resource_name="workspace-runtime",
                    resource_identifier="workspace-container",
                    state="RUNNING",
                    labels={
                        "flowweave.kind": "agent-runtime",
                        "flowweave.owner-type": "AGENT_WORKSPACE",
                    },
                ),
            ]

        def usage(self, resource_name, _resource_id):
            return DockerResourceUsage(
                cpu_usage_percent=4.0 if resource_name == "workspace-runtime" else 1.0,
                memory_usage_bytes=5,
                storage_usage_bytes=6,
                storage_limit=None,
            )

    class ExhaustedExecutor:
        def submit(self, _reader):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(controller_module, "DockerSandboxProvider", FakeProvider)
    monkeypatch.setattr(
        controller_module,
        "_ADMIN_OBSERVABILITY_FLOW_RUN_USAGE_EXECUTOR",
        ExhaustedExecutor(),
    )
    monkeypatch.setattr(
        controller_module,
        "_ADMIN_OBSERVABILITY_SERVICE_USAGE_EXECUTOR",
        ExhaustedExecutor(),
    )
    with ThreadPoolExecutor(max_workers=1) as workspace_executor:
        monkeypatch.setattr(
            controller_module,
            "_ADMIN_OBSERVABILITY_AGENT_WORKSPACE_USAGE_EXECUTOR",
            workspace_executor,
        )
        snapshot = controller_module._admin_observability_snapshot(
            SimpleNamespace(docker_binary="docker")
        )

    assert snapshot["managed_resources"][0]["usage"] is None
    assert snapshot["managed_resources"][1]["usage"] == {
        "cpu_usage_percent": 4.0,
        "memory_usage_bytes": 5,
        "storage_usage_bytes": 6,
        "storage_limit": None,
    }


def test_blocking_runtime_provision_does_not_block_controller_health(settings, monkeypatch):
    provisioning = threading.Event()
    release = threading.Event()

    def blocking_ensure(self, resource, **_kwargs):
        provisioning.set()
        assert release.wait(timeout=5)
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="runtime-container",
            state="RUNNING",
            labels={},
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", blocking_ensure)

    with TestClient(create_app(_settings(settings))) as client:
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(
                client.post,
                "/v1/sandboxes/ensure",
                headers=_headers(),
                json=_ensure_payload(),
            )
            assert provisioning.wait(timeout=2)
            started = time.monotonic()
            health = client.get("/health")
            elapsed = time.monotonic() - started
            release.set()
            provisioned = pending.result(timeout=2)

    assert health.status_code == 200
    assert elapsed < 0.5
    assert provisioned.status_code == 200


def test_runtime_provider_reconciles_runtime_network_clients_on_startup(settings, monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "reconcile_runtime_client_networks",
        lambda self: calls.append(True) or 0,
    )

    with TestClient(create_app(_settings(settings))):
        deadline = time.monotonic() + 1
        while not calls and time.monotonic() < deadline:
            time.sleep(0.01)

    assert calls == [True]


def test_runtime_provider_rejects_partial_shared_project_without_record() -> None:
    with pytest.raises(ValueError, match="project record identity"):
        RuntimeProviderSpec(
            port=8000,
            flow_run_id=_OWNER_ID,
            node_attempt_id=_RESOURCE_ID,
            runtime_allocation_id=_ENVIRONMENT_ID,
            runtime_allocation_relative=".flow-run-runtimes/" + "a" * 32 + "/" + _RESOURCE_ID,
            runtime_secret_reference_id=_ENVIRONMENT_VERSION_ID,
            environment_id=_ENVIRONMENT_ID,
            environment_version_id=_ENVIRONMENT_VERSION_ID,
            environment_version_no=1,
            project_flow_run_id=_OWNER_ID,
            project_allocation_id=_ENVIRONMENT_ID,
            project_allocation_relative=".flow-run-runtimes/" + "a" * 32 + "/" + _OWNER_ID,
        )


def _ensure_payload(**updates: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "manager_scope": _SCOPE,
        "id": _RESOURCE_ID,
        "kind": "AGENT_RUNTIME",
        "owner_type": "CAPABILITY_VALIDATION",
        "owner_id": _OWNER_ID,
        "backend_resource_name": "fw-sbx-12345678123442349234123456789abc",
        "image_reference": "sha256:" + "a" * 64,
        "spec": {
            "workspace_relative": "nodes/node-1",
            "port": 8000,
            "environment_id": _ENVIRONMENT_ID,
            "environment_version_id": _ENVIRONMENT_VERSION_ID,
            "environment_version_no": 1,
        },
        "created_at": datetime.now(UTC).isoformat(),
    }
    payload.update(updates)
    return payload


def _agent_workspace_runtime_payload() -> dict[str, object]:
    return {
        "manager_scope": _SCOPE,
        "id": _RESOURCE_ID,
        "kind": "AGENT_RUNTIME",
        "owner_type": "AGENT_WORKSPACE",
        "owner_id": _OWNER_ID,
        "backend_resource_name": backend_name(
            _RESOURCE_ID, owner_type="AGENT_WORKSPACE", owner_id=_OWNER_ID
        ),
        "image_reference": "sha256:" + "a" * 64,
        "runtime_secret_key": "x" * 32,
        "spec": {
            "agent_workspace_id": _OWNER_ID,
            "runtime_allocation_id": _ENVIRONMENT_ID,
            "runtime_allocation_relative": ".agent-workspaces/platform-default",
            "runtime_secret_reference_id": _ENVIRONMENT_VERSION_ID,
            "port": 8000,
        },
        "created_at": datetime.now(UTC).isoformat(),
    }


def _node_attempt_runtime_payload() -> dict[str, object]:
    return {
        "manager_scope": _SCOPE,
        "id": _RESOURCE_ID,
        "kind": "AGENT_RUNTIME",
        "owner_type": "FLOW_NODE_ATTEMPT",
        "owner_id": _OWNER_ID,
        "backend_resource_name": backend_name(
            _RESOURCE_ID, owner_type="FLOW_NODE_ATTEMPT", owner_id=_OWNER_ID
        ),
        "image_reference": "sha256:" + "a" * 64,
        "runtime_secret_key": "x" * 32,
        "spec": {
            "flow_run_id": _ENVIRONMENT_ID,
            "node_attempt_id": _OWNER_ID,
            "runtime_allocation_id": _ENVIRONMENT_ID,
            "runtime_allocation_relative": ".flow-run-runtimes/" + "a" * 32 + "/" + _OWNER_ID,
            "runtime_secret_reference_id": _ENVIRONMENT_VERSION_ID,
            "project_flow_run_id": _ENVIRONMENT_ID,
            "project_allocation_id": _RESOURCE_ID,
            "project_allocation_relative": (
                ".flow-run-runtimes/" + "a" * 32 + "/" + _ENVIRONMENT_ID
            ),
            "port": 8000,
            "environment_id": _ENVIRONMENT_ID,
            "environment_version_id": _ENVIRONMENT_VERSION_ID,
            "environment_version_no": 1,
        },
        "created_at": datetime.now(UTC).isoformat(),
    }


def test_controller_rejects_unauthenticated_control_request(settings, monkeypatch):
    touched: list[bool] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "ensure_running",
        lambda self, resource, **_kwargs: touched.append(True),
    )

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post("/v1/sandboxes/ensure", json=_ensure_payload())

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "CONTROLLER_UNAUTHORIZED"
    assert touched == []


def test_controller_accepts_persistent_agent_workspace_runtime(settings, monkeypatch):
    received: list[tuple[str, str, str | None]] = []

    def ensure_running(_self, resource, *, runtime_secret_key=None):
        received.append(
            (resource.owner_type, resource.agent_workspace_allocation_id, runtime_secret_key)
        )
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="agent-workspace-container",
            state="READY",
            labels={},
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/sandboxes/ensure",
            headers=_headers(),
            json=_agent_workspace_runtime_payload(),
        )

    assert response.status_code == 200, response.text
    assert received == [("AGENT_WORKSPACE", _ENVIRONMENT_ID, "x" * 32)]


def test_controller_accepts_persistent_node_attempt_runtime(settings, monkeypatch):
    received: list[tuple[str, str, str | None]] = []

    def ensure_running(_self, resource, *, runtime_secret_key=None):
        received.append((resource.owner_type, resource.runtime_allocation_id, runtime_secret_key))
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="node-attempt-container",
            state="READY",
            labels={},
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/sandboxes/ensure",
            headers=_api_headers(),
            json=_node_attempt_runtime_payload(),
        )

    assert response.status_code == 200, response.text
    assert received == [("FLOW_NODE_ATTEMPT", _ENVIRONMENT_ID, "x" * 32)]


def test_controller_rejects_wrong_scope_before_docker(settings, monkeypatch):
    touched: list[bool] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "ensure_running",
        lambda self, resource, **_kwargs: touched.append(True),
    )

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/sandboxes/ensure",
            headers=_headers(),
            json=_ensure_payload(manager_scope="another-scope"),
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CONTROLLER_SCOPE_MISMATCH"
    assert touched == []


def test_controller_rejects_arbitrary_docker_arguments(settings, monkeypatch):
    touched: list[bool] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "ensure_running",
        lambda self, resource, **_kwargs: touched.append(True),
    )

    with TestClient(create_app(_settings(settings))) as client:
        for forbidden in ("argv", "command", "mounts"):
            response = client.post(
                "/v1/sandboxes/ensure",
                headers=_headers(),
                json=_ensure_payload(**{forbidden: ["docker", "run", "--privileged"]}),
            )
            assert response.status_code == 422

    assert touched == []


def test_controller_rejects_non_deterministic_resource_name(settings, monkeypatch):
    touched: list[bool] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "ensure_running",
        lambda self, resource, **_kwargs: touched.append(True),
    )

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/sandboxes/ensure",
            headers=_headers(),
            json=_ensure_payload(backend_resource_name="victim-container"),
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SANDBOX_NAME_INVALID"
    assert touched == []


def test_controller_rejects_invalid_sandbox_contract_before_docker(settings, monkeypatch):
    touched: list[bool] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "ensure_running",
        lambda self, resource, **_kwargs: touched.append(True),
    )

    invalid_payloads = (
        _ensure_payload(owner_type="SETUP_SESSION"),
        _ensure_payload(image_reference="mutable-runtime:latest"),
        _ensure_payload(
            spec={
                "workspace_relative": "../host",
                "port": 8000,
                "environment_id": _ENVIRONMENT_ID,
                "environment_version_id": _ENVIRONMENT_VERSION_ID,
                "environment_version_no": 1,
            }
        ),
        _ensure_payload(
            spec={
                "workspace_relative": "nodes/node-1",
                "port": 8000,
                "environment_id": _ENVIRONMENT_ID,
                "environment_version_id": _ENVIRONMENT_VERSION_ID,
                "environment_version_no": 1,
                "mounts": ["/:/host"],
            }
        ),
    )
    with TestClient(create_app(_settings(settings))) as client:
        for payload in invalid_payloads:
            response = client.post("/v1/sandboxes/ensure", headers=_headers(), json=payload)
            assert response.status_code == 422, response.text

    assert touched == []


def test_controller_requires_strong_key_even_in_local_mode(settings):
    configured = _settings(settings).model_copy(update={"docker_controller_api_key": "short"})

    with pytest.raises(ValueError, match="at least 32 characters"):
        create_app(configured)

    same_keys = _settings(settings).model_copy(
        update={"docker_controller_worker_api_key": _API_KEY}
    )
    with pytest.raises(ValueError, match="must be different"):
        create_app(same_keys)


def test_controller_enforces_principal_operation_boundaries(settings, monkeypatch):
    touched: list[bool] = []

    def ensure_running(_self, resource, **_kwargs):
        touched.append(True)
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="runtime-container",
            state="READY",
            labels={},
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)

    with TestClient(create_app(_settings(settings))) as client:
        api_runtime = client.post(
            "/v1/sandboxes/ensure", headers=_api_headers(), json=_ensure_payload()
        )
        worker_terminal = client.post(
            "/v1/terminals/read",
            headers=_headers(),
            json={"manager_scope": _SCOPE, "terminal_id": "a" * 32},
        )

    assert api_runtime.status_code == 200
    assert worker_terminal.status_code == 403
    assert worker_terminal.json()["error"]["code"] == "CONTROLLER_FORBIDDEN"
    assert touched == [True]


@pytest.mark.parametrize("headers", (_api_headers(), _headers()))
def test_controller_allows_owned_runtime_delete_for_api_and_worker(settings, monkeypatch, headers):
    deleted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "delete_expected",
        lambda self, resource_name, resource_id, **_kwargs: deleted.append(
            (resource_name, resource_id)
        ),
    )
    resource_name = "fw-sbx-run-12345678-1234567890abcdef1234567890abcdef"

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/sandboxes/delete",
            headers=headers,
            json={
                "manager_scope": _SCOPE,
                "resource_name": resource_name,
                "resource_id": _RESOURCE_ID,
            },
        )

    assert response.status_code == 200, response.text
    assert deleted == [(resource_name, _RESOURCE_ID)]


def test_only_worker_can_remove_environment_credentials(settings, monkeypatch):
    removed: list[str] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "delete_environment_credentials",
        lambda self, environment_id: removed.append(environment_id),
    )
    payload = {"manager_scope": _SCOPE, "environment_id": _ENVIRONMENT_ID}

    with TestClient(create_app(_settings(settings))) as client:
        denied = client.post(
            "/v1/environments/remove-credentials",
            headers=_api_headers(),
            json=payload,
        )
        allowed = client.post(
            "/v1/environments/remove-credentials",
            headers=_headers(),
            json=payload,
        )

    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "CONTROLLER_FORBIDDEN"
    assert allowed.status_code == 200
    assert removed == [_ENVIRONMENT_ID]


def test_controller_resolves_platform_setup_image_tag(settings, monkeypatch):
    resolved: list[str] = []

    def resolve_setup_image(reference: str) -> tuple[str, str]:
        environments_docker.validate_image(reference)
        resolved.append(reference)
        return reference, "sha256:" + "a" * 64

    monkeypatch.setattr(environments_docker, "resolve_setup_image", resolve_setup_image)
    payload = {
        "manager_scope": _SCOPE,
        "reference": "flowweave-openhands-runtime:1",
    }

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/environments/resolve-base-image",
            headers=_api_headers(),
            json=payload,
        )
        invalid = client.post(
            "/v1/environments/resolve-base-image",
            headers=_api_headers(),
            json={**payload, "reference": "flowweave/../host:1"},
        )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "reference": "flowweave-openhands-runtime:1",
        "digest": "sha256:" + "a" * 64,
    }
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "ENVIRONMENT_IMAGE_INVALID"
    assert resolved == ["flowweave-openhands-runtime:1"]


@pytest.mark.parametrize(
    ("path", "allowed_role"),
    (
        ("/v1/sandboxes/inspect", "worker"),
        ("/v1/sandboxes/list", "worker"),
        ("/v1/environments/remove-image", "worker"),
        ("/v1/gates/execute", "worker"),
        ("/v1/dependencies/build", "worker"),
        ("/v1/plugins/resolve", "worker"),
        ("/v1/plugins/resolve-marketplace", "worker"),
        ("/v1/terminals/start", "api"),
        ("/v1/terminals/read", "api"),
        ("/v1/terminals/write", "api"),
        ("/v1/terminals/resize", "api"),
        ("/v1/terminals/close", "api"),
    ),
)
def test_controller_denies_each_single_role_operation_to_the_other_principal(
    settings, path, allowed_role
):
    headers = _headers() if allowed_role == "api" else _api_headers()

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(path, headers=headers, json={"manager_scope": _SCOPE})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CONTROLLER_FORBIDDEN"


@pytest.mark.parametrize("headers", (_api_headers(), _headers()))
def test_controller_allows_api_and_worker_to_publish_environment(settings, headers):
    # A schema error proves the request passed the controller's principal gate;
    # the actual endpoint requires a valid, managed setup resource. Publication
    # is invoked by the durable Worker after the API has accepted the request.
    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/environments/publish",
            headers=headers,
            json={"manager_scope": _SCOPE},
        )

    assert response.status_code == 422


@pytest.mark.parametrize("headers", (_api_headers(), _headers()))
def test_controller_fails_closed_for_unregistered_control_path(settings, headers):
    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/future-host-control",
            headers=headers,
            json={"manager_scope": _SCOPE},
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CONTROLLER_FORBIDDEN"


def test_controller_allows_worker_cleanup_operations(settings, monkeypatch):
    removed_images: list[str] = []
    removed_legacy: list[str] = []
    monkeypatch.setattr(
        environments_docker,
        "remove_image",
        lambda reference, **_kwargs: removed_images.append(reference),
    )
    monkeypatch.setattr(
        environments_docker,
        "remove_legacy_setup_container",
        lambda resource_name, **_kwargs: removed_legacy.append(resource_name),
    )
    image_reference = "flowweave/environment-environment: v1-".replace(
        ": ", ":"
    ) + _ENVIRONMENT_VERSION_ID.replace("-", "")
    image_payload = {
        "manager_scope": _SCOPE,
        "reference": image_reference,
        "expected_digest": "sha256:" + "a" * 64,
        "environment_id": _ENVIRONMENT_ID,
        "version_id": _ENVIRONMENT_VERSION_ID,
        "version_no": 1,
    }
    legacy_payload = {
        "manager_scope": _SCOPE,
        "resource_name": "legacy-setup-container",
        "resource_id": "legacy",
        "environment_id": _ENVIRONMENT_ID,
    }

    with TestClient(create_app(_settings(settings))) as client:
        image_response = client.post(
            "/v1/environments/remove-image", headers=_headers(), json=image_payload
        )
        worker_legacy = client.post(
            "/v1/environments/remove-legacy", headers=_headers(), json=legacy_payload
        )
        api_legacy = client.post(
            "/v1/environments/remove-legacy", headers=_api_headers(), json=legacy_payload
        )

    assert image_response.status_code == 200, image_response.text
    assert worker_legacy.status_code == 200, worker_legacy.text
    assert api_legacy.status_code == 200, api_legacy.text
    assert removed_images == [image_reference]
    assert removed_legacy == ["legacy-setup-container", "legacy-setup-container"]


def test_controller_rejects_oversized_body_before_handler(settings, monkeypatch):
    touched: list[bool] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "ensure_running",
        lambda self, resource, **_kwargs: touched.append(True),
    )

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/sandboxes/ensure",
            headers={**_headers(), "Content-Type": "application/json"},
            content=b"a" * (2 * 1_048_576 + 1),
        )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "CONTROLLER_REQUEST_TOO_LARGE"
    assert touched == []


def test_controller_rejects_too_narrow_terminal_resize(settings):
    with TestClient(create_app(_settings(settings))) as client:
        response = client.post(
            "/v1/terminals/resize",
            headers=_api_headers(),
            json={
                "manager_scope": _SCOPE,
                "terminal_id": "a" * 32,
                "rows": 24,
                "columns": 2,
            },
        )

    assert response.status_code == 422


def test_controller_accepts_fixed_high_level_operation(settings, monkeypatch):
    observed: list[str] = []

    def ensure_running(self, resource, **_kwargs):
        observed.append(resource.id)
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="immutable-container-id",
            state="RUNNING",
            labels={
                "flowweave.managed": "true",
                "flowweave.manager-scope": _SCOPE,
                "flowweave.resource-id": resource.id,
            },
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post("/v1/sandboxes/ensure", headers=_headers(), json=_ensure_payload())

    assert response.status_code == 200
    assert response.json()["resource_identifier"] == "immutable-container-id"
    assert observed == [_RESOURCE_ID]


def test_controller_accepts_mcp_oauth_authorization_runtime(settings, monkeypatch):
    observed: list[str] = []

    def ensure_running(self, resource, **_kwargs):
        observed.append(resource.owner_type)
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="oauth-runtime-container",
            state="RUNNING",
            labels={},
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)
    payload = _ensure_payload(
        owner_type="MCP_OAUTH_AUTHORIZATION",
        backend_resource_name=backend_name(
            _RESOURCE_ID,
            owner_type="MCP_OAUTH_AUTHORIZATION",
            owner_id=_OWNER_ID,
        ),
    )

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post("/v1/sandboxes/ensure", headers=_headers(), json=payload)

    assert response.status_code == 200, response.text
    assert observed == ["MCP_OAUTH_AUTHORIZATION"]


def test_controller_runtime_event_stream_allows_api_and_worker_for_owned_agent_runtime(
    settings, monkeypatch
):
    verification: dict[str, object] = {}

    def inspect_owned(
        docker_binary,
        resource_name,
        resource_id,
        *,
        expected_manager_scope,
        expected_kind=None,
        timeout,
    ):
        verification.update(
            {
                "docker_binary": docker_binary,
                "resource_name": resource_name,
                "resource_id": resource_id,
                "manager_scope": expected_manager_scope,
                "kind": expected_kind,
                "timeout": timeout,
            }
        )
        return "immutable-runtime-container-id"

    async def stream(
        _settings, container_id, channel, conversation_id, timeout_seconds, after_seq=None
    ):
        assert container_id == "immutable-runtime-container-id"
        assert channel == "CONVERSATION"
        assert conversation_id == "conversation-1"
        assert timeout_seconds == 10.0
        assert after_seq is None
        yield b'{"kind":"StreamingDeltaEvent","content":"hello"}\n'
        yield b'{"kind":"MessageEvent","source":"agent"}\n'

    monkeypatch.setattr(controller_module, "inspect_owned_container", inspect_owned)
    monkeypatch.setattr(controller_module, "_runtime_event_stream", stream)
    payload = {
        "manager_scope": _SCOPE,
        "resource_name": "fw-sbx-12345678123442349234123456789abc",
        "resource_id": _RESOURCE_ID,
        "conversation_id": "conversation-1",
    }

    with TestClient(create_app(_settings(settings))) as client:
        api_response = client.post("/v1/runtimes/events", headers=_api_headers(), json=payload)
        worker_response = client.post("/v1/runtimes/events", headers=_headers(), json=payload)
        denied = client.post(
            "/v1/runtimes/events",
            headers={"Authorization": "Bearer not-a-controller-principal"},
            json=payload,
        )

    expected_events = [
        {"kind": "StreamingDeltaEvent", "content": "hello"},
        {"kind": "MessageEvent", "source": "agent"},
    ]
    assert api_response.status_code == 200
    assert worker_response.status_code == 200
    assert [json.loads(line) for line in api_response.text.splitlines()] == expected_events
    assert [json.loads(line) for line in worker_response.text.splitlines()] == expected_events
    assert verification["resource_id"] == _RESOURCE_ID
    assert verification["manager_scope"] == _SCOPE
    assert verification["kind"] == "agent-runtime"
    assert denied.status_code == 401


@pytest.mark.asyncio
async def test_runtime_event_stream_terminates_relay_when_consumer_closes(settings, monkeypatch):
    class BlockingStdout:
        def __init__(self) -> None:
            self.reading = asyncio.Event()
            self.release = asyncio.Event()
            self.calls = 0

        async def readline(self) -> bytes:
            self.calls += 1
            if self.calls == 1:
                return (
                    json.dumps(
                        {
                            controller_module._RELAY_CONTROL_KEY: {
                                "relay_id": relay_id,
                                "kind": "started",
                                "pid": 4321,
                                "active_count": 1,
                            }
                        }
                    ).encode()
                    + b"\n"
                )
            self.reading.set()
            await self.release.wait()
            return b""

    class Process:
        def __init__(self) -> None:
            self.stdout = BlockingStdout()
            self.stderr = None
            self.returncode: int | None = None
            self.terminated = False
            self.pid = 1234

        def terminate(self) -> None:
            self.terminated = True
            self.returncode = -15
            self.stdout.release.set()

        def kill(self) -> None:
            self.returncode = -9
            self.stdout.release.set()

        async def wait(self) -> int:
            await self.stdout.release.wait()
            assert self.returncode is not None
            return self.returncode

    class CleanupProcess:
        returncode = 0

        async def communicate(self):
            return b'{"terminated":true,"active_count":0}\n', b""

        def kill(self) -> None:
            raise AssertionError("remote cleanup must complete normally")

        async def wait(self) -> int:
            return 0

    process = Process()
    relay_id = "a" * 32
    cleanup_calls: list[tuple[object, ...]] = []

    async def create_process(*args, **_kwargs):
        if controller_module._RUNTIME_EVENT_RELAY_TERMINATE in args:
            cleanup_calls.append(args)
            return CleanupProcess()
        relay_id_index = args.index(controller_module._RUNTIME_EVENT_RELAY) + 5
        nonlocal relay_id
        relay_id = str(args[relay_id_index])
        return process

    monkeypatch.setattr(controller_module.asyncio, "create_subprocess_exec", create_process)
    stream = controller_module._runtime_event_stream(
        _settings(settings),
        "immutable-runtime-container-id",
        "CONVERSATION",
        "conversation-1",
        10.0,
    )
    pending = asyncio.create_task(anext(stream))
    await process.stdout.reading.wait()
    pending.cancel()
    await asyncio.gather(pending, return_exceptions=True)
    await stream.aclose()

    assert process.terminated is True
    assert len(cleanup_calls) == 1
    assert "4321" in cleanup_calls[0]
    assert relay_id in cleanup_calls[0]


@pytest.mark.asyncio
async def test_runtime_event_stream_shields_cleanup_from_response_cancel_scope(
    settings, monkeypatch
):
    relay_started = asyncio.Event()
    cleanup_completed = asyncio.Event()

    class BlockingStdout:
        def __init__(self) -> None:
            self.calls = 0
            self.release = asyncio.Event()

        async def readline(self) -> bytes:
            self.calls += 1
            if self.calls == 1:
                return (
                    json.dumps(
                        {
                            controller_module._RELAY_CONTROL_KEY: {
                                "relay_id": relay_id,
                                "kind": "started",
                                "pid": 4321,
                                "active_count": 1,
                            }
                        }
                    ).encode()
                    + b"\n"
                )
            relay_started.set()
            await self.release.wait()
            return b""

    class Process:
        def __init__(self) -> None:
            self.stdout = BlockingStdout()
            self.stderr = None
            self.returncode: int | None = None
            self.pid = 1234

        def terminate(self) -> None:
            self.returncode = -15
            self.stdout.release.set()

        def kill(self) -> None:
            self.returncode = -9
            self.stdout.release.set()

        async def wait(self) -> int:
            await self.stdout.release.wait()
            assert self.returncode is not None
            return self.returncode

    process = Process()
    relay_id = "a" * 32

    async def terminate(*_args, **_kwargs):
        await anyio.sleep(0.01)
        cleanup_completed.set()
        return True, 0

    async def create_process(*args, **_kwargs):
        relay_id_index = args.index(controller_module._RUNTIME_EVENT_RELAY) + 5
        nonlocal relay_id
        relay_id = str(args[relay_id_index])
        return process

    monkeypatch.setattr(controller_module, "_terminate_runtime_event_relay", terminate)
    monkeypatch.setattr(controller_module.asyncio, "create_subprocess_exec", create_process)

    async def consume() -> None:
        async for _record in controller_module._runtime_event_stream(
            _settings(settings),
            "immutable-runtime-container-id",
            "CONVERSATION",
            "conversation-1",
            10.0,
        ):
            pass

    async with anyio.create_task_group() as task_group:
        task_group.start_soon(consume)
        await relay_started.wait()
        task_group.cancel_scope.cancel()

    assert cleanup_completed.is_set()


@pytest.mark.asyncio
async def test_runtime_event_stream_forwards_single_event_larger_than_default_reader_limit(
    settings, monkeypatch
):
    payload = {
        "kind": "ObservationEvent",
        "content": "x" * (70 * 1024),
    }
    stdout = asyncio.StreamReader(limit=controller_module._MAX_REQUEST_BYTES)
    stderr = asyncio.StreamReader()
    stderr.feed_eof()

    class Process:
        def __init__(self) -> None:
            self.stdout = stdout
            self.stderr = stderr
            self.returncode: int | None = None
            self.pid = 1234

        def terminate(self) -> None:
            self.returncode = -15

        def kill(self) -> None:
            self.returncode = -9

        async def wait(self) -> int:
            if self.returncode is None:
                self.returncode = 0
            return self.returncode

    class CleanupProcess:
        returncode = 0

        async def communicate(self):
            return b'{"terminated":true,"active_count":0}\n', b""

        def kill(self) -> None:
            raise AssertionError("remote cleanup must complete normally")

        async def wait(self) -> int:
            return 0

    captured: dict[str, object] = {}
    cleanup_calls = 0

    async def create_process(*args, **kwargs):
        nonlocal cleanup_calls
        if controller_module._RUNTIME_EVENT_RELAY_TERMINATE in args:
            cleanup_calls += 1
            return CleanupProcess()
        captured.update(kwargs)
        relay_id_index = args.index(controller_module._RUNTIME_EVENT_RELAY) + 5
        relay_id = args[relay_id_index]
        stdout.feed_data(
            json.dumps(
                {
                    controller_module._RELAY_CONTROL_KEY: {
                        "relay_id": relay_id,
                        "kind": "started",
                        "pid": 4321,
                        "active_count": 1,
                    }
                }
            ).encode()
            + b"\n"
        )
        stdout.feed_data(
            json.dumps(
                {
                    controller_module._RELAY_CONTROL_KEY: {
                        "relay_id": relay_id,
                        "kind": "heartbeat",
                        "pid": 4321,
                    }
                }
            ).encode()
            + b"\n"
        )
        stdout.feed_data(json.dumps(payload).encode() + b"\n")
        stdout.feed_eof()
        return Process()

    monkeypatch.setattr(controller_module.asyncio, "create_subprocess_exec", create_process)
    records = [
        json.loads(record)
        async for record in controller_module._runtime_event_stream(
            _settings(settings),
            "immutable-runtime-container-id",
            "CONVERSATION",
            "conversation-1",
            10.0,
        )
    ]

    assert captured["limit"] == 2 * 1024 * 1024
    assert records == [payload]
    assert cleanup_calls == 1
    assert "MAX_ACTIVE_PER_CHANNEL = 16" in controller_module._RUNTIME_EVENT_RELAY
    assert "MAX_LIFETIME_SECONDS = 300.0" in controller_module._RUNTIME_EVENT_RELAY
    assert "HEARTBEAT_SECONDS = 10.0" in controller_module._RUNTIME_EVENT_RELAY
    assert 'os.environ.get("OH_SESSION_API_KEYS_0") or os.environ["SESSION_API_KEY"]' in (
        controller_module._RUNTIME_EVENT_RELAY
    )
    assert 'agent_server_version.startswith("1.44.")' in controller_module._RUNTIME_EVENT_RELAY
    assert 'f"/sockets/events/{conversation_id}"' in controller_module._RUNTIME_EVENT_RELAY
    assert "after_seq = int(sys.argv[1]) if sys.argv[1] else None" in (
        controller_module._RUNTIME_EVENT_RELAY
    )
    assert (
        "OpenHands 1.44 does not support after_seq replay" in controller_module._RUNTIME_EVENT_RELAY
    )


@pytest.mark.asyncio
async def test_runtime_event_relay_hub_shares_one_upstream_and_reaps_after_idle_grace(
    settings, monkeypatch
):
    started = asyncio.Event()
    emit = asyncio.Event()
    calls = 0

    async def upstream(*_args):
        nonlocal calls
        calls += 1
        started.set()
        await emit.wait()
        yield b'{"kind":"StreamingDeltaEvent","content":"shared"}\n'
        await asyncio.Event().wait()

    monkeypatch.setattr(controller_module, "_runtime_event_stream", upstream)
    hubs = controller_module._RuntimeEventRelayHubs(
        _settings(settings),
        max_hubs=2,
        max_subscribers=2,
        subscriber_queue_size=2,
        idle_grace_seconds=0.01,
    )
    key = controller_module._RuntimeEventRelayKey(
        resource_name="fw-sbx-agent-12345678123442349234123456789abc",
        resource_id=_RESOURCE_ID,
        container_id="generation-one-container",
        conversation_id="conversation-1",
        channel="CONVERSATION",
    )

    relay, first = await hubs.subscribe(key, timeout_seconds=10)
    same_relay, second = await hubs.subscribe(key, timeout_seconds=10)
    await started.wait()
    emit.set()

    assert await anext(first.events()) == {"kind": "StreamingDeltaEvent", "content": "shared"}
    assert await anext(second.events()) == {"kind": "StreamingDeltaEvent", "content": "shared"}
    assert calls == 1

    assert same_relay is relay
    relay.unsubscribe(first)
    relay.unsubscribe(second)
    await asyncio.sleep(0.05)
    assert key not in hubs._hubs
    await hubs.close()


@pytest.mark.asyncio
async def test_runtime_event_relay_hub_drops_slow_subscriber_without_blocking_fast_one(
    settings, monkeypatch
):
    emit = asyncio.Event()
    emit_second = asyncio.Event()

    async def upstream(*_args):
        await emit.wait()
        yield b'{"sequence":1}\n'
        await emit_second.wait()
        yield b'{"sequence":2}\n'
        await asyncio.Event().wait()

    monkeypatch.setattr(controller_module, "_runtime_event_stream", upstream)
    hubs = controller_module._RuntimeEventRelayHubs(
        _settings(settings),
        max_hubs=1,
        max_subscribers=2,
        subscriber_queue_size=1,
        idle_grace_seconds=0.01,
    )
    key = controller_module._RuntimeEventRelayKey(
        resource_name="fw-sbx-agent-12345678123442349234123456789abc",
        resource_id=_RESOURCE_ID,
        container_id="generation-one-container",
        conversation_id="conversation-1",
        channel="CONVERSATION",
    )

    relay, slow = await hubs.subscribe(key, timeout_seconds=10)
    same_relay, fast = await hubs.subscribe(key, timeout_seconds=10)
    emit.set()
    assert await anext(fast.events()) == {"sequence": 1}
    emit_second.set()
    assert await anext(fast.events()) == {"sequence": 2}
    assert slow.closed is True
    assert same_relay is relay
    relay.unsubscribe(fast)
    await asyncio.sleep(0.05)
    await hubs.close()


@pytest.mark.asyncio
async def test_runtime_event_relay_hub_closes_stale_generation_subscribers(settings, monkeypatch):
    started = asyncio.Event()

    async def upstream(*_args):
        started.set()
        await asyncio.Event().wait()
        yield b""

    monkeypatch.setattr(controller_module, "_runtime_event_stream", upstream)
    hubs = controller_module._RuntimeEventRelayHubs(
        _settings(settings), max_hubs=2, idle_grace_seconds=0.01
    )
    current_key = controller_module._RuntimeEventRelayKey(
        resource_name="fw-sbx-agent-12345678123442349234123456789abc",
        resource_id=_RESOURCE_ID,
        container_id="generation-one-container",
        conversation_id="conversation-1",
        channel="CONVERSATION",
    )
    original_relay, original_subscription = await hubs.subscribe(current_key, timeout_seconds=10)
    await started.wait()
    replacement_key = controller_module._RuntimeEventRelayKey(
        resource_name=current_key.resource_name,
        resource_id=current_key.resource_id,
        container_id="generation-two-container",
        conversation_id=current_key.conversation_id,
        channel=current_key.channel,
    )

    replacement_relay, replacement_subscription = await hubs.subscribe(
        replacement_key, timeout_seconds=10
    )
    await asyncio.sleep(0)

    assert original_subscription.closed is True
    assert original_relay.finished is True
    assert replacement_relay is not original_relay
    replacement_relay.unsubscribe(replacement_subscription)
    await hubs.close()


def test_controller_opens_terminal_for_owned_agent_workspace_runtime(settings, monkeypatch):
    verification: dict[str, object] = {}

    def inspect_owned(
        docker_binary,
        resource_name,
        resource_id,
        *,
        expected_manager_scope,
        expected_kind=None,
        timeout,
    ):
        verification.update(
            {
                "resource_name": resource_name,
                "resource_id": resource_id,
                "manager_scope": expected_manager_scope,
                "kind": expected_kind,
                "timeout": timeout,
            }
        )
        return "immutable-agent-runtime-container"

    monkeypatch.setattr(controller_module, "inspect_owned_container", inspect_owned)
    monkeypatch.setattr(
        controller_module._TerminalManager,
        "start",
        lambda _self, container_id, session_name, rows, columns, *, working_dir=None: (
            f"terminal:{container_id}:{session_name}:{rows}:{columns}:{working_dir}"
        ),
    )
    payload = {
        "manager_scope": _SCOPE,
        "resource_name": "fw-sbx-agent-12345678123442349234123456789abc",
        "resource_id": _RESOURCE_ID,
        "session_name": "agent-workspace",
        "working_dir": "/runtime/workspace/project/users/6311561c-06e4-41ad-8afe-aac35cfa83ec",
        "rows": 30,
        "columns": 120,
    }

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post("/v1/terminals/start", headers=_api_headers(), json=payload)

    assert response.status_code == 200, response.text
    assert response.json()["terminal_id"].startswith("terminal:immutable-agent-runtime-container")
    assert response.json()["terminal_id"].endswith(
        ":/runtime/workspace/project/users/6311561c-06e4-41ad-8afe-aac35cfa83ec"
    )
    assert verification == {
        "resource_name": payload["resource_name"],
        "resource_id": _RESOURCE_ID,
        "manager_scope": _SCOPE,
        "kind": "agent-runtime",
        "timeout": 30,
    }


def test_controller_accepts_managed_agent_workspace_subdirectory(settings, monkeypatch):
    monkeypatch.setattr(
        controller_module,
        "inspect_owned_container",
        lambda *args, **kwargs: "immutable-agent-runtime-container",
    )
    monkeypatch.setattr(
        controller_module._TerminalManager,
        "start",
        lambda _self, container_id, session_name, rows, columns, *, working_dir=None: (
            f"terminal:{container_id}:{working_dir}"
        ),
    )
    workspace_root = "/runtime/workspace/project/users/6311561c-06e4-41ad-8afe-aac35cfa83ec"
    payload = {
        "manager_scope": _SCOPE,
        "resource_name": "fw-sbx-agent-12345678123442349234123456789abc",
        "resource_id": _RESOURCE_ID,
        "session_name": "agent-workspace-subdirectory",
        "working_dir": f"{workspace_root}/slow-interface-fix",
    }

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post("/v1/terminals/start", headers=_api_headers(), json=payload)

    assert response.status_code == 200, response.text
    assert response.json()["terminal_id"].endswith(f":{workspace_root}/slow-interface-fix")


def test_controller_rejects_unmanaged_agent_workspace_subdirectory(settings):
    payload = {
        "manager_scope": _SCOPE,
        "resource_name": "fw-sbx-agent-12345678123442349234123456789abc",
        "resource_id": _RESOURCE_ID,
        "session_name": "agent-workspace-invalid-subdirectory",
        "working_dir": "/runtime/workspace/project/users/not-a-uuid/slow-interface-fix",
    }

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post("/v1/terminals/start", headers=_api_headers(), json=payload)

    assert response.status_code == 422, response.text


def test_blocking_terminal_read_does_not_block_controller_health(settings, monkeypatch):
    reading = threading.Event()
    release = threading.Event()

    def blocking_read(_self, _terminal_id):
        reading.set()
        assert release.wait(timeout=5)
        return b"", False

    monkeypatch.setattr(controller_module._TerminalManager, "read", blocking_read)

    with TestClient(create_app(_settings(settings))) as client:
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(
                client.post,
                "/v1/terminals/read",
                headers=_api_headers(),
                json={"manager_scope": _SCOPE, "terminal_id": "a" * 32},
            )
            assert reading.wait(timeout=2)
            started = time.monotonic()
            health = client.get("/health")
            elapsed = time.monotonic() - started
            release.set()
            terminal = pending.result(timeout=2)

    assert health.status_code == 200
    assert elapsed < 0.5
    assert terminal.status_code == 200


def test_controller_plugin_validation_is_fixed_owned_and_path_scoped(settings, monkeypatch):
    validation_id = "33333333-3333-4333-8333-333333333333"
    calls: list[dict[str, str]] = []

    def validate(
        _settings,
        *,
        resource_name: str,
        resource_id: str,
        validation_id: str,
        plugin_path: str,
    ):
        calls.append(
            {
                "resource_name": resource_name,
                "resource_id": resource_id,
                "validation_id": validation_id,
                "plugin_path": plugin_path,
            }
        )
        return {
            "plugin_name": "governed-review",
            "plugin_version": "1.0.0",
            "skill_count": 0,
            "command_count": 1,
            "agent_count": 0,
            "mcp_server_count": 0,
            "has_hooks": False,
        }

    monkeypatch.setattr(controller_module, "validate_owned_runtime_plugin", validate)
    payload = {
        "manager_scope": _SCOPE,
        "resource_name": "fw-sbx-12345678123442349234123456789abc",
        "resource_id": _RESOURCE_ID,
        "validation_id": validation_id,
        "plugin_path": (
            f"/runtime/capabilities/nodes/plugin-probe-{validation_id}/plugins/governed-review"
        ),
    }

    with TestClient(create_app(_settings(settings))) as client:
        response = client.post("/v1/runtimes/validate-plugin", headers=_api_headers(), json=payload)
        denied = client.post("/v1/runtimes/validate-plugin", headers=_headers(), json=payload)
        injected = client.post(
            "/v1/runtimes/validate-plugin",
            headers=_api_headers(),
            json={**payload, "command": ["sh", "-c", "id"]},
        )
        wrong_path = client.post(
            "/v1/runtimes/validate-plugin",
            headers=_api_headers(),
            json={
                **payload,
                "plugin_path": (
                    "/runtime/capabilities/nodes/plugin-probe-"
                    "44444444-4444-4444-8444-444444444444/plugins/governed-review"
                ),
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["plugin_name"] == "governed-review"
    assert denied.status_code == 403
    assert injected.status_code == 422
    assert wrong_path.status_code == 422
    assert wrong_path.json()["error"]["code"] == "PLUGIN_TARGET_PATH_INVALID"
    assert calls == [
        {
            "resource_name": "fw-sbx-12345678123442349234123456789abc",
            "resource_id": _RESOURCE_ID,
            "validation_id": validation_id,
            "plugin_path": (
                f"/runtime/capabilities/nodes/plugin-probe-{validation_id}/plugins/governed-review"
            ),
        }
    ]


def test_local_plugin_validation_rejects_cross_validation_path_before_docker(settings, monkeypatch):
    touched: list[bool] = []
    monkeypatch.setattr(
        docker_controller_module,
        "inspect_owned_container",
        lambda *_args, **_kwargs: touched.append(True),
    )
    configured = _settings(settings)

    with pytest.raises(DomainError) as raised:
        docker_controller_module.validate_owned_runtime_plugin(
            configured,
            resource_name="fw-sbx-12345678123442349234123456789abc",
            resource_id=_RESOURCE_ID,
            validation_id="33333333-3333-4333-8333-333333333333",
            plugin_path=(
                "/runtime/capabilities/nodes/plugin-probe-"
                "44444444-4444-4444-8444-444444444444/plugins/governed-review"
            ),
        )

    assert raised.value.code == "PLUGIN_TARGET_PATH_INVALID"
    assert touched == []


@pytest.mark.parametrize(
    "operation,role", [("list", "observer"), ("list", "controller"), ("stop", "controller")]
)
def test_temporary_service_routes_authorize_owned_runtime(settings, monkeypatch, operation, role):
    observer = "admin-observer-test-key-with-at-least-32-bytes"
    controller = "admin-controller-test-key-with-at-least-32-bytes"
    headers = {"Authorization": f"Bearer {observer if role == 'observer' else controller}"}
    configured = _settings(settings).model_copy(
        update={
            "admin_runtime_observer_key": observer,
            "admin_runtime_controller_key": controller,
        }
    )
    observation = DockerObservation(
        resource_id=_RESOURCE_ID,
        resource_name="fw-sbx-temporary-service",
        resource_identifier="owned-container",
        state="RUNNING",
        labels={"flowweave.managed": "true", "flowweave.manager-scope": _SCOPE},
    )
    monkeypatch.setattr(DockerSandboxProvider, "inspect", lambda *_: observation)
    commands = []

    def run(_self, command, *, timeout):
        commands.append(command)
        return "[]" if operation == "list" else '{"stopped":true}'

    monkeypatch.setattr(DockerSandboxProvider, "_run", run)
    payload = {
        "manager_scope": _SCOPE,
        "resource_name": observation.resource_name,
        "resource_id": _RESOURCE_ID,
    }
    if operation == "stop":
        payload.update(pid=91, started_ticks="42", process_group_id=91)
    client = TestClient(create_app(configured))
    response = client.post("/v1/runtimes/services/" + operation, headers=headers, json=payload)
    assert response.status_code == 200
    assert response.json() == ({"services": []} if operation == "list" else {"stopped": True})
    assert commands[0][:4] == ["docker", "exec", "owned-container", "/runtime/.venv/bin/python"]
    payload["resource_id"] = _OWNER_ID
    response = client.post("/v1/runtimes/services/" + operation, headers=headers, json=payload)
    assert response.status_code == 409
    assert len(commands) == 1
    assert client.post("/v1/runtimes/services/" + operation, json=payload).status_code == 401


@pytest.mark.parametrize(
    "operation,role",
    [
        ("list", "api"),
        ("list", "worker"),
        ("stop", "api"),
        ("stop", "worker"),
        ("stop", "observer"),
    ],
)
def test_temporary_services_deny_non_admin_control_roles(settings, monkeypatch, operation, role):
    observer = "admin-observer-test-key-with-at-least-32-bytes"
    configured = _settings(settings).model_copy(update={"admin_runtime_observer_key": observer})
    keys = {"api": _API_KEY, "worker": _WORKER_KEY, "observer": observer}
    touched = []
    monkeypatch.setattr(DockerSandboxProvider, "inspect", lambda *_: touched.append(True))
    response = TestClient(create_app(configured)).post(
        "/v1/runtimes/services/" + operation,
        headers={"Authorization": "Bearer " + keys[role]},
        json={
            "manager_scope": _SCOPE,
            "resource_name": "fw-sbx-temporary-service",
            "resource_id": _RESOURCE_ID,
        },
    )
    assert response.status_code == 403
    assert touched == []

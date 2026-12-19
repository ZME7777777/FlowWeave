"""Provider HTTP authorization without Docker, database or real credentials."""

from fastapi.testclient import TestClient

from flowweave.bootstrap.runtime_provider import create_app
from flowweave.bootstrap.settings import Settings

API_KEY = "test-api-principal-" + "a" * 32
WORKER_KEY = "test-worker-principal-" + "b" * 32


def client():
    return TestClient(
        create_app(
            Settings(
                _env_file=None,
                docker_controller_api_key=API_KEY,
                docker_controller_worker_api_key=WORKER_KEY,
                sandbox_manager_scope="response-route-test",
            )
        )
    )


def test_api_principal_cannot_access_collector_operations():
    with_client = client()
    for path in ("collect", "ack"):
        result = with_client.post(
            "/v1/response-collector/" + path,
            json={},
            headers={"Authorization": "Bearer " + API_KEY},
        )
        assert result.status_code == 403


def test_worker_ack_validates_scope_before_touching_storage():
    result = client().post(
        "/v1/response-collector/ack",
        json={"manager_scope": "other-scope", "app_id": "cli_test", "sequences": [1]},
        headers={"Authorization": "Bearer " + WORKER_KEY},
    )
    assert result.status_code == 403
    assert result.json()["error"]["code"] == "CONTROLLER_SCOPE_MISMATCH"


def test_worker_ack_rejects_boolean_sequence_before_touching_storage():
    result = client().post(
        "/v1/response-collector/ack",
        json={"manager_scope": "response-route-test", "app_id": "cli_test", "sequences": [True]},
        headers={"Authorization": "Bearer " + WORKER_KEY},
    )
    assert result.status_code == 422


def test_collector_resource_accepts_frozen_identity_without_startup_secret():
    from datetime import UTC, datetime
    from uuid import uuid4

    import pytest
    from pydantic import ValidationError

    from flowweave.bootstrap.runtime_provider import ResponseCollectorResourceWrite, _resource
    from flowweave.modules.sandboxes.infrastructure.docker import backend_name

    owner, identifier = uuid4(), uuid4()
    values = dict(
        manager_scope="response-route-test",
        id=identifier,
        owner_id=owner,
        kind="AGENT_RUNTIME",
        owner_type="AGENT_WORKSPACE",
        backend_resource_name=backend_name(
            str(identifier), owner_type="AGENT_WORKSPACE", owner_id=str(owner)
        ),
        image_reference="sha256:" + "a" * 64,
        created_at=datetime.now(UTC),
        spec=dict(
            port=8000,
            agent_workspace_id=owner,
            agent_user_id=uuid4(),
            runtime_allocation_id=uuid4(),
            runtime_allocation_relative=".agent-workspaces/response-spaces",
            runtime_secret_reference_id=uuid4(),
            environment_id=uuid4(),
            environment_version_id=uuid4(),
            environment_version_no=1,
        ),
    )
    payload = ResponseCollectorResourceWrite(**values)
    resource = _resource(payload)
    assert resource.owner_id == str(owner)
    assert resource.agent_workspace_allocation_id == str(payload.spec.runtime_allocation_id)
    assert resource.spec_json["environment_version_id"] == str(payload.spec.environment_version_id)
    with pytest.raises(ValidationError):
        ResponseCollectorResourceWrite(**values, runtime_secret_key="must-not-be-sent")
    with pytest.raises(ValidationError):
        ResponseCollectorResourceWrite(**{**values, "owner_id": uuid4()})


def test_worker_ack_reaches_durable_operation_with_validated_arguments(monkeypatch):
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure import provider_collector

    acknowledge = Mock(return_value={"acknowledged": True})
    monkeypatch.setattr(provider_collector, "acknowledge_events", acknowledge)
    result = client().post(
        "/v1/response-collector/ack",
        json={"manager_scope": "response-route-test", "app_id": "cli_test", "sequences": [4, 9]},
        headers={"Authorization": "Bearer " + WORKER_KEY},
    )
    assert result.status_code == 200
    assert result.json() == {"acknowledged": True}
    acknowledge.assert_called_once()
    assert acknowledge.call_args.kwargs == {"app_id": "cli_test", "sequences": [4, 9]}
    assert acknowledge.call_args.args[0].settings.docker_controller_mode == "local"

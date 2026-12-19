"""Provider admission must accept only governed shared Runtime roots."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from flowweave.bootstrap.runtime_provider import RuntimeProviderSpec


@pytest.mark.parametrize("scope", ["platform-default", "response-spaces"])
def test_governed_shared_allocation_is_accepted(scope):
    value = RuntimeProviderSpec(
        port=8000,
        agent_workspace_id=uuid4(),
        agent_user_id=uuid4(),
        runtime_allocation_id=uuid4(),
        runtime_secret_reference_id=uuid4(),
        runtime_allocation_relative=f".agent-workspaces/{scope}",
    )
    assert value.runtime_allocation_relative == f".agent-workspaces/{scope}"


@pytest.mark.parametrize(
    "path",
    [
        ".agent-workspaces/response-spaces/other",
        ".agent-workspaces/../other",
        ".agent-workspaces/arbitrary",
        "/tmp/response-spaces",
    ],
)
def test_arbitrary_shared_allocation_is_rejected(path):
    with pytest.raises(ValidationError):
        RuntimeProviderSpec(
            port=8000,
            agent_workspace_id=uuid4(),
            agent_user_id=uuid4(),
            runtime_allocation_id=uuid4(),
            runtime_secret_reference_id=uuid4(),
            runtime_allocation_relative=path,
        )


def test_response_workspace_accepts_complete_published_environment_identity():
    from types import SimpleNamespace

    from flowweave.modules.sandboxes.infrastructure.docker import DockerSandboxProvider

    workspace_id, environment_id, version_id = uuid4(), uuid4(), uuid4()
    value = RuntimeProviderSpec(
        port=8000,
        agent_workspace_id=workspace_id,
        agent_user_id=uuid4(),
        runtime_allocation_id=uuid4(),
        runtime_secret_reference_id=uuid4(),
        runtime_allocation_relative=".agent-workspaces/response-spaces",
        environment_id=environment_id,
        environment_version_id=version_id,
        environment_version_no=1,
    )
    spec = value.model_dump(mode="json")
    resource = SimpleNamespace(
        owner_type="AGENT_WORKSPACE", owner_id=str(workspace_id), spec_json=spec
    )
    assert DockerSandboxProvider._runtime_home_identity(resource) == str(environment_id)


@pytest.mark.parametrize("scope,complete", [("platform-default", True), ("response-spaces", False)])
def test_other_or_partial_workspace_environment_binding_is_rejected(scope, complete):
    with pytest.raises(ValidationError):
        RuntimeProviderSpec(
            port=8000,
            agent_workspace_id=uuid4(),
            agent_user_id=uuid4(),
            runtime_allocation_id=uuid4(),
            runtime_secret_reference_id=uuid4(),
            runtime_allocation_relative=f".agent-workspaces/{scope}",
            environment_id=uuid4(),
            environment_version_id=uuid4() if complete else None,
            environment_version_no=1 if complete else None,
        )

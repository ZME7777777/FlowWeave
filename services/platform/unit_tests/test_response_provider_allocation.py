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

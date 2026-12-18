"""Exercise actual mount admission against an isolated persistent allocation."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from flowweave.bootstrap.settings import Settings
from flowweave.modules.sandboxes.infrastructure.docker import DockerSandboxProvider
from flowweave.shared.errors import DomainError


def test_response_runtime_mounts_keep_private_state_and_user_project(tmp_path: Path):
    owner, user, allocation = str(uuid4()), str(uuid4()), str(uuid4())
    root = tmp_path / ".agent-workspaces/response-spaces"
    root.mkdir(parents=True, mode=0o700)
    root.chmod(0o700)
    marker = root / ".flowweave-allocation"
    marker.write_text(allocation)
    marker.chmod(0o400)
    for name in (
        "workspace/project",
        "state/conversations",
        "state/bash-events",
        "state/persistence",
        "state/persistence/memory",
        "state/disabled-project-memory",
        "capabilities",
        f"workspace/project/users/{user}",
    ):
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
    provider = DockerSandboxProvider(
        Settings(
            runtime_host_workspace_root=tmp_path,
            flow_run_runtime_validation_root=tmp_path,
        )
    )
    resource = SimpleNamespace(
        owner_type="AGENT_WORKSPACE",
        owner_id=owner,
        spec_json={
            "runtime_allocation_relative": ".agent-workspaces/response-spaces",
            "agent_workspace_id": owner,
            "agent_user_id": user,
            "runtime_allocation_id": allocation,
            "project_record_id": owner,
        },
    )
    mounts = provider._flow_run_runtime_mounts(resource)
    assert any(str(root / "state/conversations") in item for item in mounts)
    assert any(str(root / "workspace/project") in item for item in mounts)
    assert any("disabled-project-memory" in item and "readonly" in item for item in mounts)
    resource.spec_json["runtime_allocation_relative"] = ".agent-workspaces/response-spaces/other"
    with pytest.raises(DomainError) as exc:
        provider._flow_run_runtime_mounts(resource)
    assert exc.value.code == "SANDBOX_WORKSPACE_INVALID"

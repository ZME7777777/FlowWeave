"""Resolve the active response Runtime from the durable ownership ledger."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentWorkspace,
    AgentWorkspaceRuntime,
)
from flowweave.modules.response_spaces.infrastructure.collector_target import (
    validate_collector_resource,
)
from flowweave.modules.sandboxes.infrastructure.models import ManagedSandbox


def collector_resource_payload(db: Session, *, environment_version_id: str) -> dict | None:
    """Never choose a historical generation or fetch its startup secret."""
    resource = db.scalar(
        select(ManagedSandbox)
        .join(AgentWorkspace, AgentWorkspace.id == ManagedSandbox.owner_id)
        .join(AgentWorkspaceRuntime, AgentWorkspaceRuntime.workspace_id == AgentWorkspace.id)
        .where(
            AgentWorkspace.scope_key == "response-spaces",
            AgentWorkspace.desired_state == "RUNNING",
            AgentWorkspaceRuntime.status == "ACTIVE",
            ManagedSandbox.kind == "AGENT_RUNTIME",
            ManagedSandbox.owner_type == "AGENT_WORKSPACE",
            ManagedSandbox.generation == AgentWorkspaceRuntime.active_generation,
            ManagedSandbox.desired_state == "RUNNING",
            ManagedSandbox.observed_state == "RUNNING",
            ManagedSandbox.backend_resource_id != "",
        )
    )
    if resource is None:
        return None
    validate_collector_resource(resource, environment_version_id=environment_version_id)
    return {
        "id": resource.id,
        "kind": resource.kind,
        "owner_type": resource.owner_type,
        "owner_id": resource.owner_id,
        "backend_resource_name": resource.backend_resource_name,
        "image_reference": resource.image_reference,
        "spec": dict(resource.spec_json),
        "created_at": resource.created_at.isoformat(),
    }

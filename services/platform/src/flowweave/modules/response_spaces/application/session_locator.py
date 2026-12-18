"""Resolve a native Binding from its owned response-space business record."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentWorkDirectory,
    AgentWorkDirectoryVersion,
    AgentWorkspace,
)
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseIssue,
    ResponseTriageSession,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def locate(db: Session, space_id: str, binding_id: str) -> dict:
    read_space(db, space_id)
    owner = current_user_id()
    issue = db.scalar(
        select(ResponseIssue).where(
            ResponseIssue.owner_user_id == owner,
            ResponseIssue.space_id == space_id,
            ResponseIssue.primary_binding_id == binding_id,
        )
    )
    triage = (
        None
        if issue
        else db.scalar(
            select(ResponseTriageSession).where(
                ResponseTriageSession.owner_user_id == owner,
                ResponseTriageSession.space_id == space_id,
                ResponseTriageSession.binding_id == binding_id,
            )
        )
    )
    if issue is None and triage is None:
        raise DomainError("RESPONSE_SESSION_NOT_FOUND", "该会话不属于当前响应空间", 404)
    binding = db.scalar(
        select(AgentConversationBinding).where(
            AgentConversationBinding.owner_user_id == owner,
            AgentConversationBinding.id == binding_id,
        )
    )
    workspace = db.get(AgentWorkspace, binding.workspace_id) if binding else None
    version = (
        db.get(AgentWorkDirectoryVersion, binding.work_directory_version_id) if binding else None
    )
    if workspace is None or workspace.scope_key != "response-spaces" or version is None:
        raise DomainError("RESPONSE_SESSION_NOT_READY", "响应会话绑定尚未就绪", 409)
    directory = db.get(AgentWorkDirectory, version.work_directory_id)
    if (
        directory is None
        or directory.owner_user_id != owner
        or directory.workspace_id != workspace.id
    ):
        raise DomainError("RESPONSE_SESSION_NOT_FOUND", "响应会话目录范围无效", 404)
    return {
        "space_id": space_id,
        "binding_id": binding_id,
        "workspace_id": workspace.id,
        "work_directory_id": version.work_directory_id,
        "role": "handler" if issue else "triage",
    }

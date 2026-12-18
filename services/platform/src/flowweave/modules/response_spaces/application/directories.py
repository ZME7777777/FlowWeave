"""Server-derived response working directories in the dedicated shared Runtime."""

import stat
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_workspaces.application import service, work_directories
from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentWorkDirectory,
    AgentWorkDirectoryVersion,
)
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def ensure_directory(db: Session, space_id: str, record_id: str, *, kind: str) -> dict:
    """No caller-provided paths; existing directories never imply authorization."""
    read_space(db, space_id, lock=True)
    try:
        if str(UUID(space_id)) != space_id or str(UUID(record_id)) != record_id:
            raise ValueError()
    except ValueError:
        raise DomainError("RESPONSE_DIRECTORY_ID_INVALID", "工作目录记录标识无效", 422) from None
    if kind not in {"issues", "triage"}:
        raise DomainError("RESPONSE_DIRECTORY_KIND_INVALID", "工作目录类型无效", 422)
    workspace = service.ensure_response_agent_workspace(db)
    relative = f"response-spaces/{space_id}/{kind}/{record_id}"
    root = work_directories._project_root(db, workspace.id)
    target = root
    for part in relative.split("/"):
        target = target / part
        try:
            target.mkdir(mode=0o700, exist_ok=True)
            info = target.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise ValueError()
            if not target.resolve(strict=True).is_relative_to(root):
                raise ValueError()
        except (OSError, ValueError):
            raise DomainError("RESPONSE_DIRECTORY_UNSAFE", "响应工作目录不可用", 409) from None
    existing = db.scalar(
        select(AgentWorkDirectory)
        .join(
            AgentWorkDirectoryVersion,
            AgentWorkDirectoryVersion.work_directory_id == AgentWorkDirectory.id,
        )
        .where(
            AgentWorkDirectory.owner_user_id == current_user_id(),
            AgentWorkDirectory.workspace_id == workspace.id,
            AgentWorkDirectoryVersion.version == AgentWorkDirectory.current_version,
            AgentWorkDirectoryVersion.working_path == relative,
        )
    )
    if existing:
        if existing.archived_at:
            raise DomainError("RESPONSE_DIRECTORY_ARCHIVED", "问题工作区已归档", 409)
        return {"workspace_id": workspace.id, "work_directory_id": existing.id}
    created = work_directories.create_work_directory(
        db, workspace.id, f"{kind}-{record_id}", (relative,)
    )
    return {"workspace_id": workspace.id, "work_directory_id": created["id"]}

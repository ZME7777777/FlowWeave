"""User-directory Git identity; the Runtime configuration is the fact source."""

from __future__ import annotations

import logging
import os
import stat
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_workspaces.application.git_credential_scope import GitCredentialScope
from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentWorkspace,
    AgentWorkspaceGitCredentialBinding,
)
from flowweave.modules.credentials.application.service import resolve_credentials_for_agent
from flowweave.modules.users.application.git_identity import profile_identity
from flowweave.modules.users.application.security import (
    current_user_id,
    user_runtime_project_root,
)
from flowweave.runtime.base import RuntimeHandle
from flowweave.runtime.dependencies import get_runtime
from flowweave.shared.errors import DomainError

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class GitCredentialBindingWrite:
    repository_url: str
    credential_id: str
    token_username: str = "git"


def _workspace(db: Session, workspace_id: str) -> AgentWorkspace:
    workspace = db.get(AgentWorkspace, workspace_id)
    if workspace is None:
        raise DomainError("AGENT_WORKSPACE_NOT_FOUND", "Agent 工作区不存在", 404)
    return workspace


def _normalized_repository_url(value: str) -> str:
    scope = GitCredentialScope.parse(value)
    default_port = 443 if scope.scheme == "https" else 80
    authority = scope.host if scope.port == default_port else f"{scope.host}:{scope.port}"
    return f"{scope.scheme}://{authority}/{scope.path}"


def list_git_credentials(db: Session, workspace_id: str) -> list[dict[str, str]]:
    _workspace(db, workspace_id)
    return [
        {
            "id": item.id,
            "repository_url": item.repository_url,
            "credential_id": item.credential_id,
            "token_username": item.token_username,
        }
        for item in db.scalars(
            select(AgentWorkspaceGitCredentialBinding)
            .where(AgentWorkspaceGitCredentialBinding.workspace_id == workspace_id)
            .order_by(AgentWorkspaceGitCredentialBinding.repository_url)
        )
    ]


def replace_git_credentials(
    db: Session, workspace_id: str, bindings: Iterable[GitCredentialBindingWrite]
) -> list[dict[str, str]]:
    _workspace(db, workspace_id)
    normalized: list[GitCredentialBindingWrite] = []
    urls: set[str] = set()
    for item in bindings:
        url = _normalized_repository_url(item.repository_url)
        username = item.token_username.strip()
        if not username or any(char.isspace() or char in username for char in ":@/\\"):
            raise DomainError("AGENT_GIT_CREDENTIAL_USERNAME_INVALID", "Git 用户名无效", 422)
        if url in urls:
            raise DomainError("AGENT_GIT_CREDENTIAL_DUPLICATE", "同一 Git 地址只能绑定一次", 422)
        urls.add(url)
        normalized.append(GitCredentialBindingWrite(url, item.credential_id, username))
    credential_ids = [item.credential_id for item in normalized]
    if credential_ids:
        _values, _instructions, summaries = resolve_credentials_for_agent(db, credential_ids)
        by_id = {str(item["id"]): item for item in summaries}
        invalid = next(
            (
                item.credential_id
                for item in normalized
                if item.credential_id not in by_id
                or by_id[item.credential_id]["auth_type"] not in {"TOKEN", "USERNAME_PASSWORD"}
            ),
            None,
        )
        if invalid is not None:
            raise DomainError("AGENT_GIT_CREDENTIAL_INVALID", "请选择 Token 或用户名密码认证", 422)
    existing = db.scalars(
        select(AgentWorkspaceGitCredentialBinding)
        .where(AgentWorkspaceGitCredentialBinding.workspace_id == workspace_id)
        .with_for_update()
    ).all()
    for item in existing:
        db.delete(item)
    db.flush()
    for item in normalized:
        db.add(
            AgentWorkspaceGitCredentialBinding(
                workspace_id=workspace_id,
                repository_url=item.repository_url,
                credential_id=item.credential_id,
                token_username=item.token_username,
            )
        )
    db.flush()
    current = list_git_credentials(db, workspace_id)
    synchronize_git_credentials(db, workspace_id, _workspace_handle(db, workspace_id))
    return current


def synchronize_git_credentials(db: Session, workspace_id: str, handle: RuntimeHandle) -> None:
    bindings = list_git_credentials(db, workspace_id)
    values, _instructions, summaries = resolve_credentials_for_agent(
        db, [item["credential_id"] for item in bindings]
    )
    by_id = {str(item["id"]): item for item in summaries}
    entries: list[str] = []
    for binding in bindings:
        credential = by_id.get(binding["credential_id"])
        if credential is None:
            continue
        environment = credential["environment_names"]
        password_name = environment.get("token") or environment.get("password")
        username_name = environment.get("username")
        password = values.get(password_name) if isinstance(password_name, str) else None
        username = (
            values.get(username_name)
            if isinstance(username_name, str) and username_name
            else binding["token_username"]
        )
        if (
            not password
            or not username
            or any(character in username + password for character in "\r\n\0")
        ):
            continue
        origin = urlsplit(binding["repository_url"])
        userinfo = f"{quote(username, safe='')}:{quote(password, safe='')}"
        entries.append(f"{origin.scheme}://{userinfo}@{origin.netloc}{origin.path}")
    from flowweave.modules.agent_workspaces.application.service import agent_workspace_record_path

    project_root = agent_workspace_record_path(db, workspace_id)
    root = project_root / "users" / current_user_id()
    try:
        metadata = root.lstat()
    except OSError as exc:
        raise DomainError("AGENT_GIT_CREDENTIALS_UNAVAILABLE", "用户工作区不可用", 503) from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise DomainError("AGENT_GIT_CREDENTIALS_UNAVAILABLE", "用户工作区路径不安全", 409)
    credentials = root / ".flowweave-git-credentials"
    _write_managed_file(credentials, "\n".join(entries) + ("\n" if entries else ""))
    # The existing managed includeIf registration loads this secret-free setting.
    get_runtime().workspace_git_identity(handle, credential_file=str(credentials))


def _write_managed_file(path: Path, content: str) -> None:
    if path.is_symlink():
        raise DomainError("AGENT_GIT_CREDENTIALS_UNAVAILABLE", "工作区 Git 认证路径不安全", 409)
    if path.exists():
        metadata = path.stat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise DomainError("AGENT_GIT_CREDENTIALS_UNAVAILABLE", "工作区 Git 认证路径不安全", 409)
    descriptor, temporary = tempfile.mkstemp(prefix=".flowweave-git-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w") as output:
            output.write(content)
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        Path(temporary).unlink(missing_ok=True)


def apply_profile_identity(db: Session, workspace_id: str, handle: RuntimeHandle) -> None:
    """Best-effort profile synchronization for ordinary Agent work."""

    profile = profile_identity(db)
    if profile is None:
        return
    from flowweave.modules.agent_workspaces.application.workspace import ensure_user_project_root

    ensure_user_project_root(db, workspace_id)
    try:
        get_runtime().workspace_git_identity(handle, profile=profile)
    except DomainError as exc:
        if exc.code != "AGENT_GIT_CONFIG_UNAVAILABLE":
            raise
        _logger.warning(
            "agent_workspace_git_profile_sync_unavailable workspace=%s runtime=%s",
            workspace_id,
            handle.runtime_resource_name,
        )


def _workspace_handle(db: Session, workspace_id: str) -> RuntimeHandle:
    # These modules also depend on the session service; resolve them only at
    # the authorized application boundary rather than creating an import cycle.
    from flowweave.modules.agent_sessions.application.conversations import terminal_resource_details
    from flowweave.modules.agent_workspaces.application.workspace import ensure_user_project_root

    ensure_user_project_root(db, workspace_id)
    resource_name, resource_id = terminal_resource_details(db, workspace_id)
    return RuntimeHandle(
        job_id=f"env-exec:{resource_name}",
        conversation_id="",
        runtime_resource_id=resource_id,
        runtime_resource_name=resource_name,
        workspace_root=user_runtime_project_root(workspace_id),
    )


def git_identity(db: Session, workspace_id: str) -> dict[str, str | bool]:
    """Read the effective identity without changing user-directory configuration."""

    return get_runtime().workspace_git_identity(_workspace_handle(db, workspace_id))


def synchronize_profile_identity(db: Session, workspace_id: str) -> dict[str, str | bool]:
    """Synchronize the current user's profile only when the directory lacks one."""

    handle = _workspace_handle(db, workspace_id)
    current = get_runtime().workspace_git_identity(handle)
    if current.get("configured"):
        return current
    profile = profile_identity(db)
    if profile is None:
        raise DomainError("AGENT_GIT_PROFILE_UNAVAILABLE", "当前用户未配置有效的姓名和邮箱", 409)
    return get_runtime().workspace_git_identity(handle, profile=profile)

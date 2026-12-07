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
from flowweave.modules.users.application.git_identity import profile_identity
from flowweave.modules.users.application.security import (
    current_user_id,
    user_runtime_project_root,
)
from flowweave.runtime.base import RuntimeHandle
from flowweave.runtime.dependencies import get_runtime
from flowweave.shared.credentials_crypto import decrypt_secret, encrypt_secret
from flowweave.shared.errors import DomainError

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class GitCredentialBindingWrite:
    repository_url: str
    token: str


def _workspace(db: Session, workspace_id: str) -> AgentWorkspace:
    workspace = db.get(AgentWorkspace, workspace_id)
    if workspace is None:
        raise DomainError("AGENT_WORKSPACE_NOT_FOUND", "Agent 工作区不存在", 404)
    return workspace


def _normalized_repository_url(value: str) -> str:
    try:
        scope = GitCredentialScope.parse(value.strip())
    except ValueError as exc:
        raise DomainError(
            "AGENT_GIT_URL_INVALID",
            "Git 服务器地址无效，请填写形如 http://gitlab.example.com 的地址",
            422,
        ) from exc
    default_port = 443 if scope.scheme == "https" else 80
    authority = scope.host if scope.port == default_port else f"{scope.host}:{scope.port}"
    return f"{scope.scheme}://{authority}/{scope.path}"


def list_git_credentials(db: Session, workspace_id: str) -> list[dict[str, str | bool]]:
    _workspace(db, workspace_id)
    return [
        {
            "id": item.id,
            "repository_url": item.repository_url,
            "has_token": True,
        }
        for item in db.scalars(
            select(AgentWorkspaceGitCredentialBinding)
            .where(AgentWorkspaceGitCredentialBinding.workspace_id == workspace_id)
            .order_by(AgentWorkspaceGitCredentialBinding.repository_url)
        )
    ]


def replace_git_credentials(
    db: Session, workspace_id: str, bindings: Iterable[GitCredentialBindingWrite]
) -> list[dict[str, str | bool]]:
    _workspace(db, workspace_id)
    stored_tokens = {
        item.repository_url: item.encrypted_token
        for item in db.scalars(
            select(AgentWorkspaceGitCredentialBinding).where(
                AgentWorkspaceGitCredentialBinding.workspace_id == workspace_id
            )
        )
    }
    normalized: list[GitCredentialBindingWrite] = []
    urls: set[str] = set()
    for item in bindings:
        url = _normalized_repository_url(item.repository_url)
        token = item.token.strip()
        # An empty token keeps the already stored secret for the same server.
        if not token and url not in stored_tokens:
            raise DomainError("AGENT_GIT_TOKEN_INVALID", "Git Token 无效", 422)
        if any(character in token for character in "\r\n\0"):
            raise DomainError("AGENT_GIT_TOKEN_INVALID", "Git Token 无效", 422)
        if url in urls:
            raise DomainError("AGENT_GIT_CREDENTIAL_DUPLICATE", "同一 Git 地址只能绑定一次", 422)
        urls.add(url)
        normalized.append(GitCredentialBindingWrite(url, token))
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
                encrypted_token=encrypt_secret(item.token)
                if item.token
                else stored_tokens[item.repository_url],
            )
        )
    db.flush()
    current = list_git_credentials(db, workspace_id)
    apply_git_credentials(db, workspace_id, _workspace_handle(db, workspace_id))
    return current


def synchronize_git_credentials(db: Session, workspace_id: str, handle: RuntimeHandle) -> None:
    bindings = list_git_credentials(db, workspace_id)
    entries: list[str] = []
    for binding in bindings:
        record = db.get(AgentWorkspaceGitCredentialBinding, binding["id"])
        if record is None:
            continue
        password = decrypt_secret(record.encrypted_token)
        username = "git"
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
    get_runtime().workspace_git_identity(
        handle, credential_file=f"{handle.workspace_root}/.flowweave-git-credentials"
    )


def apply_git_credentials(db: Session, workspace_id: str, handle: RuntimeHandle) -> None:
    """Best-effort Git credential projection; never block a conversation bootstrap."""

    try:
        synchronize_git_credentials(db, workspace_id, handle)
    except DomainError as exc:
        _logger.warning(
            "agent_workspace_git_credential_sync_unavailable workspace=%s runtime=%s code=%s",
            workspace_id,
            handle.runtime_resource_name,
            exc.code,
        )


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

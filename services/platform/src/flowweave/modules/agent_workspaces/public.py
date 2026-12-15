"""Stable public facade for the independent Agent Workspace."""

from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions import public as agent_sessions
from flowweave.modules.agent_workspaces.application.service import (
    agent_workspace_owner_is_active,
    agent_workspace_record_path,
    ensure_default_agent_workspace,
    ensure_personal_assistant_agent_workspace,
    mark_agent_workspace_runtime_lost,
    process_agent_workspace_runtime,
    recover_default_agent_workspace_runtime_task,
    request_agent_workspace_runtime_replacement,
    resolve_agent_workspace_runtime_secret,
    runtime_allocation_for_agent_workspace,
)
from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentWorkDirectory,
    AgentWorkDirectoryPath,
    AgentWorkDirectoryVersion,
    AgentWorkspace,
    AgentWorkspaceCapability,
    AgentWorkspaceRuntime,
    AgentWorkspaceSessionConfiguration,
)
from flowweave.runtime.base import RuntimeHandle

process_agent_conversation_title = agent_sessions.process_agent_conversation_title
finalize_agent_conversation_title_failure = agent_sessions.finalize_agent_conversation_title_failure


def conversation_work_directory_context(
    db: Session, workspace_id: str, work_directory_id: str | None
) -> tuple[str | None, str]:
    """Resolve a new conversation's Workspace-owned directory selection."""

    # Import lazily: the Workspace file service consumes the shared session
    # facade, while the shared session core calls this host adapter.
    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.conversation_context(db, workspace_id, work_directory_id)


def frozen_conversation_work_directory_context(
    db: Session, workspace_id: str, version_id: str
) -> str:
    """Revalidate a Workspace directory version frozen on a session locator."""

    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.frozen_conversation_context(db, workspace_id, version_id)


def create_case_work_directory(
    db: Session, workspace_id: str, case_id: str, display_name: str
) -> dict[str, Any]:
    """Create one Case-specific directory below the current user's project root."""

    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.create_case_work_directory(db, workspace_id, case_id, display_name)


def write_case_files(
    db: Session,
    workspace_id: str,
    work_directory_id: str,
    **kwargs: Any,
) -> None:
    from flowweave.modules.agent_workspaces.application import work_directories

    work_directories.write_case_files(db, workspace_id, work_directory_id, **kwargs)


def delete_case_work_directory(
    db: Session, workspace_id: str, case_id: str, work_directory_id: str
) -> None:
    """Delete a Case-specific directory after its binding graph is gone."""

    from flowweave.modules.agent_workspaces.application import work_directories

    work_directories.delete_case_work_directory(db, workspace_id, case_id, work_directory_id)


def list_flow_run_work_directories(
    db: Session, flow_run_id: str, node_attempt_id: str
) -> dict[str, Any]:
    """List logical work directories owned by one FlowRun node Attempt."""

    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.list_flow_run_work_directories(db, flow_run_id, node_attempt_id)


def create_flow_run_work_directory(
    db: Session,
    flow_run_id: str,
    node_attempt_id: str,
    display_name: str,
    selected_paths: tuple[str, ...],
) -> dict[str, Any]:
    """Create a logical work directory for one FlowRun node Attempt."""

    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.create_flow_run_work_directory(
        db, flow_run_id, node_attempt_id, display_name, selected_paths
    )


def get_flow_run_work_directory(
    db: Session, flow_run_id: str, node_attempt_id: str, work_directory_id: str
) -> dict[str, Any]:
    """Return one logical work directory owned by the current node Attempt."""

    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.get_flow_run_work_directory(
        db, flow_run_id, node_attempt_id, work_directory_id
    )


def delete_flow_run_work_directory(
    db: Session, flow_run_id: str, node_attempt_id: str, work_directory_id: str
) -> None:
    """Delete one unreferenced logical directory owned by a node Attempt."""

    from flowweave.modules.agent_workspaces.application import work_directories

    work_directories.delete_flow_run_work_directory(
        db, flow_run_id, node_attempt_id, work_directory_id
    )


def flow_run_conversation_work_directory_context(
    db: Session,
    flow_run_id: str,
    node_attempt_id: str,
    work_directory_id: str | None,
) -> tuple[str | None, str]:
    """Freeze a node Attempt-owned directory selection for a new session."""

    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.flow_run_conversation_context(
        db, flow_run_id, node_attempt_id, work_directory_id
    )


def delete_session_attachment_files(db: Session, workspace_id: str, binding_id: str) -> None:
    """Remove only attachment files owned by one shared session locator."""

    from flowweave.modules.agent_workspaces.application import workspace

    workspace.delete_bound_attachment_files(db, workspace_id, binding_id)


def ensure_private_upload_directory_ignored(
    project_root: Path, runtime_root: str, working_directory: str
) -> None:
    """Exclude the platform-owned attachment directory from an enclosing Git repo."""

    from flowweave.modules.agent_workspaces.application import workspace

    workspace.ensure_private_upload_directory_ignored(
        project_root, runtime_root, working_directory
    )


def validate_message_workspace_references(
    db: Session,
    workspace_id: str,
    references: tuple[dict[str, str], ...],
    *,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
    allow_provisioning: bool = False,
) -> tuple[dict[str, str], ...]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.validate_message_workspace_references(
        db,
        workspace_id,
        references,
        work_directory_id=work_directory_id,
        binding_id=binding_id,
        allow_provisioning=allow_provisioning,
    )


def validate_uploaded_workspace_file_target(
    db: Session,
    workspace_id: str,
    parent_path: str | None,
    filename: str,
    *,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
) -> str:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.validate_uploaded_file_target(
        db,
        workspace_id,
        parent_path,
        filename,
        work_directory_id=work_directory_id,
        binding_id=binding_id,
    )


def write_uploaded_workspace_file(
    db: Session,
    workspace_id: str,
    parent_path: str,
    filename: str,
    content: bytes,
    *,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
) -> str:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.write_uploaded_file(
        db,
        workspace_id,
        parent_path,
        filename,
        content,
        work_directory_id=work_directory_id,
        binding_id=binding_id,
    )


def validate_flow_run_workspace_references(
    db: Session,
    flow_run_id: str,
    node_attempt_id: str,
    references: tuple[dict[str, str], ...],
    *,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
) -> tuple[dict[str, str], ...]:
    from flowweave.modules.agent_sessions.application import flow_node_workspace

    return flow_node_workspace.validate_message_workspace_references(
        db,
        flow_run_id=flow_run_id,
        attempt_id=node_attempt_id,
        references=references,
        work_directory_id=work_directory_id,
        binding_id=binding_id,
    )


def git_repositories(
    project_root: Path, runtime_root: str, file_roots: tuple[str, ...]
) -> list[tuple[Path, str]]:
    """Discover only repositories intersecting an already-authorized file scope."""

    from flowweave.modules.agent_workspaces.application import workspace

    return workspace._scope_repositories(project_root, runtime_root, file_roots)


def git_repository_details(repository: Path, runtime_path: str) -> dict[str, str]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.repository_details(repository, runtime_path)


def git_branches(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.git_branches(project_root, runtime_root, file_roots, repository_path)


def runtime_git_history(
    handle: RuntimeHandle,
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.runtime_git_history(
        handle, project_root, runtime_root, file_roots, repository_path
    )


def runtime_git_sync(
    handle: RuntimeHandle,
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.runtime_git_sync(
        handle, project_root, runtime_root, file_roots, repository_path
    )


def runtime_git_switch(
    handle: RuntimeHandle,
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
    ref: str,
    expected_head: str,
    expected_ref: str,
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.runtime_git_switch(
        handle,
        project_root,
        runtime_root,
        file_roots,
        repository_path,
        ref,
        expected_head,
        expected_ref,
    )


def git_sync(
    project_root: Path, runtime_root: str, file_roots: tuple[str, ...], repository_path: str
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.git_sync(project_root, runtime_root, file_roots, repository_path)


def git_log(
    project_root: Path, runtime_root: str, file_roots: tuple[str, ...], repository_path: str
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.git_log(project_root, runtime_root, file_roots, repository_path)


def git_commit(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
    commit: str,
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.git_commit(project_root, runtime_root, file_roots, repository_path, commit)


def git_file_diff(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
    commit: str,
    path: str,
    cursor: str | None = None,
    page_size: int = 256 * 1024,
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.git_file_diff(
        project_root, runtime_root, file_roots, repository_path, commit, path, cursor, page_size
    )


def git_working_changes(
    project_root: Path, runtime_root: str, file_roots: tuple[str, ...], repository_path: str
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.git_working_changes(project_root, runtime_root, file_roots, repository_path)


def git_working_file_diff(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
    kind: str,
    path: str,
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application import workspace

    return workspace.git_working_file_diff(
        project_root, runtime_root, file_roots, repository_path, kind, path
    )


def write_case_material_file(db: Session, workspace_id: str, case_id: str, content: bytes) -> str:
    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.write_case_material_file(db, workspace_id, case_id, content)


def read_case_material_file(db: Session, workspace_id: str, case_id: str, value: str) -> bytes:
    from flowweave.modules.agent_workspaces.application import work_directories

    return work_directories.read_case_material_file(db, workspace_id, case_id, value)


__all__ = (
    "write_case_material_file",
    "read_case_material_file",
    "agent_workspace_owner_is_active",
    "agent_workspace_record_path",
    "AgentWorkDirectory",
    "AgentWorkDirectoryPath",
    "AgentWorkDirectoryVersion",
    "AgentWorkspace",
    "AgentWorkspaceCapability",
    "AgentWorkspaceSessionConfiguration",
    "AgentWorkspaceRuntime",
    "conversation_work_directory_context",
    "create_case_work_directory",
    "create_flow_run_work_directory",
    "delete_flow_run_work_directory",
    "delete_session_attachment_files",
    "ensure_default_agent_workspace",
    "ensure_personal_assistant_agent_workspace",
    "frozen_conversation_work_directory_context",
    "git_commit",
    "git_file_diff",
    "git_log",
    "git_sync",
    "git_branches",
    "runtime_git_history",
    "runtime_git_sync",
    "runtime_git_switch",
    "git_repository_details",
    "git_repositories",
    "git_working_changes",
    "git_working_file_diff",
    "flow_run_conversation_work_directory_context",
    "get_flow_run_work_directory",
    "list_flow_run_work_directories",
    "mark_agent_workspace_runtime_lost",
    "process_agent_workspace_runtime",
    "request_agent_workspace_runtime_replacement",
    "process_agent_conversation_title",
    "finalize_agent_conversation_title_failure",
    "recover_default_agent_workspace_runtime_task",
    "resolve_agent_workspace_runtime_secret",
    "runtime_allocation_for_agent_workspace",
    "validate_flow_run_workspace_references",
    "validate_message_workspace_references",
    "write_case_files",
)

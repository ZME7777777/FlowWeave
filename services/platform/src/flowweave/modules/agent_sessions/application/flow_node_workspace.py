"""Node-Attempt workspace projection for sessions entered from a FlowRun node.

The project root remains shared by a FlowRun. Logical work directories are
owned by one node Attempt and never appear through another node entry.
"""

from __future__ import annotations

import base64
import binascii
import mimetypes
import os
import shutil
import stat
import time
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import flow_node_conversations
from flowweave.modules.agent_sessions.application.draft_attachments import (
    ATTACHMENT_PATH,
    assert_attachment_owner_unbound,
)
from flowweave.modules.agent_sessions.application.flow_node_host import (
    resolve_flow_node_session_host,
)
from flowweave.modules.agent_sessions.application.ide import ssh_remote_descriptor
from flowweave.modules.agent_sessions.public import AgentConversationMessageAttachment
from flowweave.modules.agent_workspaces import public as agent_workspace_host
from flowweave.modules.sandboxes import public as sandboxes
from flowweave.runtime.base import RuntimeHandle
from flowweave.shared.errors import DomainError
from flowweave.shared.models import NodeAttempt
from flowweave.shared.observability import current_metrics

_RUNTIME_PROJECT = PurePosixPath("/runtime/workspace/project")
_MAX_INDEX_ENTRIES = 20_000
_PREVIEW_CHUNK_BYTES = 512 * 1024
# Candidate outputs are copied into the Artifact store as one immutable value.
# This is intentionally independent from paged browser preview.
_MAX_FILE_BYTES = 25 * 1024 * 1024

AgentWorkDirectory = agent_workspace_host.AgentWorkDirectory
AgentWorkDirectoryPath = agent_workspace_host.AgentWorkDirectoryPath
AgentWorkDirectoryVersion = agent_workspace_host.AgentWorkDirectoryVersion


def _authorize_entry(
    db: Session, *, flow_run_id: str, attempt_id: str
) -> tuple[Path, PurePosixPath, Path, PurePosixPath]:
    resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        require_start_permission=False,
    )
    workspace = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
    )
    root = workspace.host_working_directory
    try:
        metadata = root.lstat()
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise DomainError(
            "FLOW_RUN_WORKSPACE_UNAVAILABLE", "FlowRun 工作区当前不可用", 503
        ) from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise DomainError("FLOW_RUN_WORKSPACE_INVALID", "FlowRun 工作区不是普通目录", 409)
    return (
        resolved,
        workspace.runtime_working_directory,
        workspace.host_mount_root,
        workspace.runtime_mount_root,
    )


def _version_paths(db: Session, version_id: str) -> tuple[str, ...]:
    paths = tuple(
        db.scalars(
            select(AgentWorkDirectoryPath.relative_path)
            .where(AgentWorkDirectoryPath.version_id == version_id)
            .order_by(AgentWorkDirectoryPath.position)
        )
    )
    if not paths:
        raise DomainError("AGENT_WORK_DIRECTORY_VERSION_MISSING", "工作目录版本数据不完整", 409)
    return paths


def _binding_working_directory(runtime_root: PurePosixPath, frozen: str | None) -> str:
    """Keep a frozen cwd only when it still belongs to this Attempt."""

    if frozen:
        parsed = PurePosixPath(frozen)
        if (
            parsed.is_absolute()
            and parsed.is_relative_to(runtime_root)
            and parsed.as_posix() == frozen
            and not any(part in {"", ".", ".."} for part in parsed.parts)
        ):
            return frozen
    return runtime_root.as_posix()


def _version_working_directory(runtime_root: PurePosixPath, working_path: str) -> str:
    if working_path == ".":
        return runtime_root.as_posix()
    parsed = PurePosixPath(working_path)
    if (
        parsed.is_absolute()
        or parsed.as_posix() != working_path
        or any(part in {"", ".", ".."} for part in parsed.parts)
    ):
        raise DomainError("AGENT_WORK_DIRECTORY_VERSION_MISSING", "工作目录版本数据不完整", 409)
    return str(runtime_root.joinpath(*parsed.parts))


def _scope(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None,
    work_directory_id: str | None,
    runtime_root: PurePosixPath,
) -> tuple[str, dict[str, Any] | None, tuple[str, ...]]:
    host = resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        require_start_permission=False,
    )
    attempt_root = host.session.working_directory
    if binding_id and work_directory_id:
        raise DomainError("FLOW_RUN_WORKSPACE_SCOPE_AMBIGUOUS", "不能同时指定会话与工作区", 422)
    if binding_id:
        binding = flow_node_conversations.node_conversation_binding(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        )
        if binding.work_directory_version_id is None:
            working_directory = _binding_working_directory(
                runtime_root, binding.working_directory or attempt_root
            )
            return working_directory, None, (working_directory,)
        version = db.get(AgentWorkDirectoryVersion, binding.work_directory_version_id)
        directory = (
            db.get(AgentWorkDirectory, version.work_directory_id) if version is not None else None
        )
        if (
            version is None
            or directory is None
            or directory.flow_run_id != flow_run_id
            or directory.node_attempt_id != attempt_id
        ):
            raise DomainError("AGENT_WORK_DIRECTORY_VERSION_MISSING", "工作目录版本数据不完整", 409)
        paths = _version_paths(db, version.id)
        working_directory = _version_working_directory(runtime_root, version.working_path)
        details = {
            "id": directory.id,
            "display_name": directory.display_name,
            "state": "ACTIVE",
            "current_version": {
                "id": version.id,
                "version": version.version,
                "selected_paths": list(paths),
                "working_directory": working_directory,
            },
        }
        roots = tuple(str(runtime_root / path) for path in paths)
        return working_directory, details, roots
    if work_directory_id:
        directory = agent_workspace_host.get_flow_run_work_directory(
            db, flow_run_id, attempt_id, work_directory_id
        )
        paths = tuple(directory["current_version"]["selected_paths"])
        roots = tuple(str(runtime_root / path) for path in paths)
        return directory["current_version"]["working_directory"], directory, roots
    return str(runtime_root), None, (str(runtime_root),)


def _runtime_path(project_root: Path, runtime_root: PurePosixPath, candidate: Path) -> str:
    relative = candidate.relative_to(project_root)
    return str(runtime_root.joinpath(*relative.parts))


def _validate_scope_roots(
    project_root: Path, runtime_root: PurePosixPath, roots: tuple[str, ...]
) -> None:
    """Revalidate frozen directory paths against the mutable project tree.

    A directory was safe when its immutable version was created, but a later
    filesystem mutation must not turn it into a symlink to another scope.
    """

    for raw_root in roots:
        parsed = PurePosixPath(raw_root)
        if (
            not parsed.is_absolute()
            or not parsed.is_relative_to(runtime_root)
            or parsed.as_posix() != raw_root
            or any(part in {"", ".", ".."} for part in parsed.parts)
        ):
            raise DomainError(
                "FLOW_RUN_WORKSPACE_PATH_INVALID",
                "工作区目录不在 FlowRun 项目范围内",
                409,
            )
        current = project_root
        for part in parsed.relative_to(runtime_root).parts:
            current = current / part
            try:
                metadata = current.lstat()
            except OSError as exc:
                raise DomainError(
                    "FLOW_RUN_WORKSPACE_UNAVAILABLE",
                    "工作区目录当前不可用",
                    409,
                ) from exc
            if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
                raise DomainError(
                    "FLOW_RUN_WORKSPACE_PATH_INVALID",
                    "工作区目录不能经过符号链接且必须是普通目录",
                    409,
                )


def _resolved_scope_roots(
    project_root: Path, runtime_root: PurePosixPath, roots: tuple[str, ...]
) -> tuple[Path, ...]:
    try:
        return tuple(
            project_root.joinpath(*PurePosixPath(root).relative_to(runtime_root).parts).resolve(
                strict=True
            )
            for root in roots
        )
    except (OSError, ValueError) as exc:
        raise DomainError(
            "FLOW_RUN_WORKSPACE_PATH_INVALID",
            "工作区目录当前不可用",
            409,
        ) from exc


def _entries(
    project_root: Path, runtime_root: PurePosixPath, roots: tuple[str, ...]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for raw_root in roots:
        relative = PurePosixPath(raw_root).relative_to(runtime_root)
        host_root = project_root.joinpath(*relative.parts)
        if host_root != project_root:
            items.append({"path": raw_root, "kind": "directory", "size": 0})
        for current, directories, files in os.walk(host_root, followlinks=False):
            current_path = Path(current)
            directories[:] = sorted(
                name
                for name in directories
                if not name.startswith(".") and not (current_path / name).is_symlink()
            )
            for name, kind in (
                *((name, "directory") for name in directories),
                *((name, "file") for name in sorted(files) if not name.startswith(".")),
            ):
                candidate = current_path / name
                try:
                    metadata = candidate.lstat()
                except OSError:
                    continue
                if stat.S_ISLNK(metadata.st_mode):
                    continue
                items.append(
                    {
                        "path": _runtime_path(project_root, runtime_root, candidate),
                        "kind": kind,
                        "size": metadata.st_size if kind == "file" else 0,
                    }
                )
                if len(items) >= _MAX_INDEX_ENTRIES:
                    return items
    return items


def _decode_directory_cursor(cursor: str | None) -> tuple[str, str] | None:
    if cursor is None:
        return None
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode("ascii") + b"===").decode("utf-8")
        kind, name = decoded.split("\0", 1)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise DomainError(
            "FLOW_RUN_WORKSPACE_DIRECTORY_CURSOR_INVALID", "目录分页标识无效", 422
        ) from None
    if kind not in {"directory", "file"} or not name or "/" in name:
        raise DomainError("FLOW_RUN_WORKSPACE_DIRECTORY_CURSOR_INVALID", "目录分页标识无效", 422)
    return kind, name


def _directory_cursor(kind: str, name: str) -> str:
    return base64.urlsafe_b64encode(f"{kind}\0{name}".encode()).decode("ascii").rstrip("=")


def _authorized_directory(
    project_root: Path,
    runtime_root: PurePosixPath,
    roots: tuple[str, ...],
    parent_path: str,
    *,
    include_hidden: bool = False,
) -> Path:
    parsed = PurePosixPath(parent_path)
    if (
        not parsed.is_absolute()
        or not parsed.is_relative_to(runtime_root)
        or parsed.as_posix() != parent_path
        or any(
            part in {"", ".", "..", ".flowweave", ".git", ".openhands"}
            or (part.startswith(".") and not include_hidden)
            for part in parsed.parts
        )
        or not any(
            parent_path == root or parent_path.startswith(root.rstrip("/") + "/") for root in roots
        )
    ):
        raise DomainError("FLOW_RUN_WORKSPACE_PATH_INVALID", "目录不在当前工作区范围内", 422)
    candidate = project_root.joinpath(*parsed.relative_to(runtime_root).parts)
    try:
        metadata = candidate.lstat()
        resolved = candidate.resolve(strict=True)
        authorized_roots = _resolved_scope_roots(project_root, runtime_root, roots)
    except OSError as exc:
        raise DomainError("FLOW_RUN_WORKSPACE_FILE_NOT_FOUND", "目录不存在或不可读取", 404) from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
        or not resolved.is_relative_to(project_root)
        or not any(resolved.is_relative_to(root) for root in authorized_roots)
    ):
        raise DomainError("FLOW_RUN_WORKSPACE_PATH_INVALID", "目录不在当前工作区范围内", 422)
    return resolved


def list_directory(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
    parent_path: str | None = None,
    cursor: str | None = None,
    limit: int = 100,
    include_hidden: bool = False,
) -> dict[str, Any]:
    """Read only one scope-authorized FlowRun directory page."""

    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    working_directory, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    selected_parent = parent_path or working_directory
    parent = _authorized_directory(
        project_root,
        runtime_root,
        roots,
        selected_parent,
        include_hidden=include_hidden,
    )
    after = _decode_directory_cursor(cursor)
    started_at = time.monotonic()
    outcome = "error"
    entries: list[tuple[str, str, os.stat_result]] = []
    try:
        try:
            children = tuple(parent.iterdir())
        except OSError as exc:
            raise DomainError(
                "FLOW_RUN_WORKSPACE_UNAVAILABLE", "FlowRun 工作区当前不可用", 503
            ) from exc
        for child in children:
            if child.name in {".flowweave", ".git", ".openhands"} or (
                child.name.startswith(".") and not include_hidden
            ):
                continue
            try:
                metadata = child.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(metadata.st_mode):
                continue
            if stat.S_ISDIR(metadata.st_mode):
                kind = "directory"
            elif stat.S_ISREG(metadata.st_mode):
                kind = "file"
            else:
                continue
            entries.append((kind, child.name, metadata))
        entries.sort(key=lambda item: (item[0] != "directory", item[1]))
        outcome = "ok"
    finally:
        if metrics := current_metrics():
            metrics.observe_operation(
                "flow_node_workspace.directory_listing",
                time.monotonic() - started_at,
                outcome=outcome,
                items=len(entries),
            )
    if after is not None:
        try:
            start = next(
                index + 1 for index, (kind, name, _) in enumerate(entries) if (kind, name) == after
            )
        except StopIteration as exc:
            raise DomainError(
                "FLOW_RUN_WORKSPACE_DIRECTORY_CURSOR_INVALID", "目录内容已变化，请重新读取", 409
            ) from exc
        entries = entries[start:]
    page = entries[:limit]
    return {
        "parent_path": selected_parent,
        "entries": [
            {
                "path": f"{selected_parent.rstrip('/')}/{name}",
                "kind": kind,
                "size": metadata.st_size if kind == "file" else 0,
            }
            for kind, name, metadata in page
        ],
        "next_cursor": (
            _directory_cursor(page[-1][0], page[-1][1]) if len(entries) > len(page) else None
        ),
    }


def _host_file(
    project_root: Path,
    runtime_root: PurePosixPath,
    path: str,
    roots: tuple[str, ...],
    *,
    include_hidden: bool = False,
) -> Path:
    parsed = PurePosixPath(path)
    if (
        not parsed.is_absolute()
        or not parsed.is_relative_to(runtime_root)
        or parsed.as_posix() != path
        or any(
            part in {"", ".", "..", ".flowweave", ".git", ".openhands"}
            or (part.startswith(".") and not include_hidden)
            for part in parsed.parts
        )
        or not any(path == root or path.startswith(root.rstrip("/") + "/") for root in roots)
    ):
        raise DomainError("FLOW_RUN_WORKSPACE_PATH_INVALID", "文件路径不在当前工作区范围内", 422)
    relative = parsed.relative_to(runtime_root)
    candidate = project_root.joinpath(*relative.parts)
    try:
        metadata = candidate.lstat()
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise DomainError("FLOW_RUN_WORKSPACE_FILE_NOT_FOUND", "文件不存在或不可读取", 404) from exc
    authorized_roots = _resolved_scope_roots(project_root, runtime_root, roots)
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or not resolved.is_relative_to(project_root)
        or not any(resolved.is_relative_to(root) for root in authorized_roots)
    ):
        raise DomainError("FLOW_RUN_WORKSPACE_PATH_INVALID", "文件路径不在当前工作区范围内", 422)
    return resolved


def validate_message_workspace_references(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    references: tuple[dict[str, str], ...],
    work_directory_id: str | None = None,
    binding_id: str | None = None,
) -> tuple[dict[str, str], ...]:
    """Authorize local FlowRun workspace references without reading their content."""

    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    authorized_roots = _resolved_scope_roots(project_root, runtime_root, roots)
    normalized: list[dict[str, Any]] = []
    for reference in references:
        path = reference["path"]
        kind = reference["kind"]
        if kind == "file":
            candidate = _host_file(project_root, runtime_root, path, roots)
        else:
            parsed = PurePosixPath(path)
            if (
                not parsed.is_absolute()
                or not parsed.is_relative_to(runtime_root)
                or parsed.as_posix() != path
                or any(part in {"", ".", ".."} or part.startswith(".") for part in parsed.parts)
                or not any(
                    path == root or path.startswith(root.rstrip("/") + "/") for root in roots
                )
            ):
                raise DomainError(
                    "AGENT_WORKSPACE_REFERENCE_INVALID",
                    "引用不在当前工作区范围内",
                    422,
                )
            candidate = project_root.joinpath(*parsed.relative_to(runtime_root).parts)
            try:
                metadata = candidate.lstat()
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                raise DomainError(
                    "AGENT_WORKSPACE_REFERENCE_INVALID", "引用目录已不存在", 422
                ) from exc
            if (
                stat.S_ISLNK(metadata.st_mode)
                or not stat.S_ISDIR(metadata.st_mode)
                or not resolved.is_relative_to(project_root)
                or not any(resolved.is_relative_to(root) for root in authorized_roots)
            ):
                raise DomainError("AGENT_WORKSPACE_REFERENCE_INVALID", "引用目录无效", 422)
        value: dict[str, Any] = {"path": path, "kind": kind, "display_name": candidate.name}
        if reference.get("selection") is not None:
            value["selection"] = reference["selection"]
            value["relative_path"] = PurePosixPath(path).relative_to(runtime_root).as_posix()
        normalized.append(value)
    return tuple(normalized)


def details(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
    full_index: bool = False,
) -> dict[str, Any]:
    project_root, runtime_root, mount_root, runtime_mount_root = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    working_directory, directory, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    scope = (
        {"kind": "ROOT", "display_name": "根工作区"}
        if directory is None
        else {
            "kind": "WORK_DIRECTORY",
            "id": directory["id"],
            "display_name": directory["display_name"],
        }
    )
    return {
        "root": str(runtime_root),
        "scope": scope,
        "working_directory": working_directory,
        "work_directory": directory,
        "files": _entries(project_root, runtime_root, roots) if full_index else [],
        # Git discovery has an explicit Git-panel entrypoint. Even the full
        # file index used by reference selection must not trigger repository
        # scanning or Git metadata subprocesses.
        "repositories": [],
        # This entry was authorized against an active Attempt Runtime.
        "runtime": {"state": "ACTIVE", "write_available": True},
        "ide": {
            "workspace_path": working_directory,
            "gateway": ssh_remote_descriptor(
                mount_root,
                working_directory,
                runtime_mount_root=runtime_mount_root,
            ),
        },
    }


def git_repositories(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> list[dict[str, str]]:
    """Discover authorized repositories only for an explicit Git-panel request."""

    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return [
        agent_workspace_host.git_repository_details(repository, repository_path)
        for repository, repository_path in agent_workspace_host.git_repositories(
            project_root, str(runtime_root), roots
        )
    ]


def _git_runtime_handle(db: Session, flow_run_id: str, attempt_id: str) -> RuntimeHandle:
    name, resource_id, directory = flow_node_conversations.node_draft_terminal_resource_details(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
    )
    return RuntimeHandle(
        job_id=f"env-exec:{name}",
        conversation_id="",
        runtime_resource_id=resource_id,
        runtime_resource_name=name,
        workspace_root=directory,
    )


def list_git_branches(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    repository_path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return agent_workspace_host.git_branches(
        project_root, str(runtime_root), roots, repository_path
    )


def switch_git_branch(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    repository_path: str,
    ref: str,
    expected_head: str,
    expected_ref: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return agent_workspace_host.runtime_git_switch(
        _git_runtime_handle(db, flow_run_id, attempt_id),
        project_root,
        str(runtime_root),
        roots,
        repository_path,
        ref,
        expected_head,
        expected_ref,
    )


def git_history(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    repository_path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    try:
        handle = _git_runtime_handle(db, flow_run_id, attempt_id)
    except DomainError:
        return agent_workspace_host.git_log(project_root, str(runtime_root), roots, repository_path)
    return agent_workspace_host.runtime_git_history(
        handle,
        project_root,
        str(runtime_root),
        roots,
        repository_path,
    )


def sync_git_repository(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    repository_path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return agent_workspace_host.runtime_git_sync(
        _git_runtime_handle(db, flow_run_id, attempt_id),
        project_root,
        str(runtime_root),
        roots,
        repository_path,
    )


def git_changes(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    repository_path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return agent_workspace_host.git_working_changes(
        project_root, str(runtime_root), roots, repository_path
    )


def git_change_file_diff(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    repository_path: str,
    kind: str,
    path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return agent_workspace_host.git_working_file_diff(
        project_root, str(runtime_root), roots, repository_path, kind, path
    )


def git_commit_details(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    repository_path: str,
    commit: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return agent_workspace_host.git_commit(
        project_root, str(runtime_root), roots, repository_path, commit
    )


def git_commit_file_diff(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    repository_path: str,
    commit: str,
    path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
    cursor: str | None = None,
    page_size: int = 256 * 1024,
) -> dict[str, Any]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return agent_workspace_host.git_file_diff(
        project_root, str(runtime_root), roots, repository_path, commit, path, cursor, page_size
    )


def read_file(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None,
    work_directory_id: str | None,
    path: str,
    draft_attachment_owner_id: str | None = None,
    preview: bool = False,
    offset: int = 0,
    include_hidden: bool = False,
) -> tuple[bytes, str, str, int | None, int | None]:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    is_draft_attachment = False
    if draft_attachment_owner_id is not None:
        owner = assert_attachment_owner_unbound(
            db,
            draft_attachment_owner_id,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            host_scope_id=attempt_id,
        )
        matched = ATTACHMENT_PATH.fullmatch(path)
        is_draft_attachment = matched is not None and matched.group("owner") == owner
    candidate = _host_file(
        project_root,
        runtime_root,
        path,
        (str(runtime_root / "uploads"),) if is_draft_attachment else roots,
        include_hidden=include_hidden,
    )
    try:
        size = candidate.stat().st_size
    except OSError as exc:
        raise DomainError("FLOW_RUN_WORKSPACE_FILE_NOT_FOUND", "文件不存在或不可读取", 404) from exc
    if offset < 0 or offset > size:
        raise DomainError("FLOW_RUN_WORKSPACE_PREVIEW_OFFSET_INVALID", "文件预览位置无效", 422)
    try:
        if preview:
            with candidate.open("rb") as handle:
                handle.seek(offset)
                content = handle.read(_PREVIEW_CHUNK_BYTES)
            if offset + len(content) < size:
                newline = content.rfind(b"\n")
                if newline >= 0:
                    content = content[: newline + 1]
                else:
                    decoded = content.decode("utf-8", errors="ignore").encode("utf-8")
                    content = decoded or content
        else:
            content = candidate.read_bytes()
    except OSError as exc:
        raise DomainError("FLOW_RUN_WORKSPACE_FILE_NOT_FOUND", "文件不存在或不可读取", 404) from exc
    attachment = (
        db.scalar(
            select(AgentConversationMessageAttachment)
            .where(
                AgentConversationMessageAttachment.binding_id == binding_id,
                AgentConversationMessageAttachment.path == path,
            )
            .order_by(AgentConversationMessageAttachment.created_at.desc())
        )
        if binding_id
        else None
    )
    content_type = (
        attachment.mime_type
        if attachment
        else mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    )
    filename = attachment.filename if attachment else candidate.name
    next_offset = offset + len(content) if preview and offset + len(content) < size else None
    return content, content_type, filename, (size if preview else None), next_offset


def delete_entries(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None,
    work_directory_id: str | None,
    paths: tuple[str, ...],
) -> list[str]:
    if not paths:
        raise DomainError("FLOW_RUN_WORKSPACE_DELETE_EMPTY", "请选择要删除的文件或目录", 422)
    if len(set(paths)) > 100:
        raise DomainError("FLOW_RUN_WORKSPACE_DELETE_TOO_MANY", "一次最多删除 100 项", 422)
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    candidates: list[tuple[str, Path]] = []
    for path in sorted(set(paths)):
        parsed = PurePosixPath(path)
        if (
            path in roots
            or not parsed.is_absolute()
            or not parsed.is_relative_to(runtime_root)
            or parsed.as_posix() != path
            or any(part in {"", ".", ".."} or part.startswith(".") for part in parsed.parts)
            or not any(path.startswith(root.rstrip("/") + "/") for root in roots)
        ):
            raise DomainError(
                "FLOW_RUN_WORKSPACE_PATH_INVALID",
                "不能删除当前工作区根目录或范围外路径",
                422,
            )
        candidate = project_root.joinpath(*parsed.relative_to(runtime_root).parts)
        try:
            metadata = candidate.lstat()
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise DomainError(
                "FLOW_RUN_WORKSPACE_FILE_NOT_FOUND", "文件不存在或不可读取", 404
            ) from exc
        if (
            stat.S_ISLNK(metadata.st_mode)
            or not (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode))
            or not resolved.is_relative_to(project_root)
        ):
            raise DomainError(
                "FLOW_RUN_WORKSPACE_PATH_INVALID",
                "只能删除当前工作区中的普通文件或目录",
                422,
            )
        candidates.append((path, resolved))
    selected = [
        item
        for item in candidates
        if not any(item[0].startswith(parent[0] + "/") for parent in candidates if parent != item)
    ]
    for _, candidate in selected:
        try:
            if candidate.is_dir():
                shutil.rmtree(candidate)
            else:
                candidate.unlink()
        except OSError as exc:
            raise DomainError(
                "FLOW_RUN_WORKSPACE_DELETE_FAILED", "删除工作区文件失败", 503
            ) from exc
    return [path for path, _ in selected]


def create_entry(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None,
    work_directory_id: str | None,
    parent_path: str,
    name: str,
    kind: str,
) -> None:
    """Create one ordinary entry in the authorized node workspace scope."""

    name = name.strip()
    if not name or name in {".", ".."} or name.startswith(".") or "/" in name or "\\" in name:
        raise DomainError(
            "FLOW_RUN_WORKSPACE_ENTRY_NAME_INVALID", "名称必须是非隐藏的单级文件名", 422
        )
    if kind not in {"FILE", "DIRECTORY"}:
        raise DomainError("FLOW_RUN_WORKSPACE_ENTRY_KIND_INVALID", "只支持创建文件或目录", 422)
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    _, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    parsed = PurePosixPath(parent_path)
    if (
        not parsed.is_absolute()
        or not parsed.is_relative_to(runtime_root)
        or parsed.as_posix() != parent_path
        or any(part in {"", ".", ".."} or part.startswith(".") for part in parsed.parts)
        or not any(
            parent_path == root or parent_path.startswith(root.rstrip("/") + "/") for root in roots
        )
    ):
        raise DomainError("FLOW_RUN_WORKSPACE_PATH_INVALID", "父目录不在当前工作区范围内", 422)
    parent = project_root.joinpath(*parsed.relative_to(runtime_root).parts)
    try:
        metadata = parent.lstat()
        resolved_parent = parent.resolve(strict=True)
    except OSError as exc:
        raise DomainError("FLOW_RUN_WORKSPACE_FILE_NOT_FOUND", "父目录不存在", 404) from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
        or not resolved_parent.is_relative_to(project_root)
    ):
        raise DomainError("FLOW_RUN_WORKSPACE_PATH_INVALID", "父路径不是可用目录", 422)
    target = parent / name
    try:
        if kind == "DIRECTORY":
            target.mkdir(mode=0o700)
        else:
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
    except FileExistsError as exc:
        raise DomainError("FLOW_RUN_WORKSPACE_ENTRY_EXISTS", "同名文件或目录已存在", 409) from exc
    except OSError as exc:
        raise DomainError("FLOW_RUN_WORKSPACE_CREATE_FAILED", "文件或目录创建失败", 409) from exc


def read_candidate_output_file(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    field_key: str,
    path: str,
) -> tuple[bytes, str, str]:
    """Read one unaccepted FILE candidate without exposing a workspace path.

    The caller supplies a declared output slot and its relative submission.
    Both are revalidated against the Attempt before the server resolves the
    actual persistent location.  This endpoint deliberately does not create
    an ArtifactVersion or alter any gate/transition state.
    """

    attempt = db.get(NodeAttempt, attempt_id)
    target = (attempt.output_targets_json or {}).get(field_key) if attempt else None
    if not isinstance(target, dict) or target.get("artifact_type") != "FILE":
        raise DomainError("RUNTIME_OUTPUT_INVALID", "输出字段不是文件候选", 422)
    raw_path = path.strip()
    relative = PurePosixPath(raw_path)
    if (
        relative.is_absolute()
        or not relative.parts
        or relative.as_posix() != raw_path
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise DomainError("RUNTIME_OUTPUT_INVALID", "候选文件路径无效", 422)
    # The Attempt-local directory is server-side provenance only. FlowRun
    # Agents write their candidate files in the shared project mount, so use
    # the same fully authorized root as the node workspace drawer.
    project_root, _, _, _ = _authorize_entry(db, flow_run_id=flow_run_id, attempt_id=attempt_id)
    try:
        root_metadata = project_root.lstat()
        candidate = project_root.joinpath(*relative.parts)
        metadata = candidate.lstat()
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise DomainError("RUNTIME_OUTPUT_FILE_NOT_FOUND", "候选文件不存在或不可读取", 404) from exc
    if (
        stat.S_ISLNK(root_metadata.st_mode)
        or not stat.S_ISDIR(root_metadata.st_mode)
        or stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or not resolved.is_relative_to(project_root)
    ):
        raise DomainError("RUNTIME_OUTPUT_INVALID", "候选文件不在受管节点工作区", 422)
    try:
        content = resolved.read_bytes()
    except OSError as exc:
        raise DomainError("RUNTIME_OUTPUT_FILE_NOT_FOUND", "候选文件不存在或不可读取", 404) from exc
    if len(content) > _MAX_FILE_BYTES:
        raise DomainError("RUNTIME_OUTPUT_FILE_TOO_LARGE", "候选文件超过预览大小限制", 422)
    content_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
    return content, content_type, resolved.name


def conversation_working_directory(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> str:
    project_root, runtime_root, _, _ = _authorize_entry(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )
    working_directory, _, roots = _scope(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=None,
        runtime_root=runtime_root,
    )
    _validate_scope_roots(project_root, runtime_root, roots)
    return working_directory


__all__ = (
    "conversation_working_directory",
    "create_entry",
    "details",
    "read_candidate_output_file",
    "read_file",
)

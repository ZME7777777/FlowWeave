from __future__ import annotations

import base64
import binascii
import hmac
import json
import mimetypes
import os
import re
import selectors
import shutil
import stat
import subprocess
import time
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions import public as agent_sessions
from flowweave.modules.agent_sessions.application.child_relations import (
    require_ordinary_binding,
)
from flowweave.modules.agent_sessions.application.draft_attachments import (
    ATTACHMENT_PATH,
    assert_attachment_owner_unbound,
)
from flowweave.modules.agent_workspaces.application import service, work_directories
from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentConversationBinding,
    AgentConversationMessageAttachment,
    AgentWorkDirectory,
    AgentWorkDirectoryPath,
    AgentWorkDirectoryVersion,
    AgentWorkspace,
)
from flowweave.modules.users.application.security import (
    current_user_id,
    user_runtime_project_root,
)
from flowweave.runtime.base import RuntimeHandle, RuntimeWorkspaceFile
from flowweave.runtime.dependencies import get_runtime
from flowweave.shared.errors import DomainError, not_found
from flowweave.shared.observability import current_metrics

_MAX_INDEX_ENTRIES = 20_000
_PREVIEW_CHUNK_BYTES = 512 * 1024
_GIT_TIMEOUT_SECONDS = 2
_GIT_SYNC_TIMEOUT_SECONDS = 10
_GIT_LOG_LIMIT = 80
_GIT_DIFF_LIMIT = 512 * 1024
_GIT_DIFF_PAGE_BYTES = 256 * 1024
_GIT_DIFF_MAX_SINGLE_LINE_BYTES = 2 * 1024 * 1024
_GIT_OBJECT_ID = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _preview_chunk(path: Path, offset: int, size: int) -> bytes:
    """Read one browser-safe text page without loading the complete file."""

    with path.open("rb") as handle:
        handle.seek(offset)
        content = handle.read(_PREVIEW_CHUNK_BYTES)
    if offset + len(content) >= size:
        return content
    # Prefer a whole line to preserve Markdown tables and avoid splitting a
    # UTF-8 sequence. For a single oversized line, discard only a partial tail
    # character while guaranteeing the caller still receives a non-empty page.
    newline = content.rfind(b"\n")
    if newline >= 0:
        return content[: newline + 1]
    decoded = content.decode("utf-8", errors="ignore").encode("utf-8")
    return decoded or content


def terminal_session_name(workspace_id: str, container_id: str, terminal_instance_id: str) -> str:
    """Derive a short opaque tmux identity from server-owned Runtime facts."""

    digest = sha256(f"{workspace_id}:{terminal_instance_id}".encode()).hexdigest()[:24]
    container_short_id = container_id.removeprefix("sha256:")[:12].lower()
    if not container_short_id or any(
        character not in "0123456789abcdef" for character in container_short_id
    ):
        container_short_id = sha256(container_id.encode()).hexdigest()[:12]
    return f"fw-agent-{container_short_id}-{digest}"


def _workspace(db: Session, workspace_id: str) -> AgentWorkspace:
    item = db.get(AgentWorkspace, workspace_id)
    if item is None:
        raise not_found("agent_workspace", workspace_id)
    return item


def _project_root(db: Session, workspace_id: str) -> Path:
    """Resolve the platform-owned persistent project root without using Runtime."""
    project_root = service.agent_workspace_record_path(db, workspace_id)
    try:
        metadata = project_root.lstat()
        resolved = project_root.resolve(strict=True)
    except OSError as exc:
        raise DomainError(
            "AGENT_WORKSPACE_STORAGE_UNAVAILABLE",
            "工作区持久化目录不可用",
            503,
        ) from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
        or resolved != project_root.resolve()
    ):
        raise DomainError(
            "AGENT_WORKSPACE_STORAGE_INVALID",
            "工作区持久化目录无效",
            409,
        )
    users_root = resolved / "users"
    user_root = users_root / current_user_id()
    try:
        users_root.mkdir(mode=0o700, exist_ok=True)
        user_root.mkdir(mode=0o700, exist_ok=True)
        users_root.chmod(0o700)
        user_root.chmod(0o700)
        users_metadata = users_root.lstat()
        user_metadata = user_root.lstat()
        resolved_user_root = user_root.resolve(strict=True)
    except OSError as exc:
        raise DomainError(
            "AGENT_WORKSPACE_STORAGE_UNAVAILABLE",
            "用户工作区持久化目录不可用",
            503,
        ) from exc
    if (
        stat.S_ISLNK(users_metadata.st_mode)
        or stat.S_ISLNK(user_metadata.st_mode)
        or not stat.S_ISDIR(users_metadata.st_mode)
        or not stat.S_ISDIR(user_metadata.st_mode)
        or stat.S_IMODE(users_metadata.st_mode) != 0o700
        or stat.S_IMODE(user_metadata.st_mode) != 0o700
        or not resolved_user_root.is_relative_to(resolved)
    ):
        raise DomainError(
            "AGENT_WORKSPACE_STORAGE_INVALID",
            "用户工作区持久化目录无效",
            409,
        )
    return resolved_user_root


def ensure_user_project_root(db: Session, workspace_id: str) -> Path:
    """Ensure only the authenticated user's persistent project root exists."""
    return _project_root(db, workspace_id)


def _runtime_root(workspace_id: str) -> str:
    return user_runtime_project_root(workspace_id)


def _host_path(
    project_root: Path,
    runtime_root: str,
    runtime_path: str,
    *,
    require_file: bool,
    allow_automation_workspace: bool = False,
    allow_hidden: bool = False,
) -> Path:
    parsed = PurePosixPath(runtime_path)
    root = PurePosixPath(runtime_root)
    if (
        not runtime_path.startswith(runtime_root + "/")
        or parsed.as_posix() != runtime_path
        or ".." in parsed.parts
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在工作区范围内", 422)
    relative = parsed.relative_to(root)
    hidden_parts = tuple(part for part in relative.parts if part.startswith(".") and part != ".tmp")
    if any(part in {".git", ".openhands"} for part in relative.parts):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在工作区范围内", 422)
    automation_workspace = (
        allow_automation_workspace
        and hidden_parts == (".flowweave",)
        and relative.parts[:2] == (".flowweave", "automations")
        and len(relative.parts) >= 3
    )
    if ".flowweave" in relative.parts and not automation_workspace:
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在工作区范围内", 422)
    if hidden_parts and not (allow_hidden or automation_workspace):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在工作区范围内", 422)
    candidate = project_root.joinpath(*relative.parts)
    try:
        metadata = candidate.lstat()
        resolved = candidate.resolve(strict=True)
    except (FileNotFoundError, OSError) as exc:
        raise DomainError("AGENT_WORKSPACE_FILE_NOT_FOUND", "文件不存在或不可读取", 404) from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not resolved.is_relative_to(project_root)
        or (require_file and not stat.S_ISREG(metadata.st_mode))
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在工作区范围内", 422)
    return resolved


def _workspace_entries(
    project_root: Path, runtime_root: str, working_directory: str
) -> list[dict[str, Any]]:
    started_at = time.monotonic()
    outcome = "error"
    entries: list[dict[str, Any]] = []
    try:
        host_root = (
            project_root
            if working_directory == runtime_root
            else _host_path(project_root, runtime_root, working_directory, require_file=False)
        )
        if not host_root.is_dir():
            raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "当前工作目录不存在", 409)
        for current, directory_names, file_names in os.walk(host_root, followlinks=False):
            current_path = Path(current)
            directory_names[:] = sorted(
                name
                for name in directory_names
                if not name.startswith(".") and not (current_path / name).is_symlink()
            )
            for name, kind in (
                *((name, "directory") for name in directory_names),
                *((name, "file") for name in sorted(file_names) if not name.startswith(".")),
            ):
                host_path = current_path / name
                try:
                    metadata = host_path.lstat()
                except OSError:
                    continue
                if stat.S_ISLNK(metadata.st_mode):
                    continue
                relative = host_path.relative_to(project_root).as_posix()
                entries.append(
                    {
                        "path": f"{runtime_root}/{relative}",
                        "kind": kind,
                        "size": metadata.st_size if kind == "file" else 0,
                    }
                )
                if len(entries) >= _MAX_INDEX_ENTRIES:
                    outcome = "ok"
                    return entries
        outcome = "ok"
        return entries
    finally:
        if metrics := current_metrics():
            metrics.observe_operation(
                "agent_workspace.file_tree_scan",
                time.monotonic() - started_at,
                outcome=outcome,
                items=len(entries),
            )


def _decode_directory_cursor(cursor: str | None) -> tuple[str, str] | None:
    if cursor is None:
        return None
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode("ascii") + b"===").decode("utf-8")
        kind, name = decoded.split("\0", 1)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise DomainError(
            "AGENT_WORKSPACE_DIRECTORY_CURSOR_INVALID", "目录分页标识无效", 422
        ) from None
    if kind not in {"directory", "file"} or not name or "/" in name:
        raise DomainError("AGENT_WORKSPACE_DIRECTORY_CURSOR_INVALID", "目录分页标识无效", 422)
    return kind, name


def _directory_cursor(kind: str, name: str) -> str:
    return base64.urlsafe_b64encode(f"{kind}\0{name}".encode()).decode("ascii").rstrip("=")


def _authorized_directory(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    parent_path: str,
    *,
    include_hidden: bool = False,
) -> Path:
    if not any(
        parent_path == root or parent_path.startswith(root.rstrip("/") + "/") for root in file_roots
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "目录不在当前工作区范围内", 422)
    automation_workspace = any(
        root != runtime_root and root.startswith(runtime_root + "/.flowweave/automations/")
        for root in file_roots
    )
    candidate = (
        project_root
        if parent_path == runtime_root
        else _host_path(
            project_root,
            runtime_root,
            parent_path,
            require_file=False,
            allow_automation_workspace=automation_workspace,
            allow_hidden=include_hidden,
        )
    )
    try:
        resolved = candidate.resolve(strict=True)
        metadata = candidate.lstat()
        authorized_roots = tuple(
            (
                project_root
                if root == runtime_root
                else _host_path(
                    project_root,
                    runtime_root,
                    root,
                    require_file=False,
                    allow_automation_workspace=automation_workspace,
                )
            ).resolve(strict=True)
            for root in file_roots
        )
    except OSError as exc:
        raise DomainError("AGENT_WORKSPACE_FILE_NOT_FOUND", "目录不存在或不可读取", 404) from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
        or not resolved.is_relative_to(project_root)
        or not any(resolved.is_relative_to(root) for root in authorized_roots)
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "目录不在当前工作区范围内", 422)
    return resolved


def list_directory(
    db: Session,
    workspace_id: str,
    *,
    parent_path: str | None = None,
    cursor: str | None = None,
    limit: int = 100,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
    include_hidden: bool = False,
) -> dict[str, Any]:
    """List one authorized directory without recursively indexing the project tree."""

    _workspace(db, workspace_id)
    working_directory, directory = _working_directory(
        db, workspace_id, work_directory_id, binding_id
    )
    file_roots = _file_scope_roots(db, workspace_id, work_directory_id, binding_id, directory)
    project_root = _project_root(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    selected_parent = parent_path or working_directory
    host_parent = _authorized_directory(
        project_root,
        runtime_root,
        file_roots,
        selected_parent,
        include_hidden=include_hidden,
    )
    after = _decode_directory_cursor(cursor)
    started_at = time.monotonic()
    outcome = "error"
    entries: list[tuple[str, str, Path, os.stat_result]] = []
    try:
        try:
            children = tuple(host_parent.iterdir())
        except OSError as exc:
            raise DomainError(
                "AGENT_WORKSPACE_STORAGE_UNAVAILABLE", "工作区目录当前不可用", 503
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
            entries.append((kind, child.name, child, metadata))
        entries.sort(key=lambda item: (item[0] != "directory", item[1]))
        outcome = "ok"
    finally:
        if metrics := current_metrics():
            metrics.observe_operation(
                "agent_workspace.directory_listing",
                time.monotonic() - started_at,
                outcome=outcome,
                items=len(entries),
            )
    if after is not None:
        try:
            start = next(
                index + 1
                for index, (kind, name, _, _) in enumerate(entries)
                if (kind, name) == after
            )
        except StopIteration as exc:
            raise DomainError(
                "AGENT_WORKSPACE_DIRECTORY_CURSOR_INVALID", "目录内容已变化，请重新读取", 409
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
            for kind, name, _, metadata in page
        ],
        "next_cursor": (
            _directory_cursor(page[-1][0], page[-1][1]) if len(entries) > len(page) else None
        ),
    }


def _git_value(repository: Path, *arguments: str) -> str | None:
    """Read bounded, local Git metadata without invoking a shell."""

    try:
        result = subprocess.run(
            ["git", "-C", str(repository), *arguments],
            capture_output=True,
            check=False,
            env={"PATH": os.defpath},
            text=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = result.stdout.strip()
    return value if result.returncode == 0 and value else None


def _repository_details(repository: Path, runtime_path: str) -> dict[str, Any]:
    started_at = time.monotonic()
    outcome = "error"
    try:
        details: dict[str, Any] = {"path": runtime_path}
        branch = _git_value(repository, "branch", "--show-current")
        head = _git_value(repository, "rev-parse", "HEAD")
        remote = _git_value(repository, "remote", "get-url", "origin")
        upstream = _git_value(
            repository, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"
        )
        if branch:
            details["branch"] = branch
        if head:
            details["head"] = head
        if remote:
            details["remote"] = remote
        if upstream:
            divergence = _git_value(
                repository, "rev-list", "--left-right", "--count", f"HEAD...{upstream}"
            )
            if divergence:
                counts = divergence.split()
                if len(counts) == 2 and all(value.isdigit() for value in counts):
                    details["upstream"] = upstream
                    details["ahead"] = int(counts[0])
                    details["behind"] = int(counts[1])
        status = _git_run(repository, "status", "--porcelain", "-z", "--untracked-files=normal")
        if status is not None:
            details["dirty"] = any(
                entry[3:] and not _is_private_upload_path(entry[3:])
                for entry in status.decode("utf-8", errors="replace").split("\0")
            )
        outcome = "ok"
        return details
    finally:
        if metrics := current_metrics():
            metrics.observe_operation(
                "agent_workspace.repository_metadata",
                time.monotonic() - started_at,
                outcome=outcome,
            )


def repository_details(repository: Path, runtime_path: str) -> dict[str, Any]:
    """Return safe metadata for an already-authorized repository root."""

    return _repository_details(repository, runtime_path)


def _git_run(repository: Path, *arguments: str) -> bytes | None:
    """Run an allowlisted, read-only Git command without a shell."""

    try:
        result = subprocess.run(
            ["git", "-C", str(repository), *arguments],
            capture_output=True,
            check=False,
            env={"PATH": os.defpath},
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def ensure_private_upload_directory_ignored(
    project_root: Path, runtime_root: str, working_directory: str
) -> None:
    """Keep the platform-owned attachment directory out of any enclosing Git repo."""

    runtime_path = PurePosixPath(working_directory)
    runtime_workspace_root = PurePosixPath(runtime_root)
    if not runtime_path.is_relative_to(runtime_workspace_root):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "附件目录不在当前工作区范围内", 422)
    host_directory = project_root.joinpath(
        *runtime_path.relative_to(runtime_workspace_root).parts
    )
    try:
        result = subprocess.run(
            ["git", "-C", str(host_directory), "rev-parse", "--show-toplevel"],
            capture_output=True,
            check=False,
            env={"PATH": os.defpath},
            text=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    if result.returncode != 0 or not result.stdout.strip():
        return
    repository = Path(result.stdout.strip()).resolve()
    upload_directory = (host_directory / ".uploads").resolve()
    if (
        not repository.is_relative_to(project_root.resolve())
        or not upload_directory.is_relative_to(repository)
    ):
        return
    relative_upload_directory = upload_directory.relative_to(repository).as_posix()
    pattern = f"/{relative_upload_directory}/"
    exclude_value = _git_run(
        repository,
        "rev-parse",
        "--path-format=absolute",
        "--git-path",
        "info/exclude",
    )
    if not exclude_value:
        return
    exclude_path = Path(exclude_value.decode("utf-8", errors="strict").strip())
    try:
        if exclude_path.exists() and exclude_path.is_symlink():
            raise DomainError("AGENT_WORKSPACE_GIT_EXCLUDE_INVALID", "Git 排除文件无效", 409)
        existing = exclude_path.read_text() if exclude_path.exists() else ""
        if pattern in {line.strip() for line in existing.splitlines()}:
            return
        exclude_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        exclude_path.write_text(
            f"{existing.rstrip()}\n{pattern}\n" if existing else f"{pattern}\n"
        )
    except OSError as exc:
        raise DomainError(
            "AGENT_WORKSPACE_GIT_EXCLUDE_UNAVAILABLE",
            "无法保护附件目录的 Git 排除规则",
            503,
        ) from exc


def _is_private_upload_path(path: str) -> bool:
    return any(part == ".uploads" for part in PurePosixPath(path).parts)


def _fetch_origin(repository: Path) -> None:
    """Update the configured origin without accepting a browser-supplied remote."""

    if not _git_value(repository, "remote", "get-url", "origin"):
        raise DomainError(
            "AGENT_WORKSPACE_GIT_REMOTE_NOT_FOUND", "该仓库没有可同步的 origin 远端", 409
        )
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(repository),
                "-c",
                "fetch.recurseSubmodules=false",
                "fetch",
                "--no-tags",
                "--no-recurse-submodules",
                "origin",
            ],
            capture_output=True,
            check=False,
            env={"PATH": os.defpath, "GIT_TERMINAL_PROMPT": "0"},
            timeout=_GIT_SYNC_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DomainError(
            "AGENT_WORKSPACE_GIT_SYNC_FAILED",
            "无法同步 origin 远端，请检查网络和认证后重试",
            502,
        ) from exc
    if result.returncode != 0:
        raise DomainError(
            "AGENT_WORKSPACE_GIT_SYNC_FAILED",
            "无法同步 origin 远端，请检查网络和认证后重试",
            502,
        )


def _authorized_repository(
    project_root: Path, runtime_root: str, file_roots: tuple[str, ...], repository_path: str
) -> tuple[Path, str]:
    repositories = dict(_scope_repositories(project_root, runtime_root, file_roots))
    try:
        repository = next(
            host_path
            for host_path, runtime_path in repositories.items()
            if runtime_path == repository_path
        )
    except StopIteration as exc:
        raise DomainError(
            "AGENT_WORKSPACE_REPOSITORY_NOT_FOUND", "所选目录不属于当前工作区中的 Git 仓库", 404
        ) from exc
    return repository, repository_path


def _git_commit(repository: Path, commit: str) -> str:
    if not _GIT_OBJECT_ID.fullmatch(commit):
        raise DomainError("AGENT_WORKSPACE_GIT_COMMIT_INVALID", "Git 提交标识无效", 422)
    resolved = _git_run(repository, "rev-parse", "--verify", f"{commit}^{{commit}}")
    if not resolved:
        raise DomainError("AGENT_WORKSPACE_GIT_COMMIT_NOT_FOUND", "Git 提交不存在", 404)
    return resolved.decode("ascii", errors="ignore").strip()


def _diff_cursor_key() -> bytes:
    from flowweave.shared.settings import get_settings

    configured = get_settings().credentials_master_key
    if not configured:
        raise DomainError("GIT_DIFF_PAGINATION_UNAVAILABLE", "Diff 分页暂不可用", 503)
    return sha256(f"flowweave:git-diff-cursor:{configured}".encode()).digest()


def _encode_git_diff_cursor(
    repository: Path,
    object_id: str,
    path: str,
    next_line: int,
    old_line: int,
    new_line: int,
    continued_hunk: bool,
) -> str:
    payload = json.dumps(
        {
            "repo": sha256(str(repository.resolve()).encode()).hexdigest(),
            "commit": object_id,
            "path": path,
            "next_line": next_line,
            "old_line": old_line,
            "new_line": new_line,
            "continued_hunk": continued_hunk,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    signature = hmac.new(_diff_cursor_key(), payload, "sha256").digest()
    return base64.urlsafe_b64encode(payload + signature).decode("ascii").rstrip("=")


def _decode_git_diff_cursor(
    cursor: str, repository: Path, object_id: str, path: str
) -> tuple[int, int, int, bool]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii") + b"=" * (-len(cursor) % 4))
        if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != cursor:
            raise ValueError
        if len(raw) <= 32:
            raise ValueError
        payload, signature = raw[:-32], raw[-32:]
        expected = hmac.new(_diff_cursor_key(), payload, "sha256").digest()
        value = json.loads(payload)
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        if (
            value.get("repo") != sha256(str(repository.resolve()).encode()).hexdigest()
            or value.get("commit") != object_id
            or value.get("path") != path
            or any(type(value.get(key)) is not int for key in ("next_line", "old_line", "new_line"))
            or value["next_line"] < 0
            or value["old_line"] < 0
            or value["new_line"] < 0
            or type(value.get("continued_hunk")) is not bool
        ):
            raise ValueError
        return (
            value["next_line"], value["old_line"], value["new_line"],
            value["continued_hunk"],
        )
    except (
        binascii.Error,
        UnicodeDecodeError,
        UnicodeEncodeError,
        ValueError,
        TypeError,
        json.JSONDecodeError,
    ):
        raise DomainError(
            "AGENT_WORKSPACE_GIT_DIFF_CURSOR_INVALID",
            "Diff 分页标识无效或已失效",
            422,
        ) from None


def _stream_git_diff_page(
    repository: Path,
    object_id: str,
    path: str,
    *,
    start: int,
    old_line: int,
    new_line: int,
    continued_hunk: bool,
    first_page: bool,
    page_size: int,
) -> tuple[bytes, int, int, int, bool, bool]:
    command = [
        "git", "-C", str(repository), "show", "--format=", "--no-ext-diff", "--no-renames",
        object_id, "--", path,
    ]
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.defpath},
            bufsize=0,
        )
    except OSError as exc:
        raise DomainError("AGENT_WORKSPACE_GIT_DIFF_FAILED", "无法读取 Git Diff", 502) from exc
    assert process.stdout is not None
    descriptor = process.stdout.fileno()
    os.set_blocking(descriptor, False)
    selector = selectors.DefaultSelector()
    selector.register(descriptor, selectors.EVENT_READ)
    buffer = bytearray()
    selected = bytearray()
    line_index = 0
    old_position = old_line
    new_position = new_line
    resume_hunk = continued_hunk
    in_hunk = resume_hunk
    continued_hunk = False
    size = 0
    has_more = False
    starting_old_line = old_line
    starting_new_line = new_line
    page_old_count = 0
    page_new_count = 0
    selected_continued_hunk = resume_hunk
    deadline = time.monotonic() + _GIT_TIMEOUT_SECONDS
    try:
        eof = False
        while not eof:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                process.kill()
                raise DomainError("AGENT_WORKSPACE_GIT_TIMEOUT", "读取 Git Diff 超时", 504)
            chunk = os.read(descriptor, 64 * 1024)
            if not chunk:
                eof = True
            else:
                buffer.extend(chunk)
                if len(buffer) > _GIT_DIFF_MAX_SINGLE_LINE_BYTES and b"\n" not in buffer:
                    process.kill()
                    raise DomainError(
                        "AGENT_WORKSPACE_GIT_DIFF_LINE_TOO_LARGE",
                        "Diff 单行超过安全上限，请通过查看源文件检查",
                        413,
                    )
            while True:
                newline = buffer.find(b"\n")
                if newline < 0:
                    break
                line = bytes(buffer[: newline + 1])
                del buffer[: newline + 1]
                if len(line) > _GIT_DIFF_MAX_SINGLE_LINE_BYTES:
                    process.kill()
                    raise DomainError(
                        "AGENT_WORKSPACE_GIT_DIFF_LINE_TOO_LARGE",
                        "Diff 单行超过安全上限，请通过查看源文件检查",
                        413,
                    )
                if line_index < start:
                    if line.startswith(b"@@ "):
                        match = re.match(rb"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
                        if match:
                            old_position = int(match.group(1))
                            new_position = int(match.group(2))
                        in_hunk = True
                    if in_hunk:
                        if line.startswith(b"-") and not line.startswith(b"---"):
                            old_position += 1
                        elif line.startswith(b"+") and not line.startswith(b"+++"):
                            new_position += 1
                        elif line.startswith(b" "):
                            old_position += 1
                            new_position += 1
                    line_index += 1
                    continue
                if size >= page_size:
                    continued_hunk = in_hunk and not line.startswith(b"@@ ")
                    has_more = True
                    eof = True
                    break
                if resume_hunk and line_index == start:
                    if line.startswith(b"@@ "):
                        selected_continued_hunk = False
                    else:
                        selected_continued_hunk = True
                if line_index >= start and not in_hunk and not line.startswith(b"@@ "):
                    if first_page:
                        selected.extend(line)
                        size += len(line)
                    line_index += 1
                    continue
                if line.startswith(b"@@ "):
                    match = re.match(rb"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
                    if match:
                        old_position = int(match.group(1))
                        new_position = int(match.group(2))
                    in_hunk = True
                if selected and size + len(line) > min(page_size, _GIT_DIFF_LIMIT):
                    continued_hunk = in_hunk and not line.startswith(b"@@ ")
                    has_more = True
                    eof = True
                    break
                if not selected and size + len(line) > _GIT_DIFF_LIMIT:
                    process.kill()
                    raise DomainError(
                        "AGENT_WORKSPACE_GIT_DIFF_LINE_TOO_LARGE",
                        "Diff 行超过单页上限，请通过查看源文件检查",
                        413,
                    )
                selected.extend(line)
                size += len(line)
                if line.startswith(b"-") and not line.startswith(b"---"):
                    old_position += 1
                    page_old_count += 1
                elif line.startswith(b"+") and not line.startswith(b"+++"):
                    new_position += 1
                    page_new_count += 1
                elif line.startswith(b" "):
                    old_position += 1
                    new_position += 1
                    page_old_count += 1
                    page_new_count += 1
                line_index += 1
            if eof:
                break
        if buffer and not continued_hunk:
            if line_index < start:
                line_index += 1
            else:
                if len(buffer) > _GIT_DIFF_MAX_SINGLE_LINE_BYTES:
                    raise DomainError(
                        "AGENT_WORKSPACE_GIT_DIFF_LINE_TOO_LARGE",
                        "Diff 单行超过安全上限，请通过查看源文件检查",
                        413,
                    )
                selected.extend(buffer)
                line_index += 1
        if has_more and process.poll() is None:
            process.kill()
        status = process.wait(timeout=max(0.1, deadline - time.monotonic()))
        if status not in (0, -9, -15):
            raise DomainError("AGENT_WORKSPACE_GIT_DIFF_FAILED", "读取 Git Diff 失败", 502)
        prefix = b""
        if not first_page and selected_continued_hunk:
            prefix = (
                f"@@ -{starting_old_line},{page_old_count} "
                f"+{starting_new_line},{page_new_count} @@\n"
            ).encode()
        return (
            prefix + bytes(selected),
            line_index,
            old_position,
            new_position,
            has_more,
            continued_hunk,
        )
    finally:
        selector.close()
        process.stdout.close()
        if process.poll() is None:
            process.kill()
            process.wait()


def git_sync(
    project_root: Path, runtime_root: str, file_roots: tuple[str, ...], repository_path: str
) -> dict[str, Any]:
    """Synchronize the configured origin for one authorized repository."""

    repository, runtime_path = _authorized_repository(
        project_root, runtime_root, file_roots, repository_path
    )
    _fetch_origin(repository)
    return _repository_details(repository, runtime_path)


def git_branches(
    project_root: Path, runtime_root: str, file_roots: tuple[str, ...], repository_path: str
) -> dict[str, Any]:
    repository, runtime_path = _authorized_repository(
        project_root, runtime_root, file_roots, repository_path
    )
    output = _git_run(
        repository,
        "for-each-ref",
        "--format=%(refname)%00%(symref)",
        "refs/heads/",
        "refs/remotes/",
    )
    if output is None:
        raise DomainError("AGENT_WORKSPACE_GIT_UNAVAILABLE", "无法读取分支列表", 503)
    branches = []
    for line in output.decode("utf-8", errors="replace").splitlines():
        ref, _, symbolic = line.partition("\0")
        if symbolic:
            continue
        remote = ref.startswith("refs/remotes/")
        prefix = "refs/remotes/" if remote else "refs/heads/"
        branches.append({"ref": ref, "name": ref.removeprefix(prefix), "remote": remote})
    return {"repository": _repository_details(repository, runtime_path), "branches": branches}


def runtime_git_sync(
    handle: RuntimeHandle,
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
) -> dict[str, Any]:
    repository, runtime_path = _authorized_repository(
        project_root, runtime_root, file_roots, repository_path
    )
    before = _repository_details(repository, runtime_path)
    get_runtime().workspace_git_operation(handle, runtime_path, "sync")
    after = _repository_details(repository, runtime_path)
    after["remote_status"] = (
        "verified"
        if all(before.get(key) == after.get(key) for key in ("head", "branch", "upstream"))
        else "unverified"
    )
    return after


def runtime_git_history(
    handle: RuntimeHandle,
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
) -> dict[str, Any]:
    repository, runtime_path = _authorized_repository(
        project_root, runtime_root, file_roots, repository_path
    )
    before = _repository_details(repository, runtime_path)
    remote_status = "unverified"
    try:
        after = runtime_git_sync(handle, project_root, runtime_root, file_roots, repository_path)
        if after["remote_status"] == "verified" and all(
            before.get(key) == after.get(key) for key in ("head", "branch", "upstream")
        ):
            remote_status = "verified"
    except DomainError:
        # Reading local history remains available when Runtime/auth/network is unavailable.
        pass
    history = git_log(
        project_root, runtime_root, file_roots, repository_path, remote_status=remote_status
    )
    if any(
        before.get(key) != history["repository"].get(key) for key in ("head", "branch", "upstream")
    ):
        history["repository"]["remote_status"] = "unverified"
        for commit in history["commits"]:
            commit["local_only"] = False
    return history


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
    repository, runtime_path = _authorized_repository(
        project_root, runtime_root, file_roots, repository_path
    )
    if not any(
        runtime_path == allowed or runtime_path.startswith(allowed.rstrip("/") + "/")
        for allowed in file_roots
    ):
        raise DomainError(
            "AGENT_WORKSPACE_GIT_SCOPE_INVALID", "分支切换需要整个仓库的工作区访问权限", 403
        )
    get_runtime().workspace_git_operation(
        handle,
        runtime_path,
        "switch",
        ref=ref,
        expected_head=expected_head,
        expected_ref=expected_ref,
    )
    return _repository_details(repository, runtime_path)


def git_log(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
    *,
    remote_status: str = "unverified",
) -> dict[str, Any]:
    """Return a bounded, read-only history for one authorized repository."""

    repository, runtime_path = _authorized_repository(
        project_root, runtime_root, file_roots, repository_path
    )
    output = (
        _git_run(
            repository,
            "log",
            "-z",
            f"--max-count={_GIT_LOG_LIMIT}",
            "--date=short",
            "--format=%H%x00%h%x00%an%x00%ad%x00%s",
        )
        or b""
    )
    fields = output.decode("utf-8", errors="replace").split("\0")
    repository_metadata = _repository_details(repository, runtime_path)
    upstream = repository_metadata.get("upstream")
    local_commit_ids = set()
    if upstream:
        local_output = (
            _git_run(
                repository,
                "log",
                f"--max-count={_GIT_LOG_LIMIT}",
                "--format=%H",
                f"{upstream}..HEAD",
            )
            or b""
        )
        local_commit_ids = {
            commit_id.strip()
            for commit_id in local_output.decode("ascii", errors="ignore").splitlines()
            if commit_id.strip()
        }
    commits = [
        {
            # Without `-z`, Git writes a newline between records even when the
            # custom record format ends in NUL. That newline becomes part of
            # every ID after the first one, so the commit endpoint correctly
            # rejects it as an invalid object ID. Keep the parser defensive for
            # repositories served by older Git versions as well.
            "id": fields[index].strip(),
            "short_id": fields[index + 1].strip(),
            "author": fields[index + 2],
            "date": fields[index + 3],
            "subject": fields[index + 4],
            "local_only": remote_status == "verified" and fields[index].strip() in local_commit_ids,
        }
        for index in range(0, max(0, len(fields) - 1), 5)
        if index + 4 < len(fields) and fields[index].strip()
    ]
    repository_metadata["remote_status"] = remote_status
    return {"repository": repository_metadata, "commits": commits}


def git_commit(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
    commit: str,
) -> dict[str, Any]:
    repository, runtime_path = _authorized_repository(
        project_root, runtime_root, file_roots, repository_path
    )
    object_id = _git_commit(repository, commit)
    metadata = (
        (
            _git_run(
                repository,
                "show",
                "--no-patch",
                "--format=%H%x00%h%x00%an%x00%ae%x00%aI%x00%cn%x00%ce%x00%cI%x00%s%x00%B",
                object_id,
            )
            or b""
        )
        .decode("utf-8", errors="replace")
        .split("\0", 9)
    )
    names = (
        _git_run(
            repository,
            "diff-tree",
            "--root",
            "--no-commit-id",
            "--name-status",
            "-z",
            "-r",
            object_id,
        )
        or b""
    )
    files = []
    fields = names.decode("utf-8", errors="replace").split("\0")
    index = 0
    while index < len(fields):
        status = fields[index]
        index += 1
        if not status:
            continue
        # Renames and copies carry two NUL-delimited paths. The review should
        # use their destination: it is the path `git show <commit> -- <path>`
        # can render, while the source path is only metadata.
        path_count = 2 if status[:1] in {"R", "C"} else 1
        paths = fields[index : index + path_count]
        index += path_count
        path = paths[-1] if paths else ""
        if path and "\x00" not in path:
            files.append({"path": path, "status": status[:1] or "M"})
    return {
        "repository": _repository_details(repository, runtime_path),
        "commit": {
            "id": metadata[0].strip() if metadata else object_id,
            "short_id": metadata[1].strip() if len(metadata) > 1 else object_id[:12],
            "author": metadata[2].strip() if len(metadata) > 2 else "",
            "author_email": metadata[3].strip() if len(metadata) > 3 else "",
            "authored_at": metadata[4].strip() if len(metadata) > 4 else "",
            "committer": metadata[5].strip() if len(metadata) > 5 else "",
            "committer_email": metadata[6].strip() if len(metadata) > 6 else "",
            "committed_at": metadata[7].strip() if len(metadata) > 7 else "",
            "date": metadata[4].strip() if len(metadata) > 4 else "",
            "subject": metadata[8].strip() if len(metadata) > 8 else "",
            "message": metadata[9].rstrip("\n") if len(metadata) > 9 else "",
        },
        "files": files,
    }


def git_file_diff(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
    commit: str,
    path: str,
    cursor: str | None = None,
    page_size: int = _GIT_DIFF_PAGE_BYTES,
) -> dict[str, Any]:
    repository, _ = _authorized_repository(project_root, runtime_root, file_roots, repository_path)
    object_id = _git_commit(repository, commit)
    if (
        not path
        or path.startswith("/")
        or "\x00" in path
        or any(part in {"", ".", ".."} for part in PurePosixPath(path).parts)
    ):
        raise DomainError("AGENT_WORKSPACE_GIT_PATH_INVALID", "Git 文件路径无效", 422)
    changed = (
        _git_run(
            repository,
            "diff-tree",
            "--root",
            "--no-commit-id",
            "--name-only",
            "-z",
            "-r",
            object_id,
        )
        or b""
    )
    if path not in changed.decode("utf-8", errors="replace").split("\0"):
        raise DomainError("AGENT_WORKSPACE_GIT_PATH_INVALID", "文件不属于该 Git 提交", 422)
    start, old_line, new_line, continued_hunk = (
        _decode_git_diff_cursor(cursor, repository, object_id, path)
        if cursor
        else (0, 0, 0, False)
    )
    page, index, old_position, new_position, has_more, next_continued_hunk = (
        _stream_git_diff_page(
            repository,
            object_id,
            path,
            start=start,
            old_line=old_line,
            new_line=new_line,
            continued_hunk=continued_hunk,
            first_page=cursor is None,
            page_size=page_size,
        )
    )
    next_cursor = (
        _encode_git_diff_cursor(
            repository,
            object_id,
            path,
            index,
            old_position,
            new_position,
            next_continued_hunk,
        )
        if has_more
        else None
    )
    return {
        "path": path,
        "diff": page.decode("utf-8", errors="replace"),
        "truncated": next_cursor is not None,
        "next_cursor": next_cursor,
        "hunk_too_large": False,
        "continued_hunk": continued_hunk,
    }


def _git_changed_files(repository: Path, *, staged: bool) -> list[dict[str, str]]:
    arguments = ["diff", "--name-status", "-z", "--find-renames"]
    if staged:
        arguments.append("--cached")
    output = _git_run(repository, *arguments) or b""
    fields = output.decode("utf-8", errors="replace").split("\0")
    files: list[dict[str, str]] = []
    index = 0
    while index < len(fields):
        status = fields[index]
        index += 1
        if not status:
            continue
        path_count = 2 if status[:1] in {"R", "C"} else 1
        paths = fields[index : index + path_count]
        index += path_count
        path = paths[-1] if paths else ""
        if path:
            files.append({"path": path, "status": status[:1] or "M"})
    return files


def git_working_changes(
    project_root: Path, runtime_root: str, file_roots: tuple[str, ...], repository_path: str
) -> dict[str, Any]:
    """Return staged and unstaged files without mutating the repository."""

    repository, runtime_path = _authorized_repository(
        project_root, runtime_root, file_roots, repository_path
    )
    staged = _git_changed_files(repository, staged=True)
    unstaged = _git_changed_files(repository, staged=False)
    untracked = _git_run(repository, "ls-files", "--others", "--exclude-standard", "-z") or b""
    # Git can report an unmerged path as both U and M in the working diff,
    # and as U in the index diff. It belongs only to the unresolved worktree.
    unmerged = {item["path"] for item in staged + unstaged if item["status"] == "U"}
    staged = [
        item for item in staged
        if item["path"] not in unmerged and not _is_private_upload_path(item["path"])
    ]
    unstaged = [
        item for item in unstaged
        if item["path"] not in unmerged and not _is_private_upload_path(item["path"])
    ]
    unstaged.extend(
        {"path": path, "status": "U"} for path in unmerged if not _is_private_upload_path(path)
    )
    unstaged.extend(
        {"path": path, "status": "?"}
        for path in untracked.decode("utf-8", errors="replace").split("\0")
        if path and not _is_private_upload_path(path)
    )
    return {
        "repository": _repository_details(repository, runtime_path),
        "staged": sorted(staged, key=lambda item: item["path"]),
        "unstaged": sorted(unstaged, key=lambda item: item["path"]),
    }


def _git_working_kind(value: str) -> str:
    kind = value.upper()
    if kind not in {"STAGED", "UNSTAGED"}:
        raise DomainError("AGENT_WORKSPACE_GIT_CHANGE_KIND_INVALID", "Git 本地改动类型无效", 422)
    return kind


def _git_relative_path(path: str) -> str:
    if (
        not path
        or path.startswith("/")
        or "\x00" in path
        or any(part in {"", ".", ".."} for part in PurePosixPath(path).parts)
    ):
        raise DomainError("AGENT_WORKSPACE_GIT_PATH_INVALID", "Git 文件路径无效", 422)
    return path


def _git_untracked_diff(repository: Path, path: str) -> bytes | None:
    try:
        result = subprocess.run(
            ["git", "diff", "--no-index", "--", "/dev/null", path],
            cwd=repository,
            capture_output=True,
            check=False,
            env={"PATH": os.defpath},
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode in {0, 1} else None


def git_working_file_diff(
    project_root: Path,
    runtime_root: str,
    file_roots: tuple[str, ...],
    repository_path: str,
    kind: str,
    path: str,
) -> dict[str, Any]:
    """Return a bounded read-only Diff for one staged or unstaged file."""

    repository, _ = _authorized_repository(project_root, runtime_root, file_roots, repository_path)
    selected_kind = _git_working_kind(kind)
    selected_path = _git_relative_path(path)
    changes = git_working_changes(project_root, runtime_root, file_roots, repository_path)
    group = changes["staged" if selected_kind == "STAGED" else "unstaged"]
    selected = next((item for item in group if item["path"] == selected_path), None)
    if selected is None:
        raise DomainError(
            "AGENT_WORKSPACE_GIT_CHANGE_NOT_FOUND", "文件不属于所选本地改动", 422
        )
    if selected_kind == "STAGED":
        output = _git_run(
            repository, "diff", "--cached", "--no-ext-diff", "--", selected_path
        )
    elif selected["status"] == "?":
        output = _git_untracked_diff(repository, selected_path)
    elif selected["status"] == "U":
        # Compare the worktree with index stage 2 (ours). The default combined
        # patch has two parents and cannot be shown as an ordinary two-pane diff.
        output = _git_run(repository, "diff", "--ours", "--no-ext-diff", "--", selected_path)
    else:
        output = _git_run(repository, "diff", "--no-ext-diff", "--", selected_path)
    value = output or b""
    return {
        "path": selected_path,
        "diff": value[:_GIT_DIFF_LIMIT].decode("utf-8", errors="replace"),
        "truncated": len(value) > _GIT_DIFF_LIMIT,
        "conflicted": selected["status"] == "U",
    }


def _scope_repositories(
    project_root: Path, runtime_workspace_root: str, file_roots: tuple[str, ...]
) -> list[tuple[Path, str]]:
    """Find repositories intersecting the visible scope, including an owning parent repo."""

    started_at = time.monotonic()
    outcome = "error"
    found: dict[Path, str] = {}
    try:
        for runtime_root in file_roots:
            host_root = (
                project_root
                if runtime_root == runtime_workspace_root
                else _host_path(
                    project_root, runtime_workspace_root, runtime_root, require_file=False
                )
            )
            current = host_root
            while current.is_relative_to(project_root):
                if (current / ".git").is_dir() or (current / ".git").is_file():
                    relative = current.relative_to(project_root).as_posix()
                    found[current] = (
                        runtime_workspace_root
                        if relative == "."
                        else f"{runtime_workspace_root}/{relative}"
                    )
                    break
                if current == project_root:
                    break
                current = current.parent
            for directory, directory_names, _ in os.walk(host_root, followlinks=False):
                current_path = Path(directory)
                if (current_path / ".git").is_dir() or (current_path / ".git").is_file():
                    relative = current_path.relative_to(project_root).as_posix()
                    found[current_path] = (
                        runtime_workspace_root
                        if relative == "."
                        else f"{runtime_workspace_root}/{relative}"
                    )
                directory_names[:] = [
                    name
                    for name in directory_names
                    if not name.startswith(".") and not (current_path / name).is_symlink()
                ]
                if len(found) >= 100:
                    break
        outcome = "ok"
        return sorted(found.items(), key=lambda item: item[1])
    finally:
        if metrics := current_metrics():
            metrics.observe_operation(
                "agent_workspace.repository_discovery",
                time.monotonic() - started_at,
                outcome=outcome,
                items=len(found),
            )


def _working_directory(
    db: Session,
    workspace_id: str,
    work_directory_id: str | None,
    binding_id: str | None,
    *,
    allow_provisioning: bool = False,
) -> tuple[str, dict[str, Any] | None]:
    if binding_id and work_directory_id:
        raise DomainError(
            "AGENT_WORKSPACE_SCOPE_AMBIGUOUS",
            "不能同时指定会话与工作目录",
            422,
        )
    if binding_id:
        query = select(AgentConversationBinding).where(
            AgentConversationBinding.id == binding_id,
            AgentConversationBinding.workspace_id == workspace_id,
        )
        if not allow_provisioning:
            query = query.where(AgentConversationBinding.lifecycle == "ACTIVE")
        binding = db.scalar(query)
        if binding is None:
            raise DomainError("AGENT_CONVERSATION_NOT_FOUND", "会话不存在或已删除", 404)
        require_ordinary_binding(db, binding)
        return binding.working_directory or user_runtime_project_root(workspace_id), None
    if not work_directory_id:
        return user_runtime_project_root(workspace_id), None
    directory = work_directories.get_work_directory(db, workspace_id, work_directory_id)
    # A browser draft contains only an ID. Revalidate the active directory and
    # its real project-tree path before exposing it to file or terminal APIs.
    _, working_directory = work_directories.conversation_context(
        db, workspace_id, work_directory_id
    )
    return working_directory, directory


def _scope_details(
    db: Session,
    workspace_id: str,
    work_directory_id: str | None,
    binding_id: str | None,
    directory: dict[str, Any] | None,
) -> dict[str, str]:
    """Return the server-owned product scope without inferring it from a path."""

    if directory is not None:
        return {
            "kind": "WORK_DIRECTORY",
            "id": str(directory["id"]),
            "display_name": str(directory["display_name"]),
        }
    if binding_id:
        selected = db.execute(
            select(AgentWorkDirectory.id, AgentWorkDirectory.display_name)
            .join(
                AgentWorkDirectoryVersion,
                AgentWorkDirectoryVersion.work_directory_id == AgentWorkDirectory.id,
            )
            .join(
                AgentConversationBinding,
                AgentConversationBinding.work_directory_version_id == AgentWorkDirectoryVersion.id,
            )
            .where(
                AgentConversationBinding.id == binding_id,
                AgentConversationBinding.workspace_id == workspace_id,
            )
        ).one_or_none()
        if selected is not None:
            return {
                "kind": "WORK_DIRECTORY",
                "id": selected.id,
                "display_name": selected.display_name,
            }
    if work_directory_id:
        # `_working_directory` already rejects missing or archived IDs. This is
        # defensive only and must not invent a name from the filesystem path.
        raise DomainError("AGENT_WORK_DIRECTORY_NOT_FOUND", "工作目录不存在", 404)
    return {"kind": "ROOT", "display_name": "根工作区"}


def _file_scope_roots(
    db: Session,
    workspace_id: str,
    work_directory_id: str | None,
    binding_id: str | None,
    directory: dict[str, Any] | None,
    *,
    allow_provisioning: bool = False,
) -> tuple[str, ...]:
    """Resolve file roots independently from OpenHands' single working directory."""

    version_id: str | None = None
    if directory is not None:
        version_id = str(directory["current_version"]["id"])
    elif binding_id:
        query = select(AgentConversationBinding.work_directory_version_id).where(
            AgentConversationBinding.id == binding_id,
            AgentConversationBinding.workspace_id == workspace_id,
        )
        if not allow_provisioning:
            query = query.where(AgentConversationBinding.lifecycle == "ACTIVE")
        version_id = db.scalar(query)
    elif work_directory_id:
        raise DomainError("AGENT_WORK_DIRECTORY_NOT_FOUND", "工作目录不存在", 404)
    user_root = user_runtime_project_root(workspace_id)
    if version_id is None:
        return (user_root,)
    relative_paths = tuple(
        db.scalars(
            select(AgentWorkDirectoryPath.relative_path)
            .where(AgentWorkDirectoryPath.version_id == version_id)
            .order_by(AgentWorkDirectoryPath.position)
        )
    )
    if not relative_paths:
        raise DomainError("AGENT_WORK_DIRECTORY_VERSION_MISSING", "工作目录版本数据不完整", 409)
    return tuple(f"{user_root}/{path}" for path in relative_paths)


def validate_message_workspace_references(
    db: Session,
    workspace_id: str,
    references: tuple[dict[str, str], ...],
    *,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
    allow_provisioning: bool = False,
) -> tuple[dict[str, str], ...]:
    """Authorize local file or directory references without creating uploads."""

    _workspace(db, workspace_id)
    _working_directory_path, directory = _working_directory(
        db,
        workspace_id,
        work_directory_id,
        binding_id,
        allow_provisioning=allow_provisioning,
    )
    roots = _file_scope_roots(
        db,
        workspace_id,
        work_directory_id,
        binding_id,
        directory,
        allow_provisioning=allow_provisioning,
    )
    project_root = _project_root(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    normalized: list[dict[str, Any]] = []
    for reference in references:
        path = reference["path"]
        kind = reference["kind"]
        candidate = _host_path(project_root, runtime_root, path, require_file=kind == "file")
        if not any(path == root or path.startswith(root.rstrip("/") + "/") for root in roots):
            raise DomainError("AGENT_WORKSPACE_REFERENCE_INVALID", "引用不在当前工作区范围内", 422)
        if kind == "directory" and not candidate.is_dir():
            raise DomainError("AGENT_WORKSPACE_REFERENCE_INVALID", "引用目录已不存在", 422)
        if kind == "file" and not candidate.is_file():
            raise DomainError("AGENT_WORKSPACE_REFERENCE_INVALID", "引用文件已不存在", 422)
        value: dict[str, Any] = {"path": path, "kind": kind, "display_name": candidate.name}
        if reference.get("selection") is not None:
            value["selection"] = reference["selection"]
            value["relative_path"] = PurePosixPath(path).relative_to(runtime_root).as_posix()
        normalized.append(value)
    return tuple(normalized)


def _scoped_workspace_entries(
    project_root: Path,
    runtime_root: str,
    working_directory: str,
    file_roots: tuple[str, ...],
) -> list[dict[str, Any]]:
    if len(file_roots) == 1 and file_roots[0] == working_directory:
        return _workspace_entries(project_root, runtime_root, working_directory)
    entries: list[dict[str, Any]] = []
    for root in file_roots:
        entries.append({"path": root, "kind": "directory", "size": 0})
        entries.extend(_workspace_entries(project_root, runtime_root, root))
        if len(entries) >= _MAX_INDEX_ENTRIES:
            break
    return entries[:_MAX_INDEX_ENTRIES]


def _bound_attachment_entries(
    db: Session, binding_id: str | None, project_root: Path, runtime_root: str
) -> list[dict[str, Any]]:
    """Return only files explicitly attached to the requested conversation.

    Attachments live under the shared upload directory, which may be outside a
    frozen work-directory scope.  Their database binding is the additional
    authorization boundary; this must never become a general uploads allowlist.
    """

    if binding_id is None:
        return []
    attachments = db.scalars(
        select(AgentConversationMessageAttachment).where(
            AgentConversationMessageAttachment.binding_id == binding_id
        )
    ).all()
    entries: list[dict[str, Any]] = []
    for attachment in attachments:
        try:
            host_path = _host_path(project_root, runtime_root, attachment.path, require_file=True)
            size = host_path.stat().st_size
        except (DomainError, OSError):
            continue
        entries.append({"path": attachment.path, "kind": "file", "size": size})
    return entries


def _is_bound_attachment(db: Session, binding_id: str | None, path: str) -> bool:
    if binding_id is None:
        return False
    return (
        db.scalar(
            select(AgentConversationMessageAttachment.id).where(
                AgentConversationMessageAttachment.binding_id == binding_id,
                AgentConversationMessageAttachment.path == path,
            )
        )
        is not None
    )


def _is_draft_attachment(
    db: Session, workspace_id: str, owner_id: str | None, path: str
) -> bool:
    if owner_id is None:
        return False
    owner = assert_attachment_owner_unbound(
        db,
        owner_id,
        host_kind="AGENT_WORKSPACE",
        host_id=workspace_id,
    )
    matched = ATTACHMENT_PATH.fullmatch(path)
    return matched is not None and matched.group("owner") == owner


def _subtree_has_bound_attachment(db: Session, workspace_id: str, path: str) -> bool:
    """Keep every conversation attachment out of recursive removal.

    Workspace files are shared between conversations.  Checking only the
    currently displayed binding would allow one conversation to delete a file
    still referenced by another, so the protection deliberately spans all
    bindings in this workspace.
    """

    return (
        db.scalar(
            select(AgentConversationMessageAttachment.id)
            .join(
                AgentConversationBinding,
                AgentConversationBinding.id == AgentConversationMessageAttachment.binding_id,
            )
            .where(
                AgentConversationBinding.workspace_id == workspace_id,
                (AgentConversationMessageAttachment.path == path)
                | AgentConversationMessageAttachment.path.startswith(path.rstrip("/") + "/"),
            )
        )
        is not None
    )


_PRIVATE_ATTACHMENT_PATH = re.compile(
    r"^/runtime/workspace/(?:project/(?:users/)?[0-9a-f-]{36}|project|[0-9a-f-]{36})(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*/(?:\.uploads|uploads)/"
    r"(?P<owner>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})-"
    r"[0-9a-f]{32}(?:--[A-Za-z0-9][A-Za-z0-9._-]{0,180})?$"
)


def _attachment_media_metadata(
    db: Session, binding_id: str | None, path: str
) -> tuple[str, str] | None:
    """Return trusted display metadata for a conversation-private upload.

    Historical uploads used opaque paths with no suffix.  Their persisted
    attachment projection is therefore the authoritative MIME type and
    download filename; filesystem guessing is only appropriate for normal
    workspace files.
    """

    if binding_id is None:
        return None
    attachment = db.scalar(
        select(AgentConversationMessageAttachment)
        .where(
            AgentConversationMessageAttachment.binding_id == binding_id,
            AgentConversationMessageAttachment.path == path,
        )
        .order_by(AgentConversationMessageAttachment.created_at.desc())
    )
    if attachment is None:
        return None
    return attachment.filename, attachment.mime_type


def delete_bound_attachment_files(db: Session, workspace_id: str, binding_id: str) -> None:
    """Best-effort cleanup of a deleted conversation's private attachments."""

    paths = db.scalars(
        select(AgentConversationMessageAttachment.path)
        .where(AgentConversationMessageAttachment.binding_id == binding_id)
        .distinct()
    ).all()
    project_root = _project_root(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    private_paths = set(paths)
    try:
        private_paths.update(
            str(PurePosixPath(runtime_root) / candidate.relative_to(project_root).as_posix())
            for candidate in project_root.rglob(f"{binding_id}-*")
            if candidate.is_file()
        )
    except OSError:
        pass
    for path in private_paths:
        matched = _PRIVATE_ATTACHMENT_PATH.fullmatch(path)
        if matched is None or matched.group("owner") != binding_id:
            continue
        # Do not remove an object if an unexpected historical projection shares it.
        referenced_elsewhere = db.scalar(
            select(AgentConversationMessageAttachment.id).where(
                AgentConversationMessageAttachment.binding_id != binding_id,
                AgentConversationMessageAttachment.path == path,
            )
        )
        if referenced_elsewhere is not None:
            continue
        try:
            _host_path(project_root, runtime_root, path, require_file=True).unlink()
        except (DomainError, OSError):
            # The conversation deletion has already succeeded upstream. Missing
            # files and transient storage cleanup failures must not resurrect it.
            continue
    db.flush()


def browser_resource_details(
    db: Session,
    workspace_id: str,
    *,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
) -> tuple[str, str]:
    """Authorize the current workspace scope before exposing its Runtime proxy."""

    _workspace(db, workspace_id)
    _working_directory(db, workspace_id, work_directory_id, binding_id)
    return agent_sessions.conversations.terminal_resource_details(db, workspace_id)


def terminal_details(
    db: Session,
    workspace_id: str,
    *,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
) -> tuple[str, str, str, str]:
    """Resolve the only directory a workspace terminal may start in.

    The browser never supplies a filesystem path.  A bound conversation keeps its
    frozen working directory, while an unsent draft can only use an active work
    directory selected by its server-side identifier.
    """
    _workspace(db, workspace_id)
    working_directory, _ = _working_directory(db, workspace_id, work_directory_id, binding_id)
    session_service = agent_sessions.conversations
    resource_name, resource_id, container_id = session_service.terminal_container_details(
        db, workspace_id
    )
    return resource_name, resource_id, working_directory, container_id


def details(
    db: Session,
    workspace_id: str,
    *,
    work_directory_id: str | None = None,
    binding_id: str | None = None,
    full_index: bool = False,
) -> dict[str, Any]:
    _workspace(db, workspace_id)
    working_directory, directory = _working_directory(
        db, workspace_id, work_directory_id, binding_id
    )
    scope = _scope_details(db, workspace_id, work_directory_id, binding_id, directory)
    file_roots = _file_scope_roots(db, workspace_id, work_directory_id, binding_id, directory)
    project_root = _project_root(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    try:
        session_service = agent_sessions.conversations
        _, _, container_id = session_service.terminal_container_details(db, workspace_id)
        container_short_id = container_id.removeprefix("sha256:")[:12]
    except DomainError:
        container_short_id = None
    return {
        "root": runtime_root,
        "scope": scope,
        "working_directory": working_directory,
        "work_directory": directory,
        # Full indexing is retained only for explicit directory-management
        # and reference-picker actions. Normal session and drawer hydration
        # uses the directory endpoint, which reads direct children on demand.
        "files": (
            list(
                {
                    entry["path"]: entry
                    for entry in (
                        _scoped_workspace_entries(
                            project_root, runtime_root, working_directory, file_roots
                        )
                        + _bound_attachment_entries(db, binding_id, project_root, runtime_root)
                    )
                }.values()
            )
            if full_index
            else []
        ),
        # Git discovery is deliberately not coupled to either the lightweight
        # workspace summary or a full file index. The Git panel has its own
        # explicit endpoint so opening a reference picker cannot recursively
        # scan repositories or run branch/HEAD/remote commands.
        "repositories": [],
        "runtime": {"container_id": container_short_id},
        "ide": {
            "workspace_path": working_directory,
            "gateway": agent_sessions.ssh_remote_descriptor(
                project_root,
                working_directory,
                runtime_mount_root=PurePosixPath(runtime_root),
            ),
        },
    }


def _git_scope(
    db: Session, workspace_id: str, work_directory_id: str | None, binding_id: str | None
) -> tuple[Path, str, tuple[str, ...]]:
    _workspace(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    _, directory = _working_directory(db, workspace_id, work_directory_id, binding_id)
    return (
        _project_root(db, workspace_id),
        runtime_root,
        _file_scope_roots(db, workspace_id, work_directory_id, binding_id, directory),
    )


def git_repositories(
    db: Session,
    workspace_id: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> list[dict[str, str]]:
    """Discover safe repository metadata only after an explicit Git-panel request."""

    project_root, runtime_root, file_roots = _git_scope(
        db, workspace_id, work_directory_id, binding_id
    )
    return [
        _repository_details(host_repository, runtime_path)
        for host_repository, runtime_path in _scope_repositories(
            project_root, runtime_root, file_roots
        )
    ]


def git_history(
    db: Session,
    workspace_id: str,
    repository_path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, file_roots = _git_scope(
        db, workspace_id, work_directory_id, binding_id
    )
    from flowweave.modules.agent_workspaces.application.git_settings import _workspace_handle

    try:
        handle = _workspace_handle(db, workspace_id)
    except DomainError:
        return git_log(project_root, runtime_root, file_roots, repository_path)
    return runtime_git_history(handle, project_root, runtime_root, file_roots, repository_path)


def sync_git_repository(
    db: Session,
    workspace_id: str,
    repository_path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, file_roots = _git_scope(
        db, workspace_id, work_directory_id, binding_id
    )
    from flowweave.modules.agent_workspaces.application.git_settings import _workspace_handle

    return runtime_git_sync(
        _workspace_handle(db, workspace_id), project_root, runtime_root, file_roots, repository_path
    )


def list_git_branches(
    db: Session,
    workspace_id: str,
    repository_path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    scope = _git_scope(db, workspace_id, work_directory_id, binding_id)
    return git_branches(*scope, repository_path)


def switch_git_branch(
    db: Session,
    workspace_id: str,
    repository_path: str,
    ref: str,
    expected_head: str,
    expected_ref: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    from flowweave.modules.agent_workspaces.application.git_settings import _workspace_handle

    scope = _git_scope(db, workspace_id, work_directory_id, binding_id)
    return runtime_git_switch(
        _workspace_handle(db, workspace_id),
        *scope,
        repository_path,
        ref,
        expected_head,
        expected_ref,
    )


def git_commit_details(
    db: Session,
    workspace_id: str,
    repository_path: str,
    commit: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, file_roots = _git_scope(
        db, workspace_id, work_directory_id, binding_id
    )
    return git_commit(project_root, runtime_root, file_roots, repository_path, commit)


def git_commit_file_diff(
    db: Session,
    workspace_id: str,
    repository_path: str,
    commit: str,
    path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
    cursor: str | None = None,
    page_size: int = _GIT_DIFF_PAGE_BYTES,
) -> dict[str, Any]:
    project_root, runtime_root, file_roots = _git_scope(
        db, workspace_id, work_directory_id, binding_id
    )
    return git_file_diff(
        project_root, runtime_root, file_roots, repository_path, commit, path, cursor, page_size
    )


def git_changes(
    db: Session,
    workspace_id: str,
    repository_path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, file_roots = _git_scope(
        db, workspace_id, work_directory_id, binding_id
    )
    return git_working_changes(project_root, runtime_root, file_roots, repository_path)


def git_change_file_diff(
    db: Session,
    workspace_id: str,
    repository_path: str,
    kind: str,
    path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    project_root, runtime_root, file_roots = _git_scope(
        db, workspace_id, work_directory_id, binding_id
    )
    return git_working_file_diff(
        project_root, runtime_root, file_roots, repository_path, kind, path
    )


def download(
    db: Session,
    workspace_id: str,
    path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
    draft_attachment_owner_id: str | None = None,
    *,
    preview: bool = False,
    offset: int = 0,
    include_hidden: bool = False,
) -> Any:
    _workspace(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    parsed = PurePosixPath(path)
    if (
        not path.startswith(runtime_root + "/")
        or parsed.as_posix() != path
        or ".." in parsed.parts
        or any(part in {".git", ".openhands"} for part in parsed.parts)
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在工作区范围内", 422)
    _, directory = _working_directory(db, workspace_id, work_directory_id, binding_id)
    file_roots = _file_scope_roots(db, workspace_id, work_directory_id, binding_id, directory)
    in_workspace_scope = any(
        path == root or path.startswith(root.rstrip("/") + "/") for root in file_roots
    )
    if (
        not in_workspace_scope
        and not _is_bound_attachment(db, binding_id, path)
        and not _is_draft_attachment(db, workspace_id, draft_attachment_owner_id, path)
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在当前工作目录范围内", 422)
    automation_workspace = any(
        root != runtime_root and root.startswith(runtime_root + "/.flowweave/automations/")
        for root in file_roots
    )
    host_path = _host_path(
        _project_root(db, workspace_id),
        runtime_root,
        path,
        require_file=True,
        allow_automation_workspace=automation_workspace,
        allow_hidden=include_hidden,
    )
    try:
        size = host_path.stat().st_size
    except OSError as exc:
        raise DomainError("AGENT_WORKSPACE_FILE_UNAVAILABLE", "文件暂时无法读取", 503) from exc
    if offset < 0 or offset > size:
        raise DomainError("AGENT_WORKSPACE_PREVIEW_OFFSET_INVALID", "文件预览位置无效", 422)
    try:
        if preview:
            content = _preview_chunk(host_path, offset, size)
        else:
            content = host_path.read_bytes()
    except OSError as exc:
        raise DomainError("AGENT_WORKSPACE_FILE_UNAVAILABLE", "文件暂时无法读取", 503) from exc
    attachment_metadata = _attachment_media_metadata(db, binding_id, path)
    filename, content_type = attachment_metadata or (
        host_path.name,
        mimetypes.guess_type(host_path.name)[0] or "application/octet-stream",
    )
    next_offset = offset + len(content) if preview and offset + len(content) < size else None
    return RuntimeWorkspaceFile(
        filename=filename,
        content_type=content_type,
        content=content,
        total_size=size if preview else None,
        next_offset=next_offset,
    )


def delete_entries(
    db: Session,
    workspace_id: str,
    paths: tuple[str, ...],
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> list[str]:
    """Remove selected file/directory trees from the authorized scope."""
    if not paths:
        raise DomainError("AGENT_WORKSPACE_DELETE_EMPTY", "请选择要删除的文件或目录", 422)
    if len(set(paths)) > 100:
        raise DomainError("AGENT_WORKSPACE_DELETE_TOO_MANY", "一次最多删除 100 项", 422)
    _workspace(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    _, directory = _working_directory(db, workspace_id, work_directory_id, binding_id)
    roots = _file_scope_roots(db, workspace_id, work_directory_id, binding_id, directory)
    project_root = _project_root(db, workspace_id)
    candidates: list[tuple[str, Path]] = []
    for path in sorted(set(paths), key=lambda value: (value.count("/"), value)):
        parsed = PurePosixPath(path)
        if (
            not path.startswith(runtime_root + "/")
            or parsed.as_posix() != path
            or ".." in parsed.parts
            or any(part in {".git", ".openhands"} or part.startswith(".") for part in parsed.parts)
            or path in roots
            or not any(path.startswith(root.rstrip("/") + "/") for root in roots)
            or _is_bound_attachment(db, binding_id, path)
        ):
            raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在当前工作目录范围内", 422)
        candidate = _host_path(project_root, runtime_root, path, require_file=False)
        metadata = candidate.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not (
            stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode)
        ):
            raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "只能删除普通文件或目录", 422)
        candidates.append((path, candidate))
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
            raise DomainError("AGENT_WORKSPACE_DELETE_FAILED", "删除工作区文件失败", 503) from exc
    return [path for path, _ in selected]


def delete_entry(
    db: Session,
    workspace_id: str,
    path: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
    *,
    recursive: bool = False,
) -> None:
    """Delete a user-visible ordinary file or a verified directory subtree."""
    _workspace(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    parsed = PurePosixPath(path)
    if (
        path == runtime_root
        or not path.startswith(runtime_root + "/")
        or parsed.as_posix() != path
        or ".." in parsed.parts
        or any(part.startswith(".") for part in parsed.parts)
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在工作区范围内", 422)
    _, directory = _working_directory(db, workspace_id, work_directory_id, binding_id)
    file_roots = _file_scope_roots(db, workspace_id, work_directory_id, binding_id, directory)
    if path in file_roots or not any(
        path == root or path.startswith(root.rstrip("/") + "/") for root in file_roots
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "文件路径不在当前工作目录范围内", 422)
    if _subtree_has_bound_attachment(db, workspace_id, path):
        raise DomainError("AGENT_WORKSPACE_ATTACHMENT_PROTECTED", "会话附件不能从文件栏删除", 409)
    host_path = _host_path(_project_root(db, workspace_id), runtime_root, path, require_file=False)

    def validate_tree(target: Path) -> None:
        try:
            children = list(os.scandir(target))
        except OSError as exc:
            raise DomainError("AGENT_WORKSPACE_DELETE_FAILED", "目录暂时无法删除", 409) from exc
        for child in children:
            try:
                mode = child.stat(follow_symlinks=False).st_mode
            except OSError as exc:
                raise DomainError("AGENT_WORKSPACE_DELETE_FAILED", "目录暂时无法删除", 409) from exc
            if stat.S_ISLNK(mode) or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "目录包含不能删除的特殊文件", 422)
            if stat.S_ISDIR(mode):
                validate_tree(Path(child.path))

    def remove_tree(target: Path) -> None:
        for child in os.scandir(target):
            child_path = Path(child.path)
            if child.is_dir(follow_symlinks=False):
                remove_tree(child_path)
            else:
                child_path.unlink()
        target.rmdir()

    try:
        mode = host_path.lstat().st_mode
        if stat.S_ISLNK(mode):
            raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "不能删除符号链接", 422)
        if stat.S_ISREG(mode):
            host_path.unlink()
        elif stat.S_ISDIR(mode):
            if recursive:
                # Reject unsafe descendants before any entry is removed.  This
                # keeps a malformed tree fail-closed instead of deleting a
                # prefix and only then discovering a protected node.
                validate_tree(host_path)
                remove_tree(host_path)
            else:
                host_path.rmdir()
        else:
            raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "只能删除普通文件或目录", 422)
    except OSError as exc:
        raise DomainError(
            "AGENT_WORKSPACE_DELETE_FAILED", "文件删除失败；目录必须为空或选择递归删除。", 409
        ) from exc


def validate_uploaded_file_target(
    db: Session,
    workspace_id: str,
    parent_path: str | None,
    filename: str,
    *,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> str:
    """Authorize an upload target without mutating the workspace."""

    _workspace(db, workspace_id)
    working_directory, directory = _working_directory(db, workspace_id, work_directory_id, binding_id)
    parent_path = parent_path or working_directory
    runtime_root = _runtime_root(workspace_id)
    filename = filename.strip()
    if not filename or filename in {".", ".."} or filename.startswith(".") or "/" in filename or "\\" in filename:
        raise DomainError("AGENT_WORKSPACE_ENTRY_NAME_INVALID", "名称必须是非隐藏的单级文件名", 422)
    parsed = PurePosixPath(parent_path)
    if parent_path != runtime_root and (
        not parent_path.startswith(runtime_root + "/")
        or parsed.as_posix() != parent_path
        or ".." in parsed.parts
        or any(part.startswith(".") for part in parsed.parts)
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "父目录不在工作区范围内", 422)
    file_roots = _file_scope_roots(db, workspace_id, work_directory_id, binding_id, directory)
    if not any(parent_path == root or parent_path.startswith(root.rstrip("/") + "/") for root in file_roots):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "父目录不在当前工作目录范围内", 422)
    project_root = _project_root(db, workspace_id)
    parent = project_root if parent_path == runtime_root else _host_path(project_root, runtime_root, parent_path, require_file=False)
    try:
        parent_mode = parent.lstat().st_mode
    except OSError as exc:
        raise DomainError("AGENT_WORKSPACE_FILE_NOT_FOUND", "父目录不存在", 404) from exc
    if stat.S_ISLNK(parent_mode) or not stat.S_ISDIR(parent_mode):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "父路径不是可用目录", 422)
    return parent_path


def write_uploaded_file(
    db: Session,
    workspace_id: str,
    parent_path: str,
    filename: str,
    content: bytes,
    *,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> str:
    """Persist one completed browser upload in an authorized ordinary directory."""

    parent_path = validate_uploaded_file_target(
        db, workspace_id, parent_path, filename, binding_id=binding_id, work_directory_id=work_directory_id
    )
    project_root = _project_root(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    parent = project_root if parent_path == runtime_root else _host_path(project_root, runtime_root, parent_path, require_file=False)
    target = parent / filename.strip()
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
    except FileExistsError as exc:
        raise DomainError("AGENT_WORKSPACE_ENTRY_EXISTS", "同名文件或目录已存在", 409) from exc
    except OSError as exc:
        raise DomainError("AGENT_WORKSPACE_CREATE_FAILED", "工作区文件写入失败", 503) from exc
    return f"{parent_path.rstrip('/')}/{filename.strip()}"


def create_entry(
    db: Session,
    workspace_id: str,
    parent_path: str,
    name: str,
    kind: str,
    binding_id: str | None = None,
    work_directory_id: str | None = None,
) -> None:
    """Create an empty ordinary file or directory in the authorized scope."""

    _workspace(db, workspace_id)
    runtime_root = _runtime_root(workspace_id)
    name = name.strip()
    if not name or name in {".", ".."} or name.startswith(".") or "/" in name or "\\" in name:
        raise DomainError("AGENT_WORKSPACE_ENTRY_NAME_INVALID", "名称必须是非隐藏的单级文件名", 422)
    if kind not in {"FILE", "DIRECTORY"}:
        raise DomainError("AGENT_WORKSPACE_ENTRY_KIND_INVALID", "只支持创建文件或目录", 422)
    parsed = PurePosixPath(parent_path)
    if parent_path != runtime_root and (
        not parent_path.startswith(runtime_root + "/")
        or parsed.as_posix() != parent_path
        or ".." in parsed.parts
        or any(part.startswith(".") for part in parsed.parts)
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "父目录不在工作区范围内", 422)
    _, directory = _working_directory(db, workspace_id, work_directory_id, binding_id)
    file_roots = _file_scope_roots(db, workspace_id, work_directory_id, binding_id, directory)
    if not any(
        parent_path == root or parent_path.startswith(root.rstrip("/") + "/") for root in file_roots
    ):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "父目录不在当前工作目录范围内", 422)
    project_root = _project_root(db, workspace_id)
    # `_host_path` intentionally accepts only descendants of `runtime_root`,
    # while the workspace root itself is also a valid parent for a new entry.
    # Resolve that root directly after the preceding scope checks rather than
    # passing it through the descendant-only helper.
    parent = (
        project_root
        if parent_path == runtime_root
        else _host_path(project_root, runtime_root, parent_path, require_file=False)
    )
    try:
        parent_mode = parent.lstat().st_mode
    except OSError as exc:
        raise DomainError("AGENT_WORKSPACE_FILE_NOT_FOUND", "父目录不存在", 404) from exc
    if stat.S_ISLNK(parent_mode) or not stat.S_ISDIR(parent_mode):
        raise DomainError("AGENT_WORKSPACE_PATH_INVALID", "父路径不是可用目录", 422)
    target = parent / name
    try:
        if kind == "DIRECTORY":
            target.mkdir(mode=0o700)
        else:
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
    except FileExistsError as exc:
        raise DomainError("AGENT_WORKSPACE_ENTRY_EXISTS", "同名文件或目录已存在", 409) from exc
    except OSError as exc:
        raise DomainError("AGENT_WORKSPACE_CREATE_FAILED", "文件或目录创建失败", 409) from exc

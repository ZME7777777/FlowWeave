from __future__ import annotations

import asyncio
import base64
import io
import json
import subprocess
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from flowweave.bootstrap.runtime_provider import RuntimeProviderResourceWrite
from flowweave.bootstrap.settings import Settings
from flowweave.modules.agent_sessions.application import (
    history_integration,
    resumable_attachments,
    sidebar_conversations,
)
from flowweave.modules.agent_sessions.application import search as conversation_search
from flowweave.modules.agent_sessions.application.host import (
    READ_SESSIONS,
    AgentSessionHostContext,
)
from flowweave.modules.agent_sessions.infrastructure.models import (
    AgentAttachmentUpload,
    AgentAttachmentUploadPart,
    AgentConversationMessageAttachment,
)
from flowweave.modules.agent_workspaces.application import (
    conversations,
    titles,
    work_directories,
    workspace,
)
from flowweave.modules.agent_workspaces.application.service import (
    ensure_default_agent_workspace,
    ensure_personal_assistant_agent_workspace,
    process_agent_workspace_runtime,
    recover_default_agent_workspace_runtime_task,
    runtime_allocation_for_agent_workspace,
)
from flowweave.modules.agent_workspaces.application.session_host import (
    resolve_agent_workspace_session_host,
)
from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentConversationBinding,
    AgentConversationCommand,
    AgentWorkDirectory,
    AgentWorkDirectoryPath,
    AgentWorkDirectoryVersion,
    AgentWorkspaceRuntime,
    AgentWorkspaceRuntimeAllocation,
    AgentWorkspaceRuntimeGeneration,
)
from flowweave.modules.agent_workspaces.presentation import router as agent_router
from flowweave.modules.model_providers.infrastructure.models import ModelProvider, ProviderModel
from flowweave.modules.model_providers.public import TitleProviderSnapshot
from flowweave.modules.sandboxes.infrastructure.docker import (
    DockerObservation,
    DockerSandboxProvider,
)
from flowweave.modules.tasks.public import Lease
from flowweave.modules.users.application.security import (
    FLOWWEAVE_USER_ID,
    USER_USER_ID,
    tenant_user,
    user_runtime_project_root,
)
from flowweave.runtime.base import (
    RuntimeConversationActivity,
    RuntimeConversationIdentity,
    RuntimeEvent,
    RuntimeEventBatch,
    RuntimeInputReadiness,
    RuntimeMessageSearchResult,
    RuntimePendingAction,
    RuntimePendingConfirmation,
    RuntimeProvider,
    RuntimeResult,
)
from flowweave.runtime.dependencies import runtime_context
from flowweave.runtime.mock import MockRuntime
from flowweave.shared.artifact_store import artifact_store_context
from flowweave.shared.credentials_crypto import encrypt_secret
from flowweave.shared.errors import DomainError
from flowweave.shared.models import BackgroundTask, CapabilityVersion, ManagedSandbox, TaskState
from flowweave.shared.settings import settings_context


def _agent_project_root(settings, db, workspace):
    allocation = db.scalar(
        select(AgentWorkspaceRuntimeAllocation).where(
            AgentWorkspaceRuntimeAllocation.workspace_id == workspace.id
        )
    )
    assert allocation is not None
    return settings.workspace_root / allocation.relative_root / "workspace/project"


def test_personal_assistant_workspace_has_an_independent_allocation_and_runtime(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db:
        default = ensure_default_agent_workspace(db)
        assistant = ensure_personal_assistant_agent_workspace(db, USER_USER_ID)
        assistant_again = ensure_personal_assistant_agent_workspace(db, USER_USER_ID)

        assert assistant.id == assistant_again.id
        assert assistant.id != default.id
        assert assistant.scope_key == f"personal-assistant:{USER_USER_ID}"
        default_allocation = runtime_allocation_for_agent_workspace(db, default.id)
        assistant_allocation = runtime_allocation_for_agent_workspace(db, assistant.id)
        assert default_allocation.relative_root == ".agent-workspaces/platform-default"
        assert assistant_allocation.relative_root == f".agent-workspaces/personal-assistant/{assistant.id}"
        assert assistant_allocation.relative_root != default_allocation.relative_root
        assert _agent_project_root(settings, db, assistant).is_dir()
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == assistant.id)
        )
        assert runtime is not None
        assert runtime.workspace_allocation_id == assistant_allocation.id


def test_workspace_preview_chunk_stays_on_safe_utf8_and_line_boundaries(tmp_path):
    path = tmp_path / "large-report.md"
    content = ("一段完整的 Markdown 行，用于验证 UTF-8 和换行边界。\n".encode()) * 20_000
    path.write_bytes(content)

    first = workspace._preview_chunk(path, 0, len(content))
    assert 0 < len(first) <= 512 * 1024
    assert first.endswith(b"\n")
    assert first.decode("utf-8")

    second = workspace._preview_chunk(path, len(first), len(content))
    assert second == content[len(first) : len(first) + len(second)]

    single_line = ("界" * (512 * 1024)).encode()
    path.write_bytes(single_line)
    page = workspace._preview_chunk(path, 0, len(single_line))
    assert 0 < len(page) < len(single_line)
    assert page.decode("utf-8")


def test_git_history_returns_reusable_object_ids_for_every_log_record(tmp_path):
    repository = tmp_path / "project"
    repository.mkdir()

    def git(*arguments: str) -> None:
        subprocess.run(
            ["git", "-C", str(repository), *arguments],
            check=True,
            capture_output=True,
            text=True,
        )

    git("init")
    git("config", "user.name", "FlowWeave Test")
    git("config", "user.email", "test@example.invalid")
    messages = [
        "revision 0",
        "revision 1",
        "revision 2\n\nA complete commit body.",
    ]
    for index, message in enumerate(messages):
        (repository / "history.txt").write_text(f"revision {index}\n")
        git("add", "history.txt")
        git("commit", "-m", message)

    history = workspace.git_log(
        tmp_path,
        "/runtime/workspace/project",
        ("/runtime/workspace/project",),
        "/runtime/workspace/project",
    )

    assert len(history["commits"]) == 3
    for item in history["commits"]:
        assert item["id"] == item["id"].strip()
        details = workspace.git_commit(
            tmp_path,
            "/runtime/workspace/project",
            ("/runtime/workspace/project",),
            "/runtime/workspace/project",
            item["id"],
        )
        assert details["commit"]["id"] == item["id"]
        assert details["commit"]["author_email"] == "test@example.invalid"
        assert details["commit"]["authored_at"]
        assert details["commit"]["committed_at"]
        revision = int(item["subject"].removeprefix("revision "))
        assert details["commit"]["message"] == messages[revision]
        assert details["files"]
        assert details["files"][0]["path"] == "history.txt"
        diff = workspace.git_file_diff(
            tmp_path,
            "/runtime/workspace/project",
            ("/runtime/workspace/project",),
            "/runtime/workspace/project",
            item["id"],
            details["files"][0]["path"],
        )
        assert diff["path"] == "history.txt"


def test_git_commit_diff_streams_pages_and_rejects_cursor_reuse(tmp_path, monkeypatch):
    repository = tmp_path / "project"
    repository.mkdir()

    def git(*arguments: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(repository), *arguments],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    git("init")
    git("config", "user.name", "FlowWeave Test")
    git("config", "user.email", "test@example.invalid")
    (repository / "large.txt").write_text("base\n")
    git("add", "large.txt")
    git("commit", "-m", "base")
    (repository / "large.txt").write_text("first\n" + "unchanged\n" * 40_000 + "last\n")
    git("add", "large.txt")
    git("commit", "-m", "large change")
    commit = git("rev-parse", "HEAD")
    monkeypatch.setattr(workspace, "_authorized_repository", lambda *_args: (repository, "repo"))

    with settings_context(Settings(credentials_master_key="test-git-diff-cursor-key-0123456789")):
        first = workspace.git_file_diff(
            tmp_path,
            "/runtime/workspace/project",
            ("/runtime/workspace/project",),
            "repo",
            commit,
            "large.txt",
            page_size=16 * 1024,
        )
        assert first["truncated"] is True
        assert first["next_cursor"]
        assert first["diff"].endswith("\n")
        pages = [first]
        while pages[-1]["next_cursor"]:
            pages.append(
                workspace.git_file_diff(
                    tmp_path,
                    "/runtime/workspace/project",
                    ("/runtime/workspace/project",),
                    "repo",
                    commit,
                    "large.txt",
                    pages[-1]["next_cursor"],
                    16 * 1024,
                )
            )
        assert pages[-1]["next_cursor"] is None
        patch = "".join(page["diff"] for page in pages)
        assert "+last" in patch
        assert patch.count("+unchanged") == 40_000
        assert sum(map(lambda page: len(page["diff"].encode()), pages)) < 512 * 1024
        tampered = first["next_cursor"][:-1] + ("A" if first["next_cursor"][-1] != "A" else "B")
        with pytest.raises(DomainError, match="分页标识"):
            workspace.git_file_diff(
                tmp_path,
                "/runtime/workspace/project",
                ("/runtime/workspace/project",),
                "repo",
                commit,
                "large.txt",
                tampered,
                16 * 1024,
            )


def test_git_history_marks_commits_ahead_of_the_upstream_branch(tmp_path):
    repository = tmp_path / "project"
    repository.mkdir()

    def git(*arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repository), *arguments],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "--initial-branch=main")
    git("config", "user.name", "FlowWeave Test")
    git("config", "user.email", "test@example.invalid")
    (repository / "history.txt").write_text("pushed\n")
    git("add", "history.txt")
    git("commit", "-m", "pushed revision")
    pushed_id = git("rev-parse", "HEAD")
    git("remote", "add", "origin", str(tmp_path / "remote.git"))
    git("update-ref", "refs/remotes/origin/main", pushed_id)
    git("config", "branch.main.remote", "origin")
    git("config", "branch.main.merge", "refs/heads/main")

    for index in range(2):
        (repository / "history.txt").write_text(f"local {index}\n")
        git("add", "history.txt")
        git("commit", "-m", f"local revision {index}")

    history = workspace.git_log(
        repository,
        "/runtime/workspace/project",
        ("/runtime/workspace/project",),
        "/runtime/workspace/project",
        remote_status="verified",
    )

    assert history["repository"]["upstream"] == "origin/main"
    assert history["repository"]["ahead"] == 2
    assert history["repository"]["behind"] == 0
    assert [item["local_only"] for item in history["commits"]] == [True, True, False]


def test_git_history_does_not_guess_unpushed_commits_without_upstream(tmp_path):
    repository = tmp_path / "project"
    repository.mkdir()
    subprocess.run(["git", "-C", str(repository), "init"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repository), "config", "user.name", "FlowWeave Test"],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repository), "config", "user.email", "test@example.invalid"],
        check=True,
    )
    (repository / "history.txt").write_text("local\n")
    subprocess.run(["git", "-C", str(repository), "add", "history.txt"], check=True)
    subprocess.run(
        ["git", "-C", str(repository), "commit", "-m", "local revision"],
        check=True,
        capture_output=True,
    )

    history = workspace.git_log(
        repository,
        "/runtime/workspace/project",
        ("/runtime/workspace/project",),
        "/runtime/workspace/project",
    )

    assert "upstream" not in history["repository"]
    assert "ahead" not in history["repository"]
    assert "behind" not in history["repository"]
    assert history["commits"][0]["local_only"] is False


def test_git_sync_updates_the_origin_tracking_reference(tmp_path):
    remote = tmp_path / "remote.git"
    repository = tmp_path / "project"

    def git(directory: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(directory), *arguments],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    repository.mkdir()
    git(repository, "init", "--initial-branch=main")
    git(repository, "config", "user.name", "FlowWeave Test")
    git(repository, "config", "user.email", "test@example.invalid")
    git(repository, "remote", "add", "origin", str(remote))
    (repository / "history.txt").write_text("base\n")
    git(repository, "add", "history.txt")
    git(repository, "commit", "-m", "base revision")
    git(repository, "push", "-u", "origin", "main")

    upstream_clone = tmp_path / "upstream"
    subprocess.run(
        ["git", "clone", "--branch", "main", str(remote), str(upstream_clone)],
        check=True,
        capture_output=True,
    )
    git(upstream_clone, "config", "user.name", "FlowWeave Test")
    git(upstream_clone, "config", "user.email", "test@example.invalid")
    (upstream_clone / "history.txt").write_text("remote revision\n")
    git(upstream_clone, "add", "history.txt")
    git(upstream_clone, "commit", "-m", "remote revision")
    git(upstream_clone, "push", "origin", "main")

    details = workspace.git_sync(
        repository,
        "/runtime/workspace/project",
        ("/runtime/workspace/project",),
        "/runtime/workspace/project",
    )

    assert details["upstream"] == "origin/main"
    assert details["ahead"] == 0
    assert details["behind"] == 1


def test_git_sync_rejects_repositories_without_origin(tmp_path):
    repository = tmp_path / "project"
    repository.mkdir()
    subprocess.run(["git", "-C", str(repository), "init"], check=True, capture_output=True)

    with pytest.raises(DomainError) as error:
        workspace.git_sync(
            repository,
            "/runtime/workspace/project",
            ("/runtime/workspace/project",),
            "/runtime/workspace/project",
        )

    assert error.value.code == "AGENT_WORKSPACE_GIT_REMOTE_NOT_FOUND"


def test_git_working_changes_separate_staged_unstaged_and_untracked_files(tmp_path):
    repository = tmp_path / "project"
    repository.mkdir()

    def git(*arguments: str) -> None:
        subprocess.run(
            ["git", "-C", str(repository), *arguments],
            check=True,
            capture_output=True,
            text=True,
        )

    git("init")
    git("config", "user.name", "FlowWeave Test")
    git("config", "user.email", "test@example.invalid")
    (repository / "staged.txt").write_text("base staged\n")
    (repository / "unstaged.txt").write_text("base unstaged\n")
    git("add", ".")
    git("commit", "-m", "base")

    (repository / "staged.txt").write_text("staged change\n")
    git("add", "staged.txt")
    (repository / "unstaged.txt").write_text("unstaged change\n")
    (repository / "untracked.txt").write_text("new file\n")
    (repository / ".uploads").mkdir()
    (repository / ".uploads" / "private.png").write_bytes(b"private")

    changes = workspace.git_working_changes(
        repository,
        "/runtime/workspace/project",
        ("/runtime/workspace/project",),
        "/runtime/workspace/project",
    )

    assert changes["staged"] == [{"path": "staged.txt", "status": "M"}]
    assert changes["unstaged"] == [
        {"path": "unstaged.txt", "status": "M"},
        {"path": "untracked.txt", "status": "?"},
    ]
    assert all(not item["path"].startswith(".uploads/") for item in changes["unstaged"])

    staged_diff = workspace.git_working_file_diff(
        repository,
        "/runtime/workspace/project",
        ("/runtime/workspace/project",),
        "/runtime/workspace/project",
        "STAGED",
        "staged.txt",
    )
    assert "-base staged" in staged_diff["diff"]
    assert "+staged change" in staged_diff["diff"]

    unstaged_diff = workspace.git_working_file_diff(
        repository,
        "/runtime/workspace/project",
        ("/runtime/workspace/project",),
        "/runtime/workspace/project",
        "UNSTAGED",
        "unstaged.txt",
    )
    assert "-base unstaged" in unstaged_diff["diff"]
    assert "+unstaged change" in unstaged_diff["diff"]

    untracked_diff = workspace.git_working_file_diff(
        repository,
        "/runtime/workspace/project",
        ("/runtime/workspace/project",),
        "/runtime/workspace/project",
        "UNSTAGED",
        "untracked.txt",
    )
    assert "new file" in untracked_diff["diff"]
    assert untracked_diff["truncated"] is False

    with pytest.raises(DomainError, match="不属于所选本地改动"):
        workspace.git_working_file_diff(
            tmp_path,
            "/runtime/workspace/project",
            ("/runtime/workspace/project",),
            "/runtime/workspace/project",
            "STAGED",
            "untracked.txt",
        )


def test_agent_conversation_stream_closes_idle_upstream_on_websocket_disconnect(
    settings, monkeypatch
):
    stream_started = asyncio.Event()
    stream_closed = asyncio.Event()

    class IdleStream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            stream_started.set()
            await asyncio.Event().wait()
            raise StopAsyncIteration

        async def aclose(self) -> None:
            stream_closed.set()

    class Runtime:
        def stream_events(self, _handle, *, after_seq=None):
            del after_seq
            return IdleStream()

    class Database:
        @asynccontextmanager
        async def session(self):
            yield self

        async def run_sync(self, callback):
            return callback(self)

    class Container:
        def __init__(self) -> None:
            self.settings = settings
            self.database = Database()
            self.runtime = Runtime()

    class WebSocket:
        accepted = False

        async def accept(self) -> None:
            self.accepted = True

        async def receive(self) -> dict[str, str]:
            await stream_started.wait()
            return {"type": "websocket.disconnect"}

        async def send_json(self, _event) -> None:
            raise AssertionError("an idle stream must not send an event")

        async def close(self, **_kwargs) -> None:
            raise AssertionError("a normal disconnect must not be reported as an error")

    runtime = Runtime()
    container = Container()
    container.runtime = runtime
    websocket = WebSocket()
    monkeypatch.setattr(
        agent_router.conversations,
        "runtime_stream_details",
        lambda *_args: ("mock", object()),
    )
    monkeypatch.setattr(
        agent_router.conversations,
        "get_conversation",
        lambda *_args: {"working_directory": "/runtime/workspace/project"},
    )
    monkeypatch.setattr(agent_router, "runtime_for", lambda *_args: runtime)

    asyncio.run(
        agent_router.agent_conversation_stream(
            websocket,
            "workspace-1",
            "binding-1",
            container,
        )
    )

    assert websocket.accepted is True
    assert stream_closed.is_set()


def test_agent_work_directory_root_is_implicit_and_versions_are_immutable(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        project_root = _agent_project_root(settings, db, workspace)
        (project_root / "service-a").mkdir()
        (project_root / "service-b").mkdir()
        (project_root / "service-c").mkdir()

        initial = work_directories.list_work_directories(db, workspace.id)
        assert initial == {
            "root": {
                "kind": "ROOT",
                "display_name": "根工作区",
                "working_directory": "/runtime/workspace/project",
            },
            "items": [],
        }
        assert db.scalar(select(AgentWorkDirectory.id)) is None

        created = work_directories.create_work_directory(
            db, workspace.id, "后端服务", ("service-a",)
        )
        directory_id = created["id"]
        first_version_id = created["current_version"]["id"]
        assert created["current_version"] == {
            "id": first_version_id,
            "version": 1,
            "selected_paths": ["service-a"],
            "working_directory": "/runtime/workspace/project/service-a",
        }

        multiple = work_directories.create_work_directory(
            db, workspace.id, "跨服务", ("service-b", "service-c")
        )
        assert multiple["current_version"]["selected_paths"] == ["service-b", "service-c"]
        assert multiple["current_version"]["working_directory"] == "/runtime/workspace/project"

        updated = work_directories.update_work_directory(
            db,
            workspace.id,
            directory_id,
            display_name=None,
            selected_paths=("service-b", "service-c"),
        )
        second_version_id = updated["current_version"]["id"]
        assert updated["current_version"]["version"] == 2
        assert updated["current_version"]["working_directory"] == "/runtime/workspace/project"
        assert second_version_id != first_version_id

        renamed = work_directories.update_work_directory(
            db,
            workspace.id,
            directory_id,
            display_name="核心后端",
            selected_paths=None,
        )
        assert renamed["display_name"] == "核心后端"
        assert renamed["current_version"]["version"] == 2
        versions = list(
            db.scalars(
                select(AgentWorkDirectoryVersion)
                .where(AgentWorkDirectoryVersion.work_directory_id == directory_id)
                .order_by(AgentWorkDirectoryVersion.version)
            )
        )
        assert [(item.id, item.version, item.working_path) for item in versions] == [
            (first_version_id, 1, "service-a"),
            (second_version_id, 2, "."),
        ]
        assert list(
            db.scalars(
                select(AgentWorkDirectoryPath.relative_path)
                .where(AgentWorkDirectoryPath.version_id == first_version_id)
                .order_by(AgentWorkDirectoryPath.position)
            )
        ) == ["service-a"]

        work_directories.delete_work_directory(db, workspace.id, directory_id)
        active = work_directories.list_work_directories(db, workspace.id)
        assert [item["id"] for item in active["items"]] == [multiple["id"]]
        assert db.get(AgentWorkDirectory, directory_id) is None
        assert db.get(AgentWorkDirectoryVersion, first_version_id) is None
        assert db.get(AgentWorkDirectoryVersion, second_version_id) is None


def test_case_directory_create_rollback_removes_only_uncommitted_directory(
    settings, db_session_factory
):
    from flowweave.shared.application.transactions import run_rollback_actions

    with settings_context(settings), tenant_user(FLOWWEAVE_USER_ID), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        root = _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
        case_id = str(uuid4())
        work_directories.create_case_work_directory(db, workspace.id, case_id, "Case")
        target = root / ".flowweave/cases" / case_id
        assert target.is_dir()
        db.rollback()
        run_rollback_actions(db)
        assert not target.exists()


def test_case_directory_delete_waits_for_commit_and_preserves_other_files(
    settings, db_session_factory
):
    from flowweave.shared.application.transactions import finish

    with settings_context(settings), tenant_user(FLOWWEAVE_USER_ID), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        root = _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
        case_id = str(uuid4())
        item = work_directories.create_case_work_directory(db, workspace.id, case_id, "Case")
        target = root / ".flowweave/cases" / case_id
        (target / "evidence.txt").write_text("case evidence")
        other = target.parent / "other-case"
        other.mkdir()
        (other / "keep.txt").write_text("preserve")
        db.commit()

        work_directories.delete_case_work_directory(db, workspace.id, case_id, item["id"])
        assert target.is_dir()
        db.rollback()
        from flowweave.shared.application.transactions import run_rollback_actions

        run_rollback_actions(db)
        assert target.is_dir()
        assert db.get(AgentWorkDirectory, item["id"]) is not None
        work_directories.delete_case_work_directory(db, workspace.id, case_id, item["id"])
        finish(db)
        assert not target.exists()
        assert (other / "keep.txt").read_text() == "preserve"


@pytest.mark.parametrize("component", [".flowweave", ".flowweave/cases", "leaf"])
def test_case_directory_delete_rejects_symlink_ancestors(
    settings, db_session_factory, tmp_path, component
):
    with settings_context(settings), tenant_user(FLOWWEAVE_USER_ID), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        root = _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
        case_id = str(uuid4())
        item = work_directories.create_case_work_directory(db, workspace.id, case_id, "Case")
        relative = Path(".flowweave/cases") / case_id
        changed = root / relative if component == "leaf" else root / component
        changed.rename(changed.with_name(changed.name + "-original"))
        external = tmp_path / "external"
        external.mkdir()
        changed.symlink_to(external, target_is_directory=True)
        sentinel = external / "keep.txt"
        sentinel.write_text("preserve")
        with pytest.raises(DomainError) as raised:
            work_directories.delete_case_work_directory(db, workspace.id, case_id, item["id"])
        assert raised.value.code == "CASE_WORKSPACE_DELETE_UNSAFE"
        assert sentinel.read_text() == "preserve"
        assert db.get(AgentWorkDirectory, item["id"]) is not None


def test_case_directory_delete_revalidates_path_after_database_commit(
    settings, db_session_factory, tmp_path
):
    from flowweave.shared.application.transactions import finish

    with settings_context(settings), tenant_user(FLOWWEAVE_USER_ID), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        root = _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
        case_id = str(uuid4())
        item = work_directories.create_case_work_directory(db, workspace.id, case_id, "Case")
        target = root / ".flowweave/cases" / case_id
        db.commit()
        work_directories.delete_case_work_directory(db, workspace.id, case_id, item["id"])
        target.rename(target.with_name(case_id + "-original"))
        external = tmp_path / "external"
        external.mkdir()
        (external / "keep.txt").write_text("preserve")
        target.symlink_to(external, target_is_directory=True)
        with pytest.raises(DomainError) as raised:
            finish(db)
        assert raised.value.code == "CASE_WORKSPACE_DELETE_UNSAFE"
        assert (external / "keep.txt").read_text() == "preserve"


@pytest.mark.parametrize(
    ("selected_paths", "error_code"),
    [
        (("/absolute",), "AGENT_WORK_DIRECTORY_PATH_INVALID"),
        (("../escape",), "AGENT_WORK_DIRECTORY_PATH_INVALID"),
        (("ordinary\\child",), "AGENT_WORK_DIRECTORY_PATH_INVALID"),
        (("a" * 501,), "AGENT_WORK_DIRECTORY_PATH_INVALID"),
        (("ordinary", "ordinary"), "AGENT_WORK_DIRECTORY_PATH_DUPLICATE"),
        (("parent", "parent/child"), "AGENT_WORK_DIRECTORY_PATH_OVERLAP"),
        (("missing",), "AGENT_WORK_DIRECTORY_PATH_NOT_FOUND"),
        (("file.txt",), "AGENT_WORK_DIRECTORY_PATH_NOT_DIRECTORY"),
        (("link",), "AGENT_WORK_DIRECTORY_PATH_NOT_DIRECTORY"),
    ],
)
def test_agent_work_directory_rejects_unsafe_or_invalid_paths(
    settings, db_session_factory, selected_paths, error_code
):
    with settings_context(settings), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        project_root = _agent_project_root(settings, db, workspace)
        (project_root / "ordinary").mkdir()
        (project_root / "parent/child").mkdir(parents=True)
        (project_root / "file.txt").write_text("not a directory")
        (project_root / "link").symlink_to(project_root / "ordinary", target_is_directory=True)

        with pytest.raises(DomainError) as raised:
            work_directories.create_work_directory(db, workspace.id, "不安全目录", selected_paths)
        assert raised.value.code == error_code
        assert raised.value.status == 422


def test_agent_work_directory_http_crud_and_empty_patch(client, settings, db_session_factory):
    with settings_context(settings), db_session_factory() as db:
        ensure_default_agent_workspace(db)
        db.commit()

    workspace_response = client.get("/api/v1/agent-workspaces/default")
    assert workspace_response.status_code == 200
    workspace_id = workspace_response.json()["id"]
    project_root = settings.workspace_root / ".agent-workspaces/platform-default/workspace/project"
    (project_root / "web").mkdir()

    listed = client.get(f"/api/v1/agent-workspaces/{workspace_id}/work-directories")
    assert listed.status_code == 200
    assert listed.json()["root"]["working_directory"] == "/runtime/workspace/project"
    assert listed.json()["items"] == []

    created = client.post(
        f"/api/v1/agent-workspaces/{workspace_id}/work-directories",
        json={"display_name": "Web", "selected_paths": ["web"]},
    )
    assert created.status_code == 201, created.text
    work_directory_id = created.json()["id"]

    empty_patch = client.patch(
        f"/api/v1/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}",
        json={},
    )
    assert empty_patch.status_code == 422
    assert empty_patch.json()["error"]["code"] == "AGENT_WORK_DIRECTORY_PATCH_EMPTY"

    renamed = client.patch(
        f"/api/v1/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}",
        json={"display_name": "Web 前端"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["display_name"] == "Web 前端"

    fetched = client.get(
        f"/api/v1/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}"
    )
    assert fetched.status_code == 200
    assert fetched.json()["current_version"]["selected_paths"] == ["web"]

    archived = client.delete(
        f"/api/v1/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}"
    )
    assert archived.status_code == 204
    listed = client.get(f"/api/v1/agent-workspaces/{workspace_id}/work-directories")
    assert listed.status_code == 200
    assert listed.json()["items"] == []


def test_default_agent_workspace_has_external_storage_and_no_flow_owner(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        allocation = db.scalar(
            select(AgentWorkspaceRuntimeAllocation).where(
                AgentWorkspaceRuntimeAllocation.workspace_id == workspace.id
            )
        )
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        assert allocation is not None
        assert runtime is not None
        assert allocation.relative_root == ".agent-workspaces/platform-default"
        assert (settings.workspace_root / allocation.relative_root / "workspace/project").is_dir()
        runtime_user_root = (
            settings.workspace_root
            / allocation.relative_root
            / "workspace/project/users"
            / FLOWWEAVE_USER_ID
        )
        assert runtime_user_root.is_dir()
        assert runtime_user_root.stat().st_mode & 0o777 == 0o700
        assert (settings.workspace_root / allocation.relative_root / "state/conversations").is_dir()
        assert runtime.runtime_image_digest == "sha256:" + "0" * 64
        db.commit()


def test_existing_agent_workspace_allocation_restores_builtin_runtime_user_root(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        allocation = db.scalar(
            select(AgentWorkspaceRuntimeAllocation).where(
                AgentWorkspaceRuntimeAllocation.workspace_id == workspace.id
            )
        )
        assert allocation is not None
        users_root = (
            settings.workspace_root / allocation.relative_root / "workspace/project" / "users"
        )
        (users_root / FLOWWEAVE_USER_ID).rmdir()
        users_root.rmdir()

        runtime_allocation_for_agent_workspace(db, workspace.id)

        restored = users_root / FLOWWEAVE_USER_ID
        assert restored.is_dir()
        assert restored.stat().st_mode & 0o777 == 0o700


def test_agent_workspace_resolves_the_shared_session_host_context(settings, db_session_factory):
    with settings_context(settings), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        assert runtime is not None
        runtime.status = "ACTIVE"

        host = resolve_agent_workspace_session_host(db, workspace.id, require_write=True)

        assert host.host_kind == "AGENT_WORKSPACE"
        assert host.host_id == workspace.id
        assert host.conversation_scope_id == workspace.id
        assert host.runtime_session_id == runtime.id
        assert host.working_directory == "/runtime/workspace/project"
        assert host.permits("LIST_SESSIONS")
        assert host.permits("WRITE_SESSIONS")
        assert host.model_policy == {
            "default_model_provider_id": workspace.default_model_provider_id
        }
        with pytest.raises(TypeError):
            host.model_policy["unexpected"] = "value"  # type: ignore[index]

        runtime.status = "RECONNECTING"
        read_only = resolve_agent_workspace_session_host(db, workspace.id)
        assert read_only.permits("READ_SESSIONS")
        assert not read_only.permits("WRITE_SESSIONS")
        with pytest.raises(DomainError, match="AGENT_RUNTIME_RECOVERING"):
            resolve_agent_workspace_session_host(db, workspace.id, require_write=True)


def test_agent_session_host_context_copies_verified_mapping_facts() -> None:
    manifest = {"capability_digest": "before"}
    policy = {"model": "before"}

    host = AgentSessionHostContext.create(
        host_kind="TEST",
        host_id="host-1",
        conversation_scope_id="scope-1",
        runtime_session_id="runtime-1",
        working_directory="/runtime/workspace/project",
        runtime_manifest=manifest,
        model_policy=policy,
        permissions=frozenset({READ_SESSIONS}),
    )
    manifest["capability_digest"] = "after"
    policy["model"] = "after"

    assert host.runtime_manifest == {"capability_digest": "before"}
    assert host.model_policy == {"model": "before"}
    assert host.permits(READ_SESSIONS)
    with pytest.raises(TypeError):
        host.runtime_manifest["capability_digest"] = "mutated"  # type: ignore[index]


def test_unavailable_workspace_runtime_refreshes_missing_deployment_image(
    settings, db_session_factory, monkeypatch
):
    configured = settings.model_copy(update={"runtime_adapter": "openhands"})
    first_digest = "sha256:" + "1" * 64
    replacement_digest = "sha256:" + "2" * 64
    monkeypatch.setattr(
        "flowweave.modules.agent_workspaces.application.service.resolve_setup_image",
        lambda _reference: ("image", first_digest),
    )
    with settings_context(configured), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        assert runtime is not None and runtime.runtime_image_digest == first_digest
        monkeypatch.setattr(
            "flowweave.modules.agent_workspaces.application.service.resolve_setup_image",
            lambda _reference: ("image", replacement_digest),
        )
        runtime.active_generation = 1
        runtime.status = "RECONNECTING"
        ensure_default_agent_workspace(db)
        assert runtime.runtime_image_digest == replacement_digest
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.aggregate_id == workspace.id))
        assert task is not None
        task.state = TaskState.DEAD
        task.attempts = task.max_attempts
        task.last_error = "previous deployment image was unavailable"
        ensure_default_agent_workspace(db)
        assert task.state == TaskState.RETRY
        assert task.attempts == 0
        assert task.last_error is None


def test_workspace_runtime_keeps_old_image_only_for_provider_confirmed_resource(
    settings, db_session_factory, monkeypatch
):
    configured = settings.model_copy(
        update={"runtime_adapter": "openhands", "terminal_environment_backend": "docker"}
    )
    old_digest = "sha256:" + "4" * 64
    replacement_digest = "sha256:" + "5" * 64
    monkeypatch.setattr(
        "flowweave.modules.agent_workspaces.application.service.resolve_setup_image",
        lambda _reference: ("image", old_digest),
    )
    with settings_context(configured), db_session_factory() as db:
        workspace_item = ensure_default_agent_workspace(db)
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(
                AgentWorkspaceRuntime.workspace_id == workspace_item.id
            )
        )
        assert runtime is not None
        runtime.active_generation = 1
        runtime.status = "RECONNECTING"
        db.add(
            ManagedSandbox(
                kind="AGENT_RUNTIME",
                owner_type="AGENT_WORKSPACE",
                owner_id=workspace_item.id,
                backend_resource_name=f"agent-workspace-{workspace_item.id}",
                desired_state="RUNNING",
                observed_state="CREATING",
                backend_resource_id="",
                generation=1,
                image_reference=old_digest,
                agent_workspace_allocation_id=runtime.workspace_allocation_id,
                hard_expires_at=datetime.max.replace(tzinfo=UTC),
            )
        )
        db.flush()
        monkeypatch.setattr(
            "flowweave.modules.agent_workspaces.application.service.resolve_setup_image",
            lambda _reference: ("image", replacement_digest),
        )

        ensure_default_agent_workspace(db)

        assert runtime.runtime_image_digest == replacement_digest
        assert runtime.status == "STARTING"


def test_dead_workspace_runtime_task_retries_when_resource_is_not_healthy(
    settings, db_session_factory, monkeypatch
):
    configured = settings.model_copy(
        update={"runtime_adapter": "openhands", "terminal_environment_backend": "docker"}
    )
    digest = "sha256:" + "3" * 64
    monkeypatch.setattr(
        "flowweave.modules.agent_workspaces.application.service.resolve_setup_image",
        lambda _reference: ("image", digest),
    )
    with settings_context(configured), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.aggregate_id == workspace.id))
        assert runtime is not None and task is not None

        runtime.active_generation = 1
        runtime.status = "DEGRADED"
        db.add(
            ManagedSandbox(
                kind="AGENT_RUNTIME",
                owner_type="AGENT_WORKSPACE",
                owner_id=workspace.id,
                backend_resource_name=f"agent-workspace-{workspace.id}",
                desired_state="RUNNING",
                observed_state="ERROR",
                generation=1,
                image_reference=digest,
                agent_workspace_allocation_id=runtime.workspace_allocation_id,
                hard_expires_at=datetime.max.replace(tzinfo=UTC),
            )
        )
        task.state = TaskState.SUCCEEDED
        db.flush()

        # A provider-confirmed writer must never be duplicated, even if the
        # original idempotent bootstrap task is already terminal.
        healthy_resource = db.scalar(
            select(ManagedSandbox).where(
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace.id,
            )
        )
        assert healthy_resource is not None
        healthy_resource.observed_state = "RUNNING"
        healthy_resource.backend_resource_id = "healthy-runtime"
        assert recover_default_agent_workspace_runtime_task(db) is False
        assert task.state == TaskState.SUCCEEDED

        # A Worker restart may observe a stale ERROR projection while the
        # external active writer is still alive. Do not re-open provisioning
        # merely because the control plane restarted; sandbox reconciliation
        # must establish physical loss first.
        healthy_resource.observed_state = "ERROR"
        runtime.status = "ACTIVE"
        db.flush()

        assert recover_default_agent_workspace_runtime_task(db) is False
        assert task.state == TaskState.SUCCEEDED

        # A no-cache deployment can change the pinned image after the old
        # physical writer disappeared. Re-open the latest terminal provision
        # command so desired-state recovery can create N+1.
        healthy_resource.observed_state = "ERROR"
        runtime.status = "DEGRADED"
        db.flush()

        assert recover_default_agent_workspace_runtime_task(db) is True

        assert task.state == TaskState.RETRY
        assert task.attempts == 0
        assert task.last_error is None


def test_workspace_runtime_replaces_deleted_physical_generation(
    settings, db_session_factory, monkeypatch
):
    configured = settings.model_copy(update={"terminal_environment_backend": "docker"})

    def ensure_running(_self, resource, *, runtime_secret_key):
        assert resource.owner_type == "AGENT_WORKSPACE"
        assert runtime_secret_key is not None
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier=f"container-{resource.generation}",
            state="RUNNING",
            labels={},
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)
    monkeypatch.setattr(DockerSandboxProvider, "delete", lambda *_args, **_kwargs: None)
    with settings_context(configured), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        process_agent_workspace_runtime(db, workspace.id)
        first = db.scalar(
            select(ManagedSandbox).where(
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace.id,
            )
        )
        assert first is not None
        assert first.generation == 1
        first.desired_state = "DELETED"
        first.observed_state = "ERROR"
        first.next_reconcile_at = datetime.now(UTC)
        db.flush()

        process_agent_workspace_runtime(db, workspace.id)
        current = db.scalar(
            select(ManagedSandbox)
            .where(
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace.id,
            )
            .order_by(ManagedSandbox.generation.desc())
        )
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        generations = list(
            db.scalars(
                select(AgentWorkspaceRuntimeGeneration).order_by(
                    AgentWorkspaceRuntimeGeneration.generation
                )
            )
        )
        assert current is not None
        assert current.generation == 2
        assert runtime is not None and runtime.active_generation == 2
        assert [item.generation for item in generations] == [1, 2]


def test_workspace_provision_reuses_generation_after_transient_provider_failure(
    settings, db_session_factory, monkeypatch
):
    configured = settings.model_copy(
        update={"terminal_environment_backend": "docker", "sandbox_manager_scope": "test-scope"}
    )
    calls = 0

    def ensure_running(_self, resource, *, runtime_secret_key):
        nonlocal calls
        assert runtime_secret_key is not None
        calls += 1
        if calls == 1:
            raise DomainError("SANDBOX_BACKEND_UNAVAILABLE", "Provider restarting", 503)
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="agent-runtime-container",
            state="RUNNING",
            labels={},
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)
    with settings_context(configured), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        with pytest.raises(DomainError) as caught:
            process_agent_workspace_runtime(db, workspace.id)
        assert caught.value.code == "SANDBOX_BACKEND_UNAVAILABLE"

        db.expire_all()
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        resources = list(
            db.scalars(
                select(ManagedSandbox).where(
                    ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                    ManagedSandbox.owner_id == workspace.id,
                )
            )
        )
        generations = list(
            db.scalars(
                select(AgentWorkspaceRuntimeGeneration).where(
                    AgentWorkspaceRuntimeGeneration.runtime_session_id == runtime.id
                )
            )
        )
        assert runtime is not None and runtime.status == "STARTING"
        assert len(resources) == 1 and resources[0].desired_state == "RUNNING"
        assert resources[0].last_error_code == "SANDBOX_BACKEND_UNAVAILABLE"
        assert len(generations) == 1 and generations[0].state == "PROVISIONING"
        resource_id = resources[0].id

        process_agent_workspace_runtime(db, workspace.id)
        db.expire_all()
        resources = list(
            db.scalars(
                select(ManagedSandbox).where(
                    ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                    ManagedSandbox.owner_id == workspace.id,
                )
            )
        )
        generations = list(
            db.scalars(
                select(AgentWorkspaceRuntimeGeneration).where(
                    AgentWorkspaceRuntimeGeneration.runtime_session_id == runtime.id
                )
            )
        )
        runtime = db.get(AgentWorkspaceRuntime, runtime.id)
        assert len(resources) == 1 and resources[0].id == resource_id
        assert len(generations) == 1 and generations[0].state == "READY"
        assert runtime is not None and runtime.active_generation == 1 and runtime.status == "ACTIVE"
    assert calls == 2


def test_workspace_runtime_recovery_refreshes_removed_image_digest(
    settings, db_session_factory, monkeypatch
):
    old_digest = "sha256:" + "6" * 64
    current_digest = "sha256:" + "7" * 64
    configured = settings.model_copy(
        update={
            "runtime_adapter": "openhands",
            "terminal_environment_backend": "docker",
        }
    )
    resolved_digest = old_digest
    captured: list[ManagedSandbox] = []

    def resolve_image(_reference):
        return "image", resolved_digest

    def ensure_running(_self, resource, *, runtime_secret_key):
        captured.append(resource)
        assert runtime_secret_key is not None
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="replacement-container",
            state="RUNNING",
            labels={},
        )

    monkeypatch.setattr(
        "flowweave.modules.agent_workspaces.application.service.resolve_setup_image",
        resolve_image,
    )
    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)
    with settings_context(configured), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        assert runtime is not None and runtime.runtime_image_digest == old_digest
        runtime.status = "RECONNECTING"
        runtime.active_generation = 13

        resolved_digest = current_digest
        process_agent_workspace_runtime(db, workspace.id)

        assert len(captured) == 1
        assert captured[0].generation == 1
        assert captured[0].image_reference == current_digest
        assert runtime.runtime_image_digest == current_digest
        assert runtime.status == "ACTIVE"
        assert runtime.active_generation == 1


def test_workspace_runtime_image_drift_replaces_the_old_generation(
    settings, db_session_factory, monkeypatch
):
    old_digest = "sha256:" + "8" * 64
    current_digest = "sha256:" + "9" * 64
    configured = settings.model_copy(
        update={
            "runtime_adapter": "openhands",
            "terminal_environment_backend": "docker",
        }
    )
    resolved_digest = old_digest
    deleted: list[str] = []

    def resolve_image(_reference):
        return "image", resolved_digest

    def ensure_running(_self, resource, *, runtime_secret_key):
        assert runtime_secret_key is not None
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier=f"container-{resource.generation}",
            state="RUNNING",
            labels={},
        )

    monkeypatch.setattr(
        "flowweave.modules.agent_workspaces.application.service.resolve_setup_image",
        resolve_image,
    )
    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)
    monkeypatch.setattr(
        DockerSandboxProvider,
        "delete",
        lambda _self, resource: deleted.append(resource.id),
    )
    with settings_context(configured), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        process_agent_workspace_runtime(db, workspace.id)
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        first = db.scalar(
            select(ManagedSandbox).where(
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace.id,
            )
        )
        assert runtime is not None and first is not None
        first_id = first.id
        assert first.generation == 1
        first.observed_state = "ERROR"

        resolved_digest = current_digest
        ensure_default_agent_workspace(db)
        assert runtime.runtime_image_digest == current_digest

        process_agent_workspace_runtime(db, workspace.id)

        current = db.scalar(
            select(ManagedSandbox).where(
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace.id,
            )
        )
        generations = list(
            db.scalars(
                select(AgentWorkspaceRuntimeGeneration).order_by(
                    AgentWorkspaceRuntimeGeneration.generation
                )
            )
        )
        assert current is not None
        assert deleted == [first_id]
        assert current.id != first_id
        assert current.generation == 2
        assert current.image_reference == current_digest
        assert runtime.active_generation == 2
        assert [(item.generation, item.state) for item in generations] == [
            (1, "DELETED"),
            (2, "READY"),
        ]


def test_agent_workspace_runtime_spec_matches_runtime_provider_contract(
    settings, db_session_factory, monkeypatch
):
    configured = settings.model_copy(
        update={
            "terminal_environment_backend": "docker",
            "agent_workspace_runtime_cpus": 3.0,
            "agent_workspace_runtime_memory": "4g",
        }
    )
    captured: list[ManagedSandbox] = []

    def ensure_running(_self, resource, *, runtime_secret_key):
        captured.append(resource)
        assert runtime_secret_key is not None
        return DockerObservation(
            resource_id=resource.id,
            resource_name=resource.backend_resource_name,
            resource_identifier="agent-workspace-container",
            state="RUNNING",
            labels={},
        )

    monkeypatch.setattr(DockerSandboxProvider, "ensure_running", ensure_running)
    with settings_context(configured), db_session_factory() as db:
        workspace = ensure_default_agent_workspace(db)
        process_agent_workspace_runtime(db, workspace.id)
        assert len(captured) == 1
        resource = captured[0]
        payload = RuntimeProviderResourceWrite.model_validate(
            {
                "manager_scope": configured.sandbox_manager_scope,
                "id": resource.id,
                "kind": resource.kind,
                "owner_type": resource.owner_type,
                "owner_id": resource.owner_id,
                "backend_resource_name": resource.backend_resource_name,
                "image_reference": resource.image_reference,
                "spec": resource.spec_json,
                "created_at": resource.created_at,
                "runtime_secret_key": "x" * 32,
            }
        )
        assert str(payload.spec.runtime_allocation_id) == resource.agent_workspace_allocation_id
        assert payload.spec.cpu_limit == "3.0"
        assert payload.spec.memory_limit == "4g"


def _ready_workspace_for_conversation(db):
    workspace = ensure_default_agent_workspace(db)
    provider = ModelProvider(
        name=f"agent-workspace-provider-{workspace.id}",
        base_url="https://models.example.test/v1",
        connection_state="CONNECTED",
        encrypted_api_key=encrypt_secret("test-key"),
    )
    db.add(provider)
    db.flush()
    db.add(
        ProviderModel(
            provider_id=provider.id,
            model_name="test-model",
            enabled=True,
            is_default=True,
        )
    )
    workspace.default_model_provider_id = provider.id
    runtime = db.scalar(
        select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
    )
    assert runtime is not None
    runtime.status = "ACTIVE"
    runtime.active_generation = 1
    db.add(
        ManagedSandbox(
            kind="AGENT_RUNTIME",
            owner_type="AGENT_WORKSPACE",
            owner_id=workspace.id,
            backend_resource_name=f"agent-workspace-{workspace.id}",
            backend_resource_id=f"agent-workspace-container-{workspace.id}",
            image_reference=runtime.runtime_image_digest,
            agent_workspace_allocation_id=runtime.workspace_allocation_id,
            hard_expires_at=datetime.max.replace(tzinfo=UTC),
            observed_state="RUNNING",
        )
    )
    db.flush()
    return workspace


def test_conversation_search_scopes_to_selected_work_directories_and_serializes_starts(
    settings, db_session_factory, monkeypatch
):
    """A durable search may target root and multiple frozen directory groups."""

    class ScopedSearchRuntime(MockRuntime):
        def __init__(self) -> None:
            super().__init__()
            self.messages: dict[str, tuple[RuntimeEvent, ...]] = {}

        def search_message_events(self, handle, query):
            needle = query.casefold()
            return RuntimeMessageSearchResult(
                events=tuple(
                    event
                    for event in self.messages.get(handle.conversation_id, ())
                    if needle in str(event.payload.get("content") or "").casefold()
                )
            )

        def read_search_event(self, handle, event_id):
            return next(
                (
                    event
                    for event in self.messages.get(handle.conversation_id, ())
                    if event.cursor == event_id
                ),
                None,
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **_kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="test-key",
        ),
    )
    runtime = ScopedSearchRuntime()
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        item = _ready_workspace_for_conversation(db)
        root = _agent_project_root(settings, db, item) / "users" / FLOWWEAVE_USER_ID
        (root / "backend").mkdir(parents=True, exist_ok=True)
        (root / "frontend").mkdir(parents=True, exist_ok=True)
        selected = work_directories.create_work_directory(db, item.id, "后端", ("backend",))
        ignored = work_directories.create_work_directory(db, item.id, "前端", ("frontend",))
        root = conversations.create_conversation(
            db, item.id, "根目录", item.default_model_provider_id, "search-root"
        )
        selected_conversation = conversations.create_conversation(
            db, item.id, "后端", item.default_model_provider_id, "search-selected"
        )
        ignored_conversation = conversations.create_conversation(
            db, item.id, "前端", item.default_model_provider_id, "search-ignored"
        )
        for conversation, directory in (
            (selected_conversation, selected),
            (ignored_conversation, ignored),
        ):
            binding = db.get(AgentConversationBinding, conversation["id"])
            assert binding is not None
            binding.work_directory_version_id = directory["current_version"]["id"]
        bindings = {
            item.id: item
            for item in db.scalars(
                select(AgentConversationBinding).where(
                    AgentConversationBinding.id.in_(
                        (root["id"], selected_conversation["id"], ignored_conversation["id"])
                    )
                )
            )
        }
        for binding_id, cursor in (
            (root["id"], "root-event"),
            (selected_conversation["id"], "selected-event"),
            (ignored_conversation["id"], "ignored-event"),
        ):
            binding = bindings[binding_id]
            runtime.messages[binding.openhands_conversation_id] = (
                RuntimeEvent(
                    cursor,
                    "MESSAGE",
                    {"source": "user", "content": "needle: scoped search"},
                ),
            )

        original_projection = conversations._project_conversation_references
        monkeypatch.setattr(
            conversations,
            "_project_conversation_references",
            lambda text: ("visible unrelated", (), (), ())
            if text == "needle: hidden transport"
            else original_projection(text),
        )
        selected_native_id = bindings[selected_conversation["id"]].openhands_conversation_id
        runtime.messages[selected_native_id] += (
            RuntimeEvent(
                "hidden-event",
                "MESSAGE",
                {
                    "source": "user",
                    "content": "needle: hidden transport",
                },
            ),
        )
        started = conversation_search.start(
            db,
            item.id,
            "needle",
            work_directory_ids=[selected["id"]],
            include_root=False,
        )
        assert started["work_directory_ids"] == [selected["id"]]
        assert started["include_root"] is False
        conversation_search.process(db, started["id"])
        result = conversation_search.status(db, item.id, started["id"])
        assert result["state"] == "SUCCEEDED"
        assert result["is_partial"] is False
        assert {hit["binding_id"] for hit in result["hits"]} == {selected_conversation["id"]}
        assert {hit["event_id"] for hit in result["hits"]} == {"selected-event"}
        native_search = runtime.search_conversations
        native_read = runtime.read_search_events

        def indexed_search(handles, query):
            response = native_search(handles, query)
            for hit in response["hits"]:
                hit["snippet"] = "needle"
            return response

        def forbidden_read(*args, **kwargs):
            raise AssertionError("Native verified results must not be scanned again")

        monkeypatch.setattr(runtime, "search_conversations", indexed_search)
        monkeypatch.setattr(runtime, "read_search_events", forbidden_read)
        indexed = conversation_search.start(
            db, item.id, "needle", work_directory_ids=[selected["id"]], include_root=False
        )
        conversation_search.process(db, indexed["id"])
        monkeypatch.setattr(runtime, "read_search_events", native_read)
        indexed_result = conversation_search.status(db, item.id, indexed["id"])
        assert indexed_result["state"] == "SUCCEEDED"
        assert not indexed_result["is_partial"]
        assert {hit["event_id"] for hit in indexed_result["hits"]} == {"selected-event"}
        db.commit()
        with tenant_user(str(uuid4())), db_session_factory() as other_db:
            with pytest.raises(DomainError) as hidden_search:
                conversation_search.status(other_db, item.id, started["id"])
            assert hidden_search.value.status == 404

        with pytest.raises(DomainError) as invalid_scope:
            conversation_search.start(
                db, item.id, "needle", work_directory_ids=[], include_root=False
            )
        assert invalid_scope.value.code == "AGENT_CONVERSATION_SEARCH_SCOPE_INVALID"
        with pytest.raises(DomainError) as unavailable_scope:
            conversation_search.start(
                db,
                item.id,
                "needle",
                work_directory_ids=[str(uuid4())],
                include_root=False,
            )
        assert unavailable_scope.value.code == "AGENT_CONVERSATION_SEARCH_SCOPE_INVALID"

        conversation_search.start(db, item.id, "queued search")
        with pytest.raises(DomainError) as already_running:
            conversation_search.start(db, item.id, "another search")
        assert already_running.value.code == "AGENT_CONVERSATION_SEARCH_IN_PROGRESS"


def test_agent_workspace_conversation_create_is_idempotent_and_uses_external_identity(
    settings, db_session_factory, monkeypatch
):
    class CapturingRuntime(MockRuntime):
        request = None

        def create_conversation(self, request):
            self.request = request
            return super().create_conversation(request)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **_kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=_kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=_kwargs.get("reasoning_effort"),
        ),
    )
    runtime = CapturingRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        first = conversations.create_conversation(
            db, workspace.id, "第一会话", workspace.default_model_provider_id, "create-key"
        )
        replay = conversations.create_conversation(
            db, workspace.id, "ignored", workspace.default_model_provider_id, "create-key"
        )

        assert replay == first
        assert first["lifecycle"] == "ACTIVE"
        assert first["display_title"] == "第一会话"
        assert len(conversations.list_conversations(db, workspace.id)) == 1
        assert runtime.request is not None
        assert runtime.request.agent_spec.confirmation_policy == "NEVER"
        assert runtime.request.agent_spec.condenser.kind == "LLM_SUMMARIZING"
        assert runtime.request.agent_spec.condenser.max_size == 500
        assert runtime.request.agent_spec.condenser_provider is not None
        assert runtime.request.workspace_ref == "/runtime/workspace/project"
        assert runtime.request.agent_spec.agent_context.system_message_suffix == (
            "当前会话的项目根目录是 /runtime/workspace/project。\n"
            "所有需要保留的代码、配置、文档和用户产物必须写入该目录或其子目录。\n"
            "可按需求或功能自行创建子目录；优先使用相对于项目根的路径。\n"
            "不要将用户项目文件写入项目根以外的位置，例如 /runtime 的其他目录、/tmp 或 HOME。\n"
            "不要向用户解释宿主机路径、Docker 挂载或容器实现细节；对用户而言，这就是项目根目录。\n"
            "多步骤任务必须使用原生任务跟踪器维护目标、未完成项和完成条件；压缩上下文后继续执行时，"
            "不得把最近一次局部结果误当成用户的最终目标。\n"
            "只要任务跟踪器仍有未完成项，或用户的完成条件尚未满足，就不得因为上下文压缩而提前收口。\n\n"
            "协作节奏：向用户展示的是阶段目标和可验证进展，而不是每一条工具调用的预告或复述。\n"
            "仅在开始执行、计划或风险发生变化、完成关键阶段、需要用户决定或最终交付时，给出简短进展；"
            "不要在普通工具调用前逐条解释命令。\n"
            "独立且只读的检查可以在同一轮模型输出中并行发起；存在数据依赖、写入、Git 提交/推送、"
            "部署、"
            "权限确认或其他风险的动作必须串行，先读取并验证前一步结果。\n"
            "多步骤工作使用原生任务跟踪器维护计划；只在建立、实质调整或完成关键任务时更新，不要把任务跟踪器当作每次工具调用的说明。\n"
            "最终答复应优先说明完成情况、关键结果、已运行的验证以及仍存在的风险或需要用户决定的事项。"
        )


def test_agent_workspace_projects_runtime_sandbox_images_for_the_browser(
    settings, db_session_factory, monkeypatch
):
    class ImageEventRuntime(MockRuntime):
        reload_calls = 0

        def reload_conversation(self, handle, *, expected=None):
            self.reload_calls += 1
            return super().reload_conversation(handle, expected=expected)

        def read_active_events(self, handle):
            del handle
            return RuntimeEventBatch(
                events=(
                    RuntimeEvent(
                        cursor="assistant-image",
                        event_type="COMPLETED",
                        payload={
                            "content": (
                                "扫码：![二维码]"
                                "(sandbox:/runtime/workspace/project/lark-config-auth.png)"
                            ),
                        },
                    ),
                )
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = ImageEventRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, "二维码", workspace.default_model_provider_id, "image-event-key"
        )
        runtime.reload_calls = 0

        event = conversations.events(db, workspace.id, created["id"], None)["events"][0]

    assert runtime.reload_calls == 1
    assert event["payload"]["content"] == (
        "扫码：![二维码](/api/v1/agent-workspaces/"
        f"{workspace.id}/workspace/file?path=%2Fruntime%2Fworkspace%2Fproject%2F"
        f"lark-config-auth.png&binding_id={created['id']})"
    )


def test_agent_workspace_selected_skill_is_frozen_and_mounted(
    settings, container, db_session_factory, monkeypatch, skill_capability
):
    """A published workspace Skill reaches the native AgentSpec unchanged."""

    class CapturingRuntime(MockRuntime):
        request = None

        def create_conversation(self, request):
            self.request = request
            return super().create_conversation(request)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = CapturingRuntime()
    with (
        settings_context(settings),
        artifact_store_context(container.artifact_store),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        selected = conversations.replace_workspace_capabilities(
            db, workspace.id, (skill_capability["capability_id"],)
        )
        created = conversations.create_conversation(
            db, workspace.id, "带 Skill 的会话", workspace.default_model_provider_id, "skill-key"
        )

        assert selected == created["capabilities"]
        assert runtime.request is not None
        assert [skill.name for skill in runtime.request.agent_spec.skills] == ["test-skill"]
        assert runtime.request.agent_spec.skills[0].content == "# Test Skill\n"
        assert runtime.request.agent_spec.plugins == ()
        assert runtime.request.agent_spec.mcp_servers == ()

        # Later workspace-default changes do not alter the already native
        # conversation's frozen capability provenance.
        conversations.replace_workspace_capabilities(db, workspace.id, ())
        frozen = conversations.get_conversation(db, workspace.id, created["id"])["capabilities"]
        assert frozen == selected


@pytest.mark.parametrize("named_directory", [False, True])
def test_agent_workspace_session_configuration_is_inherited_by_bootstrap(
    settings, container, db_session_factory, monkeypatch, skill_capability, named_directory
):
    """New bootstrap conversations freeze the workspace's saved defaults."""

    class CapturingRuntime(MockRuntime):
        request = None

        def create_conversation(self, request):
            self.request = request
            return super().create_conversation(request)

        def reload_conversation(self, handle, *, expected=None):
            del expected
            assert self.request is not None
            identity = super().reload_conversation(handle)
            return RuntimeConversationIdentity(
                conversation_id=identity.conversation_id,
                workspace_working_dir=self.request.workspace_ref,
                persistence_dir=identity.persistence_dir,
                event_id=identity.event_id,
                parent_id=identity.parent_id,
                action_id=identity.action_id,
                tool_call_id=identity.tool_call_id,
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = CapturingRuntime()
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        artifact_store_context(container.artifact_store),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        directory_id = None
        if named_directory:
            project_root = (
                _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
            )
            (project_root / "backend").mkdir(parents=True, exist_ok=True)
            directory_id = work_directories.create_work_directory(
                db, workspace.id, "backend", ("backend",)
            )["id"]
        saved = conversations.replace_workspace_session_configuration(
            db, workspace.id, (skill_capability["capability_id"],), (), directory_id
        )

        assert saved == {
            "capability_version_ids": [skill_capability["capability_id"]],
            "credential_ids": [],
        }

        created = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=directory_id,
            model_provider_id=workspace.default_model_provider_id,
            model_name="test-model",
            reasoning_effort=None,
            content="请使用默认会话配置。",
            idempotency_key="workspace-session-defaults",
        )

        frozen = created["conversation"]["capabilities"]
        assert len(frozen) == 1
        assert frozen[0]["id"] == skill_capability["capability_id"]
        assert frozen[0]["capability_type"] == "SKILL"
        assert frozen[0]["capability_key"] == "test-skill"
        assert frozen[0]["digest"]
        assert runtime.request is not None
        assert [skill.name for skill in runtime.request.agent_spec.skills] == ["test-skill"]


def test_agent_workspace_loads_capability_through_native_marketplace(
    settings, container, db_session_factory, monkeypatch, skill_capability
):
    """A ready Conversation receives a new Skill only after native load_plugin."""

    class CapturingRuntime(MockRuntime):
        request = None
        plugin_refs: list[str]

        def __init__(self):
            super().__init__()
            self.plugin_refs = []

        def create_conversation(self, request):
            self.request = request
            return super().create_conversation(request)

        def can_accept_input(self, handle):
            del handle
            return True

        def load_plugin(self, handle, plugin_ref):
            del handle
            self.plugin_refs.append(plugin_ref)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = CapturingRuntime()
    with (
        tenant_user(FLOWWEAVE_USER_ID),
        settings_context(settings),
        artifact_store_context(container.artifact_store),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, "动态 Skill", workspace.default_model_provider_id, "dynamic-skill-key"
        )

        registration = runtime.request.agent_spec.agent_context.registered_marketplaces
        assert len(registration) == 1
        assert registration[0]["auto_load"] is False
        assert registration[0]["source"].endswith(f"/conversations/{created['id']}/marketplace")

        updated = conversations.add_conversation_capability(
            db, workspace.id, created["id"], skill_capability["capability_id"]
        )

        assert [item["id"] for item in updated["capabilities"]] == [
            skill_capability["capability_id"]
        ]
        assert len(runtime.plugin_refs) == 1
        assert runtime.plugin_refs[0].endswith(f"@flowweave-{created['id']}")


def test_agent_workspace_registers_capabilities_as_one_ordered_batch(
    settings, client, container, db_session_factory, monkeypatch, skill_capability
):
    """A batch preserves selection order and commits acknowledged native loads."""

    class CapturingRuntime(MockRuntime):
        plugin_refs: list[str]

        def __init__(self):
            super().__init__()
            self.plugin_refs = []

        def can_accept_input(self, handle):
            del handle
            return True

        def load_plugin(self, handle, plugin_ref):
            del handle
            self.plugin_refs.append(plugin_ref)
            if len(self.plugin_refs) == 2:
                raise DomainError("PLUGIN_LOAD_FAILED", "第二项能力加载失败", 502)

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("second-skill/SKILL.md", "# Second Skill\n")
    validated = client.post(
        "/api/v1/capability-imports/validate",
        json={
            "capability_type": "SKILL",
            "filename": "second-skill.zip",
            "content_base64": base64.b64encode(archive.getvalue()).decode(),
        },
    )
    assert validated.status_code == 200, validated.text
    committed = client.post(
        "/api/v1/capability-imports", json={"import_token": validated.json()["import_token"]}
    )
    assert committed.status_code == 201, committed.text
    second_skill = committed.json()["capabilities"][0]["capability_id"]

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = CapturingRuntime()
    with (
        tenant_user(FLOWWEAVE_USER_ID),
        settings_context(settings),
        artifact_store_context(container.artifact_store),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, "批量 Skill", workspace.default_model_provider_id, "batch-skill-key"
        )
        result = conversations.register_conversation_capabilities(
            db,
            workspace.id,
            created["id"],
            (skill_capability["capability_id"], second_skill),
        )

        assert result["completed"] is False
        assert result["loaded_capability_version_ids"] == [skill_capability["capability_id"]]
        assert result["failure"] == {
            "capability_version_id": second_skill,
            "code": "PLUGIN_LOAD_FAILED",
            "message": "第二项能力加载失败",
        }
        assert [item["id"] for item in result["conversation"]["capabilities"]] == [
            skill_capability["capability_id"]
        ]
        assert len(runtime.plugin_refs) == 2


def test_agent_workspace_selected_plugin_and_mcp_are_mounted(
    settings, client, container, db_session_factory, monkeypatch
):
    """Published Plugin and MCP versions reach the native AgentSpec."""

    plugin_archive = io.BytesIO()
    with zipfile.ZipFile(plugin_archive, "w") as archive:
        archive.writestr(
            ".plugin/plugin.json",
            json.dumps({"name": "agent-review", "version": "1.0.0"}),
        )
        archive.writestr("commands/review.md", "# Review\n")
    plugin_validation = client.post(
        "/api/v1/capability-imports/validate",
        json={
            "capability_type": "PLUGIN",
            "filename": "agent-review.zip",
            "content_base64": base64.b64encode(plugin_archive.getvalue()).decode(),
        },
    )
    assert plugin_validation.status_code == 200, plugin_validation.text
    plugin_commit = client.post(
        "/api/v1/capability-imports",
        json={"import_token": plugin_validation.json()["import_token"]},
    )
    assert plugin_commit.status_code == 201, plugin_commit.text
    plugin = plugin_commit.json()["capabilities"][0]

    mcp_validation = client.post(
        "/api/v1/capability-imports/validate",
        json={
            "capability_type": "MCP",
            "filename": "agent-mcp.json",
            "content_base64": base64.b64encode(
                json.dumps(
                    {
                        "mcpServers": {
                            "agent-local": {
                                "transport": "stdio",
                                "command": "python",
                                "args": ["-m", "agent_server"],
                            }
                        }
                    }
                ).encode()
            ).decode(),
        },
    )
    assert mcp_validation.status_code == 200, mcp_validation.text
    mcp_commit = client.post(
        "/api/v1/capability-imports",
        json={"import_token": mcp_validation.json()["import_token"]},
    )
    assert mcp_commit.status_code == 201, mcp_commit.text
    mcp = mcp_commit.json()["capabilities"][0]

    class CapturingRuntime(MockRuntime):
        request = None
        mcp_probe_request = None

        def create_conversation(self, request):
            self.request = request
            return super().create_conversation(request)

        def probe_mcp(self, request):
            self.mcp_probe_request = request
            return super().probe_mcp(request)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = CapturingRuntime()
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        artifact_store_context(container.artifact_store),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        selected = conversations.replace_workspace_capabilities(
            db,
            workspace.id,
            (plugin["capability_id"], mcp["capability_id"]),
        )
        readiness = conversations.probe_workspace_mcp_readiness(
            db, workspace.id, mcp["capability_id"]
        )
        assert readiness["state"] == "READY"
        assert readiness["error_kind"] is None
        assert readiness["tools"] == ["mock_read"]
        assert readiness["reason"] is None
        assert runtime.mcp_probe_request is not None
        assert runtime.mcp_probe_request.server.name == "agent-local"
        assert runtime.mcp_probe_request.runtime_resource_name == (
            f"agent-workspace-{workspace.id}"
        )
        created = conversations.create_conversation(
            db,
            workspace.id,
            "Plugin MCP 会话",
            workspace.default_model_provider_id,
            "plugin-mcp-key",
        )

        assert created["capabilities"] == selected
        assert runtime.request is not None
        assert [item.name for item in runtime.request.agent_spec.plugins] == ["agent-review"]
        plugin_source = runtime.request.agent_spec.plugins[0].source
        assert plugin_source.endswith(f"/plugins/agent-review-{plugin['capability_id']}")
        assert [item.name for item in runtime.request.agent_spec.mcp_servers] == ["agent-local"]
        assert runtime.request.agent_spec.mcp_servers[0].config == {
            "transport": "stdio",
            "command": "python",
            "args": ["-m", "agent_server"],
            "cwd": runtime.request.agent_spec.mcp_servers[0].workspace_path,
        }
        assert runtime.request.agent_spec.skills == ()


def test_agent_workspace_files_and_terminal_revalidate_draft_directory(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        (project_root / "backend").mkdir()
        (project_root / "backend/src").mkdir()
        (project_root / "backend/README.md").write_bytes(b"mock workspace file\n")
        directory = work_directories.create_work_directory(db, item.id, "后端", ("backend",))

        details = workspace.details(db, item.id, work_directory_id=directory["id"])
        assert details["working_directory"] == "/runtime/workspace/project/backend"
        assert details["ide"]["gateway"] == {
            "supported": False,
            "status": "未配置 SSH Remote",
            "note": "部署方配置 IDEA SSH 主机、用户和宿主机工作区根目录后可连接。",
        }
        assert details["files"] == [
            {
                "path": "/runtime/workspace/project/backend/src",
                "kind": "directory",
                "size": 0,
            },
            {
                "path": "/runtime/workspace/project/backend/README.md",
                "kind": "file",
                "size": 20,
            },
        ]
        downloaded = workspace.download(
            db,
            item.id,
            "/runtime/workspace/project/backend/README.md",
            work_directory_id=directory["id"],
        )
        assert downloaded.content == b"mock workspace file\n"
        (project_root / ".tmp").mkdir()
        (project_root / ".tmp/attachment-interaction-preview.svg").write_bytes(b"<svg/>")
        generated_image = workspace.download(
            db,
            item.id,
            f"{user_runtime_project_root(item.id)}/.tmp/attachment-interaction-preview.svg",
        )
        assert generated_image.content == b"<svg/>"
        with pytest.raises(DomainError, match="工作区范围"):
            workspace.download(
                db,
                item.id,
                f"{user_runtime_project_root(item.id)}/.openhands/secret.txt",
            )

        with pytest.raises(DomainError, match="当前工作目录范围"):
            workspace.download(
                db,
                item.id,
                "/runtime/workspace/project/README.md",
                work_directory_id=directory["id"],
            )
        resource_name, resource_id, working_directory, _ = workspace.terminal_details(
            db, item.id, work_directory_id=directory["id"]
        )
        assert resource_name == f"agent-workspace-{item.id}"
        assert resource_id
        assert working_directory == "/runtime/workspace/project/backend"
        work_directories.delete_work_directory(db, item.id, directory["id"])
        with pytest.raises(DomainError) as raised:
            workspace.details(db, item.id, work_directory_id=directory["id"])
        assert raised.value.code == "AGENT_WORK_DIRECTORY_NOT_FOUND"


def test_agent_workspace_text_preview_is_paged_and_download_remains_complete(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        runtime_path = "/runtime/workspace/project/large-report.md"
        content = ("一段完整的 Markdown 行，用于验证 UTF-8 和换行边界。\n".encode()) * 20_000
        (project_root / "large-report.md").write_bytes(content)

        first = workspace.download(db, item.id, runtime_path, preview=True)
        assert first.total_size == len(content)
        assert first.next_offset == len(first.content)
        assert 0 < len(first.content) <= 512 * 1024
        assert first.content.endswith(b"\n")

        second = workspace.download(
            db, item.id, runtime_path, preview=True, offset=first.next_offset
        )
        assert (
            second.content == content[first.next_offset : first.next_offset + len(second.content)]
        )
        assert second.next_offset is not None

        downloaded = workspace.download(db, item.id, runtime_path)
        assert downloaded.content == content
        assert downloaded.next_offset is None


def test_automation_workspace_files_are_readable_only_inside_its_frozen_scope(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        item = _ready_workspace_for_conversation(db)
        directory = work_directories.create_automation_work_directory(
            db, item.id, "11111111-1111-4111-8111-111111111111", "自动化日报"
        )
        project_root = _agent_project_root(settings, db, item)
        automation_id = "11111111-1111-4111-8111-111111111111"
        automation_relative_path = f".flowweave/automations/{automation_id}"
        automation_root = project_root / automation_relative_path
        report = automation_root / "reports" / "daily.html"
        report.parent.mkdir()
        report.write_text("<!doctype html><h1>日报</h1>", encoding="utf-8")
        (project_root / ".flowweave" / "private.txt").write_text("private", encoding="utf-8")

        runtime_root = user_runtime_project_root(item.id)
        report_path = f"{runtime_root}/{automation_relative_path}/reports/daily.html"
        directory_path = f"{runtime_root}/{automation_relative_path}/reports"
        listing = workspace.list_directory(
            db, item.id, parent_path=directory_path, work_directory_id=directory["id"]
        )
        assert listing["entries"] == [
            {"path": report_path, "kind": "file", "size": len(report.read_bytes())}
        ]
        assert (
            workspace.download(
                db, item.id, report_path, work_directory_id=directory["id"], preview=True
            ).content
            == report.read_bytes()
        )

        with pytest.raises(DomainError, match="当前工作目录范围"):
            workspace.download(
                db,
                item.id,
                f"{runtime_root}/.flowweave/private.txt",
                work_directory_id=directory["id"],
            )


def test_agent_workspace_creates_entries_at_the_authorized_root_and_subdirectory(
    settings, db_session_factory
):
    """The runtime root is a valid parent, despite `_host_path` being descendant-only."""

    with settings_context(settings), db_session_factory() as db:
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        (project_root / "docs").mkdir()
        runtime_root = workspace._runtime_root(item.id)

        workspace.create_entry(db, item.id, runtime_root, "README.md", "FILE")
        workspace.create_entry(db, item.id, f"{runtime_root}/docs", "guide.md", "FILE")

        assert (project_root / "README.md").is_file()
        assert (project_root / "docs/guide.md").is_file()


def test_agent_workspace_uploaded_file_target_rejects_out_of_scope_and_writes_once(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db:
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        (project_root / "docs").mkdir()
        runtime_root = user_runtime_project_root(item.id)
        path = workspace.write_uploaded_file(
            db, item.id, f"{runtime_root}/docs", "brief.txt", b"brief"
        )
        assert path == f"{runtime_root}/docs/brief.txt"
        assert (project_root / "docs/brief.txt").read_bytes() == b"brief"
        with pytest.raises(DomainError, match="同名"):
            workspace.write_uploaded_file(
                db, item.id, f"{runtime_root}/docs", "brief.txt", b"second"
            )
        with pytest.raises(DomainError, match="文件不存在"):
            workspace.write_uploaded_file(
                db, item.id, f"{runtime_root}/outside", "brief.txt", b"outside"
            )


def test_agent_workspace_details_exposes_configured_ssh_remote(settings, db_session_factory):
    configured = settings.model_copy(
        update={
            "runtime_host_workspace_root": "/srv/flowweave/workspaces",
            "ide_ssh_host": "dev.flowweave.test",
            "ide_ssh_user": "flowweave",
            "ide_ssh_port": 2222,
        }
    )
    with settings_context(configured), db_session_factory() as db:
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(configured, db, item)
        details = workspace.details(db, item.id)

        assert details["ide"]["gateway"] == {
            "supported": True,
            "status": "可通过 SSH 连接",
            "note": "在 JetBrains Gateway 中选择 SSH，并打开以下宿主机目录。",
            "transport": "SSH_REMOTE",
            "host": "dev.flowweave.test",
            "port": 2222,
            "user": "flowweave",
            "path": str(
                Path("/srv/flowweave/workspaces")
                / project_root.relative_to(configured.workspace_root)
            ),
            "ssh_command": "ssh -p 2222 flowweave@dev.flowweave.test",
        }


def test_agent_workspace_allows_only_bound_conversation_attachments_outside_scope(
    settings, db_session_factory, monkeypatch
):
    """An upload may be outside a frozen directory, but not outside its conversation."""

    class UploadRuntime(MockRuntime):
        def upload_workspace_file(
            self, handle, *, filename, content_type, content, attachment_owner_id=None
        ):
            del handle, filename, content_type, content
            assert attachment_owner_id is not None
            return (
                f"/runtime/workspace/project/service/.uploads/{attachment_owner_id}-{uuid4().hex}"
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **_kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="test-key",
        ),
    )

    with settings_context(settings), db_session_factory() as db, runtime_context(UploadRuntime()):
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        (project_root / "service").mkdir()
        (project_root / "service" / "README.md").write_text("scoped")
        directory = work_directories.create_work_directory(db, item.id, "服务", ("service",))
        owner = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "attachment-owner"
        )
        other = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "attachment-other"
        )
        # The work-directory is frozen on the binding.  Make both test
        # conversations use the restricted scope so unrelated files remain
        # outside their normal readable tree.
        for binding_id in (owner["id"], other["id"]):
            binding = db.get(AgentConversationBinding, binding_id)
            assert binding is not None
            binding.work_directory_version_id = directory["current_version"]["id"]
            binding.working_directory = "/runtime/workspace/project/service"
        db.flush()
        attachment = conversations.upload_attachment(
            db,
            item.id,
            owner["id"],
            filename="requirements.pdf",
            content_type="application/pdf",
            content=b"%PDF-1.7",
        )
        assert str(attachment["path"]).startswith("/runtime/workspace/project/service/.uploads/")
        upload_path = (
            project_root / "service" / ".uploads" / str(attachment["path"]).rsplit("/", 1)[-1]
        )
        upload_path.parent.mkdir()
        upload_path.write_bytes(b"%PDF-1.7")
        # A bound upload is previewable from the right-hand panel before it is
        # sent, but remains inaccessible to every other conversation.
        pending_download = workspace.download(
            db, item.id, str(attachment["path"]), binding_id=owner["id"]
        )
        assert pending_download.content == b"%PDF-1.7"
        # This test runtime deliberately returns the historical opaque path
        # with no suffix.  Preview and inline delivery must still use the
        # persisted attachment metadata rather than guessing from that path.
        assert pending_download.filename == "requirements.pdf"
        assert pending_download.content_type == "application/pdf"
        with pytest.raises(DomainError, match="当前工作目录范围"):
            workspace.download(db, item.id, str(attachment["path"]), binding_id=other["id"])
        conversations.message(
            db,
            item.id,
            owner["id"],
            "",
            (
                {
                    "path": str(attachment["path"]),
                    "filename": "requirements.pdf",
                    "mime_type": "application/pdf",
                    "byte_size": 8,
                },
            ),
        )

        details = workspace.details(db, item.id, binding_id=owner["id"])
        assert str(attachment["path"]) in {entry["path"] for entry in details["files"]}
        sent_download = workspace.download(
            db, item.id, str(attachment["path"]), binding_id=owner["id"]
        )
        assert sent_download.content == b"%PDF-1.7"
        assert sent_download.filename == "requirements.pdf"
        assert sent_download.content_type == "application/pdf"
        with pytest.raises(DomainError, match="当前工作目录范围"):
            workspace.download(db, item.id, str(attachment["path"]), binding_id=other["id"])
        conversations.delete_conversation(db, item.id, owner["id"], "delete-attachment-owner")
        assert not upload_path.exists()


def test_agent_workspace_allows_only_own_uncreated_draft_attachment(settings, db_session_factory):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        (project_root / "service").mkdir()
        directory = work_directories.create_work_directory(db, item.id, "服务", ("service",))
        owner_id = str(uuid4())
        other_owner_id = str(uuid4())
        uploads = project_root / "uploads"
        uploads.mkdir()
        owned_path = (
            f"{user_runtime_project_root(item.id)}/uploads/{owner_id}-{'a' * 32}--draft.png"
        )
        other_path = (
            f"{user_runtime_project_root(item.id)}/uploads/{other_owner_id}-{'b' * 32}--other.png"
        )
        (uploads / owned_path.rsplit("/", 1)[-1]).write_bytes(b"draft-image")
        (uploads / other_path.rsplit("/", 1)[-1]).write_bytes(b"other-image")

        preview = workspace.download(
            db,
            item.id,
            owned_path,
            work_directory_id=directory["id"],
            draft_attachment_owner_id=owner_id,
        )
        assert preview.content == b"draft-image"
        with pytest.raises(DomainError, match="当前工作目录范围"):
            workspace.download(
                db,
                item.id,
                other_path,
                work_directory_id=directory["id"],
                draft_attachment_owner_id=owner_id,
            )


def test_deleting_pending_agent_attachment_removes_its_file_and_projection(
    settings, db_session_factory, monkeypatch
):
    class UploadRuntime(MockRuntime):
        def upload_workspace_file(
            self, handle, *, filename, content_type, content, attachment_owner_id=None
        ):
            del handle, filename, content_type, content
            assert attachment_owner_id is not None
            return (
                f"/runtime/workspace/project/uploads/{attachment_owner_id}-{uuid4().hex}--draft.png"
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **_kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="test-key",
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(UploadRuntime()):
        item = _ready_workspace_for_conversation(db)
        binding = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "delete-pending-attachment"
        )
        attachment = conversations.upload_attachment(
            db,
            item.id,
            binding["id"],
            filename="draft.png",
            content_type="image/png",
            content=b"image",
        )
        upload_path = (
            _agent_project_root(settings, db, item)
            / "uploads"
            / str(attachment["path"]).rsplit("/", 1)[-1]
        )
        upload_path.parent.mkdir(exist_ok=True)
        upload_path.write_bytes(b"image")

        assert conversations.delete_pending_attachment(
            db, item.id, binding["id"], str(attachment["path"])
        )
        assert not upload_path.exists()
        assert (
            db.scalar(
                select(AgentConversationMessageAttachment).where(
                    AgentConversationMessageAttachment.binding_id == binding["id"],
                    AgentConversationMessageAttachment.path == attachment["path"],
                )
            )
            is None
        )


def test_deleting_sent_agent_attachment_is_rejected(settings, db_session_factory, monkeypatch):
    class UploadRuntime(MockRuntime):
        def upload_workspace_file(
            self, handle, *, filename, content_type, content, attachment_owner_id=None
        ):
            del handle, filename, content_type, content
            assert attachment_owner_id is not None
            return (
                f"/runtime/workspace/project/uploads/{attachment_owner_id}-{uuid4().hex}--sent.png"
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **_kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="test-key",
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(UploadRuntime()):
        item = _ready_workspace_for_conversation(db)
        binding = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "reject-sent-attachment-delete"
        )
        attachment = conversations.upload_attachment(
            db,
            item.id,
            binding["id"],
            filename="sent.png",
            content_type="image/png",
            content=b"image",
        )
        conversations.message(
            db,
            item.id,
            binding["id"],
            "",
            (
                {
                    "path": str(attachment["path"]),
                    "filename": "sent.png",
                    "mime_type": "image/png",
                    "byte_size": 5,
                },
            ),
        )

        with pytest.raises(DomainError, match="已发送的附件不能删除"):
            conversations.delete_pending_attachment(
                db, item.id, binding["id"], str(attachment["path"])
            )


def test_deleting_agent_conversation_deletes_resumable_upload_state(settings, db_session_factory):
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(MockRuntime()),
    ):
        item = _ready_workspace_for_conversation(db)
        binding = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "delete-resumable-upload"
        )
        upload = resumable_attachments.create_upload(
            db,
            host_kind="AGENT_WORKSPACE",
            host_id=item.id,
            host_scope_id=None,
            binding_id=binding["id"],
            work_directory_id=None,
            attachment_owner_id=binding["id"],
            filename="pending.png",
            mime_type="image/png",
            total_size=4,
        )
        resumable_attachments.put_part(db, upload, part_number=0, content=b"part")

        conversations.delete_conversation(
            db, item.id, binding["id"], "delete-resumable-upload-command"
        )
        db.flush()
        db.expire_all()

        assert db.get(AgentAttachmentUpload, upload.id) is None
        assert (
            db.scalar(
                select(AgentAttachmentUploadPart).where(
                    AgentAttachmentUploadPart.upload_id == upload.id
                )
            )
            is None
        )


def test_discarding_agent_workspace_draft_deletes_only_its_private_attachments(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db:
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        uploads = project_root / "uploads"
        uploads.mkdir()
        owner_id = str(uuid4())
        other_owner_id = str(uuid4())
        owned = uploads / f"{owner_id}-{'a' * 32}--draft.png"
        other = uploads / f"{other_owner_id}-{'b' * 32}--other.png"
        owned.write_bytes(b"draft")
        other.write_bytes(b"other")

        assert conversations.delete_draft_attachments(db, item.id, owner_id) == 1
        assert not owned.exists()
        assert other.exists()
        assert conversations.delete_draft_attachments(db, item.id, owner_id) == 0


def test_discarding_agent_workspace_draft_deletes_resumable_upload_state(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db:
        item = _ready_workspace_for_conversation(db)
        owner_id = str(uuid4())
        other_owner_id = str(uuid4())
        owned_upload = resumable_attachments.create_upload(
            db,
            host_kind="AGENT_WORKSPACE",
            host_id=item.id,
            host_scope_id=None,
            binding_id=None,
            work_directory_id=None,
            attachment_owner_id=owner_id,
            filename="draft.png",
            mime_type="image/png",
            total_size=5,
        )
        other_upload = resumable_attachments.create_upload(
            db,
            host_kind="AGENT_WORKSPACE",
            host_id=item.id,
            host_scope_id=None,
            binding_id=None,
            work_directory_id=None,
            attachment_owner_id=other_owner_id,
            filename="other.png",
            mime_type="image/png",
            total_size=5,
        )
        resumable_attachments.put_part(db, owned_upload, part_number=0, content=b"draft")
        resumable_attachments.put_part(db, other_upload, part_number=0, content=b"other")

        assert conversations.delete_draft_attachments(db, item.id, owner_id) == 0
        db.flush()
        db.expire_all()
        assert db.get(AgentAttachmentUpload, owned_upload.id) is None
        assert (
            db.scalar(
                select(AgentAttachmentUploadPart).where(
                    AgentAttachmentUploadPart.upload_id == owned_upload.id
                )
            )
            is None
        )
        assert db.get(AgentAttachmentUpload, other_upload.id) is not None
        assert (
            db.scalar(
                select(AgentAttachmentUploadPart).where(
                    AgentAttachmentUploadPart.upload_id == other_upload.id
                )
            )
            is not None
        )


def test_discarding_agent_workspace_draft_refuses_a_created_conversation(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        item = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "created-draft-owner"
        )

        with pytest.raises(DomainError) as caught:
            conversations.delete_draft_attachments(db, item.id, created["id"])

        assert caught.value.code == "AGENT_DRAFT_ALREADY_CREATED"


def test_deleting_work_directory_cascades_its_conversations(settings, db_session_factory):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        (project_root / "service").mkdir()
        directory = work_directories.create_work_directory(db, item.id, "服务", ("service",))
        first = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "delete-directory-first"
        )
        second = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "delete-directory-second"
        )
        for binding_id in (first["id"], second["id"]):
            binding = db.get(AgentConversationBinding, binding_id)
            assert binding is not None
            binding.work_directory_version_id = directory["current_version"]["id"]
            binding.working_directory = "/runtime/workspace/project/service"
        db.flush()

        work_directories.delete_work_directory(db, item.id, directory["id"])

        assert db.get(AgentWorkDirectory, directory["id"]) is None
        assert db.get(AgentConversationBinding, first["id"]) is None
        assert db.get(AgentConversationBinding, second["id"]) is None


def test_deleting_work_directory_discards_orphaned_provisioning_conversations(
    settings, db_session_factory
):
    class MissingConversationRuntime(MockRuntime):
        def __init__(self) -> None:
            super().__init__()
            self.deleted: list[str] = []

        def delete_conversation(self, handle):
            self.deleted.append(handle.conversation_id)
            raise DomainError(
                "RUNTIME_CONVERSATION_MISSING",
                "The original OpenHands Conversation is unavailable and cannot be replaced",
                409,
            )

    runtime = MissingConversationRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        (project_root / "orphaned-service").mkdir()
        directory = work_directories.create_work_directory(
            db, item.id, "孤儿创建记录", ("orphaned-service",)
        )
        created = conversations.create_conversation(
            db, item.id, None, item.default_model_provider_id, "orphaned-provisioning"
        )
        binding = db.get(AgentConversationBinding, created["id"])
        assert binding is not None
        native_conversation_id = binding.openhands_conversation_id
        binding.lifecycle = "PROVISIONING"
        binding.work_directory_version_id = directory["current_version"]["id"]
        binding.working_directory = "/runtime/workspace/project/orphaned-service"
        db.flush()

        work_directories.delete_work_directory(db, item.id, directory["id"])

        assert runtime.deleted == [native_conversation_id]
        assert db.get(AgentWorkDirectory, directory["id"]) is None
        assert db.get(AgentConversationBinding, created["id"]) is None


def test_agent_workspace_accepts_user_root_attachment_paths():
    owner_id = str(uuid4())
    workspace_root = "/runtime/workspace/project/users/00000000-0000-0000-0000-000000000002"
    path = f"{workspace_root}/uploads/{owner_id}-{uuid4().hex}--pasted.png"
    attachments = ({"path": path, "image_data_url": "data:image/png;base64,aW1hZ2U="},)

    conversations.validate_attachment_owners(owner_id, attachments, workspace_root=workspace_root)
    prompt, image_urls = conversations.message_payload("", attachments)

    assert path in prompt
    assert image_urls == ("data:image/png;base64,aW1hZ2U=",)
    with pytest.raises(DomainError, match="附件不属于当前会话"):
        conversations.validate_attachment_owners(
            owner_id,
            attachments,
            workspace_root="/runtime/workspace/project/users/00000000-0000-0000-0000-000000000003",
        )


def test_agent_workspace_multi_directory_files_are_scoped_and_frozen(settings, db_session_factory):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        item = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, item)
        for name in ("service-a", "service-b", "service-c"):
            (project_root / name).mkdir()
            (project_root / name / f"{name}.txt").write_text(name)
        (project_root / "outside.txt").write_text("outside")
        subprocess.run(
            ["git", "init", "-b", "main"],
            cwd=project_root / "service-a",
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "add", "service-a.txt"],
            cwd=project_root / "service-a",
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=FlowWeave Test",
                "-c",
                "user.email=flowweave@example.test",
                "commit",
                "-m",
                "initial",
            ],
            cwd=project_root / "service-a",
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "remote", "add", "origin", "ssh://git.example.test/product.git"],
            cwd=project_root / "service-a",
            check=True,
            capture_output=True,
        )

        directory = work_directories.create_work_directory(
            db, item.id, "跨服务", ("service-a", "service-b")
        )
        details = workspace.details(db, item.id, work_directory_id=directory["id"])
        assert details["scope"] == {
            "kind": "WORK_DIRECTORY",
            "id": directory["id"],
            "display_name": "跨服务",
        }
        assert details["working_directory"] == "/runtime/workspace/project"
        visible_paths = {entry["path"] for entry in details["files"]}
        assert visible_paths == {
            "/runtime/workspace/project/service-a",
            "/runtime/workspace/project/service-a/service-a.txt",
            "/runtime/workspace/project/service-b",
            "/runtime/workspace/project/service-b/service-b.txt",
        }
        assert details["repositories"][0]["branch"] == "main"
        assert len(details["repositories"][0]["head"]) == 40
        assert details["repositories"][0]["remote"] == ("ssh://git.example.test/product.git")
        _, _, terminal_directory, _ = workspace.terminal_details(
            db, item.id, work_directory_id=directory["id"]
        )
        assert terminal_directory == "/runtime/workspace/project"
        assert (
            workspace.download(
                db,
                item.id,
                "/runtime/workspace/project/service-a/service-a.txt",
                work_directory_id=directory["id"],
            ).content
            == b"service-a"
        )
        for denied in (
            "/runtime/workspace/project/service-c/service-c.txt",
            "/runtime/workspace/project/outside.txt",
        ):
            with pytest.raises(DomainError, match="当前工作目录范围"):
                workspace.download(db, item.id, denied, work_directory_id=directory["id"])

        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == item.id)
        )
        assert runtime is not None
        binding = AgentConversationBinding(
            workspace_id=item.id,
            runtime_session_id=runtime.id,
            work_directory_version_id=directory["current_version"]["id"],
            working_directory="/runtime/workspace/project",
            openhands_conversation_id="11111111-1111-4111-8111-111111111111",
            create_idempotency_key="frozen-multi-directory",
            lifecycle="ACTIVE",
        )
        db.add(binding)
        db.flush()
        work_directories.update_work_directory(
            db, item.id, directory["id"], display_name=None, selected_paths=("service-c",)
        )
        frozen = workspace.details(db, item.id, binding_id=binding.id)
        frozen_paths = {entry["path"] for entry in frozen["files"]}
        assert "/runtime/workspace/project/service-a/service-a.txt" in frozen_paths
        assert "/runtime/workspace/project/service-b/service-b.txt" in frozen_paths
        assert "/runtime/workspace/project/service-c/service-c.txt" not in frozen_paths
        with pytest.raises(DomainError, match="当前工作目录范围"):
            workspace.download(
                db,
                item.id,
                "/runtime/workspace/project/service-c/service-c.txt",
                binding_id=binding.id,
            )


def test_agent_workspace_bootstrap_creates_only_on_first_message_and_freezes_directory(
    settings, db_session_factory, monkeypatch
):
    class BootstrapRuntime(MockRuntime):
        request = None
        sent: list[str] = []
        created = 0
        initial_sent = False

        def create_conversation(self, request):
            self.request = request
            self.created += 1
            return super().create_conversation(request)

        def reload_conversation(self, handle, *, expected=None):
            del expected
            assert self.request is not None
            return RuntimeConversationIdentity(
                conversation_id=handle.conversation_id,
                workspace_working_dir=self.request.workspace_ref,
                persistence_dir=(
                    f"/runtime/state/conversations/{handle.conversation_id.replace('-', '')}"
                ),
                event_id=None,
                parent_id=None,
                action_id=None,
                tool_call_id=None,
            )

        def send_message(self, handle, content, image_urls=()):
            del handle, image_urls
            self.sent.append(content)
            self.initial_sent = True
            return RuntimeResult(status="RUNNING", cursor="first-user-event")

        def read_active_events(self, handle):
            del handle
            return RuntimeEventBatch(
                events=(
                    RuntimeEvent(
                        cursor="first-user-event",
                        event_type="MESSAGE",
                        payload={"source": "user", "parent_id": "__root__"},
                    ),
                )
                if self.initial_sent
                else ()
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = BootstrapRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, workspace)
        (project_root / "backend").mkdir()
        directory = work_directories.create_work_directory(db, workspace.id, "后端", ("backend",))
        assert conversations.list_conversations(db, workspace.id) == []

        first = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=directory["id"],
            model_provider_id=workspace.default_model_provider_id,
            content="实现接口",
            idempotency_key="draft-001",
        )
        replay = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=None,
            model_provider_id=workspace.default_model_provider_id,
            content="不得重复发送",
            idempotency_key="draft-001",
        )

        assert replay == first
        assert runtime.created == 1
        assert runtime.sent == ["实现接口"]
        assert runtime.request is not None
        assert runtime.request.workspace_ref == "/runtime/workspace/project/backend"
        assert first["cursor"] == "first-user-event"
        assert first["event_id"] == "first-user-event"
        assert (
            first["conversation"]["work_directory_version_id"] == directory["current_version"]["id"]
        )
        assert first["conversation"]["work_directory_id"] == directory["id"]
        assert first["conversation"]["working_directory"] == "/runtime/workspace/project/backend"
        assert first["conversation"]["display_title"] == "实现接口"
        assert first["conversation"]["title_state"] == "PENDING"
        title_task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "GENERATE_AGENT_CONVERSATION_TITLE"
            )
        )
        assert title_task is not None
        assert title_task.aggregate_id == first["conversation"]["id"]
        assert title_task.payload_json["first_message"] == "实现接口"
        assert title_task.available_at > title_task.created_at
        listed = conversations.list_conversations(db, workspace.id)
        assert listed[0]["work_directory_id"] == directory["id"]
        assert len(conversations.list_conversations(db, workspace.id)) == 1


def test_agent_workspace_bootstrap_starts_native_goal_without_plain_first_message(
    settings, db_session_factory, monkeypatch
):
    class GoalBootstrapRuntime(MockRuntime):
        goals: list[tuple[str, int]] = []
        messages: list[str] = []

        def start_goal(self, _handle, objective, max_iterations):
            self.goals.append((objective, max_iterations))

        def send_message(self, _handle, content, image_urls=()):
            del image_urls
            self.messages.append(content)
            return super().send_message(_handle, content)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = GoalBootstrapRuntime()
    objective = "实现接口并通过定向测试"
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=None,
            model_provider_id=workspace.default_model_provider_id,
            content=objective,
            goal_objective=objective,
            idempotency_key="goal-draft-001",
        )

        assert runtime.goals == [(objective, 3)]
        assert runtime.messages == []
        assert created["cursor"] is None
        assert created["conversation"]["display_title"] == objective
        assert created["conversation"]["title_state"] == "PENDING"
        title_task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "GENERATE_AGENT_CONVERSATION_TITLE"
            )
        )
        assert title_task is not None
        assert title_task.payload_json["first_message"] == objective


def test_workspace_activity_reads_questions_only_for_native_waiting_status(monkeypatch):
    statuses = ["idle", "finished", "paused", "error", "running", "waiting_for_user_input"]
    bindings = [SimpleNamespace(id=status, openhands_conversation_id=status) for status in statuses]
    native_activity = {
        status: RuntimeConversationActivity(status, status, datetime.now(UTC).isoformat())
        for status in statuses
    }
    probes = []

    def pending_question(handle):
        probes.append(handle)
        return SimpleNamespace(action_id="open-question")

    monkeypatch.setattr(
        conversations, "get_runtime", lambda: SimpleNamespace(get_pending_question=pending_question)
    )
    monkeypatch.setattr(conversations, "_handle", lambda _db, _workspace, binding: binding.id)
    result = conversations._open_question_binding_ids(None, None, bindings, native_activity)

    assert result == {"waiting_for_user_input": "open-question"}
    assert probes == ["waiting_for_user_input"]


def test_workspace_activity_keeps_long_waiting_questions(monkeypatch):
    bindings = [SimpleNamespace(id="waiting", openhands_conversation_id="waiting")]
    native_activity = {
        "waiting": RuntimeConversationActivity(
            "waiting",
            "waiting_for_user_input",
            (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        )
    }

    def pending_question(_handle):
        return SimpleNamespace(action_id="q")

    monkeypatch.setattr(
        conversations, "get_runtime", lambda: SimpleNamespace(get_pending_question=pending_question)
    )
    monkeypatch.setattr(conversations, "_handle", lambda _db, _workspace, binding: binding.id)

    assert conversations._open_question_binding_ids(None, None, bindings, native_activity) == {
        "waiting": "q"
    }


@pytest.mark.parametrize("source_version_state", ["PUBLISHED", "RETIRED", "missing"])
def test_sidebar_conversation_inherits_source_configuration_and_appends_context(
    settings, container, db_session_factory, monkeypatch, skill_capability, source_version_state
):
    class CapturingRuntime(MockRuntime):
        requests = []
        messages = []

        def create_conversation(self, request):
            self.requests.append(request)
            return super().create_conversation(request)

        def send_message(self, handle, content, image_urls=()):
            self.messages.append(content)
            return super().send_message(handle, content, image_urls)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = CapturingRuntime()
    prepared_history: list[tuple[str, str, tuple[dict[str, str], ...]]] = []
    monkeypatch.setattr(
        history_integration,
        "prepare_creation",
        lambda _db, workspace, target, references: prepared_history.append(
            (workspace.id, target.id, references)
        ),
    )
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        artifact_store_context(container.artifact_store),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        source_version_id = skill_capability["capability_id"]
        source = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=None,
            model_provider_id=workspace.default_model_provider_id,
            model_name="test-model",
            reasoning_effort="high",
            fallback_models=(
                {
                    "model_provider_id": str(workspace.default_model_provider_id),
                    "model_name": "fallback-model",
                    "reasoning_effort": "low",
                },
            ),
            content="主会话消息",
            capability_version_ids=(source_version_id,),
            idempotency_key="sidebar-source",
        )["conversation"]

        source_version = db.get(CapabilityVersion, source_version_id)
        latest_version = CapabilityVersion(
            package_id=source_version.package_id,
            blob_id=source_version.blob_id,
            version_no=source_version.version_no + 1,
            digest="f" * 64,
            normalized_config_json=dict(source_version.normalized_config_json),
            source_filename=source_version.source_filename,
            state="PUBLISHED",
        )
        db.add(latest_version)
        if source_version_state == "missing":
            db.delete(source_version)
        else:
            source_version.state = source_version_state
        db.commit()

        annotation = {
            "id": str(uuid4()),
            "anchor_kind": "CONVERSATION_TEXT",
            "anchor": {
                "source_binding_id": source["id"],
                "event_id": "source-event",
                "quote": "SELECT id\nFROM example;",
                "compact_start": 0,
            },
            "comment": "",
        }
        created = sidebar_conversations.create_sidebar_conversation(
            db,
            workspace.id,
            source_binding_id=source["id"],
            conversation_id=str(uuid4()),
            content="侧边追问",
            attachments=(),
            references=(),
            idempotency_key="sidebar-child",
            annotations=(annotation,),
        )["conversation"]
        child = db.get(AgentConversationBinding, created["id"])

        assert child is not None
        assert child.model_provider_id == source["model_provider_id"]
        assert child.model_name == source["model_name"]
        assert child.reasoning_effort == source["reasoning_effort"]
        assert child.fallback_models_json == [
            {
                "model_provider_id": str(workspace.default_model_provider_id),
                "model_name": "fallback-model",
                "reasoning_effort": "low",
            }
        ]
        assert child.working_directory == source["working_directory"]
        assert source["capabilities"][0]["id"] == source_version_id
        assert created["capabilities"][0]["id"] == latest_version.id
        recovered = sidebar_conversations.sidebar_conversation_for_source(
            db, workspace.id, source["id"]
        )
        assert recovered["binding_id"] == child.id
        assert recovered["source_binding_id"] == source["id"]
        assert recovered["expired"] is False
        assert len(runtime.requests) == 2
        _, _, encoded = runtime.messages[-1].partition("---FLOWWEAVE_MESSAGE_CONTEXT_V5---\n")
        envelope = json.loads(encoded)
        assert envelope["current_user_request"] == {"content": "侧边追问"}
        assert envelope["collaboration_annotations"] == [annotation]
        assert envelope["reference_materials"] == []
        assert prepared_history[0][2] == ()
        assert prepared_history[1][0:2] == (workspace.id, child.id)
        implicit_reference = prepared_history[1][2][0]
        assert implicit_reference["kind"] == "conversation"
        assert implicit_reference["source_binding_id"] == source["id"]
        assert (
            implicit_reference["source_conversation_id"]
            == db.get(AgentConversationBinding, source["id"]).openhands_conversation_id
        )
        suffix = runtime.requests[-1].agent_spec.agent_context.system_message_suffix
        assert "已隐式授权按需读取此主会话" in suffix
        assert "不要在当前任务不需要时查询" in suffix
        assert "max_content_chars 必须是 1 到 10000 的整数" in suffix
        assert f"主会话绑定标识：{source['id']}" in suffix


def _title_task_lease(task: BackgroundTask) -> Lease:
    task.state = TaskState.RUNNING
    task.lease_owner = "title-test-worker"
    task.lease_generation = 1
    task.lease_until = datetime.max.replace(tzinfo=UTC)
    return Lease(task.id, task.lease_owner, task.lease_generation)


def test_agent_workspace_title_task_generates_title_and_preserves_activity_time(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    monkeypatch.setattr(
        titles,
        "title_provider_snapshot",
        lambda *_args: TitleProviderSnapshot(
            "https://titles.example.test/v1",
            {"Authorization": "Bearer x"},
            "title-model",
            "CHAT_COMPLETIONS",
        ),
    )
    monkeypatch.setattr(
        titles,
        "generate_title",
        lambda _snapshot, prompt: "检查 Hello World 项目" if prompt else "",
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace_item = _ready_workspace_for_conversation(db)
        created = conversations.bootstrap_conversation(
            db,
            workspace_item.id,
            work_directory_id=None,
            model_provider_id=workspace_item.default_model_provider_id,
            content="当前目录下有没有 hello world 的项目",
            idempotency_key="title-task-001",
        )
        assert created["conversation"]["display_title"] == "当前目录下有没有 hello world 的项目"
        assert created["conversation"]["title_state"] == "PENDING"
        task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "GENERATE_AGENT_CONVERSATION_TITLE"
            )
        )
        assert task is not None
        binding = db.get(AgentConversationBinding, created["conversation"]["id"])
        assert binding is not None
        activity_time = binding.updated_at
        titles.process_agent_conversation_title(
            db, binding.id, task.payload_json, _title_task_lease(task)
        )
        db.flush()
        db.refresh(binding)
        assert binding.display_title == "检查 Hello World 项目"
        assert binding.title_state == "GENERATED"
        assert binding.updated_at == activity_time
        assert task.payload_json == {"title_generation": 1}


def test_agent_workspace_manual_title_wins_over_late_title_task(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    called = False

    def unexpected_title(*_args):
        nonlocal called
        called = True
        return "自动标题"

    monkeypatch.setattr(titles, "generate_title", unexpected_title)
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace_item = _ready_workspace_for_conversation(db)
        created = conversations.bootstrap_conversation(
            db,
            workspace_item.id,
            work_directory_id=None,
            model_provider_id=workspace_item.default_model_provider_id,
            content="自动标题不应该覆盖手动名称",
            idempotency_key="title-task-manual",
        )
        task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "GENERATE_AGENT_CONVERSATION_TITLE"
            )
        )
        assert task is not None

        conversations.patch_conversation(
            db, workspace_item.id, created["conversation"]["id"], "我的手动会话名"
        )
        titles.process_agent_conversation_title(
            db, created["conversation"]["id"], task.payload_json, _title_task_lease(task)
        )
        binding = db.get(AgentConversationBinding, created["conversation"]["id"])
        assert binding is not None
        assert binding.display_title == "我的手动会话名"
        assert binding.title_state == "MANUAL"
        assert binding.title_generation == 2
        assert called is False
        assert task.payload_json == {"title_generation": 1}


def test_agent_workspace_title_task_retains_first_sentence_and_logs_failure(
    settings, db_session_factory, monkeypatch, caplog
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    monkeypatch.setattr(
        titles,
        "title_provider_snapshot",
        lambda *_args: (_ for _ in ()).throw(ValueError("offline")),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace_item = _ready_workspace_for_conversation(db)
        created = conversations.bootstrap_conversation(
            db,
            workspace_item.id,
            work_directory_id=None,
            model_provider_id=workspace_item.default_model_provider_id,
            content="  修复会话标题生成的失败兜底。\n后续补充信息  ",
            idempotency_key="title-task-fallback",
        )
        task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "GENERATE_AGENT_CONVERSATION_TITLE"
            )
        )
        assert task is not None
        titles.process_agent_conversation_title(
            db, created["conversation"]["id"], task.payload_json, _title_task_lease(task)
        )
        binding = db.get(AgentConversationBinding, created["conversation"]["id"])
        assert binding is not None
        assert binding.display_title == "修复会话标题生成的失败兜底。"
        assert binding.title_state == "FALLBACK"
        assert any(
            record.message == "Agent conversation title generation failed; retaining fallback title"
            and "binding_id=" + binding.id in record.getMessage()
            and "reason=unknown_title_generation_error" in record.getMessage()
            and "error_type=ValueError" in record.getMessage()
            for record in caplog.records
        )


def test_title_retry_after_is_bounded_and_only_marks_transient_failures_retryable():
    request = titles.httpx.Request("POST", "https://titles.example.test/v1/chat/completions")
    response = titles.httpx.Response(429, headers={"Retry-After": "999"}, request=request)
    retryable = titles._retryable_failure(
        titles.httpx.HTTPStatusError("rate limited", request=request, response=response)
    )

    assert retryable is not None
    assert retryable.retry_delay_seconds == 300
    assert str(retryable) == "title generation retryable failure: http_status_429"

    bad_request = titles.httpx.Response(400, request=request)
    assert (
        titles._retryable_failure(
            titles.httpx.HTTPStatusError("bad request", request=request, response=bad_request)
        )
        is None
    )


def test_agent_workspace_title_task_429_keeps_pending_until_retries_exhaust(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    request = titles.httpx.Request("POST", "https://titles.example.test/v1/chat/completions")
    response = titles.httpx.Response(429, headers={"Retry-After": "30"}, request=request)
    failure = titles.httpx.HTTPStatusError("rate limited", request=request, response=response)
    monkeypatch.setattr(
        titles, "title_provider_snapshot", lambda *_args: (_ for _ in ()).throw(failure)
    )

    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace_item = _ready_workspace_for_conversation(db)
        created = conversations.bootstrap_conversation(
            db,
            workspace_item.id,
            work_directory_id=None,
            model_provider_id=workspace_item.default_model_provider_id,
            content="429 后应等待重试",
            idempotency_key="title-task-429-retry",
        )
        task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "GENERATE_AGENT_CONVERSATION_TITLE"
            )
        )
        assert task is not None
        binding = db.get(AgentConversationBinding, created["conversation"]["id"])
        assert binding is not None

        with pytest.raises(titles.RetryableTitleGenerationError) as caught:
            titles.process_agent_conversation_title(
                db, binding.id, task.payload_json, _title_task_lease(task)
            )

        assert caught.value.retry_delay_seconds == 30
        assert binding.title_state == "PENDING"
        assert task.payload_json["first_message"] == "429 后应等待重试"

        task.state = TaskState.DEAD
        titles.finalize_agent_conversation_title_failure(db, binding.id, task.payload_json, task.id)
        db.flush()
        db.refresh(binding)
        db.refresh(task)
        assert binding.title_state == "FALLBACK"
        assert task.payload_json == {"title_generation": 1}


def test_title_cleaning_rejects_answer_like_output_and_keeps_short_phrases():
    fallback = "你是谁"

    assert titles._clean_title("我是 Codex，一个编程助手。", fallback) == fallback
    assert titles._clean_title("我可以帮你修改代码", fallback) == fallback
    assert titles._clean_title("检查当前目录", fallback) == "检查当前目录"
    assert titles._clean_title("这是一段超过标题限制的中文内容" * 3, fallback) == fallback


def test_chat_completions_title_uses_provider_protocol(monkeypatch):
    captured: dict[str, object] = {}

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "问候与协助"}}]}

    class Client:
        def __init__(self, **kwargs):
            captured["client"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def post(self, url, **kwargs):
            captured.update({"url": url, **kwargs})
            return Response()

    monkeypatch.setattr(titles.httpx, "Client", Client)
    generated = titles.generate_title(
        TitleProviderSnapshot(
            "https://models.example.test/v1",
            {"Authorization": "Bearer token"},
            "title-model",
            "CHAT_COMPLETIONS",
        ),
        "你好",
    )

    assert generated == "问候与协助"
    assert captured["url"] == "https://models.example.test/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer token"
    assert captured["json"]["stream"] is False
    assert "temperature" not in captured["json"]


def test_responses_title_uses_streaming_provider_protocol(monkeypatch):
    captured: dict[str, object] = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def raise_for_status(self):
            return None

        def iter_lines(self):
            return iter(
                (
                    'data: {"type":"response.output_text.delta","delta":"问候"}',
                    'data: {"type":"response.output_text.delta","delta":"与协助"}',
                    'data: {"type":"response.completed","response":{"output":[]}}',
                    "data: [DONE]",
                )
            )

    class Client:
        def __init__(self, **kwargs):
            captured["client"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def stream(self, method, url, **kwargs):
            captured.update({"method": method, "url": url, **kwargs})
            return Response()

    monkeypatch.setattr(titles.httpx, "Client", Client)
    generated = titles.generate_title(
        TitleProviderSnapshot(
            "https://chatgpt.example.test/backend-api/codex",
            {"Authorization": "Bearer token", "Accept": "application/json"},
            "gpt-5.6-terra",
            "RESPONSES",
        ),
        "你好",
    )

    assert generated == "问候与协助"
    assert captured["method"] == "POST"
    assert captured["url"] == "https://chatgpt.example.test/backend-api/codex/responses"
    assert captured["headers"]["Accept"] == "text/event-stream"
    assert captured["json"]["stream"] is True
    assert captured["json"]["store"] is False


def test_agent_workspace_terminal_session_names_are_safe_and_instance_scoped():
    first = workspace.terminal_session_name(
        "workspace-id",
        "sha256:ABCDEF0123456789",
        "11111111-1111-4111-8111-111111111111",
    )
    second = workspace.terminal_session_name(
        "workspace-id",
        "sha256:ABCDEF0123456789",
        "22222222-2222-4222-8222-222222222222",
    )

    assert first != second
    assert len(first) <= 64
    assert len(second) <= 64
    assert first.startswith("fw-agent-abcdef012345-")
    assert all(
        character.islower() or character.isdigit() or character == "-" for character in first
    )


@pytest.mark.parametrize("failure_stage", ["message", "history"])
def test_agent_workspace_bootstrap_explicit_failure_cleans_up_hidden_conversation(
    settings, db_session_factory, monkeypatch, failure_stage
):
    class FailingBootstrapRuntime(MockRuntime):
        deleted = 0
        fail_send = True

        def send_message(self, handle, content, image_urls=()):
            if self.fail_send:
                raise DomainError("AGENT_INPUT_REJECTED", "invalid first input", 422)
            return super().send_message(handle, content, image_urls)

        def delete_conversation(self, handle):
            del handle
            self.deleted += 1

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = FailingBootstrapRuntime()
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        from flowweave.modules.agent_sessions.infrastructure.models import (
            AgentConversationCredentialSync,
        )
        from flowweave.modules.credentials.infrastructure.models import WebsiteCredential

        workspace = _ready_workspace_for_conversation(db)
        credential = WebsiteCredential(
            name="bootstrap-fixture",
            target_host="example.test",
            auth_type="TOKEN",
            encrypted_secret=encrypt_secret("fixture-secret"),
        )
        db.add(credential)
        db.commit()
        if failure_stage == "history":

            def reject_history(db, _workspace, binding, _references):
                assert (
                    db.scalar(
                        select(AgentConversationCredentialSync).where(
                            AgentConversationCredentialSync.binding_id == binding.id
                        )
                    )
                    is not None
                )
                raise DomainError(
                    "AGENT_HISTORY_CAPABILITY_UNAVAILABLE", "history unavailable", 409
                )

            monkeypatch.setattr(conversations, "_ensure_history_references", reject_history)
        draft_id = str(uuid4())
        expected = "history unavailable" if failure_stage == "history" else "invalid first input"
        with pytest.raises(DomainError, match=expected):
            conversations.bootstrap_conversation(
                db,
                workspace.id,
                work_directory_id=None,
                conversation_id=draft_id,
                model_provider_id=workspace.default_model_provider_id,
                content="会失败",
                idempotency_key="draft-known-failure",
            )
        assert db.scalar(select(AgentConversationBinding)) is None
        assert db.scalar(select(AgentConversationCommand)) is None
        assert runtime.deleted == 1
        assert db.scalar(select(AgentConversationCredentialSync)) is None
        assert db.get(WebsiteCredential, credential.id) is not None
        assert conversations.list_conversations(db, workspace.id) == []

        runtime.fail_send = False
        monkeypatch.setattr(conversations, "_ensure_history_references", lambda *_args: True)
        result = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=None,
            conversation_id=draft_id,
            model_provider_id=workspace.default_model_provider_id,
            content="重试原草稿",
            idempotency_key="draft-known-failure",
        )
        assert result["conversation"]["id"] == draft_id
        assert result["accepted"] is True
        assert len(list(db.scalars(select(AgentConversationCredentialSync)))) == 1


@pytest.mark.parametrize(
    "cancel_stage", ["before_reserve", "before_native_create", "before_send", "after_send"]
)
def test_agent_workspace_bootstrap_cancel_until_first_message_is_dispatched(
    settings, db_session_factory, monkeypatch, cancel_stage
):
    class CancelRuntime(MockRuntime):
        deleted = 0
        created = 0
        sent: list[str] = []

        def create_conversation(self, request):
            self.created += 1
            return super().create_conversation(request)

        def send_message(self, handle, content, image_urls=()):
            self.sent.append(content)
            return super().send_message(handle, content, image_urls)

        def delete_conversation(self, handle):
            del handle
            self.deleted += 1

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = CancelRuntime()
    key = "draft-cancel"
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        draft_id = str(uuid4())

        def start():
            return conversations.bootstrap_conversation(
                db,
                workspace.id,
                work_directory_id=None,
                conversation_id=draft_id,
                model_provider_id=workspace.default_model_provider_id,
                content="撤回我",
                idempotency_key=key,
            )

        if cancel_stage == "before_reserve":
            assert conversations.cancel_bootstrap(db, workspace.id, key) == {"cancelled": True}
            with pytest.raises(DomainError) as caught:
                start()
            assert caught.value.code == "AGENT_MESSAGE_CANCELLED"
            assert runtime.created == 0 and runtime.sent == []
            return

        original = {
            "before_native_create": "_create_native_conversation",
            "before_send": "_claim_bootstrap_dispatch",
            "after_send": "_activate_bootstrapped_conversation",
        }[cancel_stage]
        real = getattr(conversations, original)

        def cancel_then_continue(*args, **kwargs):
            if cancel_stage == "before_send" and not kwargs.get("dispatching"):
                return real(*args, **kwargs)
            result = conversations.cancel_bootstrap(db, workspace.id, key)
            cancel_then_continue.result = result
            return real(*args, **kwargs)

        monkeypatch.setattr(conversations, original, cancel_then_continue)
        if cancel_stage == "after_send":
            # The first user event is already native: it cannot be retracted.
            result = start()
            assert cancel_then_continue.result == {"cancelled": False}
            assert result["accepted"] is True and runtime.sent == ["撤回我"]
            assert db.get(AgentConversationBinding, draft_id) is not None
            return
        with pytest.raises(DomainError) as caught:
            start()
        assert caught.value.code == "AGENT_MESSAGE_CANCELLED"
        assert cancel_then_continue.result == {"cancelled": True}
        assert runtime.sent == []
        assert db.scalar(select(AgentConversationBinding)) is None
        assert db.scalar(select(AgentConversationCommand)) is None
        assert conversations.list_conversations(db, workspace.id) == []


def test_agent_workspace_bootstrap_rejects_reuse_of_deleted_draft_id(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(MockRuntime()),
    ):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=None,
            model_provider_id=workspace.default_model_provider_id,
            content="首条消息",
            idempotency_key="deleted-draft",
        )
        conversations.delete_conversation(
            db, workspace.id, created["conversation"]["id"], "delete-draft"
        )

        recreated = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=None,
            model_provider_id=workspace.default_model_provider_id,
            content="删除后重新创建",
            idempotency_key="deleted-draft",
        )
        assert recreated["conversation"]["id"] != created["conversation"]["id"]


def test_agent_workspace_bootstrap_explicit_openhands_500_is_not_ambiguous(
    settings, db_session_factory, monkeypatch
):
    class RejectedBootstrapRuntime(MockRuntime):
        deleted = 0

        def send_message(self, handle, content, image_urls=()):
            del handle, content, image_urls
            raise DomainError(
                "OPENHANDS_REQUEST_FAILED",
                "OpenHands rejected the event",
                502,
                {"status_code": 500, "outcome_unknown": False},
            )

        def delete_conversation(self, handle):
            del handle
            self.deleted += 1

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = RejectedBootstrapRuntime()
    with (
        tenant_user(FLOWWEAVE_USER_ID),
        settings_context(settings),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        with pytest.raises(DomainError) as raised:
            conversations.bootstrap_conversation(
                db,
                workspace.id,
                work_directory_id=None,
                model_provider_id=workspace.default_model_provider_id,
                content="会失败",
                idempotency_key="draft-explicit-openhands-500",
            )
        assert raised.value.code == "OPENHANDS_REQUEST_FAILED"
        assert db.scalar(select(AgentConversationBinding)) is None
        assert db.scalar(select(AgentConversationCommand)) is None
        assert runtime.deleted == 1
        assert conversations.list_conversations(db, workspace.id) == []


def test_agent_workspace_bootstrap_mcp_initialization_failure_is_not_ambiguous(
    settings, db_session_factory, monkeypatch
):
    class FailingMcpInitializationRuntime(MockRuntime):
        def create_conversation(self, request):
            del request
            raise DomainError(
                "MCP_INITIALIZATION_UNAVAILABLE",
                "upstream MCP timeout",
                503,
                {"error_kind": "timeout"},
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    with (
        tenant_user(FLOWWEAVE_USER_ID),
        settings_context(settings),
        db_session_factory() as db,
        runtime_context(FailingMcpInitializationRuntime()),
    ):
        workspace = _ready_workspace_for_conversation(db)
        with pytest.raises(DomainError) as raised:
            conversations.bootstrap_conversation(
                db,
                workspace.id,
                work_directory_id=None,
                model_provider_id=workspace.default_model_provider_id,
                content="首条消息",
                idempotency_key="draft-mcp-timeout",
            )
        assert raised.value.code == "AGENT_MCP_UNAVAILABLE"
        assert raised.value.details == {"error_kind": "timeout", "capability_keys": []}
        assert db.scalar(select(AgentConversationBinding)) is None
        assert db.scalar(select(AgentConversationCommand)) is None
        assert conversations.list_conversations(db, workspace.id) == []


def test_agent_workspace_bootstrap_ambiguous_delivery_never_resends(
    settings, db_session_factory, monkeypatch
):
    class AmbiguousBootstrapRuntime(MockRuntime):
        sent = 0

        def send_message(self, handle, content, image_urls=()):
            del handle, content, image_urls
            self.sent += 1
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "temporary network failure",
                503,
                {"outcome_unknown": True},
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = AmbiguousBootstrapRuntime()
    with (
        tenant_user(FLOWWEAVE_USER_ID),
        settings_context(settings),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        for content in ("首条消息", "不得重发"):
            with pytest.raises(DomainError) as raised:
                conversations.bootstrap_conversation(
                    db,
                    workspace.id,
                    work_directory_id=None,
                    model_provider_id=workspace.default_model_provider_id,
                    content=content,
                    idempotency_key="draft-ambiguous",
                )
            assert raised.value.code == "AGENT_BOOTSTRAP_DELIVERY_AMBIGUOUS"
        command = db.scalar(select(AgentConversationCommand))
        assert command is not None and command.state == "AMBIGUOUS"
        assert runtime.sent == 1
        assert conversations.list_conversations(db, workspace.id) == []


@pytest.mark.parametrize("lazy_system_prompt", [False, True])
def test_agent_workspace_bootstrap_reconciles_ambiguous_delivery_by_native_event_identity(
    settings, db_session_factory, monkeypatch, lazy_system_prompt
):
    class ReconciledBootstrapRuntime(MockRuntime):
        sent = 0

        def send_message(self, handle, content, image_urls=()):
            del handle, content, image_urls
            self.sent += 1
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "response lost",
                503,
                {"outcome_unknown": True},
            )

        def read_active_events(self, handle):
            del handle
            return RuntimeEventBatch(
                events=(
                    *(
                        (
                            RuntimeEvent(
                                cursor="native-system-prompt",
                                event_type="STATE",
                                payload={"source_type": "SystemPromptEvent", "parent_id": None},
                            ),
                        )
                        if lazy_system_prompt
                        else ()
                    ),
                    RuntimeEvent(
                        cursor="native-first-user",
                        event_type="MESSAGE",
                        payload={
                            "source": "user",
                            "parent_id": "native-system-prompt"
                            if lazy_system_prompt
                            else "__root__",
                        },
                    ),
                )
            )

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = ReconciledBootstrapRuntime()
    with (
        tenant_user(FLOWWEAVE_USER_ID),
        settings_context(settings),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        result = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=None,
            model_provider_id=workspace.default_model_provider_id,
            content="首条消息",
            idempotency_key="draft-reconciled",
        )
        assert result["cursor"] == "native-first-user"
        assert result["conversation"]["lifecycle"] == "ACTIVE"
        assert runtime.sent == 1


def test_agent_workspace_bootstrap_retries_ambiguous_creation_with_original_uuid(
    settings, db_session_factory, monkeypatch
):
    class CreationRetryRuntime(MockRuntime):
        created = 0
        sent = 0

        def create_conversation(self, request):
            self.created += 1
            super().create_conversation(request)
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "create response lost",
                503,
                {"outcome_unknown": True},
            )

        def send_message(self, handle, content, image_urls=()):
            self.sent += 1
            return super().send_message(handle, content, image_urls)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = CreationRetryRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        with pytest.raises(DomainError) as raised:
            conversations.bootstrap_conversation(
                db,
                workspace.id,
                work_directory_id=None,
                model_provider_id=workspace.default_model_provider_id,
                content="首条消息",
                idempotency_key="draft-create-ambiguous",
            )
        assert raised.value.code == "AGENT_BOOTSTRAP_CREATION_AMBIGUOUS"

        result = conversations.bootstrap_conversation(
            db,
            workspace.id,
            work_directory_id=None,
            model_provider_id=workspace.default_model_provider_id,
            content="首条消息",
            idempotency_key="draft-create-ambiguous",
        )
        assert result["conversation"]["lifecycle"] == "ACTIVE"
        assert runtime.created == 1
        assert runtime.sent == 1


def test_agent_workspace_bootstrap_api_requires_idempotency_key(
    client, settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db:
        workspace = _ready_workspace_for_conversation(db)
        db.commit()
        workspace_id = workspace.id

    missing = client.post(
        f"/api/v1/agent-workspaces/{workspace_id}/conversations",
        json={
            "model_provider_id": "missing",
            "model_name": "test-model",
            "content": "首条消息",
        },
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "AGENT_BOOTSTRAP_IDEMPOTENCY_KEY_REQUIRED"

    created = client.post(
        f"/api/v1/agent-workspaces/{workspace_id}/conversations",
        headers={"Idempotency-Key": "bootstrap-http-001"},
        json={
            "model_provider_id": workspace.default_model_provider_id,
            "model_name": "test-model",
            "content": "首条消息",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["accepted"] is True
    assert created.json()["conversation"]["lifecycle"] == "ACTIVE"


def test_agent_workspace_message_failure_is_ambiguous_and_delete_is_tombstoned(
    settings, db_session_factory, monkeypatch
):
    class FailingRuntime(MockRuntime):
        def send_message(self, handle, content, image_urls=()):
            del handle, content, image_urls
            raise DomainError("EXECUTOR_UNAVAILABLE", "upstream unavailable", 503)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(FailingRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        try:
            conversations.message(db, workspace.id, created["id"], "hello")
        except DomainError as exc:
            assert exc.code == "AGENT_MESSAGE_DELIVERY_AMBIGUOUS"
            assert exc.status == 504
        else:
            raise AssertionError("message transport failure must not be retried")

        conversations.delete_conversation(db, workspace.id, created["id"], "delete-key")
        assert conversations.list_conversations(db, workspace.id) == []


def test_agent_workspace_management_lists_selected_conversations_and_skips_running(
    settings, db_session_factory, monkeypatch
):
    from cryptography.fernet import Fernet

    from flowweave.modules.users.application.security import tenant_user

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )

    class RunningSecondConversationRuntime(MockRuntime):
        def input_readiness(self, handle):
            if handle.conversation_id == running_native_id:
                return RuntimeInputReadiness(ready=False, execution_status="running")
            return super().input_readiness(handle)

    running_native_id = ""
    runtime = RunningSecondConversationRuntime()
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        provider = db.get(ModelProvider, workspace.default_model_provider_id)
        assert provider is not None
        provider.encrypted_api_key = Fernet(settings.credentials_master_key.encode()).encrypt(
            b"management-test-api-key"
        )
        db.flush()
        completed = conversations.create_conversation(
            db,
            workspace.id,
            "可清理会话",
            workspace.default_model_provider_id,
            "management-completed",
        )
        running = conversations.create_conversation(
            db,
            workspace.id,
            "运行中会话",
            workspace.default_model_provider_id,
            "management-running",
        )
        completed_binding = db.get(AgentConversationBinding, completed["id"])
        running_binding = db.get(AgentConversationBinding, running["id"])
        assert completed_binding is not None and running_binding is not None
        completed_binding.last_message_at = datetime.now(UTC) - timedelta(days=45)
        running_native_id = running_binding.openhands_conversation_id
        db.flush()

        listed = conversations.list_management_conversations(db, workspace.id)
        assert [item["id"] for item in listed["items"]] == [running["id"], completed["id"]]
        assert listed["items"][1]["last_message_at"] == (
            completed_binding.last_message_at.isoformat()
        )

        result = conversations.delete_management_conversations(
            db,
            workspace.id,
            (completed["id"], running["id"], completed["id"]),
            "management-delete",
        )

        assert result["deleted_ids"] == [completed["id"]]
        assert result["skipped"] == [{"id": running["id"], "code": "AGENT_CONVERSATION_RUNNING"}]
        assert db.get(AgentConversationBinding, completed["id"]) is None
        assert db.get(AgentConversationBinding, running["id"]) is not None


@pytest.mark.parametrize("archive_mode", ["normal", "legacy", "running"])
def test_agent_workspace_archives_and_restores_directories_and_conversations(
    settings, db_session_factory, monkeypatch, archive_mode
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(MockRuntime()),
    ):
        workspace = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
        project_root.mkdir(mode=0o700, exist_ok=True)
        (project_root / "archive-target").mkdir()
        directory = work_directories.create_work_directory(
            db, workspace.id, "待归档工作区", ("archive-target",)
        )
        archived_directory = work_directories.archive_work_directory(
            db, workspace.id, directory["id"]
        )
        assert archived_directory["state"] == "ARCHIVED"
        assert [
            item["id"] for item in work_directories.list_work_directories(db, workspace.id)["items"]
        ] == []
        assert [
            item["id"]
            for item in work_directories.list_work_directories(
                db, workspace.id, include_archived=True
            )["items"]
        ] == [directory["id"]]
        assert (
            work_directories.restore_work_directory(db, workspace.id, directory["id"])["state"]
            == "ACTIVE"
        )

        conversation = conversations.create_conversation(
            db,
            workspace.id,
            "待归档会话",
            workspace.default_model_provider_id,
            "archive-conversation",
        )
        archived_conversation = conversations.archive_conversation(
            db, workspace.id, conversation["id"]
        )
        assert archived_conversation["archived_at"] is not None
        assert conversations.list_conversations(db, workspace.id) == []
        assert (
            conversations.list_management_conversations(db, workspace.id, archived=False)["items"]
            == []
        )
        managed = conversations.list_management_conversations(db, workspace.id, archived=True)[
            "items"
        ]
        assert [item["id"] for item in managed] == [conversation["id"]]
        assert managed[0]["archived_at"] is not None
        restored_conversation = conversations.restore_conversation(
            db, workspace.id, conversation["id"]
        )
        assert restored_conversation["archived_at"] is None
        assert [item["id"] for item in conversations.list_conversations(db, workspace.id)] == [
            conversation["id"]
        ]

        # Include a child frozen against an older directory version and an
        # unrelated root conversation. Batch operations must cover all versions.
        children = []
        for index in range(2):
            created = conversations.create_conversation(
                db,
                workspace.id,
                f"目录会话 {index}",
                workspace.default_model_provider_id,
                f"directory-child-{index}",
            )
            child = db.get(AgentConversationBinding, created["id"])
            child.work_directory_version_id = directory["current_version"]["id"]
            child.working_directory = directory["current_version"]["working_directory"]
            children.append(child)
            if index == 0:
                (project_root / "archive-target-v2").mkdir()
                directory = work_directories.update_work_directory(
                    db,
                    workspace.id,
                    directory["id"],
                    display_name=None,
                    selected_paths=("archive-target-v2",),
                )
        db.flush()
        assert children[0].work_directory_version_id != children[1].work_directory_version_id
        if archive_mode == "running":
            original = conversations.assert_conversation_stopped

            def reject_running(_db, _workspace_id, binding_id, **kwargs):
                if binding_id == children[1].id:
                    raise DomainError("AGENT_CONVERSATION_RUNNING", "会话正在运行", 409)

            monkeypatch.setattr(conversations, "assert_conversation_stopped", reject_running)
            with pytest.raises(DomainError, match="会话正在运行"):
                work_directories.archive_work_directory(db, workspace.id, directory["id"])
            assert (
                work_directories.get_work_directory(db, workspace.id, directory["id"])["state"]
                == "ACTIVE"
            )
            assert all(child.archived_at is None for child in children)
            monkeypatch.setattr(conversations, "assert_conversation_stopped", original)
        if archive_mode == "legacy":
            from importlib.util import module_from_spec, spec_from_file_location

            from alembic.migration import MigrationContext
            from alembic.operations import Operations

            from flowweave.modules.agent_workspaces.infrastructure.models import AgentWorkDirectory

            archived_directory = db.get(AgentWorkDirectory, directory["id"])
            archived_directory.archived_at = datetime.now(UTC)
            db.flush()
            path = (
                Path(__file__).parents[1] / "migrations/versions/0184_cascade_directory_archives.py"
            )
            spec = spec_from_file_location("cascade_directory_archives", path)
            migration = module_from_spec(spec)
            spec.loader.exec_module(migration)
            with Operations.context(MigrationContext.configure(db.connection())):
                migration.upgrade()
                migration.upgrade()  # Idempotent data repair.
            db.refresh(children[0])
            db.refresh(children[1])
        else:
            work_directories.archive_work_directory(db, workspace.id, directory["id"])
        assert all(child.archived_at is not None for child in children)
        timestamps = [child.archived_at for child in children]
        work_directories.archive_work_directory(db, workspace.id, directory["id"])
        assert [child.archived_at for child in children] == timestamps
        assert (
            conversations.list_management_conversations(
                db,
                workspace.id,
                work_directory_id=directory["id"],
                archived=False,
            )["items"]
            == []
        )
        assert {
            item["id"]
            for item in conversations.list_management_conversations(
                db,
                workspace.id,
                work_directory_id=directory["id"],
                archived=True,
            )["items"]
        } == {child.id for child in children}
        assert db.get(AgentConversationBinding, conversation["id"]).archived_at is None
        assert (
            conversations.restore_conversation(db, workspace.id, children[0].id)["archived_at"]
            is None
        )
        assert (
            work_directories.get_work_directory(db, workspace.id, directory["id"])["state"]
            == "ACTIVE"
        )
        assert children[1].archived_at is not None
        work_directories.archive_work_directory(db, workspace.id, directory["id"])
        work_directories.restore_work_directory(db, workspace.id, directory["id"])
        assert all(child.archived_at is None for child in children)


def test_agent_workspace_management_lists_case_workspaces_by_case_name(
    settings, db_session_factory
):
    from flowweave.modules.cases.infrastructure.models import Case

    with settings_context(settings), tenant_user(FLOWWEAVE_USER_ID), db_session_factory() as db:
        workspace = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
        project_root.mkdir(mode=0o700, exist_ok=True)
        case_path = project_root / ".flowweave" / "cases" / "case-management"
        case_path.mkdir(parents=True)
        directory = work_directories.create_work_directory(
            db,
            workspace.id,
            "Case · 旧目录名称 · 12345678",
            (".flowweave/cases/case-management",),
        )
        item = Case(
            id="case-management",
            name="跨部门迁移场景",
            description="",
            objective="完成迁移",
            control_work_directory_id=directory["id"],
        )
        db.add(item)
        db.flush()

        assert work_directories.list_work_directories(db, workspace.id)["items"] == []
        managed = work_directories.list_management_workspaces(db, workspace.id)["items"]
        identity = [
            (
                entry["id"],
                entry["display_name"],
                entry["workspace_kind"],
                entry["source_id"],
            )
            for entry in managed
        ]
        assert identity == [(directory["id"], "跨部门迁移场景", "CASE", item.id)]


def test_agent_workspace_management_scopes_to_the_selected_work_directory(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(MockRuntime()),
    ):
        workspace = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
        project_root.mkdir(mode=0o700, exist_ok=True)
        (project_root / "backend").mkdir()
        directory = work_directories.create_work_directory(db, workspace.id, "后端", ("backend",))
        root_conversation = conversations.create_conversation(
            db, workspace.id, "根目录会话", workspace.default_model_provider_id, "management-root"
        )
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        assert runtime is not None
        directory_conversation = AgentConversationBinding(
            workspace_id=workspace.id,
            runtime_session_id=runtime.id,
            host_kind="AGENT_WORKSPACE",
            host_id=workspace.id,
            conversation_scope_id=workspace.id,
            work_directory_version_id=directory["current_version"]["id"],
            working_directory=f"{user_runtime_project_root(workspace.id)}/backend",
            openhands_conversation_id=str(uuid4()),
            display_title="目录会话",
            lifecycle="ACTIVE",
            create_idempotency_key="management-directory",
        )
        db.add(directory_conversation)
        db.flush()

        root_items = conversations.list_management_conversations(db, workspace.id)["items"]
        directory_items = conversations.list_management_conversations(
            db, workspace.id, work_directory_id=directory["id"]
        )["items"]
        assert [item["id"] for item in root_items] == [root_conversation["id"]]
        assert [item["id"] for item in directory_items] == [directory_conversation.id]

        mismatch = conversations.delete_management_conversations(
            db,
            workspace.id,
            (directory_conversation.id,),
            "management-root-scope",
        )
        assert mismatch == {
            "deleted_ids": [],
            "skipped": [
                {
                    "id": directory_conversation.id,
                    "code": "AGENT_CONVERSATION_SCOPE_MISMATCH",
                }
            ],
        }
        assert db.get(AgentConversationBinding, directory_conversation.id) is not None

        deleted = conversations.delete_management_conversations(
            db,
            workspace.id,
            (directory_conversation.id,),
            "management-directory-scope",
            work_directory_id=directory["id"],
        )
        assert deleted["deleted_ids"] == [directory_conversation.id]
        assert db.get(AgentConversationBinding, directory_conversation.id) is None
        assert db.get(AgentConversationBinding, root_conversation["id"]) is not None


def test_agent_workspace_management_respects_user_conversation_isolation(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db:
        workspace = _ready_workspace_for_conversation(db)
        own_conversation = AgentConversationBinding(
            workspace_id=workspace.id,
            runtime_session_id="management-runtime",
            host_kind="AGENT_WORKSPACE",
            host_id=workspace.id,
            conversation_scope_id=workspace.id,
            openhands_conversation_id="management-own-native",
            display_title="我的会话",
            lifecycle="ACTIVE",
            create_idempotency_key="management-own",
        )
        db.add(own_conversation)
        db.flush()
        with tenant_user(USER_USER_ID):
            other_conversation = AgentConversationBinding(
                workspace_id=workspace.id,
                runtime_session_id="management-runtime",
                host_kind="AGENT_WORKSPACE",
                host_id=workspace.id,
                conversation_scope_id=workspace.id,
                openhands_conversation_id="management-other-native",
                display_title="其他用户会话",
                lifecycle="ACTIVE",
                create_idempotency_key="management-other",
            )
            db.add(other_conversation)
            db.flush()
            other_items = conversations.list_management_conversations(db, workspace.id)["items"]
            assert [item["id"] for item in other_items] == [other_conversation.id]

        own_items = conversations.list_management_conversations(db, workspace.id)["items"]
        assert [item["id"] for item in own_items] == [own_conversation.id]
        result = conversations.delete_management_conversations(
            db,
            workspace.id,
            (other_conversation.id,),
            "management-cross-user",
        )
        assert result == {
            "deleted_ids": [],
            "skipped": [
                {
                    "id": other_conversation.id,
                    "code": "AGENT_CONVERSATION_SCOPE_MISMATCH",
                }
            ],
        }
        with tenant_user(USER_USER_ID):
            assert db.get(AgentConversationBinding, other_conversation.id) is not None


def test_agent_workspace_conversation_order_stays_at_creation_time(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        older = conversations.create_conversation(
            db, workspace.id, "较早会话", workspace.default_model_provider_id, "sort-older"
        )
        newer = conversations.create_conversation(
            db, workspace.id, "较新会话", workspace.default_model_provider_id, "sort-newer"
        )
        baseline = datetime.now(UTC) - timedelta(days=1)
        older_binding = db.get(AgentConversationBinding, older["id"])
        newer_binding = db.get(AgentConversationBinding, newer["id"])
        assert older_binding is not None
        assert newer_binding is not None
        older_binding.created_at = baseline
        newer_binding.created_at = baseline + timedelta(hours=1)
        older_binding.updated_at = baseline + timedelta(hours=2)
        newer_binding.updated_at = baseline + timedelta(hours=3)
        db.flush()
        assert [item["id"] for item in conversations.list_conversations(db, workspace.id)] == [
            newer["id"],
            older["id"],
        ]

        conversations.message(db, workspace.id, older["id"], "继续更新较早会话")

        assert [item["id"] for item in conversations.list_conversations(db, workspace.id)] == [
            newer["id"],
            older["id"],
        ]
        assert older_binding.updated_at > newer_binding.updated_at


def test_agent_workspace_conversation_default_sort_uses_creation_time() -> None:
    from types import SimpleNamespace

    older_created = datetime(2026, 1, 1, tzinfo=UTC)
    newer_created = datetime(2026, 1, 2, tzinfo=UTC)
    # Metadata and later accepted messages must not move an untouched
    # conversation ahead of a newer one.
    older_item = SimpleNamespace(
        manual_sort_rank=None,
        last_message_at=datetime(2026, 1, 3, tzinfo=UTC),
        created_at=older_created,
        updated_at=datetime(2026, 1, 4, tzinfo=UTC),
    )
    newer_item = SimpleNamespace(
        manual_sort_rank=None,
        last_message_at=None,
        created_at=newer_created,
        updated_at=older_created,
    )

    assert conversations._conversation_sort_key(newer_item) > conversations._conversation_sort_key(
        older_item
    )


def test_agent_workspace_conversation_drag_order_overrides_only_moved_binding(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        older = conversations.create_conversation(
            db, workspace.id, "较早会话", workspace.default_model_provider_id, "drag-older"
        )
        newer = conversations.create_conversation(
            db, workspace.id, "较新会话", workspace.default_model_provider_id, "drag-newer"
        )
        baseline = datetime.now(UTC) - timedelta(days=1)
        older_binding = db.get(AgentConversationBinding, older["id"])
        newer_binding = db.get(AgentConversationBinding, newer["id"])
        assert older_binding is not None and newer_binding is not None
        older_binding.created_at = baseline
        newer_binding.created_at = baseline + timedelta(hours=1)
        db.flush()

        moved = conversations.reorder_conversation(
            db,
            workspace.id,
            older["id"],
            ordered_binding_ids=(older["id"], newer["id"]),
        )

        assert moved["sort_key"] > str(newer_binding.created_at.timestamp())
        assert newer_binding.manual_sort_rank is None
        assert [item["id"] for item in conversations.list_conversations(db, workspace.id)] == [
            older["id"],
            newer["id"],
        ]

        conversations.message(db, workspace.id, older["id"], "拖拽后继续发送消息")

        assert older_binding.manual_sort_rank == Decimal(moved["sort_key"])
        assert [item["id"] for item in conversations.list_conversations(db, workspace.id)] == [
            older["id"],
            newer["id"],
        ]
        page = conversations.list_conversation_page(db, workspace.id, limit=2)
        assert [item["id"] for item in page["items"]] == [older["id"], newer["id"]]
        assert page["items"][0]["sort_key"] == moved["sort_key"]
        assert Decimal(page["items"][0]["sort_key"]) > Decimal(page["items"][1]["sort_key"])


def test_agent_workspace_conversation_drag_order_keeps_unique_ranks_after_repeated_top_moves(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        created = [
            conversations.create_conversation(
                db,
                workspace.id,
                f"会话 {index}",
                workspace.default_model_provider_id,
                f"repeat-top-{index}",
            )
            for index in range(4)
        ]
        baseline = datetime.now(UTC) - timedelta(days=1)
        for index, candidate in enumerate(created):
            binding = db.get(AgentConversationBinding, candidate["id"])
            assert binding is not None
            binding.created_at = baseline + timedelta(minutes=index)
        db.flush()

        conversations.reorder_conversation(
            db,
            workspace.id,
            created[0]["id"],
            ordered_binding_ids=(
                created[0]["id"],
                created[3]["id"],
                created[2]["id"],
                created[1]["id"],
            ),
        )
        conversations.reorder_conversation(
            db,
            workspace.id,
            created[1]["id"],
            ordered_binding_ids=(
                created[1]["id"],
                created[0]["id"],
                created[3]["id"],
                created[2]["id"],
            ),
        )

        assert [item["id"] for item in conversations.list_conversations(db, workspace.id)] == [
            created[1]["id"],
            created[0]["id"],
            created[3]["id"],
            created[2]["id"],
        ]
        manual_ranks = [
            binding.manual_sort_rank
            for candidate in created
            if (binding := db.get(AgentConversationBinding, candidate["id"])) is not None
            and binding.manual_sort_rank is not None
        ]
        assert len(manual_ranks) == len(set(manual_ranks))
        assert db.get(AgentConversationBinding, created[2]["id"]).manual_sort_rank is None


def test_agent_workspace_conversation_drag_order_accepts_a_paginated_scope_subset(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        created = [
            conversations.create_conversation(
                db,
                workspace.id,
                f"分页会话 {index}",
                workspace.default_model_provider_id,
                f"partial-drag-{index}",
            )
            for index in range(4)
        ]
        baseline = datetime.now(UTC) - timedelta(days=1)
        for index, candidate in enumerate(created):
            binding = db.get(AgentConversationBinding, candidate["id"])
            assert binding is not None
            binding.created_at = baseline + timedelta(minutes=index)
        db.flush()

        # The first sidebar page contains only the three newest bindings.
        # Reordering that page must not require loading the oldest binding.
        conversations.reorder_conversation(
            db,
            workspace.id,
            created[1]["id"],
            ordered_binding_ids=(
                created[1]["id"],
                created[3]["id"],
                created[2]["id"],
            ),
        )

        assert [item["id"] for item in conversations.list_conversations(db, workspace.id)] == [
            created[1]["id"],
            created[3]["id"],
            created[2]["id"],
            created[0]["id"],
        ]


def test_agent_workspace_conversation_drag_order_rejects_other_work_directory(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        root = conversations.create_conversation(
            db, workspace.id, "根会话", workspace.default_model_provider_id, "drag-root"
        )
        scoped = conversations.create_conversation(
            db, workspace.id, "目录会话", workspace.default_model_provider_id, "drag-scoped"
        )
        project_root = _agent_project_root(settings, db, workspace)
        (project_root / "backend").mkdir()
        directory = work_directories.create_work_directory(db, workspace.id, "后端", ("backend",))
        scoped_binding = db.get(AgentConversationBinding, scoped["id"])
        assert scoped_binding is not None
        scoped_binding.work_directory_version_id = directory["current_version"]["id"]
        db.flush()

        with pytest.raises(DomainError) as raised:
            conversations.reorder_conversation(
                db,
                workspace.id,
                root["id"],
                ordered_binding_ids=(root["id"], scoped["id"]),
            )

        assert raised.value.code == "AGENT_CONVERSATION_ORDER_SCOPE_INVALID"


def test_agent_workspace_conversation_page_is_bounded_and_cursor_stable(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        created = [
            conversations.create_conversation(
                db,
                workspace.id,
                f"分页会话 {index}",
                workspace.default_model_provider_id,
                f"page-{index}",
            )
            for index in range(3)
        ]
        baseline = datetime.now(UTC) - timedelta(days=1)
        for index, item in enumerate(created):
            binding = db.get(AgentConversationBinding, item["id"])
            assert binding is not None
            binding.created_at = baseline + timedelta(minutes=index)
            binding.updated_at = baseline + timedelta(minutes=index)
        db.flush()

        first = conversations.list_conversation_page(db, workspace.id, limit=2)
        second = conversations.list_conversation_page(
            db, workspace.id, cursor=first["next_cursor"], limit=2
        )

        assert [item["id"] for item in first["items"]] == [created[2]["id"], created[1]["id"]]
        assert [item["id"] for item in second["items"]] == [created[0]["id"]]
        assert second["next_cursor"] is None
        assert {item["id"] for item in first["items"]}.isdisjoint(
            item["id"] for item in second["items"]
        )


def test_agent_workspace_conversation_page_uses_latest_update_for_default_order(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        older = conversations.create_conversation(
            db, workspace.id, "较早创建", workspace.default_model_provider_id, "updated-order-older"
        )
        newer = conversations.create_conversation(
            db, workspace.id, "较晚创建", workspace.default_model_provider_id, "updated-order-newer"
        )
        baseline = datetime.now(UTC) - timedelta(days=1)
        older_binding = db.get(AgentConversationBinding, older["id"])
        newer_binding = db.get(AgentConversationBinding, newer["id"])
        assert older_binding is not None and newer_binding is not None
        older_binding.created_at = baseline
        newer_binding.created_at = baseline + timedelta(hours=1)
        older_binding.updated_at = baseline + timedelta(hours=2)
        newer_binding.updated_at = baseline + timedelta(hours=1)
        db.flush()

        page = conversations.list_conversation_page(db, workspace.id, limit=2)

        assert [item["id"] for item in page["items"]] == [older["id"], newer["id"]]
        assert Decimal(page["items"][0]["sort_key"]) > Decimal(page["items"][1]["sort_key"])


def test_agent_workspace_unread_state_persists_in_conversation_projection(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db,
            workspace.id,
            "持久化未读会话",
            workspace.default_model_provider_id,
            "unread-persistence",
        )

        updated_at = db.get(AgentConversationBinding, created["id"]).updated_at
        marked = conversations.set_conversation_unread(
            db, workspace.id, created["id"], unread=True, unread_origin="MANUAL"
        )
        page = conversations.list_conversation_page(db, workspace.id)

        assert marked["unread"] is True
        assert marked["unread_origin"] == "MANUAL"
        assert db.get(AgentConversationBinding, created["id"]).updated_at == updated_at
        assert page["items"][0]["unread"] is True
        assert page["items"][0]["unread_origin"] == "MANUAL"

        system_marked = conversations.set_conversation_unread(
            db, workspace.id, created["id"], unread=True, unread_origin="SYSTEM"
        )
        assert system_marked["unread_origin"] == "SYSTEM"

        cleared = conversations.set_conversation_unread(
            db, workspace.id, created["id"], unread=False
        )
        assert cleared["unread"] is False
        assert cleared["unread_origin"] is None

        acknowledged = conversations.set_conversation_unread(
            db, workspace.id, created["id"], unread=False, unread_origin="SYSTEM"
        )
        assert acknowledged["unread"] is False
        assert acknowledged["unread_origin"] == "SYSTEM"
        assert conversations.get_conversation(db, workspace.id, created["id"])["unread"] is False


def test_agent_workspace_pinned_state_persists_in_conversation_projection(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db,
            workspace.id,
            "持久化置顶会话",
            workspace.default_model_provider_id,
            "pinned-persistence",
        )

        pinned = conversations.set_conversation_pinned(db, workspace.id, created["id"], pinned=True)
        page = conversations.list_conversation_page(db, workspace.id)

        assert pinned["pinned"] is True
        assert page["items"][0]["pinned"] is True
        assert conversations.get_conversation(db, workspace.id, created["id"])["pinned"] is True

        unpinned = conversations.set_conversation_pinned(
            db, workspace.id, created["id"], pinned=False
        )
        assert unpinned["pinned"] is False
        assert conversations.list_conversation_page(db, workspace.id)["items"][0]["pinned"] is False


def test_agent_workspace_pinned_projection_includes_conversations_beyond_first_page(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        created = [
            conversations.create_conversation(
                db,
                workspace.id,
                f"置顶投影会话 {index}",
                workspace.default_model_provider_id,
                f"pinned-projection-{index}",
            )
            for index in range(4)
        ]
        baseline = datetime.now(UTC) - timedelta(days=1)
        for index, item in enumerate(created):
            binding = db.get(AgentConversationBinding, item["id"])
            assert binding is not None
            binding.created_at = baseline + timedelta(minutes=index)
        conversations.set_conversation_pinned(db, workspace.id, created[0]["id"], pinned=True)
        db.flush()

        first_page = conversations.list_conversation_page(db, workspace.id, limit=3)
        pinned = conversations.list_pinned_conversations(db, workspace.id)

        assert created[0]["id"] not in [item["id"] for item in first_page["items"]]
        assert [item["id"] for item in pinned] == [created[0]["id"]]
        assert pinned[0]["pinned"] is True


def test_agent_workspace_conversation_page_never_reads_native_runtime_state(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )

    class RuntimeThatMustNotBeRead(MockRuntime):
        def input_readiness(self, _handle):
            raise AssertionError("conversation list must not call the Runtime")

        def running_conversation_ids(self, _handle):
            raise AssertionError("conversation list must not call the Runtime")

    with (
        settings_context(settings),
        db_session_factory() as db,
        runtime_context(RuntimeThatMustNotBeRead()),
    ):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, "已失败会话", workspace.default_model_provider_id, "terminal-page"
        )

        page = conversations.list_conversation_page(db, workspace.id)

        assert [item["id"] for item in page["items"]] == [created["id"]]
        assert page["items"][0]["execution_status"] == "unknown"


def test_agent_workspace_conversation_activity_maps_native_unready_ids(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )

    class ActivityRuntime(MockRuntime):
        calls = 0
        unready_id = ""

        def conversation_activity_snapshot(self, _handle):
            self.calls += 1
            return {
                self.unready_id: RuntimeConversationActivity(
                    conversation_id=self.unready_id,
                    execution_status="waiting_for_confirmation",
                    updated_at="2999-01-01T00:00:00+00:00",
                ),
                "unbound-native-conversation": RuntimeConversationActivity(
                    conversation_id="unbound-native-conversation",
                    execution_status="waiting_for_confirmation",
                    updated_at="2999-01-01T00:00:00+00:00",
                ),
            }

        def read_active_events(self, _handle):
            raise AssertionError("activity polling must not read per-conversation events")

    runtime = ActivityRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        idle = conversations.create_conversation(
            db, workspace.id, "空闲会话", workspace.default_model_provider_id, "activity-idle"
        )
        running = conversations.create_conversation(
            db, workspace.id, "运行会话", workspace.default_model_provider_id, "activity-running"
        )
        runtime.unready_id = db.get(
            AgentConversationBinding, running["id"]
        ).openhands_conversation_id

        activity = conversations.conversation_activity(db, workspace.id)

    assert activity["running_binding_ids"] == [running["id"]]
    assert activity["possibly_stuck_binding_ids"] == []
    assert activity["failed_binding_ids"] == []
    assert [item["id"] for item in activity["conversations"]] == [running["id"]]
    assert idle["id"] not in activity["running_binding_ids"]
    assert runtime.calls == 1


@pytest.mark.parametrize(
    "completion_failure",
    [
        None,
        "finished_between_polls",
        ("RUNTIME_READ_PER_RUNTIME_SATURATED", 503),
        ("RUNTIME_BUSINESS_READ_TIMEOUT", 504),
        ("EXECUTOR_UNAVAILABLE", 503),
    ],
)
def test_agent_workspace_activity_marks_background_unread_only_after_formal_final_reply(
    settings, db_session_factory, monkeypatch, completion_failure
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )

    class ActivityRuntime(MockRuntime):
        conversation_id = ""
        active_id = ""
        visible = True
        status = "running"
        final_result: RuntimeResult | None = None
        failure: DomainError | None = None

        def conversation_activity_snapshot(self, _handle):
            identities = ([self.conversation_id] if self.visible else []) + (
                [self.active_id] if self.active_id else []
            )
            return {
                identity: RuntimeConversationActivity(
                    conversation_id=identity,
                    execution_status="running" if identity == self.active_id else self.status,
                    updated_at="2999-01-01T00:00:00+00:00",
                )
                for identity in identities
            }

        def read_active_events(self, _handle):
            if self.failure is not None:
                raise self.failure
            return RuntimeEventBatch(result=self.final_result)

    runtime = ActivityRuntime()
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db,
            workspace.id,
            "后台完成会话",
            workspace.default_model_provider_id,
            "final-reply-unread",
        )
        binding = db.get(AgentConversationBinding, created["id"])
        assert binding is not None
        runtime.conversation_id = binding.openhands_conversation_id

        missed_running_poll = completion_failure == "finished_between_polls"
        if missed_running_poll:
            assert binding.activity_was_running is False
            sent = conversations.message(db, workspace.id, binding.id, "快速完成的消息")
            assert sent["cursor"]
            db.commit()
            db.refresh(binding)
        else:
            conversations.conversation_activity(db, workspace.id)
        assert binding.activity_was_running is True

        runtime.status = "idle"
        runtime.visible = missed_running_poll
        conversations.conversation_activity(db, workspace.id)
        assert binding.unread is False
        assert binding.terminal_reconciliation_pending is True

        if completion_failure and not missed_running_poll:
            other = conversations.create_conversation(
                db,
                workspace.id,
                "仍在运行的会话",
                workspace.default_model_provider_id,
                "other-running",
            )
            runtime.active_id = db.get(
                AgentConversationBinding, other["id"]
            ).openhands_conversation_id
            code, status = completion_failure
            runtime.failure = DomainError(code, "temporary completion read failure", status)
            activity = conversations.conversation_activity(db, workspace.id)
            assert activity["running_binding_ids"] == [other["id"]]
            assert binding.terminal_reconciliation_pending is True
            assert binding.unread is False
            assert binding.last_notified_completion_event_id is None
            db.commit()
            db.refresh(binding)
            assert binding.terminal_reconciliation_pending is True
            runtime.failure = None

        runtime.final_result = RuntimeResult(
            status="COMPLETED",
            final_message="正式最终回复",
            completion_event_id="assistant-final",
            completion_event_kind="ASSISTANT_MESSAGE",
        )
        activity = conversations.conversation_activity(db, workspace.id)
        assert binding.unread is True
        assert binding.unread_origin == "MANUAL"
        assert binding.terminal_reconciliation_pending is False
        assert binding.last_notified_completion_event_id == "assistant-final"
        assert len(activity["conversations"]) == (2 if runtime.active_id else 1)
        completed = next(item for item in activity["conversations"] if item["id"] == binding.id)
        assert completed["final_reply_preview"] == {
            "event_id": "assistant-final",
            "content": "正式最终回复",
        }

        conversations.set_conversation_unread(db, workspace.id, binding.id, unread=False)
        assert binding.final_reply_preview_event_id is None
        assert binding.final_reply_preview_content is None
        conversations.conversation_activity(db, workspace.id)
        assert binding.unread is False


def test_agent_workspace_activity_ignores_missing_snapshot_for_running_conversation(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )

    class ActivityRuntime(MockRuntime):
        conversation_id = ""
        visible = True

        def conversation_activity_snapshot(self, _handle):
            if not self.visible:
                return {}
            return {
                self.conversation_id: RuntimeConversationActivity(
                    conversation_id=self.conversation_id,
                    execution_status="running",
                    updated_at="2999-01-01T00:00:00+00:00",
                )
            }

    runtime = ActivityRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, "运行中会话", workspace.default_model_provider_id, "missing-activity"
        )
        binding = db.get(AgentConversationBinding, created["id"])
        assert binding is not None
        runtime.conversation_id = binding.openhands_conversation_id

        conversations.conversation_activity(db, workspace.id)
        assert binding.activity_was_running is True

        runtime.visible = False
        conversations.conversation_activity(db, workspace.id)
        assert binding.activity_was_running is True
        assert binding.unread is False


def test_agent_workspace_activity_persists_system_unread_and_honors_acknowledgement(
    settings, db_session_factory, monkeypatch
):
    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )

    class ActivityRuntime(MockRuntime):
        failed_id = ""

        def conversation_activity_snapshot(self, _handle):
            return (
                {
                    self.failed_id: RuntimeConversationActivity(
                        conversation_id=self.failed_id,
                        execution_status="error",
                        updated_at="2999-01-01T00:00:00+00:00",
                    )
                }
                if self.failed_id
                else {}
            )

    runtime = ActivityRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db,
            workspace.id,
            "异常未读会话",
            workspace.default_model_provider_id,
            "activity-system-unread",
        )
        binding = db.get(AgentConversationBinding, created["id"])
        assert binding is not None
        runtime.failed_id = binding.openhands_conversation_id

        activity = conversations.conversation_activity(db, workspace.id)
        assert activity["failed_binding_ids"] == [binding.id]
        assert binding.unread is True
        assert binding.unread_origin == "SYSTEM"

        acknowledged = conversations.set_conversation_unread(
            db, workspace.id, binding.id, unread=False, unread_origin="SYSTEM"
        )
        assert acknowledged["unread"] is False
        conversations.conversation_activity(db, workspace.id)
        assert binding.unread is False
        assert binding.unread_origin == "SYSTEM"

        runtime.failed_id = ""
        conversations.conversation_activity(db, workspace.id)
        assert binding.unread_origin is None


def test_agent_workspace_conversation_dtos_project_runtime_write_availability(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db,
            workspace.id,
            "可续聊历史会话",
            workspace.default_model_provider_id,
            "write-availability",
        )

        assert created["write_available"] is True
        assert (
            conversations.get_conversation(db, workspace.id, created["id"])["write_available"]
            is True
        )
        assert conversations.list_conversations(db, workspace.id)[0]["write_available"] is True
        assert (
            conversations.list_conversation_page(db, workspace.id)["items"][0]["write_available"]
            is True
        )

        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        assert runtime is not None
        runtime.status = "RECONNECTING"
        db.flush()

        assert conversations.runtime_status(db, workspace.id)["write_available"] is False
        assert (
            conversations.get_conversation(db, workspace.id, created["id"])["write_available"]
            is False
        )
        assert conversations.list_conversations(db, workspace.id)[0]["write_available"] is False
        assert (
            conversations.list_conversation_page(db, workspace.id)["items"][0]["write_available"]
            is False
        )


def test_agent_workspace_manual_condensation_enqueues_without_runtime_io(monkeypatch):
    workspace = object()
    binding = SimpleNamespace(id="binding")
    task = SimpleNamespace(id="condensation-task")

    class ManualCondensationRuntime(MockRuntime):
        condense_calls = 0

        def can_accept_input(self, _actual_handle):
            raise AssertionError("the request handler must not call the runtime")

        def condense(self, _actual_handle):
            self.condense_calls += 1
            raise AssertionError("the request handler must not wait for native condensation")

    runtime = ManualCondensationRuntime()
    monkeypatch.setattr(conversations, "_workspace", lambda *_args: workspace)
    monkeypatch.setattr(conversations, "_binding", lambda *_args, **_kwargs: binding)
    monkeypatch.setattr(
        conversations,
        "enqueue_manual_condensation",
        lambda _db, *, binding_id, idempotency_key: task
        if (binding_id, idempotency_key) == ("binding", "condense-key")
        else None,
    )

    with runtime_context(runtime):
        result = conversations.condense_conversation(
            object(), "workspace", "binding", "condense-key"
        )

    assert result == {"accepted": True, "task_id": "condensation-task"}
    assert runtime.condense_calls == 0


def test_agent_workspace_runtime_replacement_fences_only_active_generation(
    settings, db_session_factory
):
    with settings_context(settings), db_session_factory() as db, runtime_context(MockRuntime()):
        workspace = _ready_workspace_for_conversation(db)
        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        source = db.scalar(
            select(ManagedSandbox).where(
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace.id,
                ManagedSandbox.generation == 1,
            )
        )
        assert runtime is not None and source is not None
        db.add(
            AgentWorkspaceRuntimeGeneration(
                runtime_session_id=runtime.id,
                generation=1,
                managed_runtime_id=source.id,
                runtime_image_digest=runtime.runtime_image_digest,
                state="READY",
                fence_token=str(uuid4()),
            )
        )
        db.flush()

        result = conversations.request_runtime_replacement(db, workspace.id)

        runtime = db.scalar(
            select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        )
        sandbox = db.scalar(
            select(ManagedSandbox).where(
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace.id,
                ManagedSandbox.generation == 1,
            )
        )
        assert sandbox is not None
        task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "PROVISION_AGENT_WORKSPACE_RUNTIME",
                BackgroundTask.aggregate_id == workspace.id,
                BackgroundTask.idempotency_key
                == f"recover-agent-workspace-runtime:{workspace.id}:{sandbox.id}",
            )
        )

        assert result["state"] == "RECOVERING"
        assert result["write_available"] is False
        assert runtime is not None
        assert runtime.status == "RECONNECTING"
        assert runtime.failure_code == "USER_REQUESTED_RUNTIME_REPLACEMENT"
        assert sandbox.desired_state == "STOPPED"
        assert task is not None


def test_agent_workspace_sends_directly_at_high_context_usage(
    settings, db_session_factory, monkeypatch
):
    class ProactiveCompactionRuntime(MockRuntime):
        used_tokens = 255_999
        fail_compaction = False
        unsafe_summary = False
        calls: list[str] = []
        condensation_count = 0
        active_events: tuple[RuntimeEvent, ...] = (
            RuntimeEvent(
                cursor="initial-user",
                event_type="MESSAGE",
                payload={
                    "source": "user",
                    "parent_id": "__root__",
                    "content": "完成端到端调研，不要提前收口",
                },
            ),
            RuntimeEvent(
                cursor="assistant-head",
                event_type="MESSAGE",
                payload={"source": "agent", "parent_id": "initial-user"},
            ),
        )
        head = "assistant-head"

        def conversation_context(self, handle):
            del handle
            return {
                "used_tokens": self.used_tokens,
                "window_tokens": 922_000,
                "cumulative_tokens": self.used_tokens,
                "provider_id": "provider-1",
                "model_name": "test-model",
                "reasoning_effort": None,
                "condenser_max_size": 500,
            }

        def condense(self, handle):
            self.calls.append("condense")
            if self.fail_compaction:
                raise DomainError("EXECUTOR_UNAVAILABLE", "compaction failed", 503)
            self.condensation_count += 1
            request_id = f"condensation-request-{self.condensation_count}"
            completed_id = f"condensation-completed-{self.condensation_count}"
            self.active_events += (
                RuntimeEvent(
                    cursor=request_id,
                    event_type="CONDENSATION_REQUESTED",
                    payload={"parent_id": self.head},
                ),
                RuntimeEvent(
                    cursor=completed_id,
                    event_type="CONDENSATION_COMPLETED",
                    payload={
                        "parent_id": request_id,
                        "forgotten_event_ids": ["assistant-head"],
                        "summary": (
                            "只有局部结果"
                            if self.unsafe_summary
                            else "USER_CONTEXT: 完成端到端调研，不要提前收口\n"
                            "COMPLETED: 已定位数据源\n"
                            "PENDING: 补齐处理、存储和客户端链路"
                        ),
                    },
                ),
            )
            self.head = completed_id
            return RuntimeResult(status="RUNNING", cursor=self.head)

        def read_active_events(self, handle):
            del handle
            return RuntimeEventBatch(events=self.active_events)

        def reload_conversation(self, handle, *, expected=None):
            del expected
            return RuntimeConversationIdentity(
                conversation_id=handle.conversation_id,
                workspace_working_dir="/runtime/workspace/project",
                persistence_dir=(
                    f"/runtime/state/conversations/{handle.conversation_id.replace('-', '')}"
                ),
                event_id=self.head,
                parent_id=None,
                action_id=None,
                tool_call_id=None,
            )

        def navigate(self, handle, event_id):
            del handle
            self.calls.append(f"navigate:{event_id}")
            self.head = event_id

        def send_message(self, handle, content, image_urls=()):
            self.calls.append(f"send:{content}")
            return super().send_message(handle, content, image_urls)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = ProactiveCompactionRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )

        below = conversations.message(db, workspace.id, created["id"], "below")
        assert below["compacted"] is False
        assert runtime.calls == ["send:below"]

        runtime.calls.clear()
        runtime.used_tokens = 256_000
        at_high_usage = conversations.message(db, workspace.id, created["id"], "threshold")
        assert at_high_usage["compacted"] is False
        assert runtime.calls == ["send:threshold"]


def test_agent_workspace_sends_legacy_conversation_without_rewriting_history(
    settings, db_session_factory, monkeypatch
):
    class LegacyPolicyRuntime(MockRuntime):
        sent = False
        head = "assistant-head"
        active_events: tuple[RuntimeEvent, ...] = (
            RuntimeEvent(
                cursor="initial-user",
                event_type="MESSAGE",
                payload={"source": "user", "parent_id": "__root__", "content": "完成任务"},
            ),
            RuntimeEvent(
                cursor="assistant-head",
                event_type="MESSAGE",
                payload={"source": "agent", "parent_id": "initial-user", "content": "阶段结果"},
            ),
        )

        def conversation_context(self, handle):
            del handle
            return {
                "used_tokens": 1_000,
                "window_tokens": 100_000,
                "condenser_max_size": 240,
            }

        def reload_conversation(self, handle, *, expected=None):
            del expected
            return RuntimeConversationIdentity(
                conversation_id=handle.conversation_id,
                workspace_working_dir="/runtime/workspace/project",
                persistence_dir=(
                    f"/runtime/state/conversations/{handle.conversation_id.replace('-', '')}"
                ),
                event_id=self.head,
                parent_id=None,
                action_id=None,
                tool_call_id=None,
            )

        def read_active_events(self, handle):
            del handle
            return RuntimeEventBatch(events=self.active_events)

        def condense(self, handle):
            del handle
            self.active_events += (
                RuntimeEvent(
                    cursor="legacy-condensation-request",
                    event_type="CONDENSATION_REQUESTED",
                    payload={"parent_id": self.head},
                ),
                RuntimeEvent(
                    cursor="legacy-condensation-completed",
                    event_type="CONDENSATION_COMPLETED",
                    payload={
                        "parent_id": "legacy-condensation-request",
                        "forgotten_event_ids": ["assistant-head"],
                        "summary": (
                            "USER_CONTEXT: 完成任务\n"
                            "COMPLETED: 已得到阶段结果\n"
                            "PENDING: 继续完成剩余事项"
                        ),
                    },
                ),
            )
            self.head = "legacy-condensation-completed"
            return RuntimeResult(status="IDLE", cursor=self.head)

        def send_message(self, handle, content, image_urls=()):
            del handle, content, image_urls
            self.sent = True
            return RuntimeResult(status="RUNNING")

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
        ),
    )
    runtime = LegacyPolicyRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        result = conversations.message(db, workspace.id, created["id"], "continue")
        assert result["accepted"] is True
        assert result["compacted"] is False
        assert runtime.sent is True
        assert runtime.head == "assistant-head"


def test_agent_workspace_uses_native_attachments_context_and_model_switch(
    settings, db_session_factory, monkeypatch
):
    class NativeWorkspaceRuntime(MockRuntime):
        sent: tuple[str, tuple[str, ...]] | None = None
        switched: RuntimeProvider | None = None

        def upload_workspace_file(
            self, handle, *, filename, content_type, content, attachment_owner_id=None
        ):
            del handle, filename, content_type, content
            assert attachment_owner_id is not None
            return f"/runtime/workspace/project/uploads/{attachment_owner_id}-{uuid4().hex}"

        def send_message(self, handle, content, image_urls=()):
            self.sent = (content, image_urls)
            return super().send_message(handle, content, image_urls)

        def conversation_context(self, handle):
            del handle
            return {
                "used_tokens": None,
                "window_tokens": 128_000,
                "cumulative_tokens": 456,
                "model_name": "test-model",
                "reasoning_effort": "medium",
                "condenser_max_size": 500,
                "condenser_max_tokens": 256_000,
            }

        def switch_model(self, handle, provider):
            del handle
            self.switched = provider

    resolved_provider_ids: list[str] = []

    def resolve_provider(_db, asset, model_name=None, reasoning_effort=None):
        provider_id = asset["asset"]["executor"]["model_provider_id"]
        resolved_provider_ids.append(provider_id)
        return RuntimeProvider(
            provider_id=provider_id,
            base_url="https://models.example.test/v1",
            model=model_name or "test-model",
            api_key="x",
            reasoning_effort=reasoning_effort,
        )

    monkeypatch.setattr(conversations, "runtime_provider", resolve_provider)
    runtime = NativeWorkspaceRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        assert created["model_provider_id"] == workspace.default_model_provider_id
        assert created["model_name"] == "test-model"
        assert created["reasoning_effort"] is None
        attachment = conversations.upload_attachment(
            db,
            workspace.id,
            created["id"],
            filename="diagram.png",
            content_type="image/png",
            content=b"image-bytes",
        )
        conversations.message(
            db,
            workspace.id,
            created["id"],
            "",
            (
                {
                    "path": str(attachment["path"]),
                    "image_data_url": str(attachment["image_data_url"]),
                },
            ),
        )
        prompt, image_urls = runtime.sent
        payload = json.loads(prompt.rpartition(conversations._MESSAGE_CONTEXT_V5_MARKER)[2])
        assert payload["current_user_request"] == {"content": ""}
        assert payload["attachment_aliases"] == [
            {"alias": "@附件1", "filename": "diagram.png", "path": attachment["path"]}
        ]
        assert image_urls == ("data:image/png;base64,aW1hZ2UtYnl0ZXM=",)
        pdf = conversations.upload_attachment(
            db,
            workspace.id,
            created["id"],
            filename="requirements.pdf",
            content_type="application/pdf",
            content=b"%PDF-1.7",
        )
        assert pdf["mime_type"] == "application/pdf"
        assert pdf["image_data_url"] is None
        conversations.message(db, workspace.id, created["id"], "", ({"path": str(pdf["path"])},))
        prompt, image_urls = runtime.sent
        payload = json.loads(prompt.rpartition(conversations._MESSAGE_CONTEXT_V5_MARKER)[2])
        assert payload["current_user_request"] == {"content": ""}
        assert payload["attachment_aliases"] == [
            {"alias": "@附件1", "filename": "requirements.pdf", "path": pdf["path"]}
        ]
        assert image_urls == ()
        selected = conversations.switch_conversation_model(
            db,
            workspace.id,
            created["id"],
            str(workspace.default_model_provider_id),
            "test-model-2",
            "high",
        )
        assert selected == {
            "model_provider_id": workspace.default_model_provider_id,
            "model_name": "test-model-2",
            "reasoning_effort": "high",
        }
        assert runtime.switched is not None
        assert runtime.switched.model == "test-model-2"
        assert runtime.switched.reasoning_effort == "high"
        conversations.message(db, workspace.id, created["id"], "切换后发送")
        assert conversations.conversation_context(db, workspace.id, created["id"]) == {
            "used_tokens": None,
            "window_tokens": 128_000,
            "cumulative_tokens": 456,
            "model_name": "test-model",
            "reasoning_effort": "medium",
            "condenser_max_size": 500,
            "condenser_max_tokens": 256_000,
            "usage_current": True,
        }
        # Selecting a provider/model is persisted immediately on the individual
        # Conversation and sending only re-applies that saved selection.
        original_provider_id = workspace.default_model_provider_id
        replacement_provider = ModelProvider(
            name=f"replacement-provider-{workspace.id}",
            base_url="https://replacement.example.test/v1",
            connection_state="CONNECTED",
        )
        db.add(replacement_provider)
        db.flush()
        db.add(
            ProviderModel(
                provider_id=replacement_provider.id,
                model_name="replacement-model",
                enabled=True,
                is_default=True,
            )
        )
        workspace.default_model_provider_id = original_provider_id
        conversations.switch_conversation_model(
            db,
            workspace.id,
            created["id"],
            replacement_provider.id,
            "replacement-model",
            256_000,
        )
        assert runtime.switched is not None
        assert runtime.switched.model == "replacement-model"
        assert resolved_provider_ids[-1] == replacement_provider.id
        assert (
            conversations.get_conversation(db, workspace.id, created["id"])["model_provider_id"]
            == replacement_provider.id
        )
        assert conversations.get_conversation(db, workspace.id, created["id"])["model_name"] == (
            "replacement-model"
        )
        conversations.message(db, workspace.id, created["id"], "切换供应商后发送")


def test_agent_workspace_reapplies_persisted_model_after_runtime_reload_before_send(
    settings, db_session_factory, monkeypatch
):
    class RebindingRuntime(MockRuntime):
        active_provider_id = "provider-from-persisted-create"
        switched: list[tuple[str, str]] = []
        sent: list[str] = []
        fail_switch = False

        def conversation_context(self, handle):
            del handle
            return {
                "used_tokens": None,
                "window_tokens": None,
                "cumulative_tokens": None,
                "provider_id": self.active_provider_id,
                "model_name": "persisted-model",
                "reasoning_effort": None,
            }

        def switch_model(self, handle, provider):
            del handle
            if self.fail_switch:
                raise DomainError("EXECUTOR_UNAVAILABLE", "switch failed", 503)
            self.active_provider_id = provider.provider_id
            self.switched.append((provider.provider_id, provider.model))

        def send_message(self, handle, content, image_urls=()):
            self.sent.append(content)
            return super().send_message(handle, content, image_urls)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, model_name=None, **_kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=model_name or "bound-model",
            api_key="x",
        ),
    )
    runtime = RebindingRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        bound_provider_id = str(created["model_provider_id"])
        conversations.switch_conversation_model(
            db, workspace.id, created["id"], bound_provider_id, "selected-model", None
        )
        assert conversations.get_conversation(db, workspace.id, created["id"])["model_name"] == (
            "selected-model"
        )
        runtime.switched.clear()

        conversations.message(db, workspace.id, created["id"], "reload 后发送")

        assert runtime.switched == [(bound_provider_id, "selected-model")]
        assert runtime.sent == ["reload 后发送"]

        runtime.active_provider_id = "provider-from-persisted-create"
        runtime.fail_switch = True
        try:
            conversations.message(db, workspace.id, created["id"], "不得发送")
        except DomainError as exc:
            assert exc.code == "AGENT_MODEL_REBIND_FAILED"
            assert exc.status == 503
        else:
            raise AssertionError("provider rebind failure must stop the user event")
        assert runtime.sent == ["reload 后发送"]


def test_agent_workspace_resume_reapplies_frozen_model_before_native_run(
    settings, db_session_factory, monkeypatch
):
    class ResumingRuntime(MockRuntime):
        switched: list[tuple[str, str]] = []
        calls: list[str] = []
        lifecycle: list[str] = []

        def switch_model(self, handle, provider):
            del handle
            self.switched.append((provider.provider_id, provider.model))
            self.lifecycle.append("switch")

        def conversation_context(self, handle):
            del handle
            return {}

        def run(self, handle):
            self.calls.append("run")
            self.lifecycle.append("run")
            return super().run(handle)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, model_name=None, **_kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=model_name or "bound-model",
            api_key="x",
        ),
    )
    runtime = ResumingRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "resume-key"
        )
        conversations.switch_conversation_model(
            db,
            workspace.id,
            created["id"],
            str(created["model_provider_id"]),
            "selected-model",
            None,
        )
        runtime.switched.clear()

        resumed = conversations.resume(db, workspace.id, created["id"])

        assert resumed["accepted"] is True
        assert runtime.switched == [(str(created["model_provider_id"]), "selected-model")]
        assert runtime.calls == ["run"]
        assert runtime.lifecycle == ["switch", "run"]
        assert runtime.sent == []


def test_agent_workspace_recovers_stale_condenser_credential_before_sending(
    settings, db_session_factory, monkeypatch
):
    class CondenserCredentialRuntime(MockRuntime):
        damaged_conversation_id: str | None = None
        created_conversation_ids: list[str] = []
        switched_conversation_ids: list[str] = []
        sent: list[tuple[str, str]] = []

        def input_readiness(self, handle):
            return RuntimeInputReadiness(
                ready=handle.conversation_id != self.damaged_conversation_id,
                execution_status=(
                    "error" if handle.conversation_id == self.damaged_conversation_id else "idle"
                ),
            )

        def read_active_events(self, handle):
            if handle.conversation_id != self.damaged_conversation_id:
                return RuntimeEventBatch(events=(), cursor=handle.cursor)
            error = RuntimeEvent(
                cursor="condenser-auth-error",
                event_type="ERROR",
                payload={
                    "error_code": "NoCondensationAvailableException",
                    "content": (
                        "Summarization LLM call failed: litellm.AuthenticationError: "
                        "AuthenticationError: Invalid API key"
                    ),
                },
            )
            return RuntimeEventBatch(events=(error,), cursor=error.cursor)

        def create_conversation(self, request):
            handle = super().create_conversation(request)
            self._results[handle.job_id] = RuntimeResult(status="IDLE", cursor=handle.cursor)
            self.created_conversation_ids.append(handle.conversation_id)
            return handle

        def switch_model(self, handle, provider):
            del provider
            self.switched_conversation_ids.append(handle.conversation_id)

        def send_message(self, handle, content, image_urls=()):
            del image_urls
            self.sent.append((handle.conversation_id, content))
            return RuntimeResult(status="RUNNING", cursor=f"user-{len(self.sent)}")

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="current-key",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = CondenserCredentialRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, "摘要器凭据恢复", workspace.default_model_provider_id, "create-key"
        )
        binding = db.get(AgentConversationBinding, created["id"])
        assert binding is not None
        runtime.damaged_conversation_id = binding.openhands_conversation_id

        first = conversations.message(db, workspace.id, binding.id, "继续当前任务")
        repaired_conversation_id = binding.openhands_conversation_id

        assert repaired_conversation_id != runtime.damaged_conversation_id
        assert first["cursor"] == "user-1"
        assert runtime.created_conversation_ids == [
            runtime.damaged_conversation_id,
            repaired_conversation_id,
        ]
        assert runtime.switched_conversation_ids == [repaired_conversation_id]
        assert runtime.sent == [(repaired_conversation_id, "继续当前任务")]

        second = conversations.message(db, workspace.id, binding.id, "继续下一步")
        assert second["cursor"] == "user-2"
        assert len(runtime.created_conversation_ids) == 2
        assert runtime.sent == [
            (repaired_conversation_id, "继续当前任务"),
            (repaired_conversation_id, "继续下一步"),
        ]


def test_agent_workspace_forks_at_native_event(settings, db_session_factory, monkeypatch):
    class ForkRuntime(MockRuntime):
        fork_call: tuple[str | None, str, bool, int, int | None, float | None] | None = None
        switched_conversation_ids: list[str] = []
        head = "assistant-event"
        active_events: tuple[RuntimeEvent, ...] = (
            RuntimeEvent(
                cursor="source-user",
                event_type="MESSAGE",
                payload={"source": "user", "parent_id": "__root__", "content": "源目标"},
            ),
            RuntimeEvent(
                cursor="assistant-event",
                event_type="MESSAGE",
                payload={"source": "agent", "parent_id": "source-user", "content": "源回复"},
            ),
        )

        def reload_conversation(self, handle, *, expected=None):
            del expected
            return RuntimeConversationIdentity(
                conversation_id=handle.conversation_id,
                workspace_working_dir=handle.working_directory or handle.workspace_root,
                persistence_dir=(
                    f"/runtime/state/conversations/{handle.conversation_id.replace('-', '')}"
                ),
                event_id=self.head,
                parent_id=None,
                action_id=None,
                tool_call_id=None,
            )

        def fork_conversation(self, handle, **kwargs):
            self.fork_call = (
                kwargs["from_event_id"],
                kwargs["expected_source_leaf_event_id"],
                kwargs["reset_metrics"],
            )
            return super().fork_conversation(handle, **kwargs)

        def read_active_events(self, handle):
            del handle
            return RuntimeEventBatch(events=self.active_events)

        def can_accept_input(self, handle):
            del handle
            return True

        def switch_model(self, handle, provider):
            del provider
            self.switched_conversation_ids.append(handle.conversation_id)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = ForkRuntime()
    with (
        settings_context(settings),
        tenant_user(FLOWWEAVE_USER_ID),
        db_session_factory() as db,
        runtime_context(runtime),
    ):
        workspace = _ready_workspace_for_conversation(db)
        project_root = _agent_project_root(settings, db, workspace) / "users" / FLOWWEAVE_USER_ID
        (project_root / "backend").mkdir(parents=True)
        directory = work_directories.create_work_directory(
            db, workspace.id, "后端服务", ("backend",)
        )
        source = conversations.create_conversation(
            db, workspace.id, "源会话", workspace.default_model_provider_id, "create-key"
        )
        source_binding = db.get(AgentConversationBinding, source["id"])
        assert source_binding is not None
        source_binding.work_directory_version_id = directory["current_version"]["id"]
        source_binding.working_directory = (
            f"/runtime/workspace/project/users/{FLOWWEAVE_USER_ID}/backend"
        )
        source_binding.streaming_callback_ready = False
        db.flush()
        conversations.switch_conversation_model(
            db,
            workspace.id,
            source["id"],
            str(workspace.default_model_provider_id),
            "fork-model",
            "high",
        )
        fork = conversations.fork_conversation(
            db, workspace.id, source["id"], "assistant-event", None, "fork-key"
        )
        assert fork["lifecycle"] == "ACTIVE"
        assert fork["display_title"] == "Fork · 源会话"
        assert fork["model_provider_id"] == source["model_provider_id"]
        assert fork["model_name"] == "fork-model"
        assert fork["reasoning_effort"] == "high"
        assert fork["streaming_callback_ready"] is False
        assert fork["work_directory_version_id"] == directory["current_version"]["id"]
        assert fork["work_directory_id"] == directory["id"]
        assert fork["working_directory"] == source_binding.working_directory
        assert runtime.fork_call == (
            "assistant-event",
            "assistant-event",
            True,
        )
        fork_binding = db.get(AgentConversationBinding, fork["id"])
        assert runtime.switched_conversation_ids == [fork_binding.openhands_conversation_id]
        assert (
            conversations.fork_conversation(
                db, workspace.id, source["id"], "assistant-event", None, "fork-key"
            )
            == fork
        )
        assert len(conversations.list_conversations(db, workspace.id)) == 2


def test_agent_workspace_refreshes_source_head_after_finish_boundary_resolution(
    settings, db_session_factory, monkeypatch
):
    class CompletingFinishRuntime(MockRuntime):
        head = "finish-action"
        fork_call: tuple[str, str] | None = None

        def can_accept_input(self, handle):
            del handle
            return True

        def reload_conversation(self, handle, *, expected=None):
            del expected
            return RuntimeConversationIdentity(
                conversation_id=handle.conversation_id,
                workspace_working_dir="/runtime/workspace/project",
                persistence_dir=(
                    f"/runtime/state/conversations/{handle.conversation_id.replace('-', '')}"
                ),
                event_id=self.head,
                parent_id=None,
                action_id=None,
                tool_call_id=None,
            )

        def resolve_fork_boundary(self, handle, event_id):
            del handle
            assert event_id == "finish-action"
            self.head = "finish-observation"
            return self.head

        def fork_conversation(self, handle, **kwargs):
            self.fork_call = (
                kwargs["from_event_id"],
                kwargs["expected_source_leaf_event_id"],
            )
            return super().fork_conversation(handle, **kwargs)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, **kwargs: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=kwargs.get("model_name") or "test-model",
            api_key="x",
            reasoning_effort=kwargs.get("reasoning_effort"),
        ),
    )
    runtime = CompletingFinishRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        source = conversations.create_conversation(
            db, workspace.id, "源会话", workspace.default_model_provider_id, "create-key"
        )

        fork = conversations.fork_conversation(
            db, workspace.id, source["id"], "finish-action", None, "fork-key"
        )

        assert fork["lifecycle"] == "ACTIVE"
        assert runtime.fork_call == ("finish-observation", "finish-observation")


def test_agent_workspace_migrates_historical_streaming_callback_before_send(
    settings, db_session_factory, monkeypatch
):
    class StreamingMigrationRuntime(MockRuntime):
        active_provider_id: str | None = None
        calls: list[str] = []
        sent: list[str] = []
        fail_switch = False
        fail_fork = False

        def reload_conversation(self, handle, *, expected=None):
            del expected
            return RuntimeConversationIdentity(
                conversation_id=handle.conversation_id,
                workspace_working_dir="/runtime/workspace/project",
                persistence_dir=(
                    f"/runtime/state/conversations/{handle.conversation_id.replace('-', '')}"
                ),
                event_id="assistant-event",
                parent_id=None,
                action_id=None,
                tool_call_id=None,
            )

        def can_accept_input(self, handle):
            del handle
            return True

        def switch_model(self, handle, provider):
            del handle
            self.calls.append(f"switch:{provider.provider_id}")
            if self.fail_switch:
                raise DomainError("EXECUTOR_UNAVAILABLE", "switch failed", 503)
            self.active_provider_id = provider.provider_id

        def fork_conversation(self, handle, **kwargs):
            self.calls.append(f"fork:{kwargs['from_event_id']}")
            if self.fail_fork:
                raise DomainError("EXECUTOR_UNAVAILABLE", "fork failed", 503)
            return super().fork_conversation(handle, **kwargs)

        def conversation_context(self, handle):
            context = super().conversation_context(handle)
            return {
                **context,
                "used_tokens": None,
                "window_tokens": None,
                "cumulative_tokens": None,
                "provider_id": self.active_provider_id,
                "model_name": "streaming-model",
                "reasoning_effort": "high",
            }

        def send_message(self, handle, content, image_urls=()):
            self.sent.append(content)
            return super().send_message(handle, content, image_urls)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda _db, asset, model_name=None, reasoning_effort=None: RuntimeProvider(
            provider_id=asset["asset"]["executor"]["model_provider_id"],
            base_url="https://models.example.test/v1",
            model=model_name or "test-model",
            api_key="x",
            reasoning_effort=reasoning_effort,
        ),
    )
    runtime = StreamingMigrationRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        source = conversations.create_conversation(
            db, workspace.id, "历史会话", workspace.default_model_provider_id, "create-key"
        )
        assert source["streaming_callback_ready"] is True
        source_binding = db.get(AgentConversationBinding, source["id"])
        assert source_binding is not None
        source_binding.streaming_callback_ready = False
        db.flush()

        provider_id = str(workspace.default_model_provider_id)
        selected = conversations.switch_conversation_model(
            db,
            workspace.id,
            source["id"],
            provider_id,
            "streaming-model",
            "high",
        )
        assert selected == {
            "model_provider_id": provider_id,
            "model_name": "streaming-model",
            "reasoning_effort": "high",
        }
        assert runtime.calls == []

        try:
            conversations.message(db, workspace.id, source["id"], "不得写入旧会话")
        except DomainError as exc:
            assert exc.code == "AGENT_STREAMING_MIGRATION_REQUIRED"
        else:
            raise AssertionError("historical binding must be migrated before a user event")
        assert runtime.sent == []

        migrated = conversations.migrate_streaming_conversation(
            db,
            workspace.id,
            source["id"],
            provider_id,
            "streaming-model",
            "high",
            "migration-key",
        )
        assert migrated["streaming_callback_ready"] is True
        assert migrated["model_provider_id"] == provider_id
        assert migrated["display_title"] == source["display_title"]
        assert runtime.calls == [f"switch:{provider_id}", "fork:assistant-event"]

        replay = conversations.migrate_streaming_conversation(
            db,
            workspace.id,
            source["id"],
            provider_id,
            "ignored-model",
            None,
            "migration-key",
        )
        assert replay["id"] == migrated["id"]
        assert runtime.calls == [f"switch:{provider_id}", "fork:assistant-event"]

        conversations.message(db, workspace.id, migrated["id"], "只发送一次")
        assert runtime.sent == ["只发送一次"]

        failed_source = conversations.create_conversation(
            db, workspace.id, "失败源", workspace.default_model_provider_id, "failed-source"
        )
        failed_binding = db.get(AgentConversationBinding, failed_source["id"])
        assert failed_binding is not None
        failed_binding.streaming_callback_ready = False
        runtime.fail_switch = True
        try:
            conversations.migrate_streaming_conversation(
                db,
                workspace.id,
                failed_source["id"],
                provider_id,
                "streaming-model",
                None,
                "failed-migration",
            )
        except DomainError as exc:
            assert exc.code == "AGENT_STREAMING_MIGRATION_FAILED"
        else:
            raise AssertionError("failed switch must stop before native fork")
        assert runtime.sent == ["只发送一次"]
        assert runtime.calls[-1] == f"switch:{provider_id}"

        fork_failed_source = conversations.create_conversation(
            db,
            workspace.id,
            "分叉失败源",
            workspace.default_model_provider_id,
            "fork-failed-source",
        )
        fork_failed_binding = db.get(AgentConversationBinding, fork_failed_source["id"])
        assert fork_failed_binding is not None
        fork_failed_binding.streaming_callback_ready = False
        runtime.fail_switch = False
        runtime.fail_fork = True
        try:
            conversations.migrate_streaming_conversation(
                db,
                workspace.id,
                fork_failed_source["id"],
                provider_id,
                "streaming-model",
                None,
                "fork-failed-migration",
            )
        except DomainError as exc:
            assert exc.code == "EXECUTOR_UNAVAILABLE"
        else:
            raise AssertionError("failed native fork must not create a migrated user turn")
        assert runtime.sent == ["只发送一次"]
        assert runtime.calls[-2:] == [f"switch:{provider_id}", "fork:assistant-event"]


def test_agent_workspace_appends_guidance_while_native_turn_is_running(
    settings, db_session_factory, monkeypatch
):
    class SerialRuntime(MockRuntime):
        ready = True
        sent: list[str] = []
        switched: int = 0

        def can_accept_input(self, handle):
            del handle
            return self.ready

        def send_message(self, handle, content, image_urls=()):
            del image_urls
            self.sent.append(content)
            self.ready = False
            return super().send_message(handle, content)

        def switch_model(self, handle, provider):
            del handle, provider
            self.switched += 1

        def interrupt(self, handle):
            del handle
            self.ready = False

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda *_args, **_kwargs: RuntimeProvider(
            provider_id="provider",
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="x",
        ),
    )
    runtime = SerialRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        locks: list[bool] = []
        original_binding = conversations._binding

        def observed_binding(*args, **kwargs):
            locks.append(bool(kwargs.get("lock", False)))
            return original_binding(*args, **kwargs)

        monkeypatch.setattr(conversations, "_binding", observed_binding)
        conversations.message(db, workspace.id, created["id"], "first")
        result = conversations.message(db, workspace.id, created["id"], "second")
        assert result["queued_during_turn"] is True
        assert runtime.sent == ["first", "second"]
        assert not any(locks)
        # Model rebinding is an idle-boundary operation. The direct native
        # event append must not mutate the model used by the active turn.
        assert runtime.switched == 1
        assert conversations.input_readiness(db, workspace.id, created["id"]) == {
            "ready": False,
            "execution_status": "running",
        }


def test_agent_workspace_read_does_not_update_connection_audit(
    settings, db_session_factory
) -> None:
    runtime = MockRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "read-only-connection"
        )
        binding = db.get(AgentConversationBinding, created["id"])
        assert binding is not None
        connected_at = datetime(2025, 1, 1, tzinfo=UTC)
        binding.last_connected_at = connected_at
        db.flush()

        conversations.get_conversation(db, workspace.id, binding.id)

        db.expire_all()
        persisted = db.get(AgentConversationBinding, binding.id)
        assert persisted is not None
        assert persisted.last_connected_at == connected_at


def test_agent_workspace_confirmation_uses_native_batch_digest(
    settings, db_session_factory, monkeypatch
):
    class ConfirmationRuntime(MockRuntime):
        decision: tuple[str, bool, str] | None = None

        def get_pending_confirmation(self, handle):
            del handle
            return RuntimePendingConfirmation(
                pending_actions_digest="batch-digest",
                cursor="action-event",
                actions=(
                    RuntimePendingAction(
                        action_id="action-event",
                        tool_call_id="tool-call",
                        tool_name="terminal",
                        arguments={"command": "pwd"},
                        security_risk="LOW",
                        summary="查看工作目录",
                        digest="action-digest",
                    ),
                ),
            )

        def respond_to_confirmation(self, handle, expected_pending_digest, accept, reason):
            if expected_pending_digest != "batch-digest":
                raise DomainError(
                    "RUNTIME_CONFIRMATION_DRIFTED",
                    "pending confirmation changed",
                    409,
                )
            self.decision = (expected_pending_digest, accept, reason)
            return super().respond_to_confirmation(handle, expected_pending_digest, accept, reason)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda *_args, **_kwargs: RuntimeProvider(
            provider_id="provider",
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="x",
        ),
    )
    runtime = ConfirmationRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        pending = conversations.pending_confirmation(db, workspace.id, created["id"])
        assert pending == {
            "pending": True,
            "pending_actions_digest": "batch-digest",
            "cursor": "action-event",
            "actions": [
                {
                    "action_id": "action-event",
                    "tool_call_id": "tool-call",
                    "tool_name": "terminal",
                    "arguments": {"command": "pwd"},
                    "security_risk": "LOW",
                    "summary": "查看工作目录",
                    "digest": "action-digest",
                }
            ],
        }
        result = conversations.decide_confirmation(
            db,
            workspace.id,
            created["id"],
            expected_pending_digest="batch-digest",
            accept=False,
            reason=" 不需要执行 ",
        )
        assert result["accepted"] is True
        assert runtime.decision == ("batch-digest", False, "不需要执行")
        try:
            conversations.decide_confirmation(
                db,
                workspace.id,
                created["id"],
                expected_pending_digest="stale-digest",
                accept=True,
                reason="批准",
            )
        except DomainError as exc:
            assert exc.code == "RUNTIME_CONFIRMATION_DRIFTED"
            assert exc.status == 409
        else:
            raise AssertionError("a stale confirmation digest must fail closed")


def test_agent_workspace_rewrites_only_the_active_branch_last_user_message(
    settings, db_session_factory, monkeypatch
):
    class RewriteRuntime(MockRuntime):
        calls: list[tuple[str, str | None]] = []

        def read_event(self, _handle, event_id):
            assert event_id == "user-event"
            return RuntimeEvent(
                cursor=event_id,
                event_type="MESSAGE",
                payload={"source": "user", "content": "before", "parent_id": "root-event"},
            )

        def read_events(self, handle):
            del handle
            return RuntimeEventBatch(
                events=(
                    RuntimeEvent(
                        cursor="user-event",
                        event_type="MESSAGE",
                        payload={"source": "user", "content": "before", "parent_id": "root-event"},
                    ),
                )
            )

        def navigate(self, handle, event_id):
            del handle
            self.calls.append(("navigate", event_id))

        def send_message(self, handle, content, image_urls=()):
            del image_urls
            self.calls.append(("send", content))
            return super().send_message(handle, content)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda *_args, **_kwargs: RuntimeProvider(
            provider_id="provider",
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="x",
        ),
    )
    runtime = RewriteRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        result = conversations.rewrite_message(
            db, workspace.id, created["id"], "user-event", "after"
        )
        assert result["accepted"] is True
        assert result["event_id"] == "user-event"
        assert runtime.calls == [("navigate", "root-event"), ("send", "after")]


def test_agent_workspace_rewrite_preserves_own_root_attachment_after_pause(
    settings, db_session_factory, monkeypatch
):
    """A first-turn draft attachment remains valid after rethink in a subdirectory."""

    class RewriteRuntime(MockRuntime):
        sent: tuple[str, tuple[str, ...]] | None = None

        def read_event(self, _handle, event_id):
            assert event_id == "first-user"
            return RuntimeEvent(
                cursor=event_id,
                event_type="MESSAGE",
                payload={"source": "user", "content": "before", "parent_id": "__root__"},
            )

        def navigate(self, _handle, event_id):
            assert event_id == "__root__"

        def send_message(self, handle, content, image_urls=()):
            self.sent = (content, image_urls)
            return super().send_message(handle, content, image_urls)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda *_args, **_kwargs: RuntimeProvider(
            provider_id="provider",
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="x",
        ),
    )
    runtime = RewriteRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "rewrite-root-attachment"
        )
        binding = db.get(AgentConversationBinding, created["id"])
        assert binding is not None
        binding.working_directory = "/runtime/workspace/project/scoped"
        attachment_path = (
            f"/runtime/workspace/project/uploads/{binding.id}-{uuid4().hex}--image.png"
        )

        result = conversations.rewrite_message(
            db,
            workspace.id,
            binding.id,
            "first-user",
            "after",
            attachments=(
                {
                    "path": attachment_path,
                    "filename": "image.png",
                    "mime_type": "image/png",
                    "byte_size": 4,
                    "image_data_url": "data:image/png;base64,aW1hZ2U=",
                },
            ),
        )

    assert result["accepted"] is True
    prompt, image_urls = runtime.sent
    payload = json.loads(prompt.rpartition(conversations._MESSAGE_CONTEXT_V5_MARKER)[2])
    assert payload["current_user_request"] == {"content": "after"}
    assert payload["attachment_aliases"] == [
        {"alias": "@附件1", "filename": "image.png", "path": attachment_path}
    ]
    assert image_urls == ("data:image/png;base64,aW1hZ2U=",)


def test_agent_workspace_rewrite_uses_the_formal_head_not_event_window_order(
    settings, db_session_factory, monkeypatch
):
    class RewriteRuntime(MockRuntime):
        calls: list[tuple[str, str | None]] = []

        def read_event(self, _handle, event_id):
            assert event_id == "latest-user"
            return RuntimeEvent(
                cursor=event_id,
                event_type="MESSAGE",
                payload={"source": "user", "content": "latest", "parent_id": "earlier-answer"},
            )

        def read_events(self, handle):
            del handle
            return RuntimeEventBatch(
                events=(
                    RuntimeEvent(
                        cursor="latest-error",
                        event_type="ERROR",
                        payload={"parent_id": "latest-user"},
                    ),
                    RuntimeEvent(
                        cursor="latest-user",
                        event_type="MESSAGE",
                        payload={
                            "source": "user",
                            "content": "latest",
                            "parent_id": "earlier-answer",
                        },
                    ),
                    RuntimeEvent(
                        cursor="earlier-answer",
                        event_type="MESSAGE",
                        payload={
                            "source": "agent",
                            "content": "earlier",
                            "parent_id": "earlier-user",
                        },
                    ),
                    RuntimeEvent(
                        cursor="earlier-user",
                        event_type="MESSAGE",
                        payload={"source": "user", "content": "old", "parent_id": "__root__"},
                    ),
                ),
                cursor="latest-error",
            )

        def navigate(self, handle, event_id):
            del handle
            self.calls.append(("navigate", event_id))

        def send_message(self, handle, content, image_urls=()):
            del image_urls
            self.calls.append(("send", content))
            return super().send_message(handle, content)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda *_args, **_kwargs: RuntimeProvider(
            provider_id="provider",
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="x",
        ),
    )
    runtime = RewriteRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        result = conversations.rewrite_message(
            db, workspace.id, created["id"], "latest-user", "after"
        )

    assert result["accepted"] is True
    assert runtime.calls == [("navigate", "earlier-answer"), ("send", "after")]


def test_agent_workspace_rewrite_reads_old_user_event_by_native_id(
    settings, db_session_factory, monkeypatch
):
    class RewriteRuntime(MockRuntime):
        calls: list[tuple[str, str | None]] = []

        def read_active_events(self, handle):
            del handle
            raise AssertionError("rewrite must not depend on a history-page window")

        def read_event(self, _handle, event_id):
            assert event_id == "latest-user"
            return RuntimeEvent(
                cursor=event_id,
                event_type="MESSAGE",
                payload={"source": "user", "content": "latest", "parent_id": "root-event"},
            )

        def navigate(self, handle, event_id):
            del handle
            self.calls.append(("navigate", event_id))

        def send_message(self, handle, content, image_urls=()):
            del image_urls
            self.calls.append(("send", content))
            return super().send_message(handle, content)

    monkeypatch.setattr(
        conversations,
        "runtime_provider",
        lambda *_args, **_kwargs: RuntimeProvider(
            provider_id="provider",
            base_url="https://models.example.test/v1",
            model="test-model",
            api_key="x",
        ),
    )
    runtime = RewriteRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "create-key"
        )
        result = conversations.rewrite_message(
            db, workspace.id, created["id"], "latest-user", "after"
        )

    assert result["accepted"] is True
    assert runtime.calls == [("navigate", "root-event"), ("send", "after")]


def test_agent_workspace_goal_control_delegates_to_native_runtime(settings, db_session_factory):
    class GoalRuntime(MockRuntime):
        calls: list[tuple[str, str | None, int | None]] = []

        def start_goal(self, _handle, objective, max_iterations):
            self.calls.append(("START", objective, max_iterations))

        def stop_goal(self, _handle):
            self.calls.append(("STOP", None, None))

        def resume_goal(self, _handle):
            self.calls.append(("RESUME", None, None))

    runtime = GoalRuntime()
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "goal-control"
        )

        started = conversations.control_goal(
            db,
            workspace.id,
            created["id"],
            action="START",
            objective="Run the focused test suite until it passes.",
            max_iterations=3,
        )
        stopped = conversations.control_goal(
            db,
            workspace.id,
            created["id"],
            action="STOP",
            objective=None,
            max_iterations=10,
        )
        resumed = conversations.control_goal(
            db,
            workspace.id,
            created["id"],
            action="RESUME",
            objective=None,
            max_iterations=10,
        )

    assert started == stopped == resumed == {"accepted": True}
    assert runtime.calls == [
        ("START", "Run the focused test suite until it passes.", 3),
        ("STOP", None, None),
        ("RESUME", None, None),
    ]

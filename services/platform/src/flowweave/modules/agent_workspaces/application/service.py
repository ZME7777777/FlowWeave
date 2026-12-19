from __future__ import annotations

import hashlib
import os
import re
import secrets
import stat
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentWorkspace,
    AgentWorkspaceRuntime,
    AgentWorkspaceRuntimeAllocation,
    AgentWorkspaceRuntimeGeneration,
    AgentWorkspaceRuntimeSecretReference,
)
from flowweave.modules.environments.public import resolve_setup_image
from flowweave.modules.sandboxes.public import DockerSandboxProvider, ManagedSandbox, backend_name
from flowweave.modules.tasks.public import enqueue
from flowweave.modules.users.application.security import FLOWWEAVE_USER_ID
from flowweave.runtime.base import RuntimeConversationIdentity
from flowweave.shared.credentials_crypto import decrypt_secret, encrypt_secret
from flowweave.shared.database import uid
from flowweave.shared.errors import DomainError
from flowweave.shared.models import BackgroundTask, TaskState
from flowweave.shared.settings import get_settings

_DEFAULT_SCOPE_KEY = "platform-default"
_RESPONSE_SCOPE_KEY = "response-spaces"
_ROOT = PurePosixPath(".agent-workspaces")
_MARKER = ".flowweave-allocation"
_REQUESTED_REPLACEMENTS = {
    "USER_REQUESTED_RUNTIME_REPLACEMENT",
    "ADMIN_RUNTIME_REPLACEMENT_REQUESTED",
}
_IMAGE_ROLLBACK = "AGENT_WORKSPACE_IMAGE_ROLLBACK"
_BASE_DIRECTORIES = (
    PurePosixPath("workspace"),
    PurePosixPath("workspace/project"),
    PurePosixPath("state"),
    PurePosixPath("state/conversations"),
    PurePosixPath("state/bash-events"),
    PurePosixPath("state/persistence"),
    PurePosixPath("capabilities"),
)
_MEMORY_ISOLATION_DIRECTORIES = (
    PurePosixPath("state/persistence/memory"),
    # OpenHands may apply the stored ``load_memory`` preference after the
    # request AgentContext has disabled it. This empty directory is mounted
    # read-only onto every Agent Workspace project's memory-loader path so a
    # user or model cannot introduce unfrozen project Memory through that
    # preference.
    PurePosixPath("state/disabled-project-memory"),
)
_DIRECTORIES = _BASE_DIRECTORIES + _MEMORY_ISOLATION_DIRECTORIES


def _workspace_root() -> Path:
    root = Path(get_settings().workspace_root).absolute()
    if root.is_symlink() or not root.is_dir():
        raise DomainError(
            "AGENT_WORKSPACE_STORAGE_UNAVAILABLE",
            "The managed workspace root must be an existing plain directory",
            503,
        )
    return root.resolve()


def _relative_root(workspace: AgentWorkspace) -> PurePosixPath:
    """Derive the only allowed allocation root for a managed workspace.

    The historical default allocation is deliberately unchanged.  Product
    workspaces receive an opaque, record-id-derived directory so user input
    (including a scope key) can never become part of a host filesystem path.
    """

    if workspace.scope_key in {_DEFAULT_SCOPE_KEY, _RESPONSE_SCOPE_KEY}:
        return _ROOT / workspace.scope_key
    raise DomainError(
        "AGENT_WORKSPACE_SCOPE_INVALID",
        "The Agent Workspace scope is not managed by this runtime lifecycle",
        409,
    )


def _host_root(relative_root: str) -> Path:
    relative = PurePosixPath(relative_root)
    allowed_default = _ROOT / _DEFAULT_SCOPE_KEY
    if (
        relative not in {allowed_default, _ROOT / _RESPONSE_SCOPE_KEY}
        or relative.is_absolute()
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_INVALID",
            "The Agent Workspace allocation path is invalid",
            409,
        )
    root = _workspace_root()
    target = root.joinpath(*relative.parts)
    if not target.is_relative_to(root):
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_INVALID",
            "The Agent Workspace allocation escaped its managed root",
            409,
        )
    return target


def _ensure_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = path.lstat()
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_CONFLICT",
            "An Agent Workspace allocation path is not a plain directory",
            409,
        )
    path.chmod(0o700)


def _verify_allocation(
    allocation: AgentWorkspaceRuntimeAllocation,
    workspace: AgentWorkspace | None = None,
    *,
    require_memory_isolation: bool = True,
) -> Path:
    if workspace is not None and allocation.relative_root != _relative_root(workspace).as_posix():
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_CONFLICT",
            "The Agent Workspace allocation does not match its managed scope",
            409,
        )
    root = _host_root(allocation.relative_root)
    marker = root / _MARKER
    try:
        root_metadata = root.lstat()
        marker_metadata = marker.lstat()
        marker_value = marker.read_text(encoding="ascii")
    except (FileNotFoundError, OSError, UnicodeDecodeError) as exc:
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_MISSING",
            "The Agent Workspace external storage is incomplete",
            409,
        ) from exc
    if (
        stat.S_ISLNK(root_metadata.st_mode)
        or not stat.S_ISDIR(root_metadata.st_mode)
        or stat.S_IMODE(root_metadata.st_mode) != 0o700
        or stat.S_ISLNK(marker_metadata.st_mode)
        or not stat.S_ISREG(marker_metadata.st_mode)
        or stat.S_IMODE(marker_metadata.st_mode) != 0o400
        or marker_value != allocation.id
    ):
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_CONFLICT",
            "The Agent Workspace external storage marker is invalid",
            409,
        )
    directories = _DIRECTORIES if require_memory_isolation else _BASE_DIRECTORIES
    for relative in directories:
        metadata = (root / relative).lstat()
        if (
            stat.S_ISLNK(metadata.st_mode)
            or not stat.S_ISDIR(metadata.st_mode)
            or stat.S_IMODE(metadata.st_mode) != 0o700
        ):
            raise DomainError(
                "AGENT_WORKSPACE_ALLOCATION_CONFLICT",
                "The Agent Workspace external storage permissions are invalid",
                409,
                {"path": relative.as_posix()},
            )
    return root


def _upgrade_memory_isolation(
    allocation: AgentWorkspaceRuntimeAllocation, workspace: AgentWorkspace | None = None
) -> Path:
    """Safely add readonly-memory mount sources to a pre-FR-316 allocation."""

    root = _verify_allocation(
        allocation, workspace, require_memory_isolation=False
    )
    for directory in _MEMORY_ISOLATION_DIRECTORIES:
        _ensure_directory(root / directory)
    return _verify_allocation(allocation, workspace)


def _ensure_builtin_runtime_user_root(
    allocation: AgentWorkspaceRuntimeAllocation, workspace: AgentWorkspace | None = None
) -> Path:
    """Create the Provider-mounted project root before Runtime provisioning."""

    root = _upgrade_memory_isolation(allocation, workspace)
    try:
        users_root = root / "workspace" / "project" / "users"
        _ensure_directory(users_root)
        _ensure_directory(users_root / FLOWWEAVE_USER_ID)
    except OSError as exc:
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_CONFLICT",
            "The Agent Workspace Runtime user directory is unavailable",
            409,
        ) from exc
    return root


def _ensure_allocation(db: Session, workspace: AgentWorkspace) -> AgentWorkspaceRuntimeAllocation:
    allocation = db.scalar(
        select(AgentWorkspaceRuntimeAllocation)
        .where(AgentWorkspaceRuntimeAllocation.workspace_id == workspace.id)
        .with_for_update()
    )
    if allocation is not None:
        _ensure_builtin_runtime_user_root(allocation, workspace)
        return allocation
    root = _host_root(_relative_root(workspace).as_posix())
    if root.exists() or root.is_symlink():
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_CONFLICT",
            "Untracked data already exists at the Agent Workspace allocation path",
            409,
        )
    allocation_id = uid()
    secret_id = uid()
    secret = secrets.token_hex(32)
    root.mkdir(mode=0o700, parents=True)
    try:
        marker = root / _MARKER
        descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        try:
            os.write(descriptor, allocation_id.encode("ascii"))
        finally:
            os.close(descriptor)
        for directory in _DIRECTORIES:
            _ensure_directory(root / directory)
        reference = AgentWorkspaceRuntimeSecretReference(
            id=secret_id,
            workspace_id=workspace.id,
            encrypted_secret_key=encrypt_secret(secret),
            secret_digest=hashlib.sha256(secret.encode("ascii")).hexdigest(),
        )
        allocation = AgentWorkspaceRuntimeAllocation(
            id=allocation_id,
            workspace_id=workspace.id,
            secret_reference_id=secret_id,
            relative_root=_relative_root(workspace).as_posix(),
        )
        # The allocation has an explicit FK but no ORM relationship to its
        # Secret Reference, so flush the reference first rather than relying
        # on SQLAlchemy's unit-of-work ordering.
        db.add(reference)
        db.flush()
        db.add(allocation)
        db.flush()
        _ensure_builtin_runtime_user_root(allocation, workspace)
        return allocation
    except BaseException:
        # The exclusive root belongs to this attempt; retain no partially valid
        # allocation if the database transaction cannot be established.
        if root.exists() and not root.is_symlink():
            for current, _dirs, _files in os.walk(root, topdown=False):
                Path(current).chmod(0o700)
            import shutil

            shutil.rmtree(root)
        raise


def _has_healthy_active_resource(db: Session, workspace_id: str, generation: int | None) -> bool:
    """Only a provider-confirmed resource may suppress bootstrap recovery."""

    if generation is None:
        return False
    return (
        db.scalar(
            select(ManagedSandbox.id).where(
                ManagedSandbox.kind == "AGENT_RUNTIME",
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace_id,
                ManagedSandbox.generation == generation,
                ManagedSandbox.desired_state == "RUNNING",
                ManagedSandbox.observed_state == "RUNNING",
                ManagedSandbox.backend_resource_id != "",
            )
        )
        is not None
    )


def _has_recovery_protected_active_resource(
    db: Session, workspace_id: str, generation: int | None
) -> bool:
    """Keep a possibly live writer out of worker-startup recovery.

    A control-plane restart can leave the persisted observation temporarily
    stale even though the external Agent Runtime container is still the active
    writer. The sandbox reconciler owns physical loss detection; reopening a
    terminal provisioning task before that check can route a healthy runtime
    through ``ensure_running`` during an otherwise unrelated deployment.
    """

    if generation is None:
        return False
    return (
        db.scalar(
            select(ManagedSandbox.id).where(
                ManagedSandbox.kind == "AGENT_RUNTIME",
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace_id,
                ManagedSandbox.generation == generation,
                ManagedSandbox.desired_state == "RUNNING",
                ManagedSandbox.backend_resource_id != "",
            )
        )
        is not None
    )


def _reset_terminal_runtime_task(
    db: Session, workspace: AgentWorkspace, runtime: AgentWorkspaceRuntime
) -> bool:
    task = db.scalar(
        select(BackgroundTask)
        .where(
            BackgroundTask.task_type == "PROVISION_AGENT_WORKSPACE_RUNTIME",
            BackgroundTask.aggregate_id == workspace.id,
            BackgroundTask.state.in_([TaskState.SUCCEEDED, TaskState.DEAD]),
        )
        .order_by(BackgroundTask.updated_at.desc(), BackgroundTask.created_at.desc())
        .with_for_update()
    )
    if task is None:
        return False
    if _has_healthy_active_resource(db, workspace.id, runtime.active_generation):
        return False
    if runtime.status == "ACTIVE" and _has_recovery_protected_active_resource(
        db, workspace.id, runtime.active_generation
    ):
        return False
    task.state = TaskState.RETRY
    task.attempts = 0
    task.available_at = datetime.now(UTC)
    task.lease_owner = None
    task.lease_until = None
    task.last_error = None
    return True


def _recover_managed_workspace_runtime_task(db: Session, scope_key: str) -> bool:
    workspace = db.scalar(
        select(AgentWorkspace).where(AgentWorkspace.scope_key == scope_key)
    )
    if workspace is None or workspace.desired_state != "RUNNING":
        return False
    runtime = db.scalar(
        select(AgentWorkspaceRuntime).where(AgentWorkspaceRuntime.workspace_id == workspace.id)
    )
    if runtime is None:
        return False
    return _reset_terminal_runtime_task(db, workspace, runtime)


def recover_default_agent_workspace_runtime_task(db: Session) -> bool:
    """Unstick an exhausted ordinary Workspace provisioning task."""
    return _recover_managed_workspace_runtime_task(db, _DEFAULT_SCOPE_KEY)


def recover_response_agent_workspace_runtime_task(db: Session) -> bool:
    """Recover the dedicated response Runtime without changing its frozen image."""
    return _recover_managed_workspace_runtime_task(db, _RESPONSE_SCOPE_KEY)


def runtime_allocation_for_agent_workspace(
    db: Session, workspace_id: str
) -> AgentWorkspaceRuntimeAllocation:
    allocation = db.scalar(
        select(AgentWorkspaceRuntimeAllocation).where(
            AgentWorkspaceRuntimeAllocation.workspace_id == workspace_id
        )
    )
    if allocation is None:
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_REQUIRED",
            "The Agent Workspace external storage has not been allocated",
            409,
        )
    workspace = db.get(AgentWorkspace, workspace_id)
    if workspace is None:
        raise DomainError("AGENT_WORKSPACE_NOT_FOUND", "Agent Workspace does not exist", 404)
    _ensure_builtin_runtime_user_root(allocation, workspace)
    return allocation


def agent_workspace_record_path(db: Session, workspace_id: str) -> Path:
    """Return the host project store for the user-scoped Agent Workspace."""

    allocation = runtime_allocation_for_agent_workspace(db, workspace_id)
    project_store = _verify_allocation(allocation) / "workspace" / "project"
    metadata = project_store.lstat()
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise DomainError(
            "AGENT_WORKSPACE_ALLOCATION_CONFLICT",
            "The Agent Workspace project store is not a plain directory",
            409,
        )
    project_store.chmod(0o700)
    return project_store


def resolve_agent_workspace_runtime_secret(db: Session, allocation_id: str) -> str:
    allocation = db.get(AgentWorkspaceRuntimeAllocation, allocation_id)
    reference = (
        db.get(AgentWorkspaceRuntimeSecretReference, allocation.secret_reference_id)
        if allocation is not None
        else None
    )
    if reference is None:
        raise DomainError(
            "AGENT_WORKSPACE_SECRET_REFERENCE_MISSING",
            "The Agent Workspace Runtime Secret Reference is unavailable",
            409,
        )
    try:
        value = decrypt_secret(reference.encrypted_secret_key)
    except Exception as exc:
        raise DomainError(
            "AGENT_WORKSPACE_SECRET_REFERENCE_INVALID",
            "The Agent Workspace Runtime Secret Reference cannot be decrypted",
            409,
        ) from exc
    if (
        len(value) < 32
        or hashlib.sha256(value.encode("utf-8")).hexdigest() != reference.secret_digest
    ):
        raise DomainError(
            "AGENT_WORKSPACE_SECRET_REFERENCE_INVALID",
            "The Agent Workspace Runtime Secret Reference failed integrity validation",
            409,
        )
    return value


def _ensure_managed_agent_workspace(
    db: Session, *, scope_key: str, display_name: str
) -> AgentWorkspace:
    """Create or recover one controlled Agent Workspace and its Runtime.

    This is intentionally private to the workspace module. Product modules
    may ask for a named managed scope, but cannot manufacture allocation paths
    or bypass the Runtime provisioning lifecycle.
    """
    from flowweave.modules.agent_sessions.application.child_recovery import (
        has_governed_workspace_parent,
    )

    workspace = db.scalar(
        select(AgentWorkspace).where(AgentWorkspace.scope_key == scope_key).with_for_update()
    )
    if workspace is None:
        workspace = AgentWorkspace(scope_key=scope_key, display_name=display_name)
        db.add(workspace)
        db.flush()
    allocation = _ensure_allocation(db, workspace)
    runtime = db.scalar(
        select(AgentWorkspaceRuntime)
        .where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        .with_for_update()
    )
    if scope_key == _RESPONSE_SCOPE_KEY:
        from flowweave.modules.response_spaces.application.runtime_environment import (
            selected_environment_digest,
        )

        digest = selected_environment_digest(db)
        if runtime is not None and runtime.runtime_image_digest != digest:
            raise DomainError(
                "RESPONSE_RUNTIME_REPLACEMENT_REQUIRED",
                "运行环境版本与现有响应Runtime不同，请通过正式替换流程更新",
                409,
            )
    elif runtime is not None and (
        has_governed_workspace_parent(db, runtime.id)
        or runtime.failure_code in _REQUESTED_REPLACEMENTS | {_IMAGE_ROLLBACK}
    ):
        digest = runtime.runtime_image_digest
    elif get_settings().runtime_adapter == "mock":
        digest = "sha256:" + "0" * 64
    else:
        _reference, digest = resolve_setup_image(get_settings().agent_workspace_runtime_image)
    if runtime is None:
        if re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None:
            raise DomainError(
                "AGENT_WORKSPACE_RUNTIME_IMAGE_INVALID",
                "The default Agent Runtime image did not resolve to an immutable digest",
                409,
            )
        runtime = AgentWorkspaceRuntime(
            workspace_id=workspace.id,
            runtime_image_digest=digest,
            workspace_allocation_id=allocation.id,
            status="STARTING",
        )
        db.add(runtime)
        db.flush()
    elif runtime.workspace_allocation_id != allocation.id:
        raise DomainError(
            "AGENT_WORKSPACE_RUNTIME_SPEC_CONFLICT",
            "The Agent Workspace Runtime is bound to a different storage allocation",
            409,
        )
    elif runtime.runtime_image_digest != digest and not _has_healthy_active_resource(
        db, workspace.id, runtime.active_generation
    ):
        # Only an active managed resource may still own an OpenHands writer
        # lease. If there is none (including after a no-cache deployment has
        # removed the prior local image), pin the platform's current Runtime
        # image before the desired-state recovery creates N+1. External
        # Workspace, Conversation and Secret state remain unchanged.
        runtime.runtime_image_digest = digest
        runtime.status = "STARTING"
        runtime.failure_code = None
        runtime.failure_summary = None
        runtime.row_version += 1
    if get_settings().runtime_adapter != "mock" and workspace.desired_state == "RUNNING":
        task = enqueue(
            db,
            task_type="PROVISION_AGENT_WORKSPACE_RUNTIME",
            aggregate_type="AGENT_WORKSPACE",
            aggregate_id=workspace.id,
            idempotency_key=f"provision-agent-workspace-runtime:{workspace.id}",
        )
        task.max_attempts = max(task.max_attempts, 20)
        # Bootstrap is desired state, not a one-shot provisioning command. A
        # fresh deployment can make an unavailable image available, provided
        # no active resource remains writable.
        _reset_terminal_runtime_task(db, workspace, runtime)
    return workspace


def ensure_default_agent_workspace(db: Session) -> AgentWorkspace:
    return _ensure_managed_agent_workspace(
        db, scope_key=_DEFAULT_SCOPE_KEY, display_name="Agent 工作区"
    )


def ensure_response_agent_workspace(db: Session) -> AgentWorkspace:
    """One dedicated shared runtime; response tenants isolate logical directories."""
    return _ensure_managed_agent_workspace(
        db, scope_key=_RESPONSE_SCOPE_KEY, display_name="响应空间运行环境"
    )


def agent_workspace_owner_is_active(db: Session, workspace_id: str) -> bool:
    return (
        db.scalar(
            select(AgentWorkspace.id).where(
                AgentWorkspace.id == workspace_id,
                AgentWorkspace.desired_state == "RUNNING",
            )
        )
        is not None
    )


def process_agent_workspace_runtime(db: Session, workspace_id: str) -> None:
    from flowweave.modules.agent_sessions.application import child_recovery

    workspace = db.scalar(
        select(AgentWorkspace).where(AgentWorkspace.id == workspace_id).with_for_update()
    )
    if workspace is None or workspace.desired_state != "RUNNING":
        return
    allocation = runtime_allocation_for_agent_workspace(db, workspace.id)
    agent_workspace_record_path(db, workspace.id)
    runtime = db.scalar(
        select(AgentWorkspaceRuntime)
        .where(AgentWorkspaceRuntime.workspace_id == workspace.id)
        .with_for_update()
    )
    if runtime is None:
        raise DomainError(
            "AGENT_WORKSPACE_RUNTIME_MISSING", "The Agent Workspace Runtime is missing", 409
        )
    governed = child_recovery.has_governed_workspace_parent(db, runtime.id)
    previous_generation = (
        db.scalar(
            select(AgentWorkspaceRuntimeGeneration).where(
                AgentWorkspaceRuntimeGeneration.runtime_session_id == runtime.id,
                AgentWorkspaceRuntimeGeneration.generation == runtime.active_generation,
            )
        )
        if runtime.active_generation is not None
        else None
    )
    previous_image = previous_generation.runtime_image_digest if previous_generation else None
    previous_generation_no = runtime.active_generation
    requested_replacement = runtime.failure_code in _REQUESTED_REPLACEMENTS
    rolling_back = runtime.failure_code == _IMAGE_ROLLBACK
    expected_children: dict[str, RuntimeConversationIdentity] = {}
    resources = list(
        db.scalars(
            select(ManagedSandbox)
            .where(
                ManagedSandbox.kind == "AGENT_RUNTIME",
                ManagedSandbox.owner_type == "AGENT_WORKSPACE",
                ManagedSandbox.owner_id == workspace.id,
            )
            .order_by(ManagedSandbox.generation.desc())
            .with_for_update()
        )
    )
    running = [item for item in resources if item.desired_state == "RUNNING"]
    if len(running) > 1:
        raise DomainError(
            "AGENT_WORKSPACE_RUNTIME_GENERATION_CONFLICT",
            "The Agent Workspace has multiple writable Runtime generations",
            409,
        )
    deleted_resource = (
        resources[0]
        if resources
        and (
            resources[0].desired_state == "DELETED"
            or (requested_replacement and resources[0].desired_state == "STOPPED")
        )
        else None
    )
    if (
        deleted_resource is None
        and running
        and running[0].image_reference != runtime.runtime_image_digest
    ):
        # A deployment may have advanced the logical image after the provider
        # stopped confirming the old writer. Never reconcile that old physical
        # generation against the new logical digest: fence and remove it, then
        # create N+1 from the unchanged external Workspace and Conversation
        # state below.
        deleted_resource = running[0]
        deleted_resource.desired_state = "DELETED"
        deleted_resource.next_reconcile_at = datetime.now(UTC)
    selected_image = runtime.runtime_image_digest
    if (
        workspace.scope_key != _RESPONSE_SCOPE_KEY
        and (not running or deleted_resource is not None)
        and (requested_replacement or not governed)
        and not rolling_back
        and get_settings().runtime_adapter != "mock"
    ):
        _, selected_image = resolve_setup_image(get_settings().agent_workspace_runtime_image)
        if re.fullmatch(r"sha256:[0-9a-f]{64}", selected_image) is None:
            raise DomainError(
                "AGENT_WORKSPACE_RUNTIME_IMAGE_INVALID",
                "The default Agent Runtime image did not resolve to an immutable digest",
                409,
            )
    if deleted_resource is not None:
        families = child_recovery.collect(db, runtime.id)
        graceful = True
        if families:
            runtime.status = "RECONNECTING"
            db.commit()
            if not rolling_back:
                try:
                    expected_children = child_recovery.probe(
                        families, deleted_resource.backend_resource_name
                    )
                except DomainError as exc:
                    if selected_image != deleted_resource.image_reference or exc.status not in {
                        503,
                        504,
                    }:
                        raise
            drained = DockerSandboxProvider(get_settings()).drain(deleted_resource)
            if not drained.stopped:
                raise DomainError(
                    "AGENT_RUNTIME_DRAIN_PENDING", "原 Runtime 尚未停止，数据已保留", 503
                )
            graceful = drained.graceful
        historical_generation = db.scalar(
            select(AgentWorkspaceRuntimeGeneration)
            .where(
                AgentWorkspaceRuntimeGeneration.runtime_session_id == runtime.id,
                AgentWorkspaceRuntimeGeneration.managed_runtime_id == deleted_resource.id,
            )
            .with_for_update()
        )
        if historical_generation is not None:
            historical_generation.managed_runtime_id = None
            historical_generation.state = "DELETED"
            historical_generation.stopped_at = datetime.now(UTC)
            if families and not graceful:
                historical_generation.failure_code = "CHILD_RECOVERY_LEASE_TAKEOVER"
            historical_generation.row_version += 1
        DockerSandboxProvider(get_settings()).delete(deleted_resource)
        db.delete(deleted_resource)
        db.flush()
        resources = [item for item in resources if item.id != deleted_resource.id]
        running = [item for item in running if item.id != deleted_resource.id]
    resource = running[0] if running else None
    if resource is None:
        if runtime.runtime_image_digest != selected_image:
            runtime.runtime_image_digest = selected_image
            runtime.status = "STARTING"
            runtime.failure_code = None
            runtime.failure_summary = None
            runtime.row_version += 1
        floor = int(
            db.scalar(
                select(
                    func.coalesce(func.max(AgentWorkspaceRuntimeGeneration.generation), 0)
                ).where(AgentWorkspaceRuntimeGeneration.runtime_session_id == runtime.id)
            )
            or 0
        )
        generation = floor + 1
        now = datetime.now(UTC)
        resource_id = uid()
        response_environment_spec = {}
        if workspace.scope_key == _RESPONSE_SCOPE_KEY:
            from flowweave.modules.response_spaces.application.runtime_environment import (
                selected_environment_spec,
            )

            response_environment_spec = selected_environment_spec(db, runtime.runtime_image_digest)
        resource = ManagedSandbox(
            id=resource_id,
            kind="AGENT_RUNTIME",
            owner_type="AGENT_WORKSPACE",
            owner_id=workspace.id,
            backend="docker",
            backend_resource_name=backend_name(
                resource_id, owner_type="AGENT_WORKSPACE", owner_id=workspace.id
            ),
            generation=generation,
            image_reference=runtime.runtime_image_digest,
            agent_workspace_allocation_id=allocation.id,
            spec_json={
                "port": 8000,
                "agent_workspace_id": workspace.id,
                "agent_user_id": FLOWWEAVE_USER_ID,
                "project_record_id": workspace.id,
                "runtime_allocation_id": allocation.id,
                "runtime_allocation_relative": allocation.relative_root,
                "runtime_secret_reference_id": allocation.secret_reference_id,
                "cpu_limit": str(get_settings().agent_workspace_runtime_cpus),
                "memory_limit": get_settings().agent_workspace_runtime_memory,
                **response_environment_spec,
            },
            hard_expires_at=now + timedelta(days=3650),
            observed_state="CREATING",
        )
        db.add(resource)
        db.flush()
    generation = db.scalar(
        select(AgentWorkspaceRuntimeGeneration)
        .where(AgentWorkspaceRuntimeGeneration.managed_runtime_id == resource.id)
        .with_for_update()
    )
    if generation is None:
        generation = AgentWorkspaceRuntimeGeneration(
            runtime_session_id=runtime.id,
            generation=resource.generation,
            managed_runtime_id=resource.id,
            runtime_image_digest=runtime.runtime_image_digest,
            state="PROVISIONING",
            fence_token=uid(),
            started_at=datetime.now(UTC),
        )
        db.add(generation)
        db.flush()

    # Runtime Provider delivery is indeterminate at the transport boundary.
    # Commit the fenced physical intent first, so a worker rollback after a
    # temporary provider outage cannot discard it and allocate N+1 on retry.
    # This mirrors FlowRun Runtime provisioning's independent durable ledger.
    db.commit()
    secret = resolve_agent_workspace_runtime_secret(db, allocation.id)

    def roll_back_image(exc: DomainError) -> bool:
        if (
            previous_image is None
            or resource.image_reference == previous_image
            or not (400 <= exc.status < 500 and exc.status != 429)
        ):
            return False
        db.refresh(runtime, with_for_update=True)
        db.refresh(resource, with_for_update=True)
        db.refresh(generation, with_for_update=True)
        if (
            runtime.active_generation != previous_generation_no
            or runtime.status == "ACTIVE"
            or runtime.runtime_image_digest != resource.image_reference
            or resource.desired_state != "RUNNING"
            or generation.managed_runtime_id != resource.id
        ):
            return False
        resource.desired_state = "DELETED"
        resource.next_reconcile_at = datetime.now(UTC)
        generation.state = "FAILED"
        generation.failure_code = exc.code
        generation.failure_summary = "Candidate Runtime failed verification"
        generation.row_version += 1
        runtime.status = "RECONNECTING"
        runtime.runtime_image_digest = previous_image
        runtime.failure_code = _IMAGE_ROLLBACK
        runtime.failure_summary = "Restoring the previous Runtime image after verification failed"
        runtime.row_version += 1
        db.commit()
        return True

    try:
        observation = DockerSandboxProvider(get_settings()).ensure_running(
            resource, runtime_secret_key=secret
        )
    except DomainError as exc:
        if roll_back_image(exc):
            raise
        if exc.code == "SANDBOX_BACKEND_UNAVAILABLE":
            # A transport failure after Docker accepted create is reconciled
            # through the same deterministic resource name/generation rather
            # than allocating another first generation.
            resource.desired_state = "RUNNING"
            resource.observed_state = "ERROR"
            resource.last_error_code = exc.code
            resource.last_error_detail = exc.message
            resource.cleanup_attempts += 1
            resource.next_reconcile_at = datetime.now(UTC) + timedelta(
                seconds=min(2 ** min(resource.cleanup_attempts, 10), 3600)
            )
            runtime.status = "STARTING"
            runtime.failure_code = exc.code
            runtime.failure_summary = (
                "Runtime Provider is temporarily unavailable; provisioning will retry"
            )
            runtime.row_version += 1
            db.commit()
            raise
        resource.desired_state = "DELETED"
        resource.next_reconcile_at = datetime.now(UTC)
        generation.state = "FAILED"
        generation.failure_code = exc.code
        generation.failure_summary = "Runtime provisioning failed; inspect protected logs"
        generation.stopped_at = datetime.now(UTC)
        generation.row_version += 1
        runtime.status = "DEGRADED"
        runtime.failure_code = exc.code
        runtime.failure_summary = "Runtime provisioning failed; inspect protected logs"
        runtime.row_version += 1
        db.commit()
        raise
    resource.backend_resource_id = observation.resource_identifier
    resource.observed_state = observation.state
    resource.last_activity_at = datetime.now(UTC)
    resource.idle_expires_at = None
    resource.last_error_code = None
    resource.last_error_detail = None
    families = child_recovery.collect(db, runtime.id)
    if families and (
        runtime.active_generation != resource.generation or runtime.status != "ACTIVE"
    ):
        source_generation = runtime.active_generation
        runtime.status = "RECONNECTING"
        takeover = db.scalar(
            select(AgentWorkspaceRuntimeGeneration)
            .where(
                AgentWorkspaceRuntimeGeneration.runtime_session_id == runtime.id,
                AgentWorkspaceRuntimeGeneration.failure_code == "CHILD_RECOVERY_LEASE_TAKEOVER",
            )
            .order_by(AgentWorkspaceRuntimeGeneration.generation.desc())
            .limit(1)
        )
        not_before = (
            takeover.stopped_at + timedelta(seconds=45)
            if takeover is not None and takeover.stopped_at is not None
            else None
        )
        db.commit()
        while not_before is not None and datetime.now(UTC) < not_before:
            time.sleep(min(1.0, max((not_before - datetime.now(UTC)).total_seconds(), 0.0)))
        try:
            child_recovery.probe(families, resource.backend_resource_name, expected_children)
            db.refresh(runtime, with_for_update=True)
            db.refresh(resource)
            db.refresh(generation, with_for_update=True)
            db.refresh(workspace)
            if (
                runtime.active_generation != source_generation
                or resource.desired_state != "RUNNING"
                or resource.image_reference != runtime.runtime_image_digest
                or generation.runtime_image_digest != runtime.runtime_image_digest
                or generation.managed_runtime_id != resource.id
                or workspace.desired_state != "RUNNING"
                or child_recovery.collect(db, runtime.id) != families
            ):
                raise DomainError(
                    "AGENT_CHILD_RECOVERY_SET_CHANGED", "恢复范围变化，数据已保留", 503
                )
        except DomainError as exc:
            db.refresh(runtime)
            if runtime.active_generation == source_generation:
                if roll_back_image(exc):
                    raise
                runtime.status = "DEGRADED"
                runtime.failure_code = exc.code
                runtime.failure_summary = (
                    "Native parent/child recovery failed; original state retained"
                )
                generation.failure_code = exc.code
                generation.failure_summary = runtime.failure_summary
                db.commit()
            raise
    generation.state = "READY"
    generation.ready_at = datetime.now(UTC)
    generation.failure_code = None
    generation.failure_summary = None
    generation.stopped_at = None
    generation.row_version += 1
    runtime.active_generation = resource.generation
    runtime.status = "ACTIVE"
    runtime.failure_code = None
    runtime.failure_summary = None
    runtime.row_version += 1
    db.flush()


def request_agent_workspace_runtime_replacement(
    db: Session,
    *,
    workspace_id: str,
    runtime_session_id: str,
    expected_generation: int,
    expected_session_row_version: int,
) -> dict[str, object]:
    """Fence and recover one Agent Workspace Runtime through its native lifecycle.

    This is a deliberate administrator request, not a Docker-level restart.  It
    retains the externally persisted workspace and OpenHands Conversation state,
    makes the old generation non-routable, and delegates creation of the next
    generation to the existing provision task.
    """

    runtime = db.scalar(
        select(AgentWorkspaceRuntime)
        .where(
            AgentWorkspaceRuntime.id == runtime_session_id,
            AgentWorkspaceRuntime.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if runtime is None:
        raise DomainError(
            "ADMIN_RUNTIME_NOT_FOUND", "The selected Agent Workspace Runtime was not found", 404
        )
    if (
        runtime.active_generation != expected_generation
        or runtime.row_version != expected_session_row_version
    ):
        raise DomainError(
            "ADMIN_RUNTIME_VERSION_CONFLICT",
            "The Agent Workspace Runtime changed; refresh its observation before retrying",
            409,
            {
                "active_generation": runtime.active_generation,
                "row_version": runtime.row_version,
            },
        )
    if runtime.status not in {"ACTIVE", "DEGRADED", "MAINTENANCE"}:
        raise DomainError(
            "RUNTIME_REPLACEMENT_NOT_ALLOWED",
            "The Agent Workspace Runtime does not allow replacement",
            409,
            {"runtime_session_id": runtime.id, "status": runtime.status},
        )
    if runtime.active_generation is None:
        raise DomainError(
            "RUNTIME_REPLACEMENT_NOT_ALLOWED",
            "The Agent Workspace Runtime has no active generation to replace",
            409,
            {"runtime_session_id": runtime.id},
        )
    generation = db.scalar(
        select(AgentWorkspaceRuntimeGeneration)
        .where(
            AgentWorkspaceRuntimeGeneration.runtime_session_id == runtime.id,
            AgentWorkspaceRuntimeGeneration.generation == runtime.active_generation,
        )
        .with_for_update()
    )
    if generation is None or generation.managed_runtime_id is None:
        raise DomainError(
            "RUNTIME_REPLACEMENT_TARGET_MISSING",
            "The active Agent Workspace Runtime generation has no managed resource",
            409,
            {"runtime_session_id": runtime.id, "generation": runtime.active_generation},
        )
    mark_agent_workspace_runtime_lost(
        db,
        workspace_id,
        generation.managed_runtime_id,
        failure_code="ADMIN_RUNTIME_REPLACEMENT_REQUESTED",
        failure_summary="An administrator submitted a controlled Runtime replacement",
    )
    return {
        "runtime_session_id": runtime.id,
        "runtime_kind": "AGENT_WORKSPACE",
        "owner_id": workspace_id,
        "status": "RECONNECTING",
        "expected_generation": expected_generation,
    }


def mark_agent_workspace_runtime_lost(
    db: Session,
    workspace_id: str,
    sandbox_id: str,
    *,
    failure_code: str = "SANDBOX_RUNTIME_LOST",
    failure_summary: str = "The Agent Runtime is being replaced",
) -> None:
    runtime = db.scalar(
        select(AgentWorkspaceRuntime)
        .join(
            AgentWorkspaceRuntimeGeneration,
            AgentWorkspaceRuntimeGeneration.runtime_session_id == AgentWorkspaceRuntime.id,
        )
        .where(
            AgentWorkspaceRuntime.workspace_id == workspace_id,
            AgentWorkspaceRuntimeGeneration.managed_runtime_id == sandbox_id,
        )
        .with_for_update()
    )
    if runtime is None:
        return
    runtime.status = "RECONNECTING"
    runtime.failure_code = failure_code[:100]
    runtime.failure_summary = failure_summary[:2000]
    runtime.row_version += 1
    resource = db.get(ManagedSandbox, sandbox_id)
    if resource is not None:
        # The replacement worker must read the source native identities before
        # draining it. The generic reconciler never deletes a STOPPED intent.
        resource.desired_state = "STOPPED" if failure_code in _REQUESTED_REPLACEMENTS else "DELETED"
        resource.next_reconcile_at = datetime.now(UTC)
    task = enqueue(
        db,
        task_type="PROVISION_AGENT_WORKSPACE_RUNTIME",
        aggregate_type="AGENT_WORKSPACE",
        aggregate_id=workspace_id,
        idempotency_key=f"recover-agent-workspace-runtime:{workspace_id}:{sandbox_id}",
    )
    task.max_attempts = max(task.max_attempts, 20)


__all__ = (
    "agent_workspace_owner_is_active",
    "agent_workspace_record_path",
    "ensure_default_agent_workspace",
    "mark_agent_workspace_runtime_lost",
    "process_agent_workspace_runtime",
    "request_agent_workspace_runtime_replacement",
    "recover_default_agent_workspace_runtime_task",
    "resolve_agent_workspace_runtime_secret",
    "runtime_allocation_for_agent_workspace",
)

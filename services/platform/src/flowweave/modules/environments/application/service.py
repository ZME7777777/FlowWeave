from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import func, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from flowweave.modules.environments.infrastructure import docker
from flowweave.modules.sandboxes import public as sandboxes
from flowweave.modules.tasks.public import Lease, enqueue, lease_is_current
from flowweave.runtime.base import (
    FLOWWEAVE_LLM_TIMEOUT_POLICY,
    RuntimeLLMTimeoutPolicy,
)
from flowweave.runtime.child_contract import (
    V3_ARCHIVE_SHA256,
    V3_PACKAGE_VERSION,
    V3_SOURCE_COMMIT,
    require_child_capability_manifest,
)
from flowweave.runtime.child_governance_contract import (
    GOVERNED_CHILD_SOURCES,
    V5_COMPATIBLE_SOURCE_ARCHIVES,
    require_governed_child_capability_manifest,
)
from flowweave.runtime.protocol_profiles import (
    DEFAULT_FLOW_RUN_PROTOCOL_PROFILE,
    FlowRunProtocolProfile,
    require_flow_run_protocol_profile,
)
from flowweave.shared.application.transactions import finish
from flowweave.shared.domain.openhands import OpenHandsServerIdentity
from flowweave.shared.domain.runtime_capabilities import (
    normalize_runtime_capabilities,
    openhands_install_capabilities,
    runtime_capability_profile,
)
from flowweave.shared.errors import DomainError, conflict, not_found
from flowweave.shared.models import (
    BackgroundTask,
    CapabilityValidation,
    EnvironmentSetupSession,
    EnvironmentVersion,
    FlowRun,
    MCPOAuthSecretReference,
    RunSnapshot,
    TaskState,
    TerminalEnvironment,
)
from flowweave.shared.schemas import TerminalEnvironmentWrite
from flowweave.shared.settings import get_settings


def _time(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _version_dict(
    item: EnvironmentVersion,
    *,
    run_reference_count: int = 0,
    flow_run_reference_count: int = 0,
    flow_reference_count: int = 0,
    snapshot_reference_count: int = 0,
) -> dict[str, Any]:
    return {
        "id": item.id,
        "environment_id": item.environment_id,
        "version_no": item.version_no,
        "parent_version_id": item.parent_version_id,
        "description": item.description,
        "state": item.state,
        "base_image_reference": item.base_image_reference,
        "base_image_digest": item.base_image_digest,
        "image_reference": item.image_reference,
        "image_digest": item.image_digest,
        "runtime_protocol_profile": item.runtime_protocol_profile,
        "runtime_capabilities": list(item.runtime_capabilities or []),
        "manifest": item.manifest_json or {},
        "error_detail": item.error_detail,
        "run_reference_count": run_reference_count,
        "flow_run_reference_count": flow_run_reference_count,
        "flow_reference_count": flow_reference_count,
        "snapshot_reference_count": snapshot_reference_count,
        "reference_count": (run_reference_count + flow_reference_count + snapshot_reference_count),
        "created_at": _time(item.created_at),
    }


def _session_dict(item: EnvironmentSetupSession) -> dict[str, Any]:
    return {
        "id": item.id,
        "environment_id": item.environment_id,
        "base_version_id": item.base_version_id,
        "state": item.state,
        "base_image_reference": item.base_image_reference,
        "base_image_digest": item.base_image_digest,
        "expires_at": _time(item.expires_at),
        "error_detail": item.error_detail,
        "created_at": _time(item.created_at),
        "updated_at": _time(item.updated_at),
    }


_CLEANUP_MAX_ATTEMPTS = 20


def validate_runtime_manifest(
    manifest: object,
    *,
    environment_version_id: str | None = None,
    expected_runtime_capabilities: tuple[str, ...] | None = None,
    runtime_protocol_profile: str | None = None,
) -> None:
    """Validate an Environment Version against its own frozen evidence.

    A Runtime manifest records the Agent Server provenance used to build that
    immutable image. It must not be compared with the control plane's current
    OpenHands baseline: upgrading that baseline would otherwise invalidate
    existing FlowRuns, nodes and Conversations. Runtime startup separately
    probes the Server against this manifest's own identity and contract.
    """

    document = cast(dict[str, object], manifest) if isinstance(manifest, dict) else {}
    provenance = document.get("runtime_provenance")
    provenance = cast(dict[str, object], provenance) if isinstance(provenance, dict) else {}
    packages = provenance.get("package_versions")
    actual_packages = cast(dict[str, object], packages) if isinstance(packages, dict) else {}
    actual_commit = provenance.get("source_commit")
    actual_ref = provenance.get("source_ref")
    build = document.get("build")
    build = cast(dict[str, object], build) if isinstance(build, dict) else {}
    validation = document.get("validation")
    validation = cast(dict[str, object], validation) if isinstance(validation, dict) else {}
    contract_check = validation.get("contract_check")
    contract_check = (
        cast(dict[str, object], contract_check) if isinstance(contract_check, dict) else {}
    )
    tool_probe = validation.get("tool_workspace_probe")
    tool_probe = cast(dict[str, object], tool_probe) if isinstance(tool_probe, dict) else {}
    security_scan = validation.get("security_scan")
    security_scan = (
        cast(dict[str, object], security_scan) if isinstance(security_scan, dict) else {}
    )
    common_contract_valid = (
        build.get("builder") == "openhands.agent_server.docker.build"
        and build.get("target") in {"source-minimal", "source"}
        and build.get("platform") in {"linux/amd64", "linux/arm64"}
        and bool(build.get("user_base_image_reference"))
        and bool(build.get("user_base_image_digest"))
        and build.get("runtime_image_digest") == document.get("image_id")
        and contract_check.get("status") == "PASSED"
        and tool_probe.get("status") == "PASSED"
        and bool(security_scan.get("status"))
    )
    expected_package_names = {
        "openhands-agent-server",
        "openhands-sdk",
        "openhands-tools",
        "openhands-workspace",
    }
    provenance_valid = not actual_packages or set(actual_packages).issubset(expected_package_names)
    if not common_contract_valid or not provenance_valid:
        raise DomainError(
            "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
            "The terminal environment is missing immutable Runtime build evidence",
            409,
            {
                "environment_version_id": environment_version_id,
                "actual_package_versions": actual_packages,
                "actual_source_commit": actual_commit,
                "actual_source_ref": actual_ref,
                "actual_source_archive_digest": provenance.get("source_archive_digest"),
                "build": build,
                "validation": validation,
            },
        )
    if runtime_protocol_profile is not None:
        profile = require_flow_run_protocol_profile(runtime_protocol_profile)
        if profile in {
            FlowRunProtocolProfile.OH_FW_V2,
            FlowRunProtocolProfile.OH_FW_V3,
            FlowRunProtocolProfile.OH_FW_V4,
            FlowRunProtocolProfile.OH_FW_V5,
        }:
            execution_policy = document.get("execution_policy")
            execution_policy = (
                cast(dict[str, object], execution_policy)
                if isinstance(execution_policy, dict)
                else {}
            )
            try:
                timeout_policy = RuntimeLLMTimeoutPolicy.from_manifest_document(
                    execution_policy.get("llm_timeouts")
                )
            except ValueError as exc:
                raise DomainError(
                    "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
                    "The V2 Runtime manifest is missing its immutable LLM timeout policy",
                    409,
                    {"environment_version_id": environment_version_id},
                ) from exc
            if timeout_policy != FLOWWEAVE_LLM_TIMEOUT_POLICY:
                raise DomainError(
                    "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
                    "The V2 Runtime manifest LLM timeout policy differs from FlowWeave",
                    409,
                    {"environment_version_id": environment_version_id},
                )
    if runtime_protocol_profile == FlowRunProtocolProfile.OH_FW_V3:
        require_child_capability_manifest(document.get("child_conversations"))
        if (
            actual_commit != V3_SOURCE_COMMIT
            or provenance.get("source_archive_digest") != V3_ARCHIVE_SHA256
            or actual_packages != {name: V3_PACKAGE_VERSION for name in expected_package_names}
        ):
            raise DomainError(
                "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
                "The V3 Runtime image does not contain the frozen child extension",
                409,
                {"environment_version_id": environment_version_id},
            )
    if runtime_protocol_profile in {
        FlowRunProtocolProfile.OH_FW_V4,
        FlowRunProtocolProfile.OH_FW_V5,
    }:
        source, archive, package = GOVERNED_CHILD_SOURCES[runtime_protocol_profile]
        require_governed_child_capability_manifest(
            document.get("child_conversations"), runtime_protocol_profile
        )
        sources = (
            V5_COMPATIBLE_SOURCE_ARCHIVES
            if runtime_protocol_profile == FlowRunProtocolProfile.OH_FW_V5
            else {source: archive}
        )
        if (
            not isinstance(actual_commit, str)
            or actual_commit not in sources
            or actual_ref != actual_commit
            or provenance.get("source_archive_digest") != sources[actual_commit]
            or actual_packages != {name: package for name in expected_package_names}
        ):
            raise DomainError(
                "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
                "The V4 Runtime image does not contain the frozen child governance extension",
                409,
                {"environment_version_id": environment_version_id},
            )
    raw_install_capabilities = build.get("install_capabilities")
    if raw_install_capabilities is not None:
        try:
            parsed_capabilities = (
                ()
                if raw_install_capabilities == ""
                else tuple(str(raw_install_capabilities).split(","))
            )
            capabilities = normalize_runtime_capabilities(parsed_capabilities)
        except ValueError as exc:
            raise DomainError(
                "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
                "The terminal environment has an invalid Runtime capability build spec",
                409,
                {"environment_version_id": environment_version_id},
            ) from exc
        expected_target = "source-minimal" if not capabilities else "source"
        if (
            raw_install_capabilities != openhands_install_capabilities(capabilities)
            or build.get("capability_profile") != runtime_capability_profile(capabilities)
            or build.get("target") != expected_target
        ):
            raise DomainError(
                "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
                "The terminal environment has an invalid Runtime capability build spec",
                409,
                {"environment_version_id": environment_version_id},
            )
        if (
            expected_runtime_capabilities is not None
            and capabilities != normalize_runtime_capabilities(expected_runtime_capabilities)
        ):
            raise DomainError(
                "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
                "The Runtime image capability build spec differs from its frozen version",
                409,
                {"environment_version_id": environment_version_id},
            )


def runtime_server_identity(
    manifest: object,
    *,
    environment_version_id: str | None = None,
    runtime_protocol_profile: str | None = None,
) -> OpenHandsServerIdentity:
    """Return the Agent Server identity frozen by one Environment Version."""

    validate_runtime_manifest(
        manifest,
        environment_version_id=environment_version_id,
        runtime_protocol_profile=runtime_protocol_profile,
    )
    document = cast(dict[str, object], manifest)
    provenance = cast(dict[str, object], document["runtime_provenance"])
    packages = cast(dict[str, object], provenance.get("package_versions") or {})
    package_version = str(packages.get("openhands-agent-server") or "")
    return OpenHandsServerIdentity(
        package_version=package_version,
        source_commit=str(provenance.get("source_commit") or ""),
        source_ref=str(provenance.get("source_ref") or ""),
    )


def _control_engine(db: Session) -> Engine:
    bind = db.get_bind()
    return bind.engine if isinstance(bind, Connection) else bind


def _session_lock(connection: Connection, key: str) -> int:
    lock_id = connection.scalar(select(func.hashtextextended(key, 0)))
    if lock_id is None:
        raise RuntimeError("Could not derive the environment control lock")
    connection.scalar(select(func.pg_advisory_lock(lock_id)))
    connection.commit()
    return int(lock_id)


def _session_unlock(connection: Connection, lock_id: int) -> None:
    if connection.in_transaction():
        connection.rollback()
    connection.scalar(select(func.pg_advisory_unlock(lock_id)))
    connection.commit()


def _enqueue_setup_cleanup(
    db: Session, item: EnvironmentSetupSession, *, delete_session: bool = False
) -> None:
    if not item.container_id:
        return
    if item.sandbox_id:
        sandboxes.request_delete(db, item.sandbox_id)
    task = enqueue(
        db,
        task_type="CLEANUP_SETUP_CONTAINER",
        aggregate_type="SETUP_SESSION",
        aggregate_id=item.id,
        idempotency_key=f"cleanup-setup-container:{item.id}:{item.container_id}",
        payload={
            "container_id": item.container_id,
            "sandbox_id": item.sandbox_id,
            "delete_session": delete_session,
        },
    )
    if delete_session:
        task.payload_json = {**(task.payload_json or {}), "delete_session": True}
    task.max_attempts = max(task.max_attempts, _CLEANUP_MAX_ATTEMPTS)


def _enqueue_image_cleanup(
    db: Session,
    *,
    environment_id: str,
    version_id: str,
    version_no: int,
    image_reference: str,
    image_digest: str,
) -> None:
    if not image_reference or not image_digest:
        return
    task = enqueue(
        db,
        task_type="CLEANUP_ENVIRONMENT_IMAGE",
        aggregate_type="ENVIRONMENT_VERSION",
        aggregate_id=version_id,
        idempotency_key=f"cleanup-environment-image:{version_id}",
        payload={
            "environment_id": environment_id,
            "version_id": version_id,
            "version_no": version_no,
            "image_reference": image_reference,
            "image_digest": image_digest,
        },
    )
    task.max_attempts = max(task.max_attempts, _CLEANUP_MAX_ATTEMPTS)


def _enqueue_credential_cleanup(db: Session, environment_id: str) -> None:
    task = enqueue(
        db,
        task_type="CLEANUP_ENVIRONMENT_CREDENTIALS",
        aggregate_type="ENVIRONMENT",
        aggregate_id=environment_id,
        idempotency_key=f"cleanup-environment-credentials:{environment_id}",
        payload={"environment_id": environment_id},
    )
    task.max_attempts = max(task.max_attempts, _CLEANUP_MAX_ATTEMPTS)


def _expire_setup_sessions(db: Session, environment_id: str | None = None) -> int:
    query = select(EnvironmentSetupSession).where(
        EnvironmentSetupSession.state.in_(["STARTING", "RUNNING"]),
        EnvironmentSetupSession.expires_at <= datetime.now(UTC),
    )
    if environment_id is not None:
        query = query.where(EnvironmentSetupSession.environment_id == environment_id)
    expired = list(db.scalars(query.with_for_update()))
    for item in expired:
        item.state = "EXPIRED"
        item.updated_at = datetime.now(UTC)
        _enqueue_setup_cleanup(db, item)
    return len(expired)


def expire_setup_sessions(db: Session, *, commit: bool = True) -> int:
    """Actively reclaim expired setup containers from a worker maintenance pass."""

    expired = _expire_setup_sessions(db)
    if commit:
        finish(db)
    else:
        db.flush()
    return expired


def recover_environment_cleanup_tasks(db: Session, *, commit: bool = True) -> int:
    """Requeue terminal resource cleanups that exhausted normal delivery retries."""

    recovered = 0
    terminal_sessions = list(
        db.scalars(
            select(EnvironmentSetupSession).where(
                EnvironmentSetupSession.container_id != "",
                EnvironmentSetupSession.state.in_(["PUBLISHED", "CANCELLED", "EXPIRED"]),
            )
        )
    )
    for item in terminal_sessions:
        key = f"cleanup-setup-container:{item.id}:{item.container_id}"
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.idempotency_key == key))
        if task is None:
            _enqueue_setup_cleanup(db, item)
            recovered += 1
        elif task.state == TaskState.DEAD or (
            task.state == TaskState.SUCCEEDED
            and str((task.payload_json or {}).get("container_id") or "") == item.container_id
            and (
                item.sandbox_id is None
                or str((task.payload_json or {}).get("sandbox_id") or "") == item.sandbox_id
            )
        ):
            postcondition_missing = task.state == TaskState.SUCCEEDED
            task.state = TaskState.RETRY
            task.available_at = datetime.now(UTC)
            task.lease_owner = None
            task.lease_until = None
            task.last_error = (
                "RESOURCE_CLEANUP_POSTCONDITION_MISSING"
                if postcondition_missing
                else "RESOURCE_CLEANUP_RECOVERY"
            )
            task.max_attempts = max(task.max_attempts, _CLEANUP_MAX_ATTEMPTS)
            recovered += 1
    dead_image_tasks = list(
        db.scalars(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "CLEANUP_ENVIRONMENT_IMAGE",
                BackgroundTask.state == TaskState.DEAD,
            )
        )
    )
    for task in dead_image_tasks:
        if any(
            code in (task.last_error or "")
            for code in (
                "ENVIRONMENT_IMAGE_OWNERSHIP_MISMATCH",
                "ENVIRONMENT_IMAGE_TAG_CONFLICT",
            )
        ):
            continue
        task.state = TaskState.RETRY
        task.available_at = datetime.now(UTC)
        task.lease_owner = None
        task.lease_until = None
        task.last_error = "RESOURCE_CLEANUP_RECOVERY"
        task.max_attempts = max(task.max_attempts, _CLEANUP_MAX_ATTEMPTS)
        recovered += 1
    dead_credential_tasks = list(
        db.scalars(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "CLEANUP_ENVIRONMENT_CREDENTIALS",
                BackgroundTask.state == TaskState.DEAD,
            )
        )
    )
    for task in dead_credential_tasks:
        if "SANDBOX_RESOURCE_CONFLICT" not in (task.last_error or ""):
            task.state = TaskState.RETRY
            task.available_at = datetime.now(UTC)
            task.lease_owner = None
            task.lease_until = None
            task.last_error = "RESOURCE_CLEANUP_RECOVERY"
            task.max_attempts = max(task.max_attempts, _CLEANUP_MAX_ATTEMPTS)
            recovered += 1
    if commit:
        finish(db)
    else:
        db.flush()
    return recovered


def process_cleanup_setup_container(
    db: Session, session_id: str, payload: dict[str, Any], lease: Lease, *, commit: bool = True
) -> None:
    item = get_setup_session(db, session_id)
    expected_container_id = str(payload.get("container_id") or "")
    if not expected_container_id or item.container_id != expected_container_id:
        return
    expected_sandbox_id = str(payload.get("sandbox_id") or "")
    current_sandbox_id = item.sandbox_id
    if expected_sandbox_id and current_sandbox_id not in {None, expected_sandbox_id}:
        return
    db.rollback()
    if expected_sandbox_id and current_sandbox_id == expected_sandbox_id:
        try:
            sandboxes.delete_sandbox_now(db, expected_sandbox_id)
        except DomainError as exc:
            # The Runtime Provider reconciler may confirm external deletion
            # and remove the ledger row between cleanup enqueue and delivery.
            # The setup task still owns clearing both application locators.
            if exc.code != "RESOURCE_NOT_FOUND":
                raise
    else:
        if not expected_sandbox_id:
            # Compatibility for setup sessions created before the sandbox ledger.
            docker.remove_legacy_setup_container(
                expected_container_id, environment_id=item.environment_id
            )
    if not lease_is_current(db, lease):
        raise RuntimeError("task lease was lost during setup container cleanup")
    current = db.scalar(
        select(EnvironmentSetupSession)
        .where(EnvironmentSetupSession.id == session_id)
        .with_for_update()
    )
    if (
        current is not None
        and current.container_id == expected_container_id
        and current.sandbox_id in {None, expected_sandbox_id or None}
    ):
        if bool(payload.get("delete_session")) and current.state == "CANCELLED":
            db.delete(current)
        else:
            current.sandbox_id = None
            current.container_id = ""
            current.error_detail = None
    db.commit() if commit else db.flush()


def process_cleanup_environment_image(
    db: Session, payload: dict[str, Any], lease: Lease, *, commit: bool = True
) -> None:
    reference = str(payload.get("image_reference") or "")
    digest = str(payload.get("image_digest") or "")
    environment_id = str(payload.get("environment_id") or "") or None
    version_id = str(payload.get("version_id") or "") or None
    raw_version_no = payload.get("version_no")
    version_no = int(raw_version_no) if raw_version_no is not None else None
    if not reference or not digest:
        return
    if environment_id and version_id:
        # Use the same parent-row lock as reference creation and deletion. The
        # task payload is only intent; current database references remain the
        # authority immediately before destructive Docker I/O.
        db.scalar(
            select(TerminalEnvironment.id)
            .where(TerminalEnvironment.id == environment_id)
            .with_for_update()
        )
        current_version = db.get(EnvironmentVersion, version_id)
        run_reference = db.scalar(
            select(FlowRun.id).where(FlowRun.environment_version_id == version_id).limit(1)
        )
        setup_reference = db.scalar(
            select(EnvironmentSetupSession.id)
            .where(
                (EnvironmentSetupSession.base_version_id == version_id)
                | (EnvironmentSetupSession.published_version_id == version_id),
                (EnvironmentSetupSession.state.in_(["STARTING", "RUNNING"]))
                | (EnvironmentSetupSession.container_id != ""),
            )
            .limit(1)
        )
        sandbox_reference = sandboxes.image_has_live_sandbox(db, reference=reference, digest=digest)
        if (
            (
                current_version is not None
                and (current_version.state == "READY" or bool(current_version.image_reference))
            )
            or run_reference is not None
            or setup_reference is not None
            or sandbox_reference
        ):
            raise DomainError(
                "ENVIRONMENT_IMAGE_STILL_REFERENCED",
                "The environment image is still referenced by durable state",
                409,
                {"environment_id": environment_id, "version_id": version_id},
            )
    db.rollback()
    docker.remove_image(
        reference,
        expected_digest=digest,
        environment_id=environment_id,
        version_id=version_id,
        version_no=version_no,
    )
    if not lease_is_current(db, lease):
        raise RuntimeError("task lease was lost during environment image cleanup")
    if commit:
        db.commit()
    else:
        db.flush()


def process_cleanup_environment_credentials(
    db: Session, environment_id: str, lease: Lease, *, commit: bool = True
) -> None:
    item = db.scalar(
        select(TerminalEnvironment)
        .where(TerminalEnvironment.id == environment_id)
        .with_for_update()
    )
    if item is not None:
        raise DomainError(
            "ENVIRONMENT_CREDENTIAL_CLEANUP_STALE",
            "Credential cleanup requires the environment row to be physically deleted",
            409,
            {"environment_id": environment_id},
        )
    if sandboxes.environment_has_live_sandbox(db, environment_id=environment_id):
        raise DomainError(
            "ENVIRONMENT_CREDENTIALS_STILL_REFERENCED",
            "The environment credential volume is still mounted by a sandbox",
            409,
            {"environment_id": environment_id},
        )
    db.rollback()
    sandboxes.delete_environment_credentials(environment_id)
    if not lease_is_current(db, lease):
        raise RuntimeError("task lease was lost during environment credential cleanup")
    db.commit() if commit else db.flush()


def environment_dict(db: Session, item: TerminalEnvironment) -> dict[str, Any]:
    versions = list(
        db.scalars(
            select(EnvironmentVersion)
            .where(EnvironmentVersion.environment_id == item.id)
            .order_by(EnvironmentVersion.version_no.desc())
        )
    )
    sessions = list(
        db.scalars(
            select(EnvironmentSetupSession)
            .where(
                EnvironmentSetupSession.environment_id == item.id,
                EnvironmentSetupSession.state.in_(["STARTING", "RUNNING", "PUBLISHING"]),
            )
            .order_by(EnvironmentSetupSession.created_at.desc())
        )
    )
    version_ids = [version.id for version in versions]
    run_references: dict[str, int] = {}
    flow_run_references: dict[str, int] = {}
    snapshot_references: dict[str, int] = {}
    if version_ids:
        for version_id, record_count, root_count in db.execute(
            select(
                FlowRun.environment_version_id,
                func.count(FlowRun.id),
                func.count(FlowRun.id).filter(FlowRun.parent_flow_run_id.is_(None)),
            )
            .where(FlowRun.environment_version_id.in_(version_ids))
            .group_by(FlowRun.environment_version_id)
        ):
            if version_id is not None:
                run_references[version_id] = int(record_count)
                flow_run_references[version_id] = int(root_count)
        snapshot_references = {
            version_id: int(count)
            for version_id, count in db.execute(
                select(RunSnapshot.environment_version_id, func.count(RunSnapshot.id))
                .where(RunSnapshot.environment_version_id.in_(version_ids))
                .group_by(RunSnapshot.environment_version_id)
            )
            if version_id is not None
        }
    return {
        "id": item.id,
        "name": item.name,
        "description": item.description,
        "row_version": item.row_version,
        "versions": [
            _version_dict(
                version,
                run_reference_count=run_references.get(version.id, 0),
                flow_run_reference_count=flow_run_references.get(version.id, 0),
                flow_reference_count=0,
                snapshot_reference_count=snapshot_references.get(version.id, 0),
            )
            for version in versions
        ],
        "active_sessions": [_session_dict(session) for session in sessions],
        "created_at": _time(item.created_at),
        "updated_at": _time(item.updated_at),
    }


def list_environments(db: Session) -> list[dict[str, Any]]:
    if _expire_setup_sessions(db):
        finish(db)
    return [
        environment_dict(db, item)
        for item in db.scalars(
            select(TerminalEnvironment).order_by(TerminalEnvironment.updated_at.desc())
        )
    ]


def _environment(db: Session, environment_id: str) -> TerminalEnvironment:
    item = db.get(TerminalEnvironment, environment_id)
    if item is None:
        raise not_found("terminal_environment", environment_id)
    return item


def lock_referenceable_version(db: Session, version_id: str) -> EnvironmentVersion | None:
    """Lock and return a READY version whose parent environment is active.

    Reference creation and environment deletion deliberately acquire the parent
    environment row first. This common lock order closes the check/use race in
    which a node or run could bind a version while its environment was being
    soft-deleted.
    """

    environment_id = db.scalar(
        select(EnvironmentVersion.environment_id).where(EnvironmentVersion.id == version_id)
    )
    if environment_id is None:
        return None
    parent = db.scalar(
        select(TerminalEnvironment)
        .where(TerminalEnvironment.id == environment_id)
        .with_for_update()
    )
    if parent is None:
        return None
    version = db.scalar(
        select(EnvironmentVersion).where(EnvironmentVersion.id == version_id).with_for_update()
    )
    if version is None or version.state != "READY" or not version.image_digest:
        return None
    require_flow_run_protocol_profile(version.runtime_protocol_profile)
    return version


def read_referenced_version(
    db: Session,
    *,
    flow_run_id: str,
    version_id: str,
    image_digest: str,
    protocol_profile: str,
) -> EnvironmentVersion | None:
    """Read an existing immutable reference without acquiring a creation lock.

    FlowRun creation holds the parent/version locks when adding this durable
    reference. Environment deletion checks it under those same locks. Native
    observation adds no reference and must not serialize readers behind them.
    Runtime provisioning retains its own owner lock and generation CAS.
    """

    version = db.scalar(
        select(EnvironmentVersion)
        .join(TerminalEnvironment, TerminalEnvironment.id == EnvironmentVersion.environment_id)
        .join(FlowRun, FlowRun.environment_version_id == EnvironmentVersion.id)
        .where(
            FlowRun.id == flow_run_id,
            EnvironmentVersion.id == version_id,
            EnvironmentVersion.state == "READY",
            EnvironmentVersion.image_digest == image_digest,
            EnvironmentVersion.runtime_protocol_profile == protocol_profile,
        )
    )
    if version is not None:
        require_flow_run_protocol_profile(version.runtime_protocol_profile)
    return version


def read_environment(db: Session, environment_id: str) -> dict[str, Any]:
    item = _environment(db, environment_id)
    if _expire_setup_sessions(db, environment_id):
        finish(db)
    return environment_dict(db, item)


def list_version_runs(
    db: Session, environment_id: str, version_id: str, *, page: int, page_size: int
) -> dict[str, Any]:
    _environment(db, environment_id)
    version = db.scalar(
        select(EnvironmentVersion).where(
            EnvironmentVersion.id == version_id,
            EnvironmentVersion.environment_id == environment_id,
        )
    )
    if version is None:
        raise not_found("environment_version", version_id)
    # Physical Runtime belongs to the top-level FlowRun. Execution records
    # share that container and must not appear as separate environment users.
    condition = (FlowRun.environment_version_id == version_id) & FlowRun.parent_flow_run_id.is_(
        None
    )
    total = db.scalar(select(func.count()).select_from(FlowRun).where(condition)) or 0
    runs = db.scalars(
        select(FlowRun)
        .where(condition)
        .order_by(FlowRun.started_at.desc(), FlowRun.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return {
        "items": [
            {
                "id": run.id,
                "name": run.name,
                "flow_definition_id": run.flow_definition_id,
                "run_no": run.run_no,
                "run_mode": run.run_mode,
                "parent_flow_run_id": run.parent_flow_run_id,
                "state": run.state,
                "started_at": _time(run.started_at),
                "finished_at": _time(run.finished_at),
            }
            for run in runs
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def save_environment(
    db: Session, payload: TerminalEnvironmentWrite, environment_id: str | None = None
) -> dict[str, Any]:
    if environment_id:
        item = _environment(db, environment_id)
        if payload.row_version != item.row_version:
            raise conflict(
                "terminal environment was modified",
                expected=payload.row_version,
                actual=item.row_version,
            )
        item.row_version += 1
    else:
        base_image, base_image_digest = docker.resolve_setup_image(
            get_settings().terminal_environment_setup_image
        )
        item = TerminalEnvironment(
            name=payload.name,
            description=payload.description,
            base_image=base_image,
            base_image_digest=base_image_digest,
        )
        db.add(item)
    item.name = payload.name
    item.description = payload.description
    item.updated_at = datetime.now(UTC)
    finish(db)
    return environment_dict(db, item)


def create_setup_session(
    db: Session, environment_id: str, base_version_id: str | None
) -> dict[str, Any]:
    # This command owns an independent, crash-recoverable state machine. End
    # the API read transaction before waiting on either the allocation lock or
    # Docker. No unrelated writes are allowed before this command is entered.
    db.rollback()
    engine = _control_engine(db)
    with engine.connect() as connection:
        lock_id = _session_lock(connection, f"ENVIRONMENT_SETUP:{environment_id}")
        try:
            capacity_lock_id = _session_lock(connection, "ENVIRONMENT_SETUP:CAPACITY")
            try:
                with Session(bind=connection, expire_on_commit=False) as control_db:
                    environment = control_db.scalar(
                        select(TerminalEnvironment)
                        .where(TerminalEnvironment.id == environment_id)
                        .with_for_update()
                    )
                    if environment is None:
                        raise not_found("terminal_environment", environment_id)
                    if _expire_setup_sessions(control_db):
                        control_db.flush()
                    active = control_db.scalar(
                        select(EnvironmentSetupSession).where(
                            EnvironmentSetupSession.environment_id == environment.id,
                            EnvironmentSetupSession.state.in_(
                                ["STARTING", "RUNNING", "PUBLISHING"]
                            ),
                        )
                    )
                    if active is not None:
                        raise DomainError(
                            "ENVIRONMENT_SETUP_ALREADY_RUNNING",
                            "This environment already has an active setup session",
                            409,
                            {"session_id": active.id},
                        )
                    active_count = int(
                        control_db.scalar(
                            select(func.count(EnvironmentSetupSession.id)).where(
                                EnvironmentSetupSession.state.in_(
                                    ["STARTING", "RUNNING", "PUBLISHING"]
                                )
                            )
                        )
                        or 0
                    )
                    max_active = get_settings().terminal_environment_max_active_sessions
                    if active_count >= max_active:
                        raise DomainError(
                            "ENVIRONMENT_SETUP_CAPACITY_EXCEEDED",
                            "The global setup session capacity is exhausted",
                            429,
                            {"active_sessions": active_count, "max_active_sessions": max_active},
                        )
                    if not environment.base_image_digest:
                        raise DomainError(
                            "ENVIRONMENT_BASE_IMAGE_UNRESOLVED",
                            "This historical Environment has no frozen setup image digest",
                            409,
                            {"environment_id": environment.id},
                        )
                    image = environment.base_image_digest
                    base_image_reference = environment.base_image
                    base_image_digest = environment.base_image_digest
                    base_version_no: int | None = None
                    if base_version_id:
                        version = control_db.get(EnvironmentVersion, base_version_id)
                        if (
                            version is None
                            or version.environment_id != environment.id
                            or version.state != "READY"
                        ):
                            raise DomainError(
                                "ENVIRONMENT_VERSION_INVALID",
                                "The selected base environment version is unavailable",
                                422,
                            )
                        image = version.image_digest or version.image_reference
                        base_image_reference = version.base_image_reference
                        base_image_digest = version.base_image_digest
                        base_version_no = version.version_no
                    item = EnvironmentSetupSession(
                        environment_id=environment.id,
                        base_version_id=base_version_id,
                        state="STARTING",
                        base_image_reference=base_image_reference,
                        base_image_digest=base_image_digest,
                        expires_at=datetime.now(UTC)
                        + timedelta(
                            seconds=get_settings().terminal_environment_session_ttl_seconds
                        ),
                    )
                    control_db.add(item)
                    control_db.commit()
                    session_id = item.id
                    expires_at = item.expires_at
            finally:
                _session_unlock(connection, capacity_lock_id)

            try:
                # create_setup_sandbox commits its ledger before Docker. The
                # connection holding our advisory lock is idle during this I/O.
                resource = sandboxes.create_setup_sandbox(
                    db,
                    owner_id=session_id,
                    environment_id=environment_id,
                    image=image,
                    base_image_reference=base_image_reference,
                    base_image_digest=base_image_digest,
                    base_version_id=base_version_id,
                    base_version_no=base_version_no,
                    hard_expires_at=expires_at,
                )
            except DomainError as exc:
                with Session(bind=connection) as control_db:
                    current = control_db.get(EnvironmentSetupSession, session_id)
                    if current is not None and current.state == "STARTING":
                        current.state = "FAILED"
                        current.error_detail = exc.message
                    control_db.commit()
                raise

            with Session(bind=connection, expire_on_commit=False) as control_db:
                current = control_db.scalar(
                    select(EnvironmentSetupSession)
                    .where(EnvironmentSetupSession.id == session_id)
                    .with_for_update()
                )
                if current is None or current.state != "STARTING":
                    sandboxes.request_delete_durable(db, resource.id)
                    raise DomainError(
                        "ENVIRONMENT_SETUP_STALE",
                        "The setup session changed while its sandbox was starting",
                        409,
                    )
                current.sandbox_id = resource.id
                current.container_id = resource.backend_resource_name
                current.state = "RUNNING"
                current.error_detail = None
                control_db.commit()
                result = _session_dict(current)
            return result
        finally:
            _session_unlock(connection, lock_id)


def get_setup_session(db: Session, session_id: str) -> EnvironmentSetupSession:
    item = db.get(EnvironmentSetupSession, session_id)
    if item is None:
        raise not_found("environment_setup_session", session_id)
    return item


def setup_sandbox_owner_is_active(
    db: Session,
    owner_id: str,
    sandbox_id: str,
    *,
    created_at: datetime,
    now: datetime,
    binding_grace_seconds: int,
) -> bool:
    """Report whether a setup session still authorizes its sandbox.

    The setup-session row and sandbox ledger are committed in separate phases.
    During that bounded interval the owner row may still be invisible to the
    control-plane transaction, so a newly-created sandbox remains provisionally
    active until the binding grace period ends.
    """

    item = db.get(EnvironmentSetupSession, owner_id)
    provisioning = bool(
        (item is None or (item.sandbox_id is None and item.state == "STARTING"))
        and created_at + timedelta(seconds=binding_grace_seconds) > now
    )
    return bool(
        provisioning
        or (
            item is not None
            and item.sandbox_id == sandbox_id
            and item.state in {"STARTING", "RUNNING", "PUBLISHING"}
        )
    )


def terminal_session_details(
    db: Session, session_id: str
) -> tuple[str, str, str | None, str, datetime]:
    """Expire stale setup containers before allowing a terminal attachment."""

    _expire_setup_sessions(db)
    item = get_setup_session(db, session_id)
    return (
        item.state,
        item.container_id,
        item.sandbox_id,
        item.environment_id,
        item.expires_at,
    )


def publish_setup_session(
    db: Session,
    session_id: str,
    description: str = "",
    runtime_capabilities: tuple[str, ...] = ("browser",),
    runtime_protocol_profile: str | None = None,
    *,
    execute: bool = True,
    retry_on_error: bool = False,
) -> dict[str, Any]:
    try:
        requested_capabilities = normalize_runtime_capabilities(runtime_capabilities)
    except ValueError as exc:
        raise DomainError(
            "ENVIRONMENT_RUNTIME_CAPABILITIES_INVALID",
            "The requested Runtime capabilities are invalid",
            422,
        ) from exc
    requested_protocol_profile = require_flow_run_protocol_profile(
        runtime_protocol_profile or DEFAULT_FLOW_RUN_PROTOCOL_PROFILE
    )
    db.rollback()
    engine = _control_engine(db)
    with engine.connect() as connection:
        lock_id = _session_lock(connection, f"ENVIRONMENT_PUBLISH:{session_id}")
        try:
            with Session(bind=connection, expire_on_commit=False) as control_db:
                item = control_db.scalar(
                    select(EnvironmentSetupSession)
                    .where(EnvironmentSetupSession.id == session_id)
                    .with_for_update()
                )
                if item is None:
                    raise not_found("environment_setup_session", session_id)
                if item.state == "PUBLISHED" and item.published_version_id:
                    published_version = control_db.get(
                        EnvironmentVersion, item.published_version_id
                    )
                    if published_version is not None and published_version.state == "READY":
                        frozen_protocol_profile = require_flow_run_protocol_profile(
                            published_version.runtime_protocol_profile
                        )
                        if requested_protocol_profile != frozen_protocol_profile:
                            raise DomainError(
                                "ENVIRONMENT_RUNTIME_PROTOCOL_PROFILE_IMMUTABLE",
                                "The Runtime protocol profile is already frozen for this version",
                                409,
                                {"environment_version_id": published_version.id},
                            )
                        if requested_capabilities != normalize_runtime_capabilities(
                            published_version.runtime_capabilities or []
                        ):
                            raise DomainError(
                                "ENVIRONMENT_RUNTIME_CAPABILITIES_IMMUTABLE",
                                (
                                    "The Runtime capability selection is already frozen "
                                    "for this version"
                                ),
                                409,
                                {"environment_version_id": published_version.id},
                            )
                        return _version_dict(published_version)
                if item.state == "PUBLISHING" and item.published_version_id:
                    version = control_db.get(EnvironmentVersion, item.published_version_id)
                    if version is None:
                        raise DomainError(
                            "ENVIRONMENT_PUBLISH_STALE",
                            "The publishing setup session has no version record",
                            409,
                        )
                    frozen_capabilities = normalize_runtime_capabilities(
                        version.runtime_capabilities or []
                    )
                    frozen_protocol_profile = require_flow_run_protocol_profile(
                        version.runtime_protocol_profile
                    )
                    if requested_protocol_profile != frozen_protocol_profile:
                        raise DomainError(
                            "ENVIRONMENT_RUNTIME_PROTOCOL_PROFILE_IMMUTABLE",
                            "The Runtime protocol profile is already frozen for this version",
                            409,
                            {"environment_version_id": version.id},
                        )
                    if requested_capabilities != frozen_capabilities:
                        raise DomainError(
                            "ENVIRONMENT_RUNTIME_CAPABILITIES_IMMUTABLE",
                            "The Runtime capability selection is already frozen for this version",
                            409,
                            {"environment_version_id": version.id},
                        )
                    resource_name = item.container_id
                    sandbox_id = item.sandbox_id
                    environment_id = item.environment_id
                    version_id = version.id
                    version_no = version.version_no
                    base_image_reference = item.base_image_reference
                    base_image_digest = item.base_image_digest
                else:
                    if item.expires_at <= datetime.now(UTC):
                        item.state = "EXPIRED"
                        _enqueue_setup_cleanup(control_db, item)
                        control_db.commit()
                        raise DomainError(
                            "ENVIRONMENT_SETUP_NOT_RUNNING",
                            "The setup session expired before it could be published",
                            409,
                        )
                    if item.state != "RUNNING" or not item.container_id:
                        raise DomainError(
                            "ENVIRONMENT_SETUP_NOT_RUNNING",
                            "Only a running setup session can be published",
                            409,
                        )
                    if not item.sandbox_id:
                        raise DomainError(
                            "ENVIRONMENT_SANDBOX_MISSING",
                            "The setup session has no managed sandbox ledger entry",
                            409,
                        )
                    if not item.base_image_reference or not item.base_image_digest:
                        raise DomainError(
                            "ENVIRONMENT_BASE_IMAGE_UNRESOLVED",
                            "This historical setup session has no frozen image provenance",
                            409,
                            {"session_id": item.id},
                        )
                    environment = control_db.scalar(
                        select(TerminalEnvironment)
                        .where(TerminalEnvironment.id == item.environment_id)
                        .with_for_update()
                    )
                    if environment is None:
                        raise not_found("terminal_environment", item.environment_id)
                    version = (
                        control_db.get(EnvironmentVersion, item.published_version_id)
                        if item.published_version_id
                        else None
                    )
                    if version is None:
                        persisted_max = int(
                            control_db.scalar(
                                select(
                                    func.coalesce(func.max(EnvironmentVersion.version_no), 0)
                                ).where(EnvironmentVersion.environment_id == item.environment_id)
                            )
                            or 0
                        )
                        version_no = max(environment.last_version_no, persisted_max) + 1
                        environment.last_version_no = version_no
                        version = EnvironmentVersion(
                            environment_id=item.environment_id,
                            version_no=version_no,
                            parent_version_id=item.base_version_id,
                            description=description,
                            state="PUBLISHING",
                            base_image_reference=item.base_image_reference,
                            base_image_digest=item.base_image_digest,
                            runtime_protocol_profile=requested_protocol_profile.value,
                            runtime_capabilities=list(requested_capabilities),
                        )
                        control_db.add(version)
                        control_db.flush()
                        item.published_version_id = version.id
                    else:
                        frozen_capabilities = normalize_runtime_capabilities(
                            version.runtime_capabilities or []
                        )
                        frozen_protocol_profile = require_flow_run_protocol_profile(
                            version.runtime_protocol_profile
                        )
                        if requested_protocol_profile != frozen_protocol_profile:
                            raise DomainError(
                                "ENVIRONMENT_RUNTIME_PROTOCOL_PROFILE_IMMUTABLE",
                                "The Runtime protocol profile is already frozen for this version",
                                409,
                                {"environment_version_id": version.id},
                            )
                        if requested_capabilities != frozen_capabilities:
                            raise DomainError(
                                "ENVIRONMENT_RUNTIME_CAPABILITIES_IMMUTABLE",
                                (
                                    "The Runtime capability selection is already frozen "
                                    "for this version"
                                ),
                                409,
                                {"environment_version_id": version.id},
                            )
                        version.state = "PUBLISHING"
                        version.error_detail = None
                    item.state = "PUBLISHING"
                    item.error_detail = None
                    resource_name = item.container_id
                    sandbox_id = item.sandbox_id
                    environment_id = item.environment_id
                    version_id = version.id
                    version_no = version.version_no
                    base_image_reference = item.base_image_reference
                    base_image_digest = item.base_image_digest
                frozen_runtime_capabilities = normalize_runtime_capabilities(
                    version.runtime_capabilities or []
                )
                if not execute:
                    task = enqueue(
                        control_db,
                        task_type="PUBLISH_ENVIRONMENT_VERSION",
                        aggregate_type="SETUP_SESSION",
                        aggregate_id=item.id,
                        idempotency_key=f"publish-environment-version:{item.id}:{version_id}",
                        payload={
                            "description": version.description,
                            "runtime_protocol_profile": version.runtime_protocol_profile,
                            "runtime_capabilities": list(frozen_runtime_capabilities),
                        },
                    )
                    if task.state == TaskState.DEAD:
                        task.state = TaskState.PENDING
                        task.available_at = datetime.now(UTC)
                        task.lease_owner = None
                        task.lease_until = None
                        task.attempts = 0
                        task.last_error = None
                    task.max_attempts = max(task.max_attempts, 3)
                    control_db.commit()
                    return _session_dict(item)
                control_db.commit()

            published: docker.PublishedImage | None = None
            try:
                # The advisory-lock connection is idle while the controller or
                # local Docker performs scans and image commit.
                published = docker.publish_setup_container(
                    resource_name,
                    sandbox_id=sandbox_id,
                    environment_id=environment_id,
                    version_id=version_id,
                    version_no=version_no,
                    base_image_reference=base_image_reference,
                    base_image_digest=base_image_digest,
                    runtime_capabilities=frozen_runtime_capabilities,
                )
                validate_runtime_manifest(
                    published.manifest,
                    environment_version_id=version_id,
                    expected_runtime_capabilities=frozen_runtime_capabilities,
                    runtime_protocol_profile=requested_protocol_profile.value,
                )
            except DomainError as exc:
                with Session(bind=connection) as control_db:
                    failed = control_db.get(EnvironmentVersion, version_id)
                    failed_session = control_db.get(EnvironmentSetupSession, session_id)
                    if retry_on_error:
                        if published is not None:
                            _enqueue_image_cleanup(
                                control_db,
                                environment_id=environment_id,
                                version_id=version_id,
                                version_no=version_no,
                                image_reference=published.reference,
                                image_digest=published.digest,
                            )
                        control_db.commit()
                        raise
                    if failed is not None and failed.state == "PUBLISHING":
                        failed.state = "FAILED"
                        failed.error_detail = exc.message
                    if failed_session is not None and failed_session.state == "PUBLISHING":
                        failed_session.state = "RUNNING"
                        failed_session.error_detail = exc.message
                    if published is not None:
                        _enqueue_image_cleanup(
                            control_db,
                            environment_id=environment_id,
                            version_id=version_id,
                            version_no=version_no,
                            image_reference=published.reference,
                            image_digest=published.digest,
                        )
                    control_db.commit()
                raise

            with Session(bind=connection, expire_on_commit=False) as control_db:
                current = control_db.scalar(
                    select(EnvironmentSetupSession)
                    .where(EnvironmentSetupSession.id == session_id)
                    .with_for_update()
                )
                current_version = control_db.get(EnvironmentVersion, version_id)
                if (
                    current is None
                    or current.state != "PUBLISHING"
                    or current.published_version_id != version_id
                    or current_version is None
                    or current_version.state != "PUBLISHING"
                ):
                    if current_version is not None:
                        current_version.state = "FAILED"
                        current_version.error_detail = "Publishing result became stale"
                    _enqueue_image_cleanup(
                        control_db,
                        environment_id=environment_id,
                        version_id=version_id,
                        version_no=version_no,
                        image_reference=published.reference,
                        image_digest=published.digest,
                    )
                    control_db.commit()
                    raise DomainError(
                        "ENVIRONMENT_PUBLISH_STALE",
                        "The setup session changed while its image was publishing",
                        409,
                    )
                current_version.image_reference = published.reference
                current_version.image_digest = published.digest
                current_version.manifest_json = published.manifest
                current_version.state = "READY"
                current_version.error_detail = None
                current.state = "PUBLISHED"
                _enqueue_setup_cleanup(control_db, current)
                control_db.commit()
                return _version_dict(current_version)
        finally:
            _session_unlock(connection, lock_id)


def process_publish_environment_version(
    db: Session, session_id: str, payload: dict[str, Any], *, commit: bool = True
) -> None:
    """Build a previously accepted environment version from the Worker queue."""

    del commit  # publish_setup_session owns the control-plane transactions.
    raw_capabilities = payload.get("runtime_capabilities")
    capabilities = (
        tuple(str(item) for item in raw_capabilities) if isinstance(raw_capabilities, list) else ()
    )
    protocol_profile = payload.get("runtime_protocol_profile")
    publish_setup_session(
        db,
        session_id,
        str(payload.get("description") or ""),
        capabilities,
        str(protocol_profile) if protocol_profile is not None else None,
        retry_on_error=True,
    )


def record_publish_environment_version_failure(db: Session, session_id: str, error: str) -> None:
    """Expose a terminal Worker failure on the frozen version and setup session."""

    item = db.get(EnvironmentSetupSession, session_id)
    if item is None or item.state != "PUBLISHING":
        return
    version = (
        db.get(EnvironmentVersion, item.published_version_id) if item.published_version_id else None
    )
    if version is not None and version.state == "PUBLISHING":
        version.state = "FAILED"
        version.error_detail = error[:2000]
    item.state = "RUNNING"
    item.error_detail = error[:2000]


def stop_setup_session(db: Session, session_id: str) -> None:
    item = get_setup_session(db, session_id)
    if item.state == "PUBLISHING":
        raise DomainError(
            "ENVIRONMENT_PUBLISH_IN_PROGRESS",
            "The environment image is publishing and cannot be discarded",
            409,
            {"session_id": item.id},
        )
    if item.state in {"STARTING", "RUNNING"}:
        item.state = "CANCELLED"
    if not item.container_id:
        db.delete(item)
    else:
        _enqueue_setup_cleanup(db, item, delete_session=True)
    finish(db)


def delete_environment_version(db: Session, environment_id: str, version_id: str) -> None:
    parent = db.scalar(
        select(TerminalEnvironment)
        .where(TerminalEnvironment.id == environment_id)
        .with_for_update()
    )
    if parent is None:
        raise not_found("terminal_environment", environment_id)
    version = db.scalar(
        select(EnvironmentVersion)
        .where(
            EnvironmentVersion.id == version_id,
            EnvironmentVersion.environment_id == environment_id,
        )
        .with_for_update()
    )
    if version is None:
        raise not_found("environment_version", version_id)

    if get_settings().response_workspace_environment_version_id == version.id:
        raise DomainError("ENVIRONMENT_VERSION_IN_USE", "该版本已绑定响应空间运行环境", 409)

    run_reference_count = int(
        db.scalar(
            select(func.count(FlowRun.id)).where(FlowRun.environment_version_id == version.id)
        )
        or 0
    )
    flow_reference_count = 0
    snapshot_reference_count = int(
        db.scalar(
            select(func.count(RunSnapshot.id)).where(
                RunSnapshot.environment_version_id == version.id
            )
        )
        or 0
    )
    setup_reference = db.scalar(
        select(EnvironmentSetupSession.id).where(
            EnvironmentSetupSession.base_version_id == version.id,
            (EnvironmentSetupSession.state.in_(["STARTING", "RUNNING"]))
            | (EnvironmentSetupSession.container_id != ""),
        )
    )
    validation_reference_count = int(
        db.scalar(
            select(func.count(CapabilityValidation.id)).where(
                CapabilityValidation.environment_version_id == version.id
            )
        )
        or 0
    )
    oauth_reference_count = int(
        db.scalar(
            select(func.count(MCPOAuthSecretReference.id)).where(
                MCPOAuthSecretReference.environment_version_id == version.id
            )
        )
        or 0
    )
    if (
        run_reference_count
        or flow_reference_count
        or snapshot_reference_count
        or setup_reference is not None
        or validation_reference_count
        or oauth_reference_count
    ):
        details: dict[str, Any] = {
            "environment_id": environment_id,
            "version_id": version.id,
            "run_reference_count": run_reference_count,
            "flow_reference_count": flow_reference_count,
            "snapshot_reference_count": snapshot_reference_count,
        }
        if setup_reference is not None:
            details["setup_reference_count"] = 1
        if validation_reference_count:
            details["capability_validation_reference_count"] = validation_reference_count
        if oauth_reference_count:
            details["mcp_oauth_secret_reference_count"] = oauth_reference_count
        raise DomainError(
            "ENVIRONMENT_VERSION_IN_USE",
            "The terminal environment version is still referenced",
            409,
            details,
        )

    # These links preserve provenance only. They do not make an otherwise
    # unused image part of a live runtime contract.
    db.execute(
        update(EnvironmentVersion)
        .where(EnvironmentVersion.parent_version_id == version.id)
        .values(parent_version_id=None)
    )
    db.execute(
        update(EnvironmentSetupSession)
        .where(EnvironmentSetupSession.base_version_id == version.id)
        .values(base_version_id=None)
    )
    image_reference = version.image_reference
    image_digest = version.image_digest
    environment_id = version.environment_id
    version_no = version.version_no
    version_id = version.id
    db.delete(version)
    if image_reference and image_digest:
        _enqueue_image_cleanup(
            db,
            environment_id=environment_id,
            version_id=version_id,
            version_no=version_no,
            image_reference=image_reference,
            image_digest=image_digest,
        )
    finish(db)


def delete_environment(db: Session, environment_id: str) -> None:
    item = db.scalar(
        select(TerminalEnvironment)
        .where(TerminalEnvironment.id == environment_id)
        .with_for_update()
    )
    if item is None:
        raise not_found("terminal_environment", environment_id)
    versions = list(
        db.scalars(
            select(EnvironmentVersion)
            .where(EnvironmentVersion.environment_id == environment_id)
            .order_by(EnvironmentVersion.id)
            .with_for_update()
        )
    )
    version_ids = [version.id for version in versions]
    if get_settings().response_workspace_environment_version_id in version_ids:
        raise DomainError("ENVIRONMENT_IN_USE", "该环境已绑定响应空间运行环境", 409)

    oauth_reference_count = int(
        db.scalar(
            select(func.count(MCPOAuthSecretReference.id)).where(
                MCPOAuthSecretReference.environment_version_id.in_(version_ids)
            )
        )
        or 0
    )
    if oauth_reference_count:
        raise DomainError(
            "ENVIRONMENT_IN_USE",
            "The terminal environment is referenced by MCP OAuth audit history",
            409,
            {"mcp_oauth_secret_reference_count": oauth_reference_count},
        )
    run_reference_count = int(
        db.scalar(
            select(func.count(FlowRun.id)).where(FlowRun.environment_version_id.in_(version_ids))
        )
        or 0
    )
    snapshot_reference_count = int(
        db.scalar(
            select(func.count(RunSnapshot.id)).where(
                RunSnapshot.environment_version_id.in_(version_ids)
            )
        )
        or 0
    )
    if run_reference_count or snapshot_reference_count:
        raise DomainError(
            "ENVIRONMENT_IN_USE",
            "The terminal environment is referenced by a Snapshot or FlowRun",
            409,
            {
                "flow_run_reference_count": run_reference_count,
                "snapshot_reference_count": snapshot_reference_count,
            },
        )
    active_sessions = list(
        db.scalars(
            select(EnvironmentSetupSession).where(
                EnvironmentSetupSession.environment_id == environment_id,
                (EnvironmentSetupSession.state.in_(["STARTING", "RUNNING"]))
                | (EnvironmentSetupSession.container_id != ""),
            )
        )
    )
    if active_sessions:
        raise DomainError(
            "ENVIRONMENT_SETUP_ACTIVE",
            "Stop the active setup session before deleting the environment",
            409,
            {"session_ids": [session.id for session in active_sessions]},
        )
    db.execute(
        update(EnvironmentSetupSession)
        .where(EnvironmentSetupSession.environment_id == environment_id)
        .values(base_version_id=None, published_version_id=None)
    )
    db.execute(
        update(EnvironmentVersion)
        .where(EnvironmentVersion.environment_id == environment_id)
        .values(parent_version_id=None)
    )
    for version in versions:
        if version.image_reference and version.image_digest:
            _enqueue_image_cleanup(
                db,
                environment_id=environment_id,
                version_id=version.id,
                version_no=version.version_no,
                image_reference=version.image_reference,
                image_digest=version.image_digest,
            )
        db.delete(version)
    _enqueue_credential_cleanup(db, environment_id)
    db.delete(item)
    finish(db)

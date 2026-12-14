from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import exists, func, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from flowweave.modules.sandboxes.application.runtime_allocation import (
    flow_run_record_id,
    resolve_runtime_secret,
    runtime_allocation_for_flow_run,
    runtime_allocation_for_node_attempt,
)
from flowweave.modules.sandboxes.application.runtime_owner import runtime_owner_flow_run_id
from flowweave.modules.sandboxes.application.runtime_replacement import (
    enqueue_flow_run_runtime_replacement,
)
from flowweave.modules.sandboxes.application.runtime_sessions import (
    RuntimeSessionFence,
    activate_runtime_generation,
    delete_flow_run_runtime_session,
    ensure_flow_run_runtime_session,
    ensure_node_attempt_runtime_session,
    ensure_runtime_generation,
    fail_runtime_generation,
    next_runtime_generation_number,
)
from flowweave.modules.sandboxes.infrastructure.docker import (
    DockerObservation,
    DockerSandboxProvider,
    backend_name,
)
from flowweave.modules.sandboxes.infrastructure.models import (
    FlowRunRuntime,
    ManagedSandbox,
    RuntimeGeneration,
)
from flowweave.runtime.protocol_profiles import (
    FlowRunProtocolProfile,
    require_flow_run_protocol_profile,
)
from flowweave.shared.application.transactions import register_rollback_action
from flowweave.shared.database import uid
from flowweave.shared.domain.openhands import OpenHandsServerIdentity
from flowweave.shared.errors import DomainError, not_found
from flowweave.shared.infrastructure.docker_control import ephemeral_lease_is_expired
from flowweave.shared.models import AttemptState, EnvironmentVersion, NodeAttempt, NodeRun
from flowweave.shared.settings import get_settings

# These Runtimes own externally persisted OpenHands state.  They must live
# until their product lifecycle explicitly deletes them: treating any one of
# them as temporary lets reconciliation interrupt a live tool call and then
# silently start a fresh Agent Server generation.
_PERSISTENT_RUNTIME_OWNER_TYPES = frozenset({"FLOW_RUN", "FLOW_NODE_ATTEMPT", "AGENT_WORKSPACE"})


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    inspected: int = 0
    deleted: int = 0
    expired: int = 0
    orphans_deleted: int = 0
    errors: int = 0


@dataclass(frozen=True, slots=True)
class RuntimeProviderAllocation:
    id: str
    resource_name: str
    base_url: str
    runtime_fence: RuntimeSessionFence | None = None


@dataclass(frozen=True, slots=True)
class _ReconcileOutcome:
    kind: str
    observation: DockerObservation | None = None
    error: DomainError | None = None


def _has_governed_parent(db: Session, runtime_session_id: str) -> bool:
    from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
    from flowweave.modules.users.application.security import tenant_bypass

    with tenant_bypass():
        return (
            db.scalar(
                select(AgentConversationBinding.id)
                .where(
                    AgentConversationBinding.runtime_session_id == runtime_session_id,
                    AgentConversationBinding.child_parent_manifest_json["profile"]
                    .as_string()
                    .in_(("OH_FW_V4", "OH_FW_V5")),
                )
                .limit(1)
            )
            is not None
        )


def _error(resource: ManagedSandbox, exc: DomainError) -> None:
    resource.observed_state = "ERROR"
    resource.last_error_code = exc.code
    resource.last_error_detail = exc.message
    resource.cleanup_attempts += 1
    resource.next_reconcile_at = datetime.now(UTC) + timedelta(
        seconds=min(2 ** min(resource.cleanup_attempts, 10), 3600)
    )


def _control_engine(db: Session) -> Engine:
    """Return an Engine so control-plane writes never reuse the caller transaction."""

    bind = db.get_bind()
    return bind.engine if isinstance(bind, Connection) else bind


def _renew_runtime_lease(resource: ManagedSandbox, *, now: datetime) -> None:
    if resource.owner_type in _PERSISTENT_RUNTIME_OWNER_TYPES:
        resource.last_activity_at = now
        resource.idle_expires_at = None
        return
    if resource.hard_expires_at <= now:
        raise DomainError(
            "SANDBOX_HARD_EXPIRED",
            "The Runtime sandbox reached its absolute lifetime limit",
            409,
            {"sandbox_id": resource.id},
        )
    settings = get_settings()
    resource.last_activity_at = now
    resource.idle_expires_at = min(
        resource.hard_expires_at,
        now + timedelta(seconds=settings.sandbox_runtime_idle_ttl_seconds),
    )


def create_setup_sandbox(
    db: Session,
    *,
    owner_id: str,
    environment_id: str,
    image: str,
    base_image_reference: str,
    base_image_digest: str,
    base_version_id: str | None,
    base_version_no: int | None,
    hard_expires_at: datetime,
) -> ManagedSandbox:
    provider = DockerSandboxProvider(get_settings())
    # Reject a disabled backend before a rollback compensation is registered.
    # Otherwise the compensation itself could mask the configuration error by
    # trying to contact Docker even though creation was never attempted.
    provider.require_enabled()
    resource_id = uid()
    created_at = datetime.now(UTC)
    resource = ManagedSandbox(
        id=resource_id,
        kind="ENVIRONMENT_SETUP",
        owner_type="SETUP_SESSION",
        owner_id=owner_id,
        backend="docker",
        backend_resource_name=backend_name(
            resource_id, owner_type="SETUP_SESSION", owner_id=owner_id
        ),
        image_reference=image,
        spec_json={
            "environment_id": environment_id,
            "base_version_id": base_version_id,
            "base_version_no": base_version_no,
            "base_image_reference": base_image_reference,
            "base_image_digest": base_image_digest,
        },
        hard_expires_at=hard_expires_at,
        observed_state="CREATING",
        # Do not let maintenance race a legitimate slow docker run. If this
        # process dies, the durable row becomes eligible after the same bounded
        # startup window and reconciliation completes cleanup or creation.
        next_reconcile_at=created_at
        + timedelta(seconds=get_settings().terminal_environment_start_timeout_seconds),
    )
    with Session(bind=_control_engine(db), expire_on_commit=False) as control_db:
        control_db.add(resource)
        control_db.commit()
        control_db.expunge(resource)

    # The business transaction can still fail after Docker succeeds. Persist a
    # monotonic delete request; reconciliation performs the ownership-checked
    # physical cleanup.
    register_rollback_action(
        db, lambda resource_id=resource.id: request_delete_durable(db, resource_id)
    )
    try:
        observation = provider.ensure_running(resource)
    except DomainError as exc:
        with Session(bind=_control_engine(db), expire_on_commit=False) as control_db:
            current = control_db.get(ManagedSandbox, resource.id)
            if current is not None:
                _error(current, exc)
                current.desired_state = "DELETED"
                current.next_reconcile_at = datetime.now(UTC)
                control_db.commit()
        raise
    with Session(bind=_control_engine(db), expire_on_commit=False) as control_db:
        current = control_db.get(ManagedSandbox, resource.id)
        if current is None:
            raise RuntimeError("Setup sandbox ledger row disappeared during creation")
        current.backend_resource_id = observation.resource_identifier
        current.observed_state = observation.state
        current.last_activity_at = datetime.now(UTC)
        current.next_reconcile_at = datetime.now(UTC) + timedelta(
            seconds=get_settings().sandbox_reconcile_seconds
        )
        current.last_error_code = None
        current.last_error_detail = None
        control_db.commit()
        control_db.expunge(current)
        resource = current
    return resource


def _create_managed_runtime(
    db: Session,
    *,
    flow_run_id: str | None = None,
    node_attempt_id: str | None = None,
    owner_type: str,
    owner_id: str,
    image: str,
    environment_id: str,
    environment_version_id: str,
    environment_version_no: int,
    runtime_server_identity: OpenHandsServerIdentity,
    runtime_protocol_profile: FlowRunProtocolProfile | str | None = None,
    workspace_relative: str = "",
) -> RuntimeProviderAllocation:
    settings = get_settings()
    provider = DockerSandboxProvider(settings)
    provider.require_enabled()
    flow_run_runtime = owner_type == "FLOW_RUN"
    node_attempt_runtime = owner_type == "FLOW_NODE_ATTEMPT"
    protocol_profile = (
        require_flow_run_protocol_profile(runtime_protocol_profile)
        if runtime_protocol_profile is not None
        else None
    )
    if (flow_run_runtime or node_attempt_runtime) != (flow_run_id is not None):
        raise DomainError(
            "RUNTIME_PROVIDER_OWNER_INVALID",
            "Persistent Runtime ownership must include exactly one FlowRun allocation",
            422,
            {"owner_type": owner_type, "owner_id": owner_id},
        )
    if (flow_run_runtime or node_attempt_runtime) and protocol_profile is None:
        raise DomainError(
            "RUNTIME_PROTOCOL_PROFILE_REQUIRED",
            "Persistent FlowRun Runtimes require a frozen protocol profile",
            409,
            {"owner_type": owner_type, "owner_id": owner_id},
        )
    if flow_run_runtime and owner_id != flow_run_id:
        raise DomainError(
            "RUNTIME_PROVIDER_OWNER_INVALID",
            "The Runtime Provider owner must be the allocated FlowRun",
            422,
            {"owner_type": owner_type, "owner_id": owner_id},
        )
    if node_attempt_runtime and (not node_attempt_id or owner_id != node_attempt_id):
        raise DomainError(
            "RUNTIME_PROVIDER_OWNER_INVALID",
            "The Runtime Provider owner must be the allocated Node Attempt",
            422,
            {"owner_type": owner_type, "owner_id": owner_id},
        )
    if not (flow_run_runtime or node_attempt_runtime) and owner_type not in {
        "CAPABILITY_VALIDATION",
        "MCP_OAUTH_AUTHORIZATION",
    }:
        raise DomainError(
            "RUNTIME_PROVIDER_OWNER_INVALID",
            "Temporary Runtime ownership must identify a validation or OAuth lifecycle",
            422,
            {"owner_type": owner_type, "owner_id": owner_id},
        )
    if (flow_run_runtime or node_attempt_runtime) == bool(workspace_relative):
        raise DomainError(
            "RUNTIME_PROVIDER_WORKSPACE_INVALID",
            "Only temporary Runtimes may select an isolated workspace subdirectory",
            422,
            {"owner_type": owner_type, "owner_id": owner_id},
        )
    if node_attempt_runtime:
        if flow_run_id is None or node_attempt_id is None:
            raise RuntimeError("validated Node Attempt Runtime identity became unavailable")
        attempt_flow_run_id = flow_run_id
        attempt_runtime_id = node_attempt_id
        node_attempt_allocation = runtime_allocation_for_node_attempt(
            db,
            flow_run_id=attempt_flow_run_id,
            node_attempt_id=attempt_runtime_id,
        )
        project_allocation = runtime_allocation_for_flow_run(db, flow_run_id)
        project_record_id = flow_run_record_id(
            db, flow_run_id=flow_run_id, node_attempt_id=node_attempt_id
        )
    elif flow_run_runtime:
        attempt_flow_run_id = None
        attempt_runtime_id = None
        node_attempt_allocation = None
        project_allocation = None
        # A FlowRun Runtime is preprovisioned before a concrete execution
        # record exists.  Mount its project store root; Attempt Runtimes bind
        # the record-specific directory once a NodeRun is created.
        project_record_id = None
    else:
        attempt_flow_run_id = None
        attempt_runtime_id = None
        node_attempt_allocation = None
        project_allocation = None
        project_record_id = None
    flow_run_allocation = (
        node_attempt_allocation
        if node_attempt_runtime
        else runtime_allocation_for_flow_run(db, flow_run_id)
        if flow_run_id
        else None
    )
    runtime_secret_key = (
        resolve_runtime_secret(db, flow_run_allocation.id)
        if flow_run_allocation is not None
        else None
    )
    engine = _control_engine(db)
    # Runtime provisioning intentionally owns a short independent transaction.
    # The ledger row is committed before Docker is touched, so a process crash
    # always leaves enough durable state for the reconciler to recover.
    with engine.connect() as connection:
        lock_key = f"AGENT_RUNTIME:{owner_type}:{owner_id}"
        lock_id = connection.scalar(select(func.hashtextextended(lock_key, 0)))
        if lock_id is None:
            raise RuntimeError("Could not derive the Runtime sandbox allocation lock")
        connection.scalar(select(func.pg_advisory_lock(lock_id)))
        connection.commit()
        try:
            with Session(bind=connection, expire_on_commit=False) as control_db:
                if node_attempt_runtime:
                    if (
                        attempt_flow_run_id is None
                        or attempt_runtime_id is None
                        or flow_run_allocation is None
                    ):
                        raise RuntimeError("Node Attempt Runtime allocation disappeared")
                    logical_session = ensure_node_attempt_runtime_session(
                        control_db,
                        flow_run_id=attempt_flow_run_id,
                        node_attempt_id=attempt_runtime_id,
                        environment_version_id=environment_version_id,
                        runtime_image_digest=image,
                        workspace_allocation=flow_run_allocation,
                        protocol_profile=protocol_profile,
                    )
                elif flow_run_id is not None and flow_run_allocation is not None:
                    logical_session = ensure_flow_run_runtime_session(
                        control_db,
                        flow_run_id=flow_run_id,
                        environment_version_id=environment_version_id,
                        runtime_image_digest=image,
                        workspace_allocation=flow_run_allocation,
                        protocol_profile=protocol_profile,
                    )
                else:
                    logical_session = None
                active_resources = list(
                    control_db.scalars(
                        select(ManagedSandbox)
                        .where(
                            ManagedSandbox.kind == "AGENT_RUNTIME",
                            ManagedSandbox.owner_type == owner_type,
                            ManagedSandbox.owner_id == owner_id,
                            ManagedSandbox.desired_state.in_(("RUNNING", "STOPPED")),
                        )
                        .order_by(ManagedSandbox.generation.desc())
                        .limit(2)
                        .with_for_update()
                    )
                )
                if len(active_resources) > 1:
                    raise DomainError(
                        "RUNTIME_GENERATION_CONFLICT",
                        "The Runtime owner has multiple writable physical generations",
                        409,
                        {"owner_type": owner_type, "owner_id": owner_id},
                    )
                resource = active_resources[0] if active_resources else None
                if (
                    (flow_run_runtime or node_attempt_runtime)
                    and logical_session is not None
                    and logical_session.active_generation is not None
                    and (
                        logical_session.status in {"REPLACING", "RECONNECTING", "DEGRADED"}
                        or resource is None
                        or resource.generation != logical_session.active_generation
                        or resource.observed_state in {"ERROR", "DELETING"}
                    )
                    and _has_governed_parent(control_db, logical_session.id)
                ):
                    # Reuse durable replacement, including the native lease
                    # handoff and identity probes, before admitting any access.
                    # The same allocation lock also fences its target creation.
                    if logical_session.status == "ACTIVE":
                        logical_session.status = "RECONNECTING"
                        logical_session.row_version += 1
                    enqueue_flow_run_runtime_replacement(
                        control_db,
                        flow_run_id=logical_session.flow_run_id,
                        node_attempt_id=logical_session.node_attempt_id,
                        failed_generation=logical_session.active_generation,
                        reason="AGENT_CHILD_RUNTIME_RECOVERY",
                    )
                    control_db.commit()
                    raise DomainError(
                        "RUNTIME_SESSION_NOT_ACTIVE", "正在恢复原父子会话，请稍后重试", 503
                    )
                if resource is None:
                    managed_generation_floor = int(
                        control_db.scalar(
                            select(func.coalesce(func.max(ManagedSandbox.generation), 0)).where(
                                ManagedSandbox.kind == "AGENT_RUNTIME",
                                ManagedSandbox.owner_type == owner_type,
                                ManagedSandbox.owner_id == owner_id,
                            )
                        )
                        or 0
                    )
                    generation = (
                        next_runtime_generation_number(
                            control_db,
                            logical_session.id,
                            managed_generation_floor=managed_generation_floor,
                        )
                        if logical_session is not None
                        else managed_generation_floor + 1
                    )
                    resource_id = uid()
                    created_at = datetime.now(UTC)
                    resource = ManagedSandbox(
                        id=resource_id,
                        kind="AGENT_RUNTIME",
                        owner_type=owner_type,
                        owner_id=owner_id,
                        backend="docker",
                        backend_resource_name=backend_name(
                            resource_id, owner_type=owner_type, owner_id=owner_id
                        ),
                        generation=generation,
                        image_reference=image,
                        runtime_allocation_id=(
                            flow_run_allocation.id if flow_run_allocation is not None else None
                        ),
                        spec_json={
                            "port": 8000,
                            "environment_id": environment_id,
                            "environment_version_id": environment_version_id,
                            "environment_version_no": environment_version_no,
                            "workspace_relative": workspace_relative or None,
                            "flow_run_id": flow_run_id,
                            "node_attempt_id": node_attempt_id,
                            "runtime_allocation_id": (
                                flow_run_allocation.id if flow_run_allocation is not None else None
                            ),
                            "runtime_allocation_relative": (
                                flow_run_allocation.relative_root
                                if flow_run_allocation is not None
                                else None
                            ),
                            "runtime_secret_reference_id": (
                                flow_run_allocation.secret_reference_id
                                if flow_run_allocation is not None
                                else None
                            ),
                            "project_flow_run_id": (
                                project_allocation.flow_run_id
                                if project_allocation is not None
                                else None
                            ),
                            "project_allocation_id": (
                                project_allocation.id if project_allocation is not None else None
                            ),
                            "project_allocation_relative": (
                                project_allocation.relative_root
                                if project_allocation is not None
                                else None
                            ),
                            "project_record_id": project_record_id,
                            "cpu_limit": str(settings.terminal_environment_cpus),
                            "memory_limit": settings.terminal_environment_memory,
                            "storage_limit": settings.sandbox_storage_size,
                        },
                        idle_expires_at=created_at
                        + timedelta(seconds=get_settings().sandbox_runtime_idle_ttl_seconds)
                        if not (flow_run_runtime or node_attempt_runtime)
                        else None,
                        hard_expires_at=created_at
                        + timedelta(seconds=get_settings().sandbox_runtime_hard_ttl_seconds),
                        observed_state="CREATING",
                    )
                    control_db.add(resource)
                elif (
                    resource.image_reference != image
                    or resource.runtime_allocation_id
                    != (flow_run_allocation.id if flow_run_allocation is not None else None)
                    or str((resource.spec_json or {}).get("workspace_relative") or "")
                    != workspace_relative
                    or str((resource.spec_json or {}).get("environment_id") or "") != environment_id
                    or str((resource.spec_json or {}).get("environment_version_id") or "")
                    != environment_version_id
                    or int((resource.spec_json or {}).get("environment_version_no") or 0)
                    != environment_version_no
                ):
                    raise DomainError(
                        "SANDBOX_SPEC_CONFLICT",
                        "An active Runtime sandbox has a different immutable specification",
                        409,
                        {"sandbox_id": resource.id},
                    )
                else:
                    # Historical ledgers may retain OpenHands provenance
                    # fields. They are audit metadata only: a baseline upgrade
                    # must not rewrite them or reject the retained Runtime.
                    if resource.desired_state == "STOPPED":
                        # A completed FlowRun deliberately drains its retained
                        # Runtime. A later read-only visit to its existing
                        # OpenHands Conversation may safely revive that exact
                        # immutable allocation; do not create a new generation
                        # or change the retained workspace/secret binding.
                        #
                        # `activate_runtime_generation()` already fences the
                        # matching logical Session/Generation STOPPED -> ACTIVE
                        # transition after Docker confirms it is ready. Mark the
                        # physical desired state before calling the provider so
                        # the active-connection guard cannot observe a stopped
                        # ledger row after the container has started.
                        resource.desired_state = "RUNNING"
                        resource.observed_state = "PENDING"
                        resource.next_reconcile_at = datetime.now(UTC)
                logical_generation = (
                    ensure_runtime_generation(
                        control_db,
                        session=logical_session,
                        generation=resource.generation,
                        managed_runtime=resource,
                    )
                    if logical_session is not None
                    else None
                )
                control_db.commit()

                try:
                    observation = provider.ensure_running(
                        resource, runtime_secret_key=runtime_secret_key
                    )
                except DomainError as exc:
                    _error(resource, exc)
                    if logical_session is not None and exc.code == "SANDBOX_BACKEND_UNAVAILABLE":
                        # The Provider can be briefly unavailable while its
                        # Docker daemon or the Provider process is restarted.
                        # Keep this committed physical intent and its fenced
                        # PROVISIONING generation so the task retry addresses
                        # the same deterministic resource name.  Deleting it
                        # here makes every retry allocate N+1 and can leave
                        # an indeterminate Docker create orphaned.
                        resource.desired_state = "RUNNING"
                        control_db.commit()
                        raise
                    resource.desired_state = "DELETED"
                    resource.next_reconcile_at = datetime.now(UTC)
                    if logical_session is not None and logical_generation is not None:
                        fail_runtime_generation(
                            control_db,
                            session=logical_session,
                            generation=logical_generation,
                            failure_code=exc.code,
                            failure_summary=(
                                "Runtime Provider provisioning failed; inspect protected logs"
                            ),
                        )
                    control_db.commit()
                    raise

                resource.backend_resource_id = observation.resource_identifier
                resource.observed_state = observation.state
                _renew_runtime_lease(resource, now=datetime.now(UTC))
                resource.last_error_code = None
                resource.last_error_detail = None
                runtime_fence = (
                    activate_runtime_generation(
                        control_db,
                        session=logical_session,
                        generation=logical_generation,
                        instance_id=observation.resource_identifier,
                    )
                    if logical_session is not None and logical_generation is not None
                    else None
                )
                control_db.commit()
                allocation = RuntimeProviderAllocation(
                    id=resource.id,
                    resource_name=resource.backend_resource_name,
                    base_url=f"http://{resource.backend_resource_name}:8000",
                    runtime_fence=runtime_fence,
                )
        finally:
            if connection.in_transaction():
                connection.rollback()
            connection.scalar(select(func.pg_advisory_unlock(lock_id)))
            connection.commit()
    return allocation


def ensure_flow_run_runtime(
    db: Session,
    *,
    flow_run_id: str,
    image: str,
    environment_id: str,
    environment_version_id: str,
    environment_version_no: int,
    runtime_server_identity: OpenHandsServerIdentity,
    runtime_protocol_profile: FlowRunProtocolProfile | str,
) -> RuntimeProviderAllocation:
    """Return the single physical Runtime Provider allocation for one FlowRun."""
    flow_run_id = runtime_owner_flow_run_id(db, flow_run_id)

    return _create_managed_runtime(
        db,
        flow_run_id=flow_run_id,
        owner_type="FLOW_RUN",
        owner_id=flow_run_id,
        image=image,
        environment_id=environment_id,
        environment_version_id=environment_version_id,
        environment_version_no=environment_version_no,
        runtime_server_identity=runtime_server_identity,
        runtime_protocol_profile=runtime_protocol_profile,
    )


def ensure_node_attempt_runtime(
    db: Session,
    *,
    flow_run_id: str,
    node_attempt_id: str,
    image: str,
    environment_id: str,
    environment_version_id: str,
    environment_version_no: int,
    runtime_server_identity: OpenHandsServerIdentity,
    runtime_protocol_profile: FlowRunProtocolProfile | str,
) -> RuntimeProviderAllocation:
    """Provision or reuse the one durable Runtime for a node Attempt.

    A physical Runtime is deliberately scoped to the Attempt rather than the
    FlowRun.  Its workspace, OpenHands persistence and secret are therefore
    never shared with another Attempt.
    """

    return _create_managed_runtime(
        db,
        flow_run_id=flow_run_id,
        node_attempt_id=node_attempt_id,
        owner_type="FLOW_NODE_ATTEMPT",
        owner_id=node_attempt_id,
        image=image,
        environment_id=environment_id,
        environment_version_id=environment_version_id,
        environment_version_no=environment_version_no,
        runtime_server_identity=runtime_server_identity,
        runtime_protocol_profile=runtime_protocol_profile,
    )


def create_temporary_runtime(
    db: Session,
    *,
    owner_type: Literal["CAPABILITY_VALIDATION", "MCP_OAUTH_AUTHORIZATION"],
    owner_id: str,
    image: str,
    environment_id: str,
    environment_version_id: str,
    environment_version_no: int,
    workspace_relative: str,
) -> RuntimeProviderAllocation:
    """Create compute for an explicit non-conversation temporary lifecycle."""

    environment = db.get(EnvironmentVersion, environment_version_id)
    if environment is None or environment.environment_id != environment_id:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The temporary Runtime Environment Version is unavailable",
            409,
            {"environment_version_id": environment_version_id},
        )
    # Import lazily because Environment publication itself delegates temporary
    # Runtime lifecycle work to this module. The identity remains a property
    # of the selected immutable Environment Version, never the current global
    # OpenHands baseline.
    from flowweave.modules.environments.public import runtime_server_identity

    server_identity = runtime_server_identity(
        environment.manifest_json,
        environment_version_id=environment.id,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )

    return _create_managed_runtime(
        db,
        owner_type=owner_type,
        owner_id=owner_id,
        image=image,
        environment_id=environment_id,
        environment_version_id=environment_version_id,
        environment_version_no=environment_version_no,
        runtime_server_identity=server_identity,
        workspace_relative=workspace_relative,
    )


def touch_runtime(db: Session, sandbox_id: str | None) -> None:
    """Renew the idle lease in a transaction independent from Runtime delivery."""

    if not sandbox_id:
        return
    with Session(bind=_control_engine(db), expire_on_commit=False) as control_db:
        resource = control_db.get(ManagedSandbox, sandbox_id)
        if resource is None or resource.kind != "AGENT_RUNTIME":
            raise not_found("managed_sandbox", sandbox_id)
        if resource.desired_state != "RUNNING":
            raise DomainError(
                "SANDBOX_NOT_ACTIVE",
                "The Runtime sandbox is no longer active",
                409,
                {"sandbox_id": sandbox_id},
            )
        _renew_runtime_lease(resource, now=datetime.now(UTC))
        control_db.commit()


def request_delete_durable(db: Session, sandbox_id: str | None) -> None:
    """Persist deletion independently from a caller that may still roll back."""

    if not sandbox_id:
        return
    with Session(bind=_control_engine(db), expire_on_commit=False) as control_db:
        resource = control_db.get(ManagedSandbox, sandbox_id)
        if resource is None:
            return
        if resource.owner_type in _PERSISTENT_RUNTIME_OWNER_TYPES:
            # Attempt/Conversation cleanup cannot stop compute whose
            # OpenHands state is persistent. The explicit FlowRun/Workspace
            # deletion paths use delete_sandbox_now instead.
            return
        resource.desired_state = "DELETED"
        resource.next_reconcile_at = datetime.now(UTC)
        control_db.commit()


def delete_sandbox_now(db: Session, sandbox_id: str) -> None:
    resource = db.scalar(
        select(ManagedSandbox).where(ManagedSandbox.id == sandbox_id).with_for_update()
    )
    if resource is None:
        raise not_found("managed_sandbox", sandbox_id)
    resource.desired_state = "DELETED"
    resource.observed_state = "DELETING"
    provider = DockerSandboxProvider(get_settings())
    try:
        provider.delete(resource)
    except DomainError as exc:
        _error(resource, exc)
        raise
    # Do not rely on the database's ON DELETE SET NULL here. Older production
    # databases can legitimately lack that FK action, and SQLAlchemy does not
    # infer it from the model. Once the provider has confirmed physical
    # deletion, detach every immutable generation explicitly before deleting
    # the replaceable sandbox ledger row. This also lets the Runtime Session
    # deletion guard observe the real post-provider state in the same UoW.
    db.execute(
        update(RuntimeGeneration)
        .where(RuntimeGeneration.managed_runtime_id == resource.id)
        .values(managed_runtime_id=None)
    )
    # The deletion intent remains durable until the external resource is gone.
    # Once Docker confirms cleanup, absence of the ledger row is authoritative.
    db.delete(resource)


def delete_flow_run_runtimes_now(db: Session, flow_run_id: str) -> None:
    """Delete every physical generation owned by one explicitly deleted FlowRun."""

    sandbox_ids = list(
        db.scalars(
            select(ManagedSandbox.id).where(
                ManagedSandbox.kind == "AGENT_RUNTIME",
                (
                    (ManagedSandbox.owner_type == "FLOW_RUN")
                    & (ManagedSandbox.owner_id == flow_run_id)
                )
                | (
                    ManagedSandbox.id.in_(
                        select(RuntimeGeneration.managed_runtime_id)
                        .join(
                            FlowRunRuntime,
                            FlowRunRuntime.id == RuntimeGeneration.runtime_session_id,
                        )
                        .where(
                            FlowRunRuntime.flow_run_id == flow_run_id,
                            RuntimeGeneration.managed_runtime_id.is_not(None),
                        )
                    )
                ),
            )
        )
    )
    for sandbox_id in sandbox_ids:
        delete_sandbox_now(db, sandbox_id)
    DockerSandboxProvider(get_settings()).delete_flow_run_runtime_network(flow_run_id)
    db.flush()
    # Historical cleanup may have lost the ManagedSandbox ledger row while
    # leaving the immutable generation reference behind.  Such a reference is
    # not live compute and must not block terminal FlowRun deletion; real rows
    # remain protected by delete_flow_run_runtime_session below.
    runtime_session_ids = select(FlowRunRuntime.id).where(FlowRunRuntime.flow_run_id == flow_run_id)
    db.execute(
        update(RuntimeGeneration)
        .where(
            RuntimeGeneration.runtime_session_id.in_(runtime_session_ids),
            RuntimeGeneration.managed_runtime_id.is_not(None),
            ~exists(
                select(ManagedSandbox.id).where(
                    ManagedSandbox.id == RuntimeGeneration.managed_runtime_id
                )
            ),
        )
        .values(managed_runtime_id=None)
    )
    db.flush()
    delete_flow_run_runtime_session(db, flow_run_id)


def stop_flow_run_runtimes(db: Session, flow_run_id: str, *, commit: bool = True) -> None:
    """Fence and stop every Runtime belonging to a terminal FlowRun.

    Completion and cancellation retain the externally persisted Workspace and
    OpenHands state for audit/read-only recovery, but must not leave an Agent
    Server container consuming resources indefinitely.  Permanent FlowRun
    deletion remains the only path that removes the allocation and its state.
    """

    cancelling_attempt = db.scalar(
        select(NodeAttempt.id)
        .join(NodeRun, NodeRun.id == NodeAttempt.node_run_id)
        .where(
            NodeRun.flow_run_id == flow_run_id,
            NodeAttempt.state == AttemptState.CANCELLED,
            NodeAttempt.runtime_phase.in_(("CANCELLING", "CANCEL_FAILED")),
        )
        .limit(1)
    )
    if cancelling_attempt is not None:
        raise DomainError(
            "FLOW_RUN_RUNTIME_STOP_PENDING",
            "Runtime cancellation must settle before terminal Runtime stop",
            409,
            {"flow_run_id": flow_run_id, "attempt_id": cancelling_attempt},
        )

    sessions = list(
        db.scalars(
            select(FlowRunRuntime)
            .where(FlowRunRuntime.flow_run_id == flow_run_id)
            .with_for_update()
        )
    )
    if not sessions:
        if commit:
            db.commit()
        else:
            db.flush()
        return

    targets: list[tuple[FlowRunRuntime, RuntimeGeneration, ManagedSandbox]] = []
    stopped_at = datetime.now(UTC)
    for session in sessions:
        if session.status == "DELETING":
            continue
        if (
            session.memory_read_hold_until is not None
            and session.memory_read_hold_until > stopped_at
        ):
            # A personal-memory synchronization has explicitly revived this
            # terminal Runtime only to read its persisted formal events.  Do
            # not race that bounded read with the normal compute reclamation;
            # maintenance will enqueue this stop again once the hold expires.
            continue
        session.status = "STOPPED"
        session.stopped_at = stopped_at
        session.row_version += 1
        session.updated_at = stopped_at
        if session.active_generation is None:
            continue
        generation = db.scalar(
            select(RuntimeGeneration)
            .where(
                RuntimeGeneration.runtime_session_id == session.id,
                RuntimeGeneration.generation == session.active_generation,
            )
            .with_for_update()
        )
        if generation is None or generation.managed_runtime_id is None:
            continue
        resource = db.scalar(
            select(ManagedSandbox)
            .where(ManagedSandbox.id == generation.managed_runtime_id)
            .with_for_update()
        )
        if resource is None:
            continue
        resource.desired_state = "STOPPED"
        resource.next_reconcile_at = stopped_at
        if generation.state != "STOPPED":
            targets.append((session, generation, resource))

    # Publish the fence before Docker I/O.  A failed drain rolls back the task
    # transaction and retries; a successful drain can never be routed new work.
    db.flush()
    provider = DockerSandboxProvider(get_settings())
    for _session, generation, resource in targets:
        result = provider.drain(resource)
        generation.state = "STOPPED"
        generation.stopped_at = datetime.now(UTC)
        generation.row_version += 1
        resource.observed_state = "STOPPED"
        resource.last_error_code = None
        resource.last_error_detail = None
        if not result.graceful:
            resource.last_error_detail = "Runtime stopped after an ungraceful drain"
    if commit:
        db.commit()
    else:
        db.flush()


def hold_terminal_runtime_for_memory_read(
    db: Session, *, runtime_session_id: str, hold_seconds: int = 300
) -> None:
    """Keep one stopped terminal Runtime alive long enough for a read-only hydration.

    This is deliberately a short, lease-like control-plane hold.  It neither
    grants conversation write authority nor changes the FlowRun terminal
    state.  The normal terminal-stop maintenance task resumes after expiry.
    """

    if hold_seconds < 30 or hold_seconds > 900:
        raise ValueError("Memory Runtime read hold must be between 30 and 900 seconds")
    session = db.scalar(
        select(FlowRunRuntime)
        .where(FlowRunRuntime.id == runtime_session_id)
        .with_for_update()
    )
    if session is None or session.status != "STOPPED":
        raise DomainError(
            "RUNTIME_SESSION_NOT_ACTIVE",
            "The terminal Runtime cannot be prepared for memory synchronization",
            409,
            {"runtime_session_id": runtime_session_id},
        )
    expires_at = datetime.now(UTC) + timedelta(seconds=hold_seconds)
    if session.memory_read_hold_until is None or session.memory_read_hold_until < expires_at:
        session.memory_read_hold_until = expires_at
        session.row_version += 1
        session.updated_at = datetime.now(UTC)
    db.flush()


def request_delete(db: Session, sandbox_id: str) -> None:
    resource = db.get(ManagedSandbox, sandbox_id)
    if resource is None:
        return
    if resource.owner_type in _PERSISTENT_RUNTIME_OWNER_TYPES:
        return
    resource.desired_state = "DELETED"
    resource.next_reconcile_at = datetime.now(UTC)


def owner_has_live_sandbox(db: Session, *, owner_type: str, owner_id: str) -> bool:
    """Return whether an owner still has a non-deleted managed resource."""

    return (
        db.scalar(
            select(ManagedSandbox.id).where(
                ManagedSandbox.owner_type == owner_type,
                ManagedSandbox.owner_id == owner_id,
            )
        )
        is not None
    )


def image_has_live_sandbox(db: Session, *, reference: str, digest: str) -> bool:
    """Return whether a non-deleted sandbox still depends on an image."""

    return (
        db.scalar(
            select(ManagedSandbox.id).where(
                ManagedSandbox.image_reference.in_([reference, digest]),
            )
        )
        is not None
    )


def environment_has_live_sandbox(db: Session, *, environment_id: str) -> bool:
    """Return whether an environment still owns a non-deleted sandbox."""

    return (
        db.scalar(
            select(ManagedSandbox.id).where(
                ManagedSandbox.spec_json["environment_id"].as_string() == environment_id,
            )
        )
        is not None
    )


def delete_environment_credentials(environment_id: str) -> None:
    """Delete one owned environment credential volume through the Docker provider."""

    DockerSandboxProvider(get_settings()).delete_environment_credentials(environment_id)


def _sandbox_spec_signature(resource: ManagedSandbox) -> tuple[object, ...]:
    """Fields whose change invalidates an in-flight Docker observation."""

    return (
        resource.kind,
        resource.backend,
        resource.backend_resource_name,
        resource.generation,
        resource.image_reference,
        resource.runtime_allocation_id,
        str((resource.spec_json or {}).get("runtime_allocation_relative") or ""),
        str((resource.spec_json or {}).get("project_flow_run_id") or ""),
        str((resource.spec_json or {}).get("project_allocation_id") or ""),
        str((resource.spec_json or {}).get("project_allocation_relative") or ""),
        str((resource.spec_json or {}).get("project_record_id") or ""),
        str((resource.spec_json or {}).get("workspace_relative") or ""),
    )


def _owner_is_active(
    db: Session, resource: ManagedSandbox, *, now: datetime, binding_grace_seconds: int
) -> bool:
    """Return whether the durable owner still authorizes this resource to run.

    A FlowRun Runtime is deleted only by the explicit FlowRun deletion path;
    missing allocation/Secret metadata must leave it diagnosable rather than
    infer destructive cleanup. Temporary owners use their explicit lifecycle.
    Unknown owner types fail closed after a short creation grace.
    """

    if resource.owner_type == "SETUP_SESSION":
        from flowweave.modules.environments.public import setup_sandbox_owner_is_active

        return setup_sandbox_owner_is_active(
            db,
            resource.owner_id,
            resource.id,
            created_at=resource.created_at,
            now=now,
            binding_grace_seconds=binding_grace_seconds,
        )
    if resource.owner_type in {"FLOW_RUN", "FLOW_NODE_ATTEMPT"}:
        return True
    if resource.owner_type == "AGENT_WORKSPACE":
        from flowweave.modules.agent_workspaces.public import (
            agent_workspace_owner_is_active,
        )

        return agent_workspace_owner_is_active(db, resource.owner_id)
    if resource.owner_type in {"ATTEMPT", "CONVERSATION"}:
        # These are legacy pre-FR-03 ownership modes. New code cannot create
        # them; reconciliation only drains and deletes any remaining resource.
        return False
    if resource.owner_type == "CAPABILITY_VALIDATION":
        from flowweave.modules.catalog.public import capability_validation_owner_is_active

        return capability_validation_owner_is_active(db, resource.owner_id)
    if resource.owner_type == "MCP_OAUTH_AUTHORIZATION":
        from flowweave.modules.catalog.public import (
            mcp_oauth_authorization_owner_is_active,
        )

        return mcp_oauth_authorization_owner_is_active(db, resource.owner_id)
    return resource.created_at + timedelta(seconds=binding_grace_seconds) > now


def _claim_reconcile_batch(
    connection: Connection,
    *,
    now: datetime,
    batch_size: int,
    interval_seconds: int,
    binding_grace_seconds: int,
) -> tuple[list[ManagedSandbox], int]:
    """Claim due rows in one short transaction and return detached snapshots."""

    expired = 0
    with Session(bind=connection, expire_on_commit=False) as control_db:
        resources = list(
            control_db.scalars(
                select(ManagedSandbox)
                .where(
                    ManagedSandbox.next_reconcile_at <= now,
                )
                .order_by(ManagedSandbox.next_reconcile_at, ManagedSandbox.created_at)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        )
        for resource in resources:
            owner_active = _owner_is_active(
                control_db,
                resource,
                now=now,
                binding_grace_seconds=binding_grace_seconds,
            )
            owner_inactive = not owner_active
            idle_expired = (
                resource.kind == "AGENT_RUNTIME"
                and resource.owner_type not in _PERSISTENT_RUNTIME_OWNER_TYPES
                and resource.idle_expires_at is not None
                and resource.idle_expires_at <= now
            )
            # Temporary compute retains an absolute safety boundary. FlowRun
            # compute follows the explicit Run lifecycle instead of a wall clock.
            hard_expired = (
                resource.owner_type not in _PERSISTENT_RUNTIME_OWNER_TYPES
                and resource.hard_expires_at <= now
            )
            if (hard_expired or idle_expired or owner_inactive) and (
                resource.desired_state != "DELETED"
            ):
                resource.desired_state = "DELETED"
                expired += 1
            # This is a crash-safe claim, not a long-lived lease. A process
            # failure makes the row eligible again after one normal interval.
            resource.next_reconcile_at = now + timedelta(seconds=interval_seconds)
        control_db.commit()
        control_db.expunge_all()
    return resources, expired


def _perform_reconcile(
    provider: DockerSandboxProvider,
    resource: ManagedSandbox,
    *,
    runtime_secret_key: str | None,
) -> _ReconcileOutcome:
    """Perform Docker I/O using only a detached, immutable ledger snapshot."""

    try:
        observation = provider.inspect(resource.backend_resource_name)
        if resource.desired_state == "DELETED":
            if observation is not None and observation.resource_id != resource.id:
                return _ReconcileOutcome("CONFLICT", observation)
            # Deletion covers every deterministic auxiliary resource, not only
            # the container. A Runtime container may disappear before its
            # per-sandbox network, so always execute the idempotent resource
            # deletion path even when container inspect returns None.
            provider.delete(resource)
            return _ReconcileOutcome("DELETED")
        if resource.desired_state == "STOPPED":
            if observation is not None and observation.resource_id != resource.id:
                return _ReconcileOutcome("CONFLICT", observation)
            # A paused FlowRun deliberately keeps its container and persistent
            # allocation. Reconciliation must never start it again.
            return _ReconcileOutcome("STOPPED", observation)
        if observation is not None and observation.resource_id != resource.id:
            return _ReconcileOutcome("CONFLICT", observation)
        if (
            observation is None
            and resource.kind == "AGENT_RUNTIME"
            and resource.owner_type in _PERSISTENT_RUNTIME_OWNER_TYPES
        ):
            return _ReconcileOutcome("RUNTIME_LOST")
        observation = provider.ensure_running(resource, runtime_secret_key=runtime_secret_key)
        return _ReconcileOutcome("RUNNING", observation)
    except DomainError as exc:
        if exc.code == "SANDBOX_BACKEND_UNAVAILABLE":
            # A remote Runtime Provider may be recreated or briefly unavailable
            # while the Docker container it governs keeps running.  Do not turn
            # a last-known-good observation into a false Runtime loss: the
            # normal, short reconciliation interval will verify it again when
            # the provider returns.
            return _ReconcileOutcome("BACKEND_UNAVAILABLE", error=exc)
        return _ReconcileOutcome("ERROR", error=exc)


def _apply_reconcile_outcome(
    connection: Connection,
    snapshot: ManagedSandbox,
    outcome: _ReconcileOutcome,
    *,
    now: datetime,
    interval_seconds: int,
) -> tuple[int, int]:
    """Conditionally persist an observation without overwriting newer intent."""

    deleted = errors = 0
    with Session(bind=connection, expire_on_commit=False) as control_db:
        current = control_db.scalar(
            select(ManagedSandbox).where(ManagedSandbox.id == snapshot.id).with_for_update()
        )
        if current is None:
            control_db.commit()
            return deleted, errors

        if _sandbox_spec_signature(current) != _sandbox_spec_signature(snapshot):
            # The Docker result belongs to an older immutable specification.
            # Never project it onto the newer row.
            current.next_reconcile_at = now
            control_db.commit()
            return deleted, errors

        if outcome.kind == "DELETED":
            if current.desired_state == "DELETED":
                # A physical Sandbox row is replaceable whereas generation
                # identity is retained for audit. Detach explicitly before
                # deletion because historical databases can lack the FK's
                # ON DELETE SET NULL action. Reconciliation deletes physical
                # Sandboxes for both FlowRun and Agent Workspace Runtimes.
                control_db.execute(
                    update(RuntimeGeneration)
                    .where(RuntimeGeneration.managed_runtime_id == current.id)
                    .values(managed_runtime_id=None)
                )
                from flowweave.modules.agent_workspaces.infrastructure.models import (
                    AgentWorkspaceRuntimeGeneration,
                )

                control_db.execute(
                    update(AgentWorkspaceRuntimeGeneration)
                    .where(AgentWorkspaceRuntimeGeneration.managed_runtime_id == current.id)
                    .values(managed_runtime_id=None)
                )
                control_db.delete(current)
                deleted = 1
            else:
                # Resurrection is not a supported transition, but fail safely
                # if a future caller introduces it after physical deletion.
                current.observed_state = "PENDING"
                current.backend_resource_id = ""
                current.next_reconcile_at = now
            control_db.commit()
            return deleted, errors

        # A concurrent delete request is monotonic and always wins over an
        # older RUNNING/error observation. Reconciliation will remove the
        # resource on the next pass.
        if current.desired_state == "DELETED" and snapshot.desired_state != "DELETED":
            current.next_reconcile_at = now
            control_db.commit()
            return deleted, errors

        if outcome.kind == "STOPPED":
            current.observed_state = "STOPPED"
            # A confirmed terminal observation is just as authoritative as a
            # confirmed RUNNING observation.  Do not retain a transient
            # provider outage (or a prior stale error) after Docker has
            # successfully confirmed the intentionally stopped resource.
            current.last_error_code = None
            current.last_error_detail = None
            current.next_reconcile_at = now + timedelta(seconds=interval_seconds)
        elif outcome.kind == "RUNNING" and outcome.observation is not None:
            current.observed_state = outcome.observation.state
            current.backend_resource_id = outcome.observation.resource_identifier
            current.cleanup_attempts = 0
            current.last_error_code = None
            current.last_error_detail = None
            current.next_reconcile_at = now + timedelta(seconds=interval_seconds)
        elif outcome.kind == "CONFLICT":
            current.observed_state = "ERROR"
            current.last_error_code = "SANDBOX_RESOURCE_CONFLICT"
            current.last_error_detail = "Docker labels do not match the sandbox ledger"
            current.next_reconcile_at = now + timedelta(seconds=interval_seconds)
            errors = 1
        elif outcome.kind == "RUNTIME_LOST":
            current.observed_state = "ERROR"
            current.last_error_code = "SANDBOX_RUNTIME_LOST"
            current.last_error_detail = (
                "The bound Agent Runtime resource no longer exists and cannot be "
                "recreated without losing its conversation state"
            )
            current.next_reconcile_at = now + timedelta(seconds=interval_seconds)
            errors = 1
        elif outcome.kind == "BACKEND_UNAVAILABLE" and outcome.error is not None:
            # Preserve the last trustworthy observed state and avoid the
            # exponential cleanup backoff. The next normal reconcile will
            # either restore a fresh RUNNING observation or prove a real loss.
            current.last_error_code = outcome.error.code
            current.last_error_detail = outcome.error.message
            current.next_reconcile_at = now + timedelta(seconds=interval_seconds)
            errors = 1
        elif outcome.error is not None:
            _error(current, outcome.error)
            errors = 1
        runtime_replacement_required = outcome.kind in {"RUNTIME_LOST", "CONFLICT"}
        if (
            errors
            and runtime_replacement_required
            and current.kind == "AGENT_RUNTIME"
            and current.owner_type == "FLOW_RUN"
        ):
            active_session = control_db.scalar(
                select(FlowRunRuntime)
                .join(
                    RuntimeGeneration,
                    (RuntimeGeneration.runtime_session_id == FlowRunRuntime.id)
                    & (RuntimeGeneration.generation == FlowRunRuntime.active_generation),
                )
                .where(
                    FlowRunRuntime.flow_run_id == current.owner_id,
                    FlowRunRuntime.status == "ACTIVE",
                    RuntimeGeneration.managed_runtime_id == current.id,
                    RuntimeGeneration.generation == current.generation,
                )
                .with_for_update()
            )
            if active_session is not None:
                # Freeze new routing in the same transaction that records the
                # failed observation; the durable task then owns replacement.
                active_session.status = "RECONNECTING"
                active_session.row_version += 1
                active_session.updated_at = now
                enqueue_flow_run_runtime_replacement(
                    control_db,
                    flow_run_id=current.owner_id,
                    failed_generation=current.generation,
                    reason=current.last_error_code or "RUNTIME_HEALTH_FAILED",
                )
        elif (
            errors
            and runtime_replacement_required
            and current.kind == "AGENT_RUNTIME"
            and current.owner_type == "AGENT_WORKSPACE"
        ):
            from flowweave.modules.agent_workspaces.public import (
                mark_agent_workspace_runtime_lost,
            )

            mark_agent_workspace_runtime_lost(control_db, current.owner_id, current.id)
        elif (
            errors
            and runtime_replacement_required
            and current.kind == "AGENT_RUNTIME"
            and current.owner_type == "FLOW_NODE_ATTEMPT"
        ):
            # Governed parents use the durable replacement lifecycle. Legacy
            # Attempts retain their existing cleanup/access recovery path.
            active_session = control_db.scalar(
                select(FlowRunRuntime)
                .join(
                    RuntimeGeneration,
                    (RuntimeGeneration.runtime_session_id == FlowRunRuntime.id)
                    & (RuntimeGeneration.generation == FlowRunRuntime.active_generation),
                )
                .where(
                    FlowRunRuntime.node_attempt_id == current.owner_id,
                    RuntimeGeneration.managed_runtime_id == current.id,
                    RuntimeGeneration.generation == current.generation,
                )
                .with_for_update()
            )
            if active_session is not None and active_session.status == "ACTIVE":
                active_session.status = "RECONNECTING"
                active_session.row_version += 1
                active_session.updated_at = now
            if active_session is not None and _has_governed_parent(control_db, active_session.id):
                enqueue_flow_run_runtime_replacement(
                    control_db,
                    flow_run_id=active_session.flow_run_id,
                    node_attempt_id=current.owner_id,
                    failed_generation=current.generation,
                    reason=current.last_error_code or "RUNTIME_HEALTH_FAILED",
                )
            else:
                current.desired_state = "DELETED"
                current.next_reconcile_at = now
        control_db.commit()
    return deleted, errors


def _reconcile_orphans(
    connection: Connection,
    provider: DockerSandboxProvider,
    *,
    now: datetime,
    grace_seconds: int,
) -> tuple[int, int]:
    """List Docker first, check ledger membership briefly, then delete outside SQL."""

    try:
        observations = provider.list_managed()
    except DomainError:
        return 0, 1
    resource_ids = {item.resource_id for item in observations if item.resource_id}
    known_ids: set[str] = set()
    if resource_ids:
        with Session(bind=connection) as control_db:
            known_ids.update(
                control_db.scalars(
                    select(ManagedSandbox.id).where(ManagedSandbox.id.in_(resource_ids))
                )
            )
            control_db.commit()

    deleted = errors = 0
    for observation in observations:
        if not observation.resource_id or observation.resource_id in known_ids:
            continue
        is_ephemeral = observation.labels.get("flowweave.lifecycle") == "ephemeral"
        eligible = (
            ephemeral_lease_is_expired(observation.labels, now=now)
            if is_ephemeral
            else DockerSandboxProvider.orphan_is_stale(observation, grace_seconds)
        )
        if not eligible:
            continue
        # A managed ledger row is normally committed before Docker is touched,
        # but re-check immediately before deletion so an operator repair or a
        # concurrent recovery cannot turn an earlier orphan observation into a
        # destructive stale decision. Docker ownership labels are verified once
        # more by delete_orphan after this database check.
        with Session(bind=connection) as control_db:
            now_known = control_db.get(ManagedSandbox, observation.resource_id) is not None
            control_db.commit()
        if now_known:
            continue
        try:
            provider.delete_orphan(observation)
            deleted += 1
        except DomainError:
            errors += 1
    return deleted, errors


def reconcile_managed_sandboxes(db: Session) -> ReconcileReport:
    """Converge the ledger without holding a SQL transaction during Docker I/O."""

    settings = get_settings()
    provider = DockerSandboxProvider(settings)
    if not provider.control_enabled():
        return ReconcileReport()
    engine = _control_engine(db)
    lock_key = f"SANDBOX_RECONCILE:{settings.sandbox_manager_scope}"
    with engine.connect() as connection:
        lock_id = connection.scalar(select(func.hashtextextended(lock_key, 0)))
        if lock_id is None:
            raise RuntimeError("Could not derive the sandbox reconciliation lock")
        lock_acquired = connection.scalar(select(func.pg_try_advisory_lock(lock_id)))
        connection.commit()
        if lock_acquired is not True:
            return ReconcileReport()
        try:
            now = datetime.now(UTC)
            resources, expired = _claim_reconcile_batch(
                connection,
                now=now,
                batch_size=settings.sandbox_reconcile_batch_size,
                interval_seconds=settings.sandbox_reconcile_seconds,
                binding_grace_seconds=(
                    settings.terminal_environment_start_timeout_seconds
                    + settings.sandbox_orphan_grace_seconds
                ),
            )
            deleted = errors = 0
            for snapshot in resources:
                runtime_secret_key = None
                try:
                    if snapshot.runtime_allocation_id is not None:
                        with Session(bind=connection) as secret_db:
                            runtime_secret_key = resolve_runtime_secret(
                                secret_db, snapshot.runtime_allocation_id
                            )
                            secret_db.commit()
                    elif snapshot.agent_workspace_allocation_id is not None:
                        from flowweave.modules.agent_workspaces.public import (
                            resolve_agent_workspace_runtime_secret,
                        )

                        with Session(bind=connection) as secret_db:
                            runtime_secret_key = resolve_agent_workspace_runtime_secret(
                                secret_db, snapshot.agent_workspace_allocation_id
                            )
                            secret_db.commit()
                    outcome = _perform_reconcile(
                        provider,
                        snapshot,
                        runtime_secret_key=runtime_secret_key,
                    )
                except DomainError as exc:
                    outcome = _ReconcileOutcome("ERROR", error=exc)
                item_deleted, item_errors = _apply_reconcile_outcome(
                    connection,
                    snapshot,
                    outcome,
                    now=now,
                    interval_seconds=settings.sandbox_reconcile_seconds,
                )
                deleted += item_deleted
                errors += item_errors
            orphans_deleted, orphan_errors = _reconcile_orphans(
                connection,
                provider,
                now=now,
                grace_seconds=settings.sandbox_orphan_grace_seconds,
            )
            errors += orphan_errors
            return ReconcileReport(len(resources), deleted, expired, orphans_deleted, errors)
        finally:
            try:
                if connection.in_transaction():
                    connection.rollback()
                connection.scalar(select(func.pg_advisory_unlock(lock_id)))
                connection.commit()
            finally:
                # PostgreSQL session advisory locks survive COMMIT and a
                # SQLAlchemy QueuePool returns the same physical connection to
                # later maintenance passes.  An interrupted/re-entrant unlock
                # could otherwise strand the global reconcile lock on an idle
                # pooled session indefinitely.  This control connection owns
                # no caller transaction, so invalidate it after every acquired
                # lock to guarantee the server session (and every lock count)
                # is released before the connection can be reused.
                connection.invalidate()


def sandbox_dict(item: ManagedSandbox) -> dict[str, Any]:
    return {
        "id": item.id,
        "kind": item.kind,
        "owner_type": item.owner_type,
        "owner_id": item.owner_id,
        "backend": item.backend,
        "backend_resource_name": item.backend_resource_name,
        "desired_state": item.desired_state,
        "observed_state": item.observed_state,
        "image_reference": item.image_reference,
        "hard_expires_at": item.hard_expires_at.isoformat(),
        "last_error_code": item.last_error_code,
        "last_error_detail": item.last_error_detail,
    }


def sandbox_snapshot(db: Session, sandbox_id: str | None) -> dict[str, Any] | None:
    """Return a stable cross-module view of one managed sandbox."""

    if not sandbox_id:
        return None
    item = db.get(ManagedSandbox, sandbox_id)
    if item is None:
        return None
    return {
        **sandbox_dict(item),
        "generation": item.generation,
        "spec": dict(item.spec_json or {}),
        "created_at": item.created_at,
        "next_reconcile_at": item.next_reconcile_at,
    }


def latest_runtime_sandbox_snapshot(
    db: Session, *, owner_type: str, owner_id: str
) -> dict[str, Any] | None:
    """Return the newest Agent Runtime sandbox owned by an aggregate."""

    item = db.scalar(
        select(ManagedSandbox)
        .where(
            ManagedSandbox.kind == "AGENT_RUNTIME",
            ManagedSandbox.owner_type == owner_type,
            ManagedSandbox.owner_id == owner_id,
        )
        .order_by(ManagedSandbox.generation.desc())
        .limit(1)
    )
    return sandbox_snapshot(db, item.id) if item is not None else None

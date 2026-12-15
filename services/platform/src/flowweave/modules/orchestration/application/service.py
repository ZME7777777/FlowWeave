from __future__ import annotations

import base64
import copy
import hashlib
import json
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions import public as agent_sessions
from flowweave.modules.agent_sessions.application import usage as usage_projection
from flowweave.modules.agent_sessions.public import (
    AgentConversationBinding,
    AgentConversationCapability,
    AgentConversationCommand,
    AgentConversationMessageAttachment,
)
from flowweave.modules.agent_workspaces.public import (
    AgentWorkDirectory,
    AgentWorkDirectoryPath,
    AgentWorkDirectoryVersion,
)
from flowweave.modules.catalog.public import (
    describe_asset,
    hold_snapshot_memory_references,
    resolve_version,
)
from flowweave.modules.environments.public import (
    lock_referenceable_version,
    read_referenced_version,
    runtime_server_identity,
    validate_runtime_manifest,
)
from flowweave.modules.event_automations.application.service import enqueue_matching_deliveries
from flowweave.modules.flows.public import describe_flow, load_flow
from flowweave.modules.gates.public import (
    GateExecutionPlan,
    GateResult,
    execute_gate_plan,
    resolve_failure_policy,
)
from flowweave.modules.runs.application.git_settings import (
    default_git_identity,
    record_git_identity,
)
from flowweave.modules.runs.public import (
    Artifact,
    Binding,
    InputField,
    evaluate_readiness,
)
from flowweave.modules.sandboxes import public as sandboxes
from flowweave.modules.sandboxes.infrastructure.models import ManagedSandbox, RuntimeGeneration
from flowweave.modules.tasks.public import Lease, enqueue, lease_is_current
from flowweave.runtime.base import (
    RuntimeHandle,
    RuntimePendingConfirmation,
    RuntimeResult,
    StartAttemptRequest,
)
from flowweave.runtime.dependencies import get_runtime
from flowweave.runtime.manifest import (
    runtime_manifest_hash as _runtime_manifest_hash,
)
from flowweave.runtime.manifest import (
    runtime_node,
)
from flowweave.runtime.protocol_profiles import (
    FlowRunProtocolProfile,
    child_manifest_for_protocol_profile,
    llm_timeout_policy_for_flow_run_protocol_profile,
    subagent_policy_for_flow_run_protocol_profile,
)
from flowweave.runtime.request import (
    build_runtime_request,
)
from flowweave.runtime.routing import runtime_for
from flowweave.runtime.workspace import (
    ensure_node_attempt_workspace,
)
from flowweave.shared.application.transactions import (
    finish,
    register_commit_action,
    register_rollback_action,
)
from flowweave.shared.artifact_store import get_artifact_store
from flowweave.shared.domain.openhands import OpenHandsServerIdentity
from flowweave.shared.errors import DomainError, conflict, illegal, not_found
from flowweave.shared.models import (
    ArtifactVersion,
    AttemptInputBinding,
    AttemptState,
    BackgroundTask,
    CandidateOutputSet,
    EnvironmentVersion,
    FlowEdge,
    FlowNode,
    FlowRun,
    FlowRunRuntime,
    FlowRunSchedule,
    FlowRunScheduleOccurrence,
    FlowRunState,
    GateEvaluation,
    HumanAction,
    NodeAsset,
    NodeAttempt,
    NodeRun,
    NodeRunState,
    RunEvent,
    RunSnapshot,
    RuntimeConfirmationApproval,
    TaskState,
    now,
)
from flowweave.shared.schemas import (
    AgentPresetWrite,
    ArtifactWrite,
    AttemptStartWrite,
    AttemptVersionWrite,
    AutomaticRecordConfigExportWrite,
    AutomaticRecordConfigImportWrite,
    AutomaticRunCopyWrite,
    AutomaticRunDraftUpdateWrite,
    AutomaticRunDraftWrite,
    AutomaticRunLegacyPlanRecoveryWrite,
    AutomaticRunStartWrite,
    FlowRunScheduleStateWrite,
    FlowRunScheduleWrite,
    GateRemediationWrite,
    GateRetryWithProviderWrite,
    GateRiskAcceptanceWrite,
    HumanInputWrite,
    ManualAttemptOutputsWrite,
    NodeRunCopyWrite,
    NodeRunStart,
    RejectWrite,
    RunStart,
    RuntimeCancelRecoveryWrite,
    RuntimeCompletionReconciliationWrite,
    RuntimeConfirmationDecisionWrite,
    StepwiseNodeDraftStartWrite,
    StepwiseNodeDraftWrite,
    StepwiseRecordConfigExportWrite,
    StepwiseRecordConfigImportWrite,
    StepwiseRunRecordCopyWrite,
    StepwiseRunRecordWrite,
    StepwiseRuntimePortsWrite,
    SyncSnapshotWrite,
)
from flowweave.shared.settings import get_settings


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _compile_runtime_manifest(
    definition: dict[str, Any],
    *,
    server_identity: OpenHandsServerIdentity,
    protocol_profile: FlowRunProtocolProfile | str = FlowRunProtocolProfile.OH_FW_V1,
) -> dict[str, Any]:
    """Freeze node identity and the selected V3 child capability, when enabled.

    Models, selected capabilities and binding authority remain conversation-scoped.
    """

    nodes: dict[str, dict[str, str]] = {}
    raw_nodes: object = definition.get("nodes", [])
    if not isinstance(raw_nodes, list):
        raise DomainError("SNAPSHOT_INVALID", "Snapshot nodes are invalid", 409)
    for raw_node in cast(list[object], raw_nodes):
        if not isinstance(raw_node, dict):
            raise DomainError("SNAPSHOT_INVALID", "Snapshot node is invalid", 409)
        node = cast(dict[str, Any], raw_node)
        instance_key = str(node.get("instance_key") or "")
        raw_asset: object = node.get("asset")
        if not instance_key or not isinstance(raw_asset, dict):
            raise DomainError("SNAPSHOT_INVALID", "Snapshot node asset is invalid", 409)
        asset = cast(dict[str, Any], raw_asset)
        asset_id = str(node.get("node_asset_id") or asset.get("id") or "")
        if not asset_id:
            raise DomainError("SNAPSHOT_INVALID", "Snapshot node asset id is missing", 409)
        nodes[instance_key] = {"node_asset_id": asset_id}
    children = child_manifest_for_protocol_profile(protocol_profile)
    return {
        "schema_version": 3,
        **({"child_conversations": children} if children is not None else {}),
        # This is provenance for the Environment Version selected by this
        # FlowRun, not the current control-plane baseline.  A Run must never
        # claim it was frozen against a newer Agent Server than its immutable
        # Runtime image actually contains.
        "openhands_version": server_identity.package_version,
        "source_commit": server_identity.source_commit,
        "source_ref": server_identity.source_ref,
        "nodes": nodes,
    }


def _runtime_node(snapshot: RunSnapshot, instance_key: str) -> dict[str, Any]:
    return runtime_node(
        definition=snapshot.definition_json,
        manifest=snapshot.runtime_manifest_json or {},
        expected_hash=snapshot.runtime_manifest_hash,
        snapshot_id=snapshot.id,
        instance_key=instance_key,
    )


def _event(
    db: Session,
    run_id: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
    node_run_id: str | None = None,
    attempt_id: str | None = None,
) -> None:
    event = RunEvent(
        flow_run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
        event_type=event_type,
        payload_json=payload or {},
    )
    db.add(event)
    db.flush()
    enqueue_matching_deliveries(db, event)
    from flowweave.modules.cases.public import record_case_execution_event

    record_case_execution_event(db, event)
    if event_type in {
        "NODE_RUN_COMPLETED",
        "RUNTIME_FAILED",
        "FLOW_RUN_COMPLETED",
        "FLOW_RUN_CANCELLED",
    }:
        from flowweave.modules.cases.public import project_flow_run_event

        project_flow_run_event(
            db,
            run_id,
            event_type,
            node_run_id=node_run_id,
            node_attempt_id=attempt_id,
            payload=event.payload_json,
            run_event_cursor=event.cursor,
        )


def _action(
    db: Session,
    run_id: str,
    action_type: str,
    key: str,
    payload: dict[str, Any] | None = None,
    node_run_id: str | None = None,
    attempt_id: str | None = None,
) -> HumanAction:
    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == key))
    if existing:
        return existing
    item = HumanAction(
        flow_run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
        action_type=action_type,
        idempotency_key=key,
        payload_json=payload or {},
    )
    db.add(item)
    db.flush()
    return item


def _snapshot_definition(
    db: Session, flow_id: str, *, environment_version_id: str | None = None
) -> dict[str, Any]:
    definition = describe_flow(db, load_flow(db, flow_id))
    if environment_version_id is not None:
        definition["environment_version_id"] = environment_version_id
    for node in definition["nodes"]:
        asset = db.get(NodeAsset, node["node_asset_id"])
        if not asset:
            raise not_found("node_asset", node["node_asset_id"])
        node["asset"] = describe_asset(db, asset)
    return definition


def _node(snapshot: RunSnapshot, instance_key: str) -> dict[str, Any]:
    for item in snapshot.definition_json["nodes"]:
        if item["instance_key"] == instance_key:
            return item
    raise not_found("flow_node_snapshot", instance_key)


def _reachable_node_keys(definition: dict[str, Any], start_node_key: str) -> list[str]:
    ordered = [str(item.get("instance_key") or "") for item in definition.get("nodes", [])]
    known = {key for key in ordered if key}
    if start_node_key not in known:
        raise not_found("flow_node_snapshot", start_node_key)
    targets: dict[str, list[str]] = {key: [] for key in known}
    for edge in definition.get("edges", []):
        source = str(edge.get("source_instance_key") or "")
        target = str(edge.get("target_instance_key") or "")
        if source in known and target in known and target not in targets[source]:
            targets[source].append(target)
    reached: set[str] = set()
    pending = [start_node_key]
    while pending:
        current = pending.pop(0)
        if current in reached:
            continue
        reached.add(current)
        pending.extend(targets[current])
    return [key for key in ordered if key in reached]


def _freeze_draft_agent_preset(db: Session, raw: dict[str, Any]) -> dict[str, Any]:
    config = agent_sessions.resolve_session_config(
        db,
        model_provider_id=raw.get("model_provider_id"),
        model_name=raw.get("model_name"),
        reasoning_effort=raw.get("reasoning_effort"),
        fallback_models=tuple(raw.get("fallback_models") or ()),
        capability_version_ids=tuple(raw.get("capability_version_ids") or ()),
    )
    return {
        "model_provider_id": config.model_provider_id,
        "model_name": config.model_name,
        "reasoning_effort": config.reasoning_effort,
        "fallback_models": [item.as_dict() for item in config.fallback_models],
        "node_context_enabled": bool(raw.get("node_context_enabled")),
        "node_context_prompt": raw.get("node_context_prompt"),
        "capability_version_ids": [item.version_id for item in config.capabilities],
        "capabilities": [
            {
                "version_id": item.version_id,
                "capability_type": item.capability_type,
                "capability_key": item.capability_key,
                "digest": item.digest,
            }
            for item in config.capabilities
        ],
    }


def _freeze_automatic_plan(
    db: Session,
    run: FlowRun,
    definition: dict[str, Any],
    *,
    start_node_key: str,
    node_plans: dict[str, Any],
) -> dict[str, Any]:
    reachable = _reachable_node_keys(definition, start_node_key)
    known_nodes = {
        str(item.get("instance_key") or ""): cast(dict[str, Any], item)
        for item in definition.get("nodes", [])
    }
    unknown = sorted(set(node_plans) - set(known_nodes))
    if unknown:
        raise DomainError(
            "AUTOMATION_PLAN_NODE_INVALID",
            "Automatic plan contains nodes outside the frozen Flow",
            422,
            {"node_keys": unknown},
        )
    unreachable = sorted(set(node_plans) - set(reachable))
    if unreachable:
        raise DomainError(
            "AUTOMATION_PLAN_NODE_UNREACHABLE",
            "Automatic plan contains nodes outside the selected start node's reachable flow",
            422,
            {"node_keys": unreachable},
        )
    frozen_nodes: dict[str, Any] = {}
    for node_key, plan_model in node_plans.items():
        raw = plan_model.model_dump(mode="json")
        node = known_nodes[node_key]
        asset = cast(dict[str, Any], node.get("asset") or {})
        input_types = {
            str(item.get("field_key") or ""): str(item.get("data_type") or "")
            for item in asset.get("inputs", [])
        }
        unknown_inputs = sorted(
            (set(raw["artifact_ids"]) | set(raw["input_urls"])) - set(input_types)
        )
        if unknown_inputs:
            raise DomainError(
                "AUTOMATION_PLAN_INPUT_INVALID",
                "Automatic plan input is not declared by the target node",
                422,
                {"node_key": node_key, "field_keys": unknown_inputs},
            )
        duplicate_inputs = sorted(set(raw["artifact_ids"]) & set(raw["input_urls"]))
        if duplicate_inputs:
            raise DomainError(
                "AUTOMATION_PLAN_INPUT_INVALID",
                "Automatic plan input has more than one configured source",
                422,
                {"node_key": node_key, "field_keys": duplicate_inputs},
            )
        non_url_inputs = sorted(
            field_key for field_key in raw["input_urls"] if input_types[field_key] != "URL"
        )
        if non_url_inputs:
            raise DomainError(
                "AUTOMATION_PLAN_INPUT_INVALID",
                "Automatic plan URL input does not match the declared input type",
                422,
                {"node_key": node_key, "field_keys": non_url_inputs},
            )
        _validate_input_bindings(db, run, node, dict(raw["artifact_ids"]))
        frozen_gates: list[dict[str, Any]] = []
        for gate in raw["gates"]:
            gate_preset = dict(gate["agent_preset"])
            gate_config = agent_sessions.resolve_session_config(
                db,
                model_provider_id=gate_preset.get("model_provider_id"),
                model_name=gate_preset.get("model_name"),
                reasoning_effort=gate_preset.get("reasoning_effort"),
                fallback_models=(),
                capability_version_ids=(),
            )
            frozen_gates.append(
                {
                    # ``GateWrite`` is deliberately an editable authoring
                    # shape, so it has no persisted identity. An automatic
                    # plan is different: it is the immutable policy snapshot
                    # used by a later Attempt and every sidecar/audit record
                    # needs a stable policy key.
                    "id": str(uuid4()),
                    **gate,
                    "agent_preset": {
                        "model_provider_id": gate_config.model_provider_id,
                        "model_name": gate_config.model_name,
                        "reasoning_effort": gate_config.reasoning_effort,
                    },
                }
            )
        frozen_nodes[node_key] = {
            "startup_prompt": raw["startup_prompt"],
            "agent_preset": _freeze_draft_agent_preset(db, dict(raw["agent_preset"])),
            "gates": frozen_gates,
            "artifact_ids": dict(raw["artifact_ids"]),
            "input_urls": dict(raw["input_urls"]),
        }
    issues: list[dict[str, str]] = []
    for key in reachable:
        if key not in frozen_nodes:
            issues.append(
                {
                    "code": "NODE_PLAN_REQUIRED",
                    "node_key": key,
                    "message": "请配置此节点的自动执行预设",
                }
            )
    for node_key, node_plan in frozen_nodes.items():
        node = known_nodes[node_key]
        asset = cast(dict[str, Any], node.get("asset") or {})
        declared_inputs = {
            str(field.get("field_key") or "")
            for field in cast(list[dict[str, Any]], asset.get("inputs") or [])
            if str(field.get("field_key") or "")
        }
        mapped_inputs = {
            str(mapping.get("target_input_key") or "")
            for mapping in definition.get("port_mappings", [])
            if str(mapping.get("target_instance_key") or "") == node_key
            and str(mapping.get("source_instance_key") or "") in reachable
        }
        explicit_inputs = set(node_plan["artifact_ids"]) | set(node_plan["input_urls"])
        missing_inputs = sorted(declared_inputs - mapped_inputs - explicit_inputs)
        if missing_inputs:
            issues.append(
                {
                    "code": "NODE_INPUT_REQUIRED",
                    "node_key": node_key,
                    "message": f"请配置未映射输入：{', '.join(missing_inputs)}",
                }
            )
    return {
        "git_identity": record_git_identity(run),
        "status": "DRAFT",
        "start_node_key": start_node_key,
        "reachable_node_keys": reachable,
        "node_plans": frozen_nodes,
        "readiness": {
            "ready": not issues,
            "issues": issues,
        },
    }


def _run(db: Session, run_id: str) -> FlowRun:
    item = db.get(FlowRun, run_id)
    if not item:
        raise not_found("flow_run", run_id)
    return item


def _next_flow_run_number(db: Session, flow_definition_id: str, *, top_level: bool) -> int:
    scope = (
        FlowRun.parent_flow_run_id.is_(None)
        if top_level
        else FlowRun.parent_flow_run_id.is_not(None)
    )
    return (
        db.scalar(
            select(func.max(FlowRun.run_no)).where(
                FlowRun.flow_definition_id == flow_definition_id,
                scope,
            )
        )
        or 0
    ) + 1


def _locked_run(db: Session, run_id: str) -> FlowRun:
    item = db.scalar(select(FlowRun).where(FlowRun.id == run_id).with_for_update())
    if not item:
        raise not_found("flow_run", run_id)
    return item


def _attempt(db: Session, attempt_id: str) -> NodeAttempt:
    item = db.get(NodeAttempt, attempt_id)
    if not item:
        raise not_found("node_attempt", attempt_id)
    return item


def _active_attempt_runtime_handle(
    db: Session,
    attempt: NodeAttempt,
    *,
    conversation_id: str | None = None,
    cursor: str | None = None,
    route_kind: str = "EXECUTION",
) -> RuntimeHandle:
    openhands_conversation_id = conversation_id or attempt.conversation_id
    if not openhands_conversation_id:
        raise DomainError(
            "RUNTIME_CONVERSATION_UNAVAILABLE",
            "The Attempt has no OpenHands Conversation identity",
            409,
            {"attempt_id": attempt.id},
        )
    flow_run_id = _node_run(db, attempt.node_run_id).flow_run_id
    binding = agent_sessions.flow_node_locator.conversation_binding(
        db,
        flow_run_id=flow_run_id,
        openhands_conversation_id=openhands_conversation_id,
    )
    if binding.node_attempt_id:
        # The physical FlowRun mount may contain many record directories. A
        # Conversation and its outputs are scoped to the logical record root,
        # never to that mount root. This is also the path supplied to
        # OpenHands for a shared FlowRun Runtime.
        workspace_root = str(
            sandboxes.node_attempt_workspace_context(
                db, flow_run_id=flow_run_id, node_attempt_id=binding.node_attempt_id
            ).runtime_working_directory
        )
    else:
        workspace_root = binding.working_directory or ""
    output_root = binding.working_directory or workspace_root
    if not output_root:
        raise DomainError(
            "RUNTIME_WORKSPACE_INVALID",
            "The Attempt Conversation has no managed workspace",
            409,
            {"attempt_id": attempt.id},
        )
    output_contract = {
        field_key: {
            "artifact_type": str(target.get("artifact_type") or "URL"),
            "workspace_root": output_root,
        }
        for field_key, raw_target in (attempt.output_targets_json or {}).items()
        if isinstance(raw_target, dict)
        for target in (cast(dict[str, Any], raw_target),)
    }
    if get_settings().runtime_adapter == "mock":
        return RuntimeHandle(
            job_id=f"mock-job-{attempt.id}",
            conversation_id=openhands_conversation_id,
            cursor=cursor,
            output_contract=output_contract,
            workspace_root=workspace_root,
        )
    return replace(
        agent_sessions.flow_node_locator.active_runtime_handle(
            db,
            flow_run_id=flow_run_id,
            openhands_conversation_id=openhands_conversation_id,
            # Runtime cursors are transport-local and are never persisted by FlowWeave.
            cursor=cursor,
            route_kind=route_kind,
        ),
        output_contract=output_contract,
    )


def _node_run(db: Session, node_run_id: str) -> NodeRun:
    item = db.get(NodeRun, node_run_id)
    if not item:
        raise not_found("node_run", node_run_id)
    return item


def _snapshot(db: Session, snapshot_id: str) -> RunSnapshot:
    item = db.get(RunSnapshot, snapshot_id)
    if not item:
        raise not_found("run_snapshot", snapshot_id)
    return item


def _active_snapshot(db: Session, run: FlowRun) -> RunSnapshot:
    if not run.active_snapshot_id:
        raise DomainError("INTERNAL_ERROR", "run has no active snapshot", 500)
    return _snapshot(db, run.active_snapshot_id)


def _artifact_dict(item: ArtifactVersion) -> dict[str, Any]:
    return {
        "id": item.id,
        "flow_run_id": item.flow_run_id,
        "producer_attempt_id": item.producer_attempt_id,
        "consumer_node_key": item.consumer_node_key,
        "field_key": item.field_key,
        "version_no": item.version_no,
        "artifact_type": item.artifact_type,
        "storage_key": item.storage_key,
        "uri": item.uri,
        "inline_content": item.inline_content,
        "content_hash": item.content_hash,
        "byte_size": item.byte_size,
        "mime_type": item.mime_type,
        "source": item.source,
        "metadata": item.metadata_json,
        "created_at": item.created_at.isoformat(),
    }


def _artifact_metadata_dict(item: ArtifactVersion) -> dict[str, Any]:
    """Project immutable Artifact metadata without returning its content."""

    return {
        "id": item.id,
        "flow_run_id": item.flow_run_id,
        "producer_attempt_id": item.producer_attempt_id,
        "consumer_node_key": item.consumer_node_key,
        "field_key": item.field_key,
        "version_no": item.version_no,
        "artifact_type": item.artifact_type,
        "uri": item.uri,
        "content_hash": item.content_hash,
        "byte_size": item.byte_size,
        "mime_type": item.mime_type,
        "source": item.source,
        "metadata": item.metadata_json,
        "created_at": item.created_at.isoformat(),
    }


@dataclass(frozen=True, slots=True)
class PreparedArtifact:
    id: str
    payload: ArtifactWrite
    inline_content: str | None
    storage_key: str | None
    content_hash: str
    byte_size: int


@dataclass(frozen=True, slots=True)
class ArtifactContentReference:
    inline_content: str | None
    storage_key: str | None
    uri: str | None
    mime_type: str
    filename: str


# Node outputs are copied into the Artifact store as immutable FlowRun inputs
# for downstream nodes. Keep this above the interactive upload limit without
# making one completion projection unbounded.
_MAX_ARTIFACT_FILE_BYTES = 100 * 1024 * 1024


def prepare_artifact(payload: ArtifactWrite, artifact_id: str | None = None) -> PreparedArtifact:
    """Write large content before the database transaction and freeze its metadata."""

    content = payload.inline_content
    encoded = (content or payload.uri or "").encode()
    identifier = artifact_id or str(uuid4())
    storage_key: str | None = None
    if content is not None and len(encoded) > get_settings().inline_artifact_limit:
        storage_key = get_artifact_store().put(f"artifacts/versions/{identifier}", encoded)
        content = None
    return PreparedArtifact(
        id=identifier,
        payload=payload,
        inline_content=content,
        storage_key=storage_key,
        content_hash=hashlib.sha256(encoded).hexdigest(),
        byte_size=len(encoded),
    )


def prepare_file_artifact(
    *,
    field_key: str,
    filename: str,
    mime_type: str,
    content: bytes,
    metadata: dict[str, Any] | None = None,
    artifact_id: str | None = None,
) -> PreparedArtifact:
    """Freeze one arbitrary uploaded file without trusting a client path."""

    safe_name = filename.strip()
    if (
        not safe_name
        or len(safe_name) > 240
        or "\x00" in safe_name
        or Path(safe_name).name != safe_name
        or "\\" in safe_name
    ):
        raise DomainError("ARTIFACT_FILE_INVALID", "Artifact filename is invalid", 422)
    if not content or len(content) > _MAX_ARTIFACT_FILE_BYTES:
        raise DomainError(
            "ARTIFACT_FILE_TOO_LARGE",
            "Artifact file must be between 1 byte and 100 MiB",
            422,
            {"max_bytes": _MAX_ARTIFACT_FILE_BYTES},
        )
    normalized_mime = mime_type.lower().strip() or "application/octet-stream"
    if len(normalized_mime) > 100:
        raise DomainError("ARTIFACT_FILE_INVALID", "Artifact MIME type is invalid", 422)
    identifier = artifact_id or str(uuid4())
    storage_key = get_artifact_store().put(f"artifacts/versions/{identifier}", content)
    merged_metadata = dict(metadata or {})
    merged_metadata["filename"] = safe_name
    payload = ArtifactWrite.model_construct(
        field_key=field_key,
        artifact_type="FILE",
        inline_content=None,
        uri=None,
        mime_type=normalized_mime,
        metadata=merged_metadata,
    )
    return PreparedArtifact(
        id=identifier,
        payload=payload,
        inline_content=None,
        storage_key=storage_key,
        content_hash=hashlib.sha256(content).hexdigest(),
        byte_size=len(content),
    )


def discard_prepared_artifacts(items: list[PreparedArtifact]) -> None:
    """Idempotently compensate objects whose database transaction did not commit."""

    store = get_artifact_store()
    for item in items:
        if item.storage_key is not None:
            store.delete(item.storage_key)


def _register_artifact(
    db: Session,
    run_id: str,
    prepared: PreparedArtifact,
    *,
    source: str = "HUMAN",
    attempt_id: str | None = None,
    consumer_node_key: str | None = None,
    runtime_completion_event_id: str | None = None,
) -> ArtifactVersion:
    payload = prepared.payload
    if runtime_completion_event_id is not None:
        existing = db.scalar(
            select(ArtifactVersion).where(
                ArtifactVersion.producer_attempt_id == attempt_id,
                ArtifactVersion.field_key == payload.field_key,
                ArtifactVersion.runtime_completion_event_id == runtime_completion_event_id,
            )
        )
        if existing is not None:
            # Preparing a FILE output already copied it to the Artifact store.
            # This duplicate formal completion owns no second version or blob.
            discard_prepared_artifacts([prepared])
            if (
                existing.content_hash != prepared.content_hash
                or existing.artifact_type != payload.artifact_type
            ):
                raise DomainError(
                    "RUNTIME_OUTPUT_PROJECTION_DRIFT",
                    "The same OpenHands completion event returned different output content",
                    409,
                    {"field": payload.field_key},
                )
            return existing
    if prepared.storage_key is not None:
        key = prepared.storage_key
        register_rollback_action(db, lambda key=key: get_artifact_store().delete(key))
    version = (
        db.scalar(
            select(func.max(ArtifactVersion.version_no)).where(
                ArtifactVersion.flow_run_id == run_id,
                ArtifactVersion.field_key == payload.field_key,
            )
        )
        or 0
    ) + 1
    item = ArtifactVersion(
        id=prepared.id,
        flow_run_id=run_id,
        producer_attempt_id=attempt_id,
        consumer_node_key=consumer_node_key,
        field_key=payload.field_key,
        version_no=version,
        runtime_completion_event_id=runtime_completion_event_id,
        artifact_type=payload.artifact_type,
        storage_key=prepared.storage_key,
        uri=payload.uri,
        inline_content=prepared.inline_content,
        content_hash=prepared.content_hash,
        byte_size=prepared.byte_size,
        mime_type=payload.mime_type,
        source=source,
        metadata_json=payload.metadata,
    )
    db.add(item)
    db.flush()
    _event(
        db,
        run_id,
        "ARTIFACT_VERSION_CREATED",
        {"artifact_id": item.id, "field_key": item.field_key, "version_no": version},
        attempt_id=attempt_id,
    )
    if attempt_id is not None:
        from flowweave.modules.cases.public import project_flow_run_artifacts

        project_flow_run_artifacts(db, run_id, artifact_id=item.id)
    if source == "RUNTIME" and attempt_id is not None:
        from flowweave.modules.cases.public import project_flow_run_observations

        project_flow_run_observations(db, run_id)
    return item


def _current_candidate_output_set(db: Session, attempt: NodeAttempt) -> CandidateOutputSet | None:
    candidate_id = getattr(attempt, "current_candidate_output_set_id", None)
    if not candidate_id:
        return None
    return db.get(CandidateOutputSet, candidate_id)


def _candidate_artifacts(
    db: Session, candidate: CandidateOutputSet | None
) -> list[ArtifactVersion]:
    if candidate is None or not candidate.artifact_ids_json:
        return []
    rows = list(
        db.scalars(
            select(ArtifactVersion).where(ArtifactVersion.id.in_(candidate.artifact_ids_json))
        )
    )
    by_id = {row.id: row for row in rows}
    return [
        by_id[artifact_id] for artifact_id in candidate.artifact_ids_json if artifact_id in by_id
    ]


def _runtime_output_growth_violations(
    db: Session,
    attempt: NodeAttempt,
    prepared_outputs: list[PreparedArtifact],
) -> list[dict[str, int | str]]:
    """Detect a bounded-window Artifact projection loop before writing rows."""

    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.runtime_output_version_window_seconds)
    violations: list[dict[str, int | str]] = []
    for prepared in prepared_outputs:
        field_key = prepared.payload.field_key
        count = int(
            db.scalar(
                select(func.count(ArtifactVersion.id)).where(
                    ArtifactVersion.producer_attempt_id == attempt.id,
                    ArtifactVersion.field_key == field_key,
                    ArtifactVersion.source == "RUNTIME",
                    ArtifactVersion.created_at >= cutoff,
                )
            )
            or 0
        )
        if count >= settings.runtime_output_version_limit:
            violations.append(
                {
                    "field_key": field_key,
                    "existing_versions": count,
                    "limit": settings.runtime_output_version_limit,
                }
            )
    return violations


def _block_runtime_output_growth(
    db: Session,
    attempt: NodeAttempt,
    prepared_outputs: list[PreparedArtifact],
    violations: list[dict[str, int | str]],
) -> None:
    """Keep the append-only history and expose a projection-loop failure."""

    discard_prepared_artifacts(prepared_outputs)
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    attempt.state = AttemptState.END_BLOCKED
    attempt.runtime_phase = "FAILED"
    attempt.error_code = "RUNTIME_OUTPUT_VERSION_LIMIT_EXCEEDED"
    attempt.error_detail = "Runtime output versions exceeded the bounded projection limit."
    attempt.state_version += 1
    run.state = FlowRunState.WAITING_HUMAN
    _event(
        db,
        run.id,
        "RUNTIME_OUTPUT_VERSION_GROWTH_BLOCKED",
        {"violations": violations},
        node_run.id,
        attempt.id,
    )


def create_artifact(db: Session, run_id: str, prepared: PreparedArtifact) -> dict[str, Any]:
    run = _run(db, run_id)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("cannot add artifact to terminal run", state=run.state)
    item = _register_artifact(db, run_id, prepared)
    finish(db)
    return _artifact_dict(item)


def create_node_input_artifact(
    db: Session,
    run_id: str,
    instance_key: str,
    prepared: PreparedArtifact,
) -> dict[str, Any]:
    """Create one direct human input tied to one snapshot node contract."""

    run = _run(db, run_id)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("cannot add input to terminal run", state=run.state)
    node = _node(_active_snapshot(db, run), instance_key)
    field_types = {field.key: field.data_type for field in _input_fields(node)}
    field_key = prepared.payload.field_key
    if field_key not in field_types or prepared.payload.artifact_type != field_types[field_key]:
        raise DomainError(
            "INPUT_BINDING_INVALID",
            "input does not match the declared node field",
            422,
            {"field": field_key},
        )
    item = _register_artifact(
        db,
        run_id,
        prepared,
        source="HUMAN_INPUT",
        consumer_node_key=instance_key,
    )
    finish(db)
    return _artifact_dict(item)


def delete_artifact(db: Session, run_id: str, artifact_id: str) -> None:
    """Delete an unbound human-provided artifact from a run's artifact pool."""

    run = _run(db, run_id)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("cannot remove artifact from terminal run", state=run.state)
    item = db.get(ArtifactVersion, artifact_id)
    if item is None or item.flow_run_id != run.id:
        raise not_found("artifact_version", artifact_id)
    if item.producer_attempt_id is not None or item.source not in {"HUMAN", "HUMAN_INPUT"}:
        raise DomainError(
            "ARTIFACT_DELETE_BLOCKED",
            "Only human-provided artifacts can be removed from the artifact pool",
            409,
            {"id": artifact_id},
        )
    plan_nodes = cast(dict[str, Any], (run.automation_plan_json or {}).get("node_plans") or {})
    plan_references = sorted(
        node_key
        for node_key, node_plan in plan_nodes.items()
        if artifact_id in set(cast(dict[str, str], node_plan.get("artifact_ids") or {}).values())
    )
    if plan_references:
        raise DomainError(
            "ARTIFACT_DELETE_BLOCKED",
            "Artifact is frozen by an automatic run draft",
            409,
            {"id": artifact_id, "node_keys": plan_references},
        )
    binding_count = (
        db.scalar(
            select(func.count())
            .select_from(AttemptInputBinding)
            .where(AttemptInputBinding.artifact_version_id == artifact_id)
        )
        or 0
    )
    if binding_count:
        raise DomainError(
            "ARTIFACT_DELETE_BLOCKED",
            "Artifact is already bound to a node attempt",
            409,
            {"id": artifact_id, "binding_count": binding_count},
        )
    storage_key = item.storage_key
    db.delete(item)
    _event(db, run.id, "ARTIFACT_VERSION_DELETED", {"artifact_id": artifact_id})
    if storage_key:
        register_commit_action(db, lambda key=storage_key: get_artifact_store().delete(key))
    finish(db)


def artifact_content_reference(db: Session, artifact_id: str) -> ArtifactContentReference:
    """Read an immutable content pointer inside a short database transaction."""

    item = db.get(ArtifactVersion, artifact_id)
    if not item:
        raise not_found("artifact_version", artifact_id)
    configured_name = str(item.metadata_json.get("filename", ""))
    filename = (
        Path(configured_name).name
        if configured_name
        else f"{item.field_key}-v{item.version_no}.txt"
    )
    return ArtifactContentReference(
        inline_content=item.inline_content,
        storage_key=item.storage_key,
        uri=item.uri,
        mime_type=item.mime_type,
        filename=filename,
    )


def list_nested_automatic_run_artifacts(
    db: Session,
    parent_run_id: str,
    run_id: str,
    *,
    page: int,
    page_size: int,
    attempt_id: str | None = None,
    artifact_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Page Artifact metadata for one scoped automatic record.

    Artifact content is intentionally excluded. Clients use the existing
    per-artifact content endpoint only after a user explicitly opens or
    downloads an item.
    """

    run = nested_automatic_run(db, parent_run_id, run_id)
    statement = select(ArtifactVersion).where(ArtifactVersion.flow_run_id == run.id)
    if attempt_id:
        attempt = _attempt(db, attempt_id)
        if _node_run(db, attempt.node_run_id).flow_run_id != run.id:
            raise not_found("node_attempt", attempt_id)
        statement = statement.where(ArtifactVersion.producer_attempt_id == attempt.id)
        candidate = _current_candidate_output_set(db, attempt)
        if candidate is not None:
            statement = statement.where(ArtifactVersion.id.in_(candidate.artifact_ids_json or []))
        elif db.scalar(
            select(func.count(ArtifactVersion.id)).where(
                ArtifactVersion.producer_attempt_id == attempt.id,
                ArtifactVersion.source == "RUNTIME",
            )
        ):
            statement = statement.where(False)
    if artifact_ids:
        statement = statement.where(ArtifactVersion.id.in_(artifact_ids))
    total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    artifacts = list(
        db.scalars(
            statement.order_by(
                ArtifactVersion.field_key,
                ArtifactVersion.version_no.desc(),
                ArtifactVersion.created_at.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return {
        "items": [_artifact_metadata_dict(item) for item in artifacts],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def duplicate_runtime_artifact_audit(
    db: Session,
    parent_run_id: str,
    run_id: str,
    *,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    """Report conservative duplicate-runtime-output candidates without mutation.

    A matching content hash is evidence worth reviewing, not proof that any
    historical Artifact can be removed.  This projection deliberately avoids
    content and storage columns, performs no Runtime I/O, and never creates a
    cleanup command.
    """

    run = nested_automatic_run(db, parent_run_id, run_id)
    candidates = (
        select(
            ArtifactVersion.producer_attempt_id.label("attempt_id"),
            ArtifactVersion.field_key.label("field_key"),
            ArtifactVersion.content_hash.label("content_hash"),
        )
        .where(
            ArtifactVersion.flow_run_id == run.id,
            ArtifactVersion.source == "RUNTIME",
            ArtifactVersion.producer_attempt_id.is_not(None),
        )
        .group_by(
            ArtifactVersion.producer_attempt_id,
            ArtifactVersion.field_key,
            ArtifactVersion.content_hash,
        )
        .having(func.count(ArtifactVersion.id) > 1)
    )
    total = int(db.scalar(select(func.count()).select_from(candidates.subquery())) or 0)
    group_rows = list(
        db.execute(
            candidates.order_by(
                ArtifactVersion.producer_attempt_id,
                ArtifactVersion.field_key,
                ArtifactVersion.content_hash,
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).mappings()
    )
    if not group_rows:
        return {
            "items": [],
            "total": total,
            "page": page,
            "page_size": page_size,
            "read_only": True,
            "cleanup": {
                "state": "CONFIRMATION_REQUIRED",
                "message": "审计仅列出候选项；不会删除任何产物、工作区或执行记录。",
            },
        }

    identities = [
        and_(
            ArtifactVersion.producer_attempt_id == row["attempt_id"],
            ArtifactVersion.field_key == row["field_key"],
            ArtifactVersion.content_hash == row["content_hash"],
        )
        for row in group_rows
    ]
    artifact_rows = list(
        db.execute(
            select(
                ArtifactVersion.id,
                ArtifactVersion.producer_attempt_id,
                ArtifactVersion.field_key,
                ArtifactVersion.version_no,
                ArtifactVersion.content_hash,
                ArtifactVersion.artifact_type,
                ArtifactVersion.byte_size,
                ArtifactVersion.mime_type,
                ArtifactVersion.runtime_completion_event_id,
                ArtifactVersion.created_at,
            )
            .where(
                ArtifactVersion.flow_run_id == run.id,
                ArtifactVersion.source == "RUNTIME",
                or_(*identities),
            )
            .order_by(ArtifactVersion.version_no, ArtifactVersion.created_at, ArtifactVersion.id)
        ).mappings()
    )
    artifact_ids = [str(row["id"]) for row in artifact_rows]
    references_by_artifact: dict[str, list[dict[str, Any]]] = {}
    if artifact_ids:
        for reference in db.execute(
            select(
                AttemptInputBinding.artifact_version_id,
                AttemptInputBinding.attempt_id,
                AttemptInputBinding.input_field_key,
                AttemptInputBinding.binding_source,
            ).where(AttemptInputBinding.artifact_version_id.in_(artifact_ids))
        ).mappings():
            references_by_artifact.setdefault(str(reference["artifact_version_id"]), []).append(
                {
                    "consumer_attempt_id": str(reference["attempt_id"]),
                    "input_field_key": str(reference["input_field_key"]),
                    "binding_source": str(reference["binding_source"]),
                }
            )
    attempt_ids = {str(row["attempt_id"]) for row in group_rows}
    attempts = {
        str(row["id"]): row
        for row in db.execute(
            select(NodeAttempt.id, NodeAttempt.node_run_id, NodeAttempt.workspace_ref)
            .join(NodeRun, NodeRun.id == NodeAttempt.node_run_id)
            .where(NodeAttempt.id.in_(attempt_ids), NodeRun.flow_run_id == run.id)
        ).mappings()
    }
    if set(attempts) != attempt_ids:
        raise DomainError(
            "AUTOMATIC_ARTIFACT_AUDIT_SCOPE_INVALID",
            "Artifact producer Attempt is outside the automatic record scope",
            409,
        )
    work_directory_counts = {
        str(row["node_attempt_id"]): int(row["count"])
        for row in db.execute(
            select(
                AgentWorkDirectory.node_attempt_id,
                func.count(AgentWorkDirectory.id).label("count"),
            )
            .where(
                AgentWorkDirectory.flow_run_id == run.id,
                AgentWorkDirectory.node_attempt_id.in_(attempt_ids),
            )
            .group_by(AgentWorkDirectory.node_attempt_id)
        ).mappings()
    }
    artifacts_by_group: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for artifact in artifact_rows:
        artifact_id = str(artifact["id"])
        key = (
            str(artifact["producer_attempt_id"]),
            str(artifact["field_key"]),
            str(artifact["content_hash"]),
        )
        artifacts_by_group.setdefault(key, []).append(
            {
                "id": artifact_id,
                "version_no": int(artifact["version_no"]),
                "artifact_type": str(artifact["artifact_type"]),
                "byte_size": int(artifact["byte_size"]),
                "mime_type": str(artifact["mime_type"]),
                "runtime_completion_event_id": artifact["runtime_completion_event_id"],
                "created_at": artifact["created_at"].isoformat(),
                "input_references": references_by_artifact.get(artifact_id, []),
            }
        )
    plan_artifact_ids = {
        str(artifact_id)
        for node_plan in cast(
            dict[str, Any], (run.automation_plan_json or {}).get("node_plans") or {}
        ).values()
        if isinstance(node_plan, dict)
        for artifact_id in cast(dict[str, Any], node_plan.get("artifact_ids") or {}).values()
    }
    items: list[dict[str, Any]] = []
    for group in group_rows:
        attempt_id = str(group["attempt_id"])
        attempt = attempts[attempt_id]
        key = (attempt_id, str(group["field_key"]), str(group["content_hash"]))
        group_artifacts = artifacts_by_group[key]
        completion_event_ids = sorted(
            {
                str(item["runtime_completion_event_id"])
                for item in group_artifacts
                if item["runtime_completion_event_id"] is not None
            }
        )
        input_reference_count = sum(len(item["input_references"]) for item in group_artifacts)
        plan_reference_ids = [
            str(item["id"]) for item in group_artifacts if str(item["id"]) in plan_artifact_ids
        ]
        cleanup_reasons = [
            "本端点只生成审计计划；本切片没有删除 Artifact、工作区、Attempt 或 FlowRun 的操作。",
            "任何后续清理都必须逐项取得显式确认，并在写入前重新验证当前引用和工作区影响。",
        ]
        if not completion_event_ids:
            cleanup_reasons.append(
                "候选缺少正式 Runtime completion identity，只能以内容哈希作为历史核验线索。"
            )
        elif len(completion_event_ids) == 1:
            cleanup_reasons.append(
                "候选共享同一正式 Runtime completion identity，"
                "但历史审计记录仍不得在未经确认时删除。"
            )
        else:
            cleanup_reasons.append(
                "候选对应多个正式 Runtime completion identity，"
                "内容哈希相同不足以判断其中任一版本为冗余。"
            )
        if input_reference_count:
            cleanup_reasons.append(
                f"候选仍有 {input_reference_count} 个 Attempt 输入绑定引用，必须保留或显式迁移。"
            )
        if plan_reference_ids:
            cleanup_reasons.append("候选仍被该自动运行的冻结计划引用，必须保留或显式更新计划。")
        if work_directory_counts.get(attempt_id, 0) or attempt["workspace_ref"]:
            cleanup_reasons.append(
                "生产 Attempt 仍记录工作区影响；Artifact 清理不能隐含删除或修改该工作区。"
            )
        items.append(
            {
                "producer_attempt_id": attempt_id,
                "producer_node_run_id": str(attempt["node_run_id"]),
                "field_key": str(group["field_key"]),
                "content_hash": str(group["content_hash"]),
                "evidence": {
                    "kind": (
                        "FORMAL_COMPLETION_ID_REPLAY"
                        if len(completion_event_ids) == 1
                        else "CONTENT_HASH_MATCH_ONLY"
                    ),
                    "runtime_completion_event_ids": completion_event_ids,
                },
                "artifacts": group_artifacts,
                "workspace_impact": {
                    "workspace_ref_recorded": bool(attempt["workspace_ref"]),
                    "work_directory_count": work_directory_counts.get(attempt_id, 0),
                },
                "cleanup": {
                    "state": "CONFIRMATION_REQUIRED",
                    "proposed_action": "NO_ACTION_IN_THIS_RELEASE",
                    "plan_reference_artifact_ids": plan_reference_ids,
                    "reasons": cleanup_reasons,
                },
            }
        )
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "read_only": True,
        "cleanup": {
            "state": "CONFIRMATION_REQUIRED",
            "message": "审计仅列出候选项；不会删除任何产物、工作区或执行记录。",
        },
    }


def read_artifact_content(reference: ArtifactContentReference) -> tuple[bytes, str, str]:
    """Read object storage after the database transaction has ended."""

    if reference.inline_content is not None:
        content = reference.inline_content.encode("utf-8")
    elif reference.storage_key:
        try:
            content = get_artifact_store().read(reference.storage_key)
        except FileNotFoundError as exc:
            raise DomainError(
                "ARTIFACT_UNAVAILABLE", "Artifact content is unavailable", 404
            ) from exc
    elif reference.uri:
        raise DomainError(
            "ARTIFACT_EXTERNAL",
            "External artifact content must be opened at its source URI",
            409,
            {"uri": reference.uri},
        )
    else:
        raise DomainError("ARTIFACT_UNAVAILABLE", "Artifact content is unavailable", 404)
    return content, reference.mime_type, reference.filename


def _runtime_input_fields(node: dict[str, Any]) -> list[dict[str, Any]]:
    asset = cast(dict[str, Any], node.get("asset") or {})
    fields = [
        dict(field)
        for field in cast(list[object], asset.get("inputs") or [])
        if isinstance(field, dict)
    ]
    extensions = node.get("runtime_port_overrides")
    if not isinstance(extensions, dict):
        return fields
    for raw in extensions.get("inputs", []):
        if not isinstance(raw, dict):
            continue
        field_key = str(raw.get("field_key") or "")
        data_type = str(raw.get("data_type") or "")
        if not field_key or data_type not in {"URL", "FILE"}:
            continue
        fields = [field for field in fields if str(field.get("field_key") or "") != field_key]
        fields.append(
            {
                "field_key": field_key,
                "display_name": str(raw.get("display_name") or field_key),
                "data_type": data_type,
                "description": str(raw.get("description") or ""),
                "required": bool(raw.get("required", False)),
                "runtime_port": True,
            }
        )
    return fields


def _input_fields(node: dict[str, Any]) -> tuple[InputField, ...]:
    return tuple(
        InputField(
            str(field["field_key"]),
            str(field["data_type"]),
            bool(field.get("required", True)),
        )
        for field in _runtime_input_fields(node)
    )


def _effective_input_fields(snapshot: RunSnapshot, node: dict[str, Any]) -> tuple[InputField, ...]:
    node_key = str(node.get("instance_key") or "")
    mapped_inputs = {
        str(mapping.get("target_input_key") or "")
        for mapping in snapshot.definition_json.get("port_mappings", [])
        if isinstance(mapping, dict) and str(mapping.get("target_instance_key") or "") == node_key
    }
    return tuple(
        InputField(
            str(field["field_key"]),
            str(field["data_type"]),
            bool(field.get("required", False))
            or str(field.get("field_key") or "") in mapped_inputs,
        )
        for field in _runtime_input_fields(node)
    )


def _runtime_output_fields(node: dict[str, Any]) -> list[dict[str, Any]]:
    asset = cast(dict[str, Any], node.get("asset") or {})
    fields = [
        dict(field)
        for field in cast(list[object], asset.get("outputs") or [])
        if isinstance(field, dict)
    ]
    extensions = node.get("runtime_port_overrides")
    if not isinstance(extensions, dict):
        return fields
    for raw in extensions.get("outputs", []):
        if not isinstance(raw, dict):
            continue
        field_key = str(raw.get("field_key") or "")
        data_type = str(raw.get("data_type") or "")
        if not field_key or data_type not in {"URL", "FILE"}:
            continue
        fields = [field for field in fields if str(field.get("field_key") or "") != field_key]
        fields.append(
            {
                "field_key": field_key,
                "display_name": str(raw.get("display_name") or field_key),
                "data_type": data_type,
                "description": str(raw.get("description") or ""),
                "output_scope": str(raw.get("output_scope") or "FLOW"),
                "runtime_port": True,
            }
        )
    return fields


def _validate_runtime_definition_ports(definition: dict[str, Any]) -> None:
    nodes = {
        str(node.get("instance_key") or ""): node
        for node in definition.get("nodes", [])
        if isinstance(node, dict) and str(node.get("instance_key") or "")
    }
    targets: set[tuple[str, str]] = set()
    for mapping in definition.get("port_mappings", []):
        if not isinstance(mapping, dict):
            continue
        source_key = str(mapping.get("source_instance_key") or "")
        target_key = str(mapping.get("target_instance_key") or "")
        source_output = str(mapping.get("source_output_key") or "")
        target_input = str(mapping.get("target_input_key") or "")
        source = nodes.get(source_key)
        target = nodes.get(target_key)
        source_types = {
            str(field.get("field_key") or ""): str(field.get("data_type") or "")
            for field in _runtime_output_fields(source or {})
        }
        target_types = {
            str(field.get("field_key") or ""): str(field.get("data_type") or "")
            for field in _runtime_input_fields(target or {})
        }
        if not source_output or source_types.get(source_output) is None:
            raise DomainError("RUN_REVISION_INVALID", "runtime source output is invalid", 422)
        if not target_input or target_types.get(target_input) is None:
            raise DomainError("RUN_REVISION_INVALID", "runtime target input is invalid", 422)
        if source_types[source_output] != target_types[target_input]:
            raise DomainError("RUN_REVISION_INVALID", "runtime port types are incompatible", 422)
        identity = (target_key, target_input)
        if identity in targets:
            raise DomainError(
                "RUN_REVISION_INVALID", "runtime target input has multiple mappings", 422
            )
        targets.add(identity)
    for node in nodes.values():
        overrides = node.get("runtime_port_overrides")
        if not isinstance(overrides, dict):
            continue
        for direction, fields in (
            ("inputs", _runtime_input_fields(node)),
            ("outputs", _runtime_output_fields(node)),
        ):
            keys = [str(field.get("field_key") or "") for field in fields]
            if not all(keys) or len(keys) != len(set(keys)):
                raise DomainError(
                    "RUN_REVISION_INVALID",
                    f"runtime {direction} must have unique field keys",
                    422,
                )
        for field in overrides.get("outputs", []):
            if not isinstance(field, dict):
                continue
            if str(field.get("output_scope") or "FLOW") not in {"FLOW", "OBSERVATION", "CASE"}:
                raise DomainError("RUN_REVISION_INVALID", "runtime output scope is invalid", 422)


def _validate_input_bindings(
    db: Session,
    run: FlowRun,
    node: dict[str, Any],
    artifact_ids: dict[str, str],
) -> None:
    input_types = {field.key: field.data_type for field in _input_fields(node)}
    unknown_fields = sorted(set(artifact_ids) - set(input_types))
    if unknown_fields:
        raise DomainError(
            "INPUT_BINDING_INVALID",
            "binding field is not an input of the target node",
            422,
            {"fields": unknown_fields},
        )
    for field_key, artifact_id in artifact_ids.items():
        artifact = db.get(ArtifactVersion, artifact_id)
        if artifact is None or artifact.flow_run_id != run.id:
            raise DomainError(
                "INPUT_BINDING_INVALID",
                "artifact does not belong to run",
                422,
                {"id": artifact_id, "field": field_key},
            )
        if artifact.artifact_type != input_types[field_key]:
            raise DomainError(
                "INPUT_BINDING_INVALID",
                "artifact type does not match the target input",
                422,
                {
                    "id": artifact_id,
                    "field": field_key,
                    "expected": input_types[field_key],
                    "actual": artifact.artifact_type,
                },
            )
        if artifact.producer_attempt_id is None and artifact.consumer_node_key != str(
            node["instance_key"]
        ):
            raise DomainError(
                "INPUT_BINDING_INVALID",
                "human input is bound to a different node",
                422,
                {"id": artifact_id, "field": field_key},
            )


def _validate_runtime_direction_graph(definition: dict[str, Any]) -> None:
    nodes = {
        str(node.get("instance_key") or "")
        for node in definition.get("nodes", [])
        if isinstance(node, dict) and str(node.get("instance_key") or "")
    }
    adjacency: dict[str, set[str]] = {node: set() for node in nodes}
    for edge in definition.get("edges", []):
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("source_instance_key") or "")
        target = str(edge.get("target_instance_key") or "")
        if source in adjacency and target in adjacency:
            adjacency[source].add(target)
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            raise DomainError("RUN_REVISION_INVALID", "runtime graph cannot contain cycles", 422)
        if node in visited:
            return
        visiting.add(node)
        for target in adjacency[node]:
            visit(target)
        visiting.remove(node)
        visited.add(node)

    for node in nodes:
        visit(node)


_MANUAL_NODE_CONTEXT_ID = "__node_context_prompt__"


def _node_with_selected_context(
    node: dict[str, Any],
    context_ids: list[str] | None,
    *,
    node_context_prompt: str | None = None,
) -> dict[str, Any]:
    """Keep legacy Attempts unchanged, but filter new explicit selections."""

    if context_ids is None:
        return node
    asset = cast(dict[str, Any], node.get("asset") or {})
    executor = cast(dict[str, Any], asset.get("executor") or {})
    selected = set(context_ids)
    next_executor = dict(executor)
    saved_context_prompt = str(executor.get("context_prompt") or "")
    next_executor["context_prompt"] = (
        (node_context_prompt if node_context_prompt is not None else saved_context_prompt)
        if _MANUAL_NODE_CONTEXT_ID in selected
        else ""
    )
    next_executor["context_capability_ids"] = [
        item
        for item in cast(list[object], executor.get("context_capability_ids") or [])
        if isinstance(item, str) and item in selected
    ]
    raw_contexts = asset.get("context_capabilities")
    next_asset = dict(asset)
    next_asset["executor"] = next_executor
    selected_contexts: list[dict[str, object]] = []
    if isinstance(raw_contexts, list):
        for item_value in cast(list[object], raw_contexts):
            if not isinstance(item_value, dict):
                continue
            item = cast(dict[str, object], item_value)
            if str(item.get("id") or "") in selected:
                selected_contexts.append(item)
    next_asset["context_capabilities"] = selected_contexts
    next_node = dict(node)
    next_node["asset"] = next_asset
    return next_node


def _bindings(db: Session, attempt_id: str) -> list[AttemptInputBinding]:
    return list(
        db.scalars(
            select(AttemptInputBinding)
            .where(AttemptInputBinding.attempt_id == attempt_id)
            .order_by(AttemptInputBinding.input_field_key)
        )
    )


def _inline_execution() -> bool:
    return get_settings().execution_mode == "inline"


def _task_key(task_type: str, attempt: NodeAttempt, suffix: str = "") -> str:
    tail = f":{suffix}" if suffix else ""
    return f"{task_type.lower()}:{attempt.id}:v{attempt.state_version}{tail}"


def _dispatch_readiness(db: Session, attempt: NodeAttempt) -> None:
    if _inline_execution():
        _evaluate_readiness(db, attempt)
        return
    enqueue(
        db,
        task_type="EVALUATE_READINESS",
        aggregate_type="ATTEMPT",
        aggregate_id=attempt.id,
        idempotency_key=_task_key("EVALUATE_READINESS", attempt),
    )


def _dispatch_gates(db: Session, attempt: NodeAttempt, stage: str) -> None:
    if _inline_execution():
        _run_gates_inline(db, attempt, stage)
        return
    enqueue(
        db,
        task_type="RUN_GATE_POLICY",
        aggregate_type="ATTEMPT",
        aggregate_id=attempt.id,
        idempotency_key=_task_key("RUN_GATE_POLICY", attempt, stage),
        payload={"stage": stage},
    )


def _dispatch_poll(
    db: Session,
    attempt: NodeAttempt,
    poll_no: int,
    *,
    delayed: bool,
) -> None:
    enqueue(
        db,
        task_type="POLL_RUNTIME",
        aggregate_type="ATTEMPT",
        aggregate_id=attempt.id,
        idempotency_key=f"poll-runtime:{attempt.id}:{poll_no}",
        payload={"poll_no": poll_no},
        available_at=(
            datetime.now(UTC) + timedelta(seconds=get_settings().runtime_poll_seconds)
            if delayed
            else None
        ),
    )


def _dispatch_runtime_wakeup(
    db: Session,
    attempt: NodeAttempt,
    wakeup_no: int,
    *,
    delayed: bool = False,
) -> None:
    task = enqueue(
        db,
        task_type="WAIT_RUNTIME_WAKEUP",
        aggregate_type="ATTEMPT",
        aggregate_id=attempt.id,
        idempotency_key=f"wait-runtime-wakeup:{attempt.id}:v{attempt.state_version}:{wakeup_no}",
        payload={"wakeup_no": wakeup_no},
        available_at=(
            datetime.now(UTC) + timedelta(seconds=get_settings().runtime_poll_seconds)
            if delayed
            else None
        ),
    )
    task.max_attempts = max(task.max_attempts, 100)


def _observes_native_conversation(attempt: NodeAttempt) -> bool:
    """Whether an Attempt must retain its formal OpenHands event subscription.

    ``END_BLOCKED`` is a FlowWeave control-plane projection, not a terminal
    instruction for the underlying OpenHands Conversation.  In particular, a
    later native user turn can follow a tool, gate, or delivery failure.  Keep
    observing its primary Conversation until the user explicitly cancels the
    Attempt; a subsequent native execution state then determines the next
    projection.
    """

    return bool(attempt.conversation_id) and (
        attempt.state == AttemptState.END_BLOCKED
        or (attempt.state == AttemptState.EXECUTING and attempt.runtime_phase == "RUNNING")
    )


def _automatic_plan_gate_id_issues(node_plans: dict[str, Any]) -> list[dict[str, Any]]:
    """Return immutable-plan gate identities that cannot safely execute.

    Pre-FR-221 frozen automatic plans did not persist the ``id`` added above.
    Do not invent one while executing historical work: the policy identity is
    part of its sidecar and evaluation audit lineage. The caller must stop
    before materialising input Artifacts or an Attempt.
    """

    issues: list[dict[str, Any]] = []
    for node_key, node_plan in node_plans.items():
        if not isinstance(node_plan, dict):
            continue
        gates = node_plan.get("gates")
        if not isinstance(gates, list):
            continue
        for position, gate in enumerate(gates):
            if (
                not isinstance(gate, dict)
                or not isinstance(gate.get("id"), str)
                or not gate["id"].strip()
            ):
                issues.append({"node_key": str(node_key), "position": position})
    return issues


def _upgrade_legacy_automatic_plan_gate_ids(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Add IDs only to mutable copies of legacy frozen automatic plans.

    Gate identity is immutable once execution or sidecar audit exists. This
    helper is consequently used only for a newly copied draft or for the
    explicit zero-NodeRun recovery command below.
    """

    upgraded: list[dict[str, Any]] = []
    node_plans = plan.get("node_plans")
    if not isinstance(node_plans, dict):
        return upgraded
    for node_key, node_plan in node_plans.items():
        if not isinstance(node_plan, dict):
            continue
        gates = node_plan.get("gates")
        if not isinstance(gates, list):
            continue
        for position, gate in enumerate(gates):
            if not isinstance(gate, dict):
                continue
            if isinstance(gate.get("id"), str) and gate["id"].strip():
                continue
            gate["id"] = str(uuid4())
            upgraded.append({"node_key": str(node_key), "position": position})
    return upgraded


def _completion_event_identity(result: RuntimeResult) -> tuple[str, str] | None:
    """Return a formal native completion event identity, never a leaf cursor.

    OpenHands can formally finish either through the built-in FinishAction or
    through an assistant MessageEvent after its native execution state is
    ``finished``. The runtime adapter records which path supplied the ID.
    The legacy default preserves existing non-OpenHands test/runtime adapters
    that only emitted the already-established completion event ID.
    """

    candidate = result.completion_event_id
    if not isinstance(candidate, str) or not candidate.strip():
        return None
    kind = result.completion_event_kind or "FINISH_ACTION"
    if kind not in {"FINISH_ACTION", "ASSISTANT_MESSAGE"}:
        return None
    return candidate.strip(), kind


def _completion_event_id(result: RuntimeResult) -> str | None:
    identity = _completion_event_identity(result)
    return identity[0] if identity is not None else None


def _completion_already_projected(
    db: Session | None, attempt_id: str, completion_event_id: str
) -> bool:
    """Check the durable audit marker written with a completed projection."""

    if db is None:
        return False
    markers = db.scalars(
        select(RunEvent.payload_json).where(
            RunEvent.attempt_id == attempt_id,
            RunEvent.event_type == "RUNTIME_COMPLETION_PROJECTED",
        )
    )
    return any(
        isinstance(marker, dict) and marker.get("completion_event_id") == completion_event_id
        for marker in markers
    )


def _block_missing_completion_identity(
    db: Session,
    attempt: NodeAttempt,
    *,
    observed_completion_event_id: str | None,
) -> None:
    """Fail closed only when OpenHands did not provide a formal completion ID."""

    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    attempt.error_code = "RUNTIME_COMPLETION_IDENTITY_MISSING"
    attempt.error_detail = (
        "Agent 已返回结果，但 OpenHands 未提供可核验的正式完成事件标识；"
        "为避免错误登记节点产物，平台已暂停流转。"
    )
    attempt.state_version += 1
    run.state = FlowRunState.WAITING_HUMAN
    _event(
        db,
        run.id,
        "RUNTIME_COMPLETION_IDENTITY_MISSING",
        {"completion_event_id": observed_completion_event_id},
        node_run.id,
        attempt.id,
    )


def process_runtime_wakeup(
    db: Session,
    attempt_id: str,
    wakeup_no: int,
    lease: Lease,
    *,
    backoff_no: int = 0,
    commit: bool = True,
) -> None:
    attempt = _attempt(db, attempt_id)
    observing_blocked_attempt = attempt.state == AttemptState.END_BLOCKED
    if not _observes_native_conversation(attempt):
        return
    expected_version = attempt.state_version
    _ensure_attempt_runtime_for_native_observation(db, attempt)
    handle = _active_attempt_runtime_handle(db, attempt)
    _release_worker_read_transaction(db, lease)
    try:
        wakeup = get_runtime().wait_for_wakeup(
            handle,
            channel="CONVERSATION",
            timeout_seconds=get_settings().runtime_wakeup_timeout_seconds,
        )
    except DomainError:
        wakeup = None
    _require_current_lease(db, lease)
    current = _attempt(db, attempt_id)
    if current.state_version != expected_version:
        # State changes do not revoke the native Conversation.  For example a
        # poll can project END_BLOCKED while this long-poll is in flight.  The
        # replacement subscription observes the same formal Conversation
        # rather than silently abandoning it.
        if _observes_native_conversation(current):
            _dispatch_runtime_wakeup(db, current, wakeup_no + 1, delayed=True)
            _finish_transaction(db, commit)
        return
    if not _observes_native_conversation(current) or (
        observing_blocked_attempt != (current.state == AttemptState.END_BLOCKED)
    ):
        return
    # Wake-up frames reduce latency, but are not a durable terminal-state
    # guarantee.  On a timeout or unavailable channel, enqueue one bounded
    # REST reconciliation through the normal state machine so a persisted
    # OpenHands Finish lifecycle cannot strand this Attempt in EXECUTING.
    poll_kind = "wakeup" if wakeup is not None and wakeup.notified else "reconcile"
    poll_task = enqueue(
        db,
        task_type="POLL_RUNTIME",
        aggregate_type="ATTEMPT",
        aggregate_id=current.id,
        idempotency_key=(
            f"poll-runtime-{poll_kind}:{current.id}:v{current.state_version}:{wakeup_no}"
        ),
        payload={"poll_no": wakeup_no},
    )
    poll_task.max_attempts = max(poll_task.max_attempts, 10)
    next_backoff = 0 if wakeup is not None else min(backoff_no + 1, 8)
    task = enqueue(
        db,
        task_type="WAIT_RUNTIME_WAKEUP",
        aggregate_type="ATTEMPT",
        aggregate_id=current.id,
        idempotency_key=(
            f"wait-runtime-wakeup:{current.id}:v{current.state_version}:{wakeup_no + 1}"
        ),
        payload={"wakeup_no": wakeup_no + 1, "backoff_no": next_backoff},
        available_at=datetime.now(UTC)
        + timedelta(
            seconds=(
                min(
                    get_settings().runtime_wakeup_backoff_max_seconds,
                    max(get_settings().runtime_poll_seconds, float(2**next_backoff)),
                )
                if next_backoff
                else get_settings().runtime_poll_seconds
            )
        ),
    )
    task.max_attempts = max(task.max_attempts, 100)
    _finish_transaction(db, commit)


def _confirmation_dict(item: RuntimeConfirmationApproval) -> dict[str, Any]:
    return {
        "id": item.id,
        "attempt_id": item.attempt_id,
        "conversation_id": item.flow_run_conversation_binding_id,
        "pending_actions_digest": item.pending_actions_digest,
        "pending_actions": item.pending_actions_json,
        "risk_summary": item.risk_summary_json,
        "action_count": item.action_count,
        "state": item.state,
        "decision_accept": item.decision_accept,
        "decision_reason": item.decision_reason,
        "decided_by": item.decided_by,
        "decided_at": item.decided_at.isoformat() if item.decided_at else None,
        "state_version": item.state_version,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


def _freeze_runtime_confirmation(
    db: Session, attempt: NodeAttempt, pending: RuntimePendingConfirmation
) -> RuntimeConfirmationApproval:
    if not attempt.conversation_id:
        raise DomainError(
            "RUNTIME_PROTOCOL_ERROR",
            "OpenHands confirmation is missing its durable conversation mapping",
            502,
        )
    flow_run_id = _node_run(db, attempt.node_run_id).flow_run_id
    conversation = agent_sessions.flow_node_locator.conversation_binding(
        db,
        flow_run_id=flow_run_id,
        openhands_conversation_id=attempt.conversation_id,
    )
    active = db.scalar(
        select(RuntimeConfirmationApproval)
        .where(
            RuntimeConfirmationApproval.flow_run_conversation_binding_id == conversation.id,
            RuntimeConfirmationApproval.state.in_(["PENDING", "DECIDING"]),
        )
        .with_for_update()
    )
    if active is not None:
        if active.pending_actions_digest == pending.pending_actions_digest:
            return active
        active.state = "EXPIRED"
        active.state_version += 1

    actions = [
        {
            "action_id": action.action_id,
            "tool_call_id": action.tool_call_id,
            "tool_name": action.tool_name,
            "arguments": action.arguments,
            "security_risk": action.security_risk,
            "summary": action.summary,
            "digest": action.digest,
        }
        for action in pending.actions
    ]
    item = RuntimeConfirmationApproval(
        attempt_id=attempt.id,
        flow_run_conversation_binding_id=conversation.id,
        pending_actions_digest=pending.pending_actions_digest,
        pending_actions_json=actions,
        risk_summary_json=[
            {
                "action_id": action.action_id,
                "security_risk": action.security_risk,
                "summary": action.summary,
            }
            for action in pending.actions
        ],
        action_count=len(actions),
        state="PENDING",
    )
    db.add(item)
    db.flush()
    return item


def _require_current_lease(db: Session, lease: Lease | None) -> None:
    if lease is not None and not lease_is_current(db, lease):
        raise RuntimeError("task lease was lost during external runtime operation")


def _evaluate_readiness(db: Session, attempt: NodeAttempt) -> None:
    node_run = _node_run(db, attempt.node_run_id)
    snapshot = _snapshot(db, attempt.snapshot_id)
    node = _node(snapshot, node_run.flow_node_snapshot_key)
    rows = _bindings(db, attempt.id)
    ids = [x.artifact_version_id for x in rows]
    artifacts = {
        x.id: Artifact(x.id, x.artifact_type)
        for x in db.scalars(select(ArtifactVersion).where(ArtifactVersion.id.in_(ids)))
    }
    result = evaluate_readiness(
        _effective_input_fields(snapshot, node),
        tuple(Binding(x.input_field_key, x.artifact_version_id) for x in rows),
        artifacts,
    )
    if result.ready:
        attempt.state = AttemptState.START_GATES
        attempt.state_version += 1
        _dispatch_gates(db, attempt, "START")
    else:
        attempt.state = AttemptState.WAITING_INPUT
        attempt.error_code = "INPUTS_MISSING" if result.missing else "INPUTS_INCOMPATIBLE"
        attempt.error_detail = json.dumps(
            {"missing": result.missing, "incompatible": result.incompatible}
        )
        _event(
            db,
            node_run.flow_run_id,
            "ATTEMPT_WAITING_INPUT",
            {"missing": result.missing, "incompatible": result.incompatible},
            node_run.id,
            attempt.id,
        )


def _gate_artifact(item: ArtifactVersion) -> dict[str, Any]:
    return {
        "id": item.id,
        "producer_attempt_id": item.producer_attempt_id,
        "field_key": item.field_key,
        "version_no": item.version_no,
        "artifact_type": item.artifact_type,
        "inline_content": item.inline_content,
        "uri": item.uri,
        "content_hash": item.content_hash,
        "byte_size": item.byte_size,
        "mime_type": item.mime_type,
        "source": item.source,
        "metadata": item.metadata_json,
    }


def _review_artifact(item: ArtifactVersion) -> dict[str, Any]:
    """Add a bounded, local-only preview for semantic output review."""

    value = _gate_artifact(item)
    if item.artifact_type == "URL":
        value["review_preview"] = {"kind": "URL", "value": item.uri}
        return value
    raw: bytes | None = None
    if item.inline_content is not None:
        raw = item.inline_content.encode()
    elif item.storage_key:
        raw = get_artifact_store().read(item.storage_key)
    if raw is None:
        return value
    # The review Agent needs enough representative content to assess whether a
    # FILE is usable, but giving it the whole document encourages it to quote
    # that document back in its small JSON decision.  Keep this deliberately
    # below the sidecar response budget; the complete immutable Artifact stays
    # available through the normal, authorized preview endpoint.
    preview = raw[: 8 * 1024]
    try:
        text = preview.decode("utf-8")
    except UnicodeDecodeError:
        value["review_preview"] = {
            "kind": "BINARY",
            "byte_count": len(raw),
            "truncated": len(raw) > len(preview),
        }
        return value
    value["review_preview"] = {
        "kind": "TEXT",
        "content": text,
        "truncated": len(raw) > len(preview),
    }
    return value


def _gate_review_artifact_projection(value: dict[str, Any]) -> dict[str, Any]:
    """Project one Gate input without retaining Artifact content in the DB.

    The complete preview is deliberately sent only to the isolated OpenHands
    review Conversation.  The control plane retains just enough immutable,
    safe metadata to explain what the Agent was asked to review after that
    Conversation is no longer convenient to inspect.
    """

    metadata = value.get("metadata")
    filename = metadata.get("filename") if isinstance(metadata, dict) else None
    projected = {
        key: value.get(key)
        for key in (
            "id",
            "field_key",
            "version_no",
            "artifact_type",
            "content_hash",
            "byte_size",
            "mime_type",
            "source",
        )
    }
    if isinstance(filename, str) and filename:
        projected["filename"] = filename
    preview = value.get("review_preview")
    if isinstance(preview, dict):
        kind = str(preview.get("kind") or "")
        if kind == "TEXT":
            content = preview.get("content")
            projected["review_preview"] = {
                "kind": "TEXT",
                "character_count": len(content) if isinstance(content, str) else 0,
                "truncated": bool(preview.get("truncated")),
            }
        elif kind == "BINARY":
            projected["review_preview"] = {
                "kind": "BINARY",
                "byte_count": preview.get("byte_count"),
                "truncated": bool(preview.get("truncated")),
            }
        elif kind == "URL":
            # The URL can be credential-bearing. Record that it was supplied,
            # never its value; the immutable Artifact remains the authorized
            # way to open it.
            projected["review_preview"] = {"kind": "URL"}
    return projected


def _gate_review_projection(context: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    """Freeze the explainable, non-content portion of one Gate review."""

    config = policy.get("config")
    configured = config if isinstance(config, dict) else {}
    input_bindings = context.get("input_bindings")
    outputs = context.get("outputs")
    node = context.get("node")
    input_items = input_bindings if isinstance(input_bindings, list) else []
    output_items = outputs if isinstance(outputs, list) else []
    return {
        "schema_version": 1,
        "criteria": {
            "instructions": str(configured.get("prompt") or "").strip(),
            "script": str(configured.get("code") or "").strip(),
        },
        "review_context": {
            "stage": context.get("stage"),
            "node": {
                key: node.get(key)
                for key in ("instance_key", "alias", "asset_name", "inputs", "outputs")
                if isinstance(node, dict) and key in node
            },
            "input_bindings": [
                {
                    "input_field_key": item.get("input_field_key"),
                    "binding_source": item.get("binding_source"),
                    "artifact": _gate_review_artifact_projection(item["artifact"]),
                }
                for item in input_items
                if isinstance(item, dict) and isinstance(item.get("artifact"), dict)
            ],
            "candidate_outputs": [
                _gate_review_artifact_projection(item)
                for item in output_items
                if isinstance(item, dict)
            ],
            "downstream_consumers": context.get("downstream_consumers")
            if isinstance(context.get("downstream_consumers"), list)
            else [],
            "upstream_gate_audit": context.get("upstream_gate_audit")
            if isinstance(context.get("upstream_gate_audit"), dict)
            else {"schema_version": 1, "inputs": []},
        },
    }


def _downstream_consumers(snapshot: RunSnapshot, source_node_key: str) -> list[dict[str, Any]]:
    """Build the immutable downstream input contracts for one source node.

    The output reviewer must evaluate an output against the actual port mapping
    and target input contract in the Run Snapshot.  It must not infer a generic
    document-quality standard from a filename or an output-field label.
    """

    nodes = {
        str(item.get("instance_key") or ""): item
        for item in snapshot.definition_json.get("nodes", [])
        if isinstance(item, dict) and str(item.get("instance_key") or "")
    }
    consumers: dict[str, dict[str, Any]] = {}
    for raw_mapping in snapshot.definition_json.get("port_mappings", []):
        if not isinstance(raw_mapping, dict):
            continue
        mapping = cast(dict[str, Any], raw_mapping)
        if str(mapping.get("source_instance_key") or "") != source_node_key:
            continue
        target_key = str(mapping.get("target_instance_key") or "")
        source_output_key = str(mapping.get("source_output_key") or "")
        target_input_key = str(mapping.get("target_input_key") or "")
        if not target_key or not source_output_key or not target_input_key:
            continue
        target = nodes.get(target_key)
        asset = cast(dict[str, Any], target.get("asset") or {}) if target else {}
        target_field = next(
            (
                field
                for field in asset.get("inputs", [])
                if isinstance(field, dict) and str(field.get("field_key") or "") == target_input_key
            ),
            None,
        )
        target_input = (
            {
                key: target_field[key]
                for key in ("field_key", "display_name", "data_type", "description")
                if key in target_field
            }
            if isinstance(target_field, dict)
            else {"field_key": target_input_key, "declared": False}
        )
        consumer = consumers.setdefault(
            target_key,
            {
                "instance_key": target_key,
                "alias": target.get("alias") if target else None,
                "asset_name": asset.get("name"),
                "mappings": [],
            },
        )
        consumer["mappings"].append(
            {
                "source_output_key": source_output_key,
                "target_input": target_input,
            }
        )
    return list(consumers.values())


def _upstream_gate_audit_capsule(
    db: Session, flow_run_id: str, input_bindings: list[dict[str, Any]]
) -> dict[str, Any]:
    """Prove only current-run, passing upstream inputs without exposing content.

    A primary Agent and an author Gate need the same immutable proof when a
    downstream result cites upstream Artifact or Gate identities.  The proof is
    derived from the actual input binding, never copied from an editable node
    prompt, and deliberately contains metadata rather than Artifact bodies.
    """

    inputs: list[dict[str, Any]] = []
    for binding in input_bindings:
        artifact = binding.get("artifact")
        if not isinstance(artifact, dict):
            continue
        item: dict[str, Any] = {
            "input_field_key": binding.get("input_field_key"),
            "binding_source": binding.get("binding_source"),
            "artifact": _gate_review_artifact_projection(artifact),
        }
        producer_attempt_id = artifact.get("producer_attempt_id")
        if not isinstance(producer_attempt_id, str) or not producer_attempt_id:
            item["verification"] = {"status": "NOT_APPLICABLE"}
            inputs.append(item)
            continue
        producer_attempt = db.get(NodeAttempt, producer_attempt_id)
        producer_node_run = (
            db.get(NodeRun, producer_attempt.node_run_id) if producer_attempt is not None else None
        )
        if producer_node_run is None or producer_node_run.flow_run_id != flow_run_id:
            item["verification"] = {"status": "UNAVAILABLE", "reason": "PRODUCER_OUT_OF_SCOPE"}
            inputs.append(item)
            continue
        candidate = _current_candidate_output_set(db, producer_attempt)
        if (
            candidate is None
            or candidate.status != "GATE_PASSED"
            or str(artifact.get("id") or "") not in candidate.artifact_ids_json
        ):
            item["verification"] = {
                "status": "UNAVAILABLE",
                "reason": "UPSTREAM_CANDIDATE_NOT_PASSED",
            }
            inputs.append(item)
            continue
        evaluations = list(
            db.scalars(
                select(GateEvaluation).where(
                    GateEvaluation.attempt_id == producer_attempt.id,
                    GateEvaluation.candidate_output_set_id == candidate.id,
                    GateEvaluation.stage == "END",
                )
            )
        )
        latest_round = max((evaluation.evaluation_attempt for evaluation in evaluations), default=0)
        latest_evaluations = [
            evaluation
            for evaluation in evaluations
            if evaluation.evaluation_attempt == latest_round
        ]
        if not latest_evaluations or any(
            evaluation.decision != "PASS" for evaluation in latest_evaluations
        ):
            item["verification"] = {
                "status": "UNAVAILABLE",
                "reason": "UPSTREAM_GATE_DECISION_INCOMPLETE",
            }
            inputs.append(item)
            continue
        item["verification"] = {
            "status": "VERIFIED",
            "producer_attempt_id": producer_attempt.id,
            "producer_node_key": producer_node_run.flow_node_snapshot_key,
            "candidate_output_set": {"id": candidate.id, "status": candidate.status},
            "end_gate_evaluations": [
                {
                    "id": evaluation.id,
                    "policy_snapshot_key": evaluation.policy_snapshot_key,
                    "evaluation_attempt": evaluation.evaluation_attempt,
                }
                for evaluation in latest_evaluations
            ],
        }
        inputs.append(item)
    return {"schema_version": 1, "inputs": inputs}


def _startup_prompt_with_upstream_gate_audit(
    startup_prompt: str | None, upstream_gate_audit: dict[str, Any]
) -> str | None:
    """Append live port-binding evidence without mutating the frozen template."""

    inputs = upstream_gate_audit.get("inputs")
    if not isinstance(inputs, list) or not inputs:
        return startup_prompt
    instruction = (
        "\n\n[FLOWWEAVE_UPSTREAM_GATE_AUDIT_V1]\n"
        "以下是本次运行按端口实际绑定的上游审计证据。仅可引用其中 status=VERIFIED "
        "的 Artifact、候选集和门禁 ID；不得使用节点模板、其他运行或历史会话中的 ID。"
        "若基础提示词或历史记录包含不同的上游 ID，以本审计证据为唯一权威；"
        "那些不同 ID 已失效，绝不得写入本次输出。"
        " status=UNAVAILABLE 或 NOT_APPLICABLE 不表示上游已通过。\n"
        + json.dumps(upstream_gate_audit, ensure_ascii=False, sort_keys=True)
    )
    return f"{str(startup_prompt or '').rstrip()}{instruction}"


def _gate_context(
    db: Session, attempt: NodeAttempt, node_run: NodeRun, node: dict[str, Any], stage: str
) -> dict[str, Any]:
    binding_rows = _bindings(db, attempt.id)
    input_artifacts = {
        item.id: item
        for item in db.scalars(
            select(ArtifactVersion).where(
                ArtifactVersion.id.in_([row.artifact_version_id for row in binding_rows])
            )
        )
    }
    candidate = _current_candidate_output_set(db, attempt) if stage == "END" else None
    outputs = _candidate_artifacts(db, candidate) if stage == "END" else []
    bindings = [
        {
            "input_field_key": row.input_field_key,
            "binding_source": row.binding_source,
            "artifact": _gate_artifact(input_artifacts[row.artifact_version_id]),
        }
        for row in binding_rows
        if row.artifact_version_id in input_artifacts
    ]
    return {
        "schema_version": 3,
        "stage": stage,
        "attempt": {"id": attempt.id, "attempt_no": attempt.attempt_no},
        "candidate_output_set": (
            {
                "id": candidate.id,
                "status": candidate.status,
                "completion_event_id": candidate.completion_event_id,
            }
            if candidate is not None
            else None
        ),
        "node": {
            "instance_key": node_run.flow_node_snapshot_key,
            "alias": node.get("alias"),
            "asset_name": node.get("asset", {}).get("name"),
            "inputs": node.get("asset", {}).get("inputs", []),
            "outputs": node.get("asset", {}).get("outputs", []),
        },
        "input_bindings": bindings,
        "upstream_gate_audit": _upstream_gate_audit_capsule(db, node_run.flow_run_id, bindings),
        # Candidate content is exposed only as a bounded local preview. The
        # reviewer never receives a credentialed Artifact-store handle or an
        # unrestricted workspace path.
        "outputs": [_review_artifact(item) for item in outputs],
        "artifacts": [item["artifact"] for item in bindings]
        + [_gate_artifact(item) for item in outputs],
        # Only END gates need consumer contracts. This is built exclusively
        # from the immutable Snapshot bound to this Attempt.
        "downstream_consumers": (
            _downstream_consumers(
                _snapshot(db, attempt.snapshot_id), node_run.flow_node_snapshot_key
            )
            if stage == "END"
            else []
        ),
    }


_PLATFORM_OUTPUT_REVIEW_POLICY_ID = "__platform_output_contract__"
_PLATFORM_OUTPUT_REVIEW_POSITION = -10_000
_BUSINESS_RESULT_CONTRACT_POSITION = -9_000


def _platform_output_review_policy(_db: Session, _attempt: NodeAttempt) -> dict[str, Any]:
    """Build the unskippable deterministic delivery-and-mapping check.

    It intentionally has no Agent, model, or content preview.  Custom END
    gates own every semantic, content, completeness, and quality decision.
    """

    return {
        "id": _PLATFORM_OUTPUT_REVIEW_POLICY_ID,
        "stage": "END",
        "position": _PLATFORM_OUTPUT_REVIEW_POSITION,
        "gate_type": "PLATFORM_OUTPUT_CONTRACT",
        "enabled": True,
        "timeout_seconds": 1,
        "config": {
            "system_owned": True,
            "review_kind": "DELIVERY_AND_MAPPING",
        },
    }


def _business_result_contract_review_policies(
    policies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Derive deterministic, opt-in contract checks from frozen author gates."""

    derived: list[dict[str, Any]] = []
    for index, policy in enumerate(policies):
        config = policy.get("config")
        contract = config.get("business_result_contract") if isinstance(config, dict) else None
        policy_id = str(policy.get("id") or "")
        if not isinstance(contract, dict) or not policy_id:
            continue
        derived.append(
            {
                "id": f"__business_result_contract__:{policy_id}",
                "stage": "END",
                "position": _BUSINESS_RESULT_CONTRACT_POSITION + index,
                "gate_type": "BUSINESS_RESULT_CONTRACT",
                "enabled": True,
                "timeout_seconds": 1,
                "config": {
                    "system_owned": True,
                    "source_gate_policy_id": policy_id,
                    "business_result_contract": copy.deepcopy(contract),
                },
            }
        )
    return derived


def _startup_prompt_with_business_result_contract(
    startup_prompt: str | None, gate_policies: list[dict[str, Any]]
) -> str | None:
    """Tell the execution Agent the exact frozen result envelope it must deliver."""

    prompt = str(startup_prompt or "").strip()
    if "FLOWWEAVE_BUSINESS_RESULT_CONTRACT_V1" in prompt:
        return startup_prompt
    contracts = []
    for policy in gate_policies:
        config = policy.get("config")
        contract = config.get("business_result_contract") if isinstance(config, dict) else None
        if isinstance(contract, dict):
            contracts.append(contract)
    if not contracts:
        return startup_prompt
    instruction = (
        "\n\n[FLOWWEAVE_BUSINESS_RESULT_CONTRACT_V1]\n"
        "本节点的结束门禁会先对下列业务结果合同做确定性校验。请在每个合同的 "
        "result_output_keys 指定的文本输出中写入一个完整 JSON 对象，格式为 "
        '{"flowweave_business_result":{...}}。对象必须包含 schema_version: 1、'
        "status、node_kind 和 evidence；status 只有在全部证据真实、可追溯且已交付时才能为 "
        "SUCCESS。不得用 BLOCKED、FAILED、猜测、空数组或报告正文代替必需证据；未完成时如实"
        "报告，但门禁会阻止下游流转。合同如下：\n" + json.dumps(contracts, ensure_ascii=False)
    )
    return f"{prompt}{instruction}".strip()


@dataclass(frozen=True, slots=True)
class _PreparedGate:
    policy: dict[str, Any]
    execution_no: int
    plan: GateExecutionPlan


@dataclass(frozen=True, slots=True)
class _SidecarRuntimeConnection:
    runtime_session_id: str
    managed_runtime_id: str
    resource_name: str


def _flow_run_sidecar_connection(db: Session, flow_run_id: str) -> _SidecarRuntimeConnection:
    """Resolve a fenced production connection or the explicit MockRuntime locator."""

    runtime_owner_id = sandboxes.runtime_owner_flow_run_id(db, flow_run_id)
    if get_settings().runtime_adapter == "mock":
        session = db.scalar(
            select(FlowRunRuntime).where(FlowRunRuntime.flow_run_id == runtime_owner_id)
        )
        if session is None:
            raise DomainError(
                "RUNTIME_SESSION_NOT_ACTIVE",
                "The FlowRun has no Runtime Session",
                409,
                {"flow_run_id": flow_run_id},
            )
        return _SidecarRuntimeConnection(
            runtime_session_id=session.id,
            managed_runtime_id=f"mock-runtime:{runtime_owner_id}",
            resource_name=f"mock-runtime-{runtime_owner_id}",
        )
    connection = sandboxes.active_flow_run_runtime_connection(db, flow_run_id=runtime_owner_id)
    return _SidecarRuntimeConnection(
        runtime_session_id=connection.runtime_session_id,
        managed_runtime_id=connection.managed_runtime_id,
        resource_name=connection.resource_name,
    )


def _node_sidecar_connection(
    db: Session, *, flow_run_id: str, node_attempt_id: str
) -> _SidecarRuntimeConnection:
    """Resolve a gate through the same Runtime that owns its node Attempt.

    Gate Conversations persist their OpenHands state below the node Attempt's
    mounted record root.  Routing them through the parent FlowRun Runtime
    would make that root unavailable below its read-only filesystem.
    """

    if get_settings().runtime_adapter == "mock":
        # MockRuntime has no Attempt-owned physical generation.  Its existing
        # logical FlowRun locator is sufficient for unit-level execution.
        return _flow_run_sidecar_connection(db, flow_run_id)
    connection = sandboxes.active_node_runtime_connection(
        db, flow_run_id=flow_run_id, node_attempt_id=node_attempt_id
    )
    return _SidecarRuntimeConnection(
        runtime_session_id=connection.runtime_session_id,
        managed_runtime_id=connection.managed_runtime_id,
        resource_name=connection.resource_name,
    )


def _next_gate_state(stage: str, blocked: bool) -> str:
    if stage == "START":
        return AttemptState.START_BLOCKED if blocked else AttemptState.WAITING_START_CONFIRMATION
    return AttemptState.END_BLOCKED if blocked else AttemptState.WAITING_ACCEPTANCE


def _record_gate_results(
    db: Session,
    attempt: NodeAttempt,
    stage: str,
    context: dict[str, Any],
    evaluations: list[tuple[_PreparedGate, GateResult]],
    next_state: str,
) -> None:
    node_run = _node_run(db, attempt.node_run_id)
    candidate = _current_candidate_output_set(db, attempt) if stage == "END" else None
    for prepared, result in evaluations:
        policy = prepared.policy
        result_json = result.as_dict()
        # A policy can be explicitly changed for a later retry. Preserve the
        # exact model choice on every result so diagnosis never depends on a
        # mutable current provider default.
        preset = policy.get("agent_preset")
        if isinstance(preset, dict):
            result_json["_gate_agent_preset"] = {
                key: preset.get(key)
                for key in ("model_provider_id", "model_name", "reasoning_effort")
            }
        if policy.get("gate_type") not in {
            "PLATFORM_OUTPUT_CONTRACT",
            "BUSINESS_RESULT_CONTRACT",
        }:
            result_json["_gate_review"] = _gate_review_projection(context, policy)
        if prepared.plan.sidecar_binding_id and result.sidecar_available:
            result_json["_gate_conversation_binding_id"] = prepared.plan.sidecar_binding_id
            binding = db.get(AgentConversationBinding, prepared.plan.sidecar_binding_id)
            if binding is not None:
                binding.lifecycle = "ACTIVE"
                usage_projection.capture(db, binding, result.sidecar_usage)
        elif prepared.plan.sidecar_binding_id:
            # Reservation is durable before Runtime I/O. If creation never
            # produced a reloadable Conversation, do not publish a dead audit
            # locator and reclaim only the unused control-plane records.
            agent_sessions.delete_binding_records(db, prepared.plan.sidecar_binding_id)
        db.add(
            GateEvaluation(
                attempt_id=attempt.id,
                candidate_output_set_id=candidate.id if candidate is not None else None,
                policy_snapshot_key=str(policy["id"]),
                stage=stage,
                policy_position=int(policy["position"]),
                evaluation_attempt=prepared.execution_no,
                state="FINISHED",
                decision=result.decision,
                input_hash=_hash(
                    {
                        "context": context,
                        "policy": policy,
                        "evaluation_attempt": prepared.execution_no,
                    }
                ),
                result_json=result_json,
                log_excerpt=result.log_excerpt,
                error_code=result.error_code,
            )
        )
    if candidate is not None:
        decisions = [result.decision for _prepared, result in evaluations]
        if "ERROR" in decisions:
            candidate.status = "GATE_ERROR"
            candidate.gate_error_code = next(
                (
                    result.error_code
                    for _prepared, result in evaluations
                    if result.decision == "ERROR" and result.error_code
                ),
                None,
            )
        elif "FAIL" in decisions:
            candidate.status = "GATE_FAILED"
            candidate.gate_error_code = None
        else:
            candidate.status = "GATE_PASSED"
            candidate.gate_error_code = None
    attempt.state = next_state
    _event(
        db,
        node_run.flow_run_id,
        "GATE_STAGE_FINISHED",
        {"stage": stage, "state": next_state},
        node_run.id,
        attempt.id,
    )
    run = _run(db, node_run.flow_run_id)
    if run.run_mode == "AUTOMATIC":
        execution_errors = [
            result for _prepared, result in evaluations if result.decision == "ERROR"
        ]
        if execution_errors:
            # A Gate ERROR means that FlowWeave could not execute or obtain a
            # trustworthy judgement.  It is not evidence that the primary
            # Agent's output is wrong, so never turn it into an output-repair
            # fork or consume one of the bounded repair rounds.
            error_codes = sorted(
                {result.error_code for result in execution_errors if result.error_code}
            )
            gate_stage_label = "启动" if stage == "START" else "完成"
            max_execution_no = max(
                (prepared.execution_no for prepared, _result in evaluations), default=0
            )
            retryable_execution_errors = all(
                result.error_code != "GATE_CONFIG_INVALID" for result in execution_errors
            )
            if max_execution_no <= 3 and retryable_execution_errors:
                # A technical gate ERROR is retryable independently of output
                # remediation. Re-run the same frozen stage up to three times
                # before handing control to an operator.
                attempt.error_code = None
                attempt.error_detail = (
                    f"自动{gate_stage_label}门禁执行异常，正在进行第 "
                    f"{max_execution_no + 1}/3 次重试。"
                )
                attempt.state = (
                    AttemptState.START_GATES if stage == "START" else AttemptState.END_GATES
                )
                attempt.state_version += 1
                run.state = FlowRunState.ACTIVE
                _event(
                    db,
                    run.id,
                    "AUTOMATIC_GATE_RETRY_SCHEDULED",
                    {
                        "stage": stage,
                        "retry_no": max_execution_no + 1,
                        "max_retries": 3,
                        "gate_error_codes": error_codes,
                    },
                    node_run.id,
                    attempt.id,
                )
                _dispatch_gates(db, attempt, stage)
                return
            attempt.error_code = "AUTOMATIC_GATE_EXECUTION_FAILED"
            attempt.error_detail = (
                f"自动{gate_stage_label}门禁重试 3 次后仍执行异常，已停止自动运行。"
                "请查看门禁详情中的技术原因后重试。"
            )
            attempt.state_version += 1
            run.state = FlowRunState.WAITING_HUMAN
            _event(
                db,
                run.id,
                "AUTOMATIC_GATE_EXECUTION_FAILED",
                {"stage": stage, "gate_error_codes": error_codes},
                node_run.id,
                attempt.id,
            )
            return
        if next_state == AttemptState.WAITING_START_CONFIRMATION:
            _dispatch_automatic_start(db, attempt)
            return
        if next_state == AttemptState.WAITING_ACCEPTANCE:
            _dispatch_automatic_advance(db, attempt)
            return
        # A business FAIL is a valid Gate judgement. It is not authorization
        # for FlowWeave to create, fork, or direct an author Conversation (FR-241).
        # Keep the blocked Attempt until an operator explicitly acts, unless the
        # flow designer declared on the failing gate that the execution must end.
        failed_policy_ids = [
            str(prepared.policy.get("id"))
            for prepared, result in evaluations
            if result.decision == "FAIL"
        ]
        declared = (
            resolve_failure_policy(
                cast(list[dict[str, Any]], getattr(attempt, "gate_policies_json", None) or []),
                failed_policy_ids,
            )
            if failed_policy_ids
            else None
        )
        if declared is not None and declared.action == "STOP" and stage == "END":
            _event(
                db,
                run.id,
                "AUTOMATIC_GATE_STOPPED",
                {
                    "stage": stage,
                    "state": next_state,
                    "decision": "FAIL",
                    "failure_policy": declared.as_dict(),
                },
                node_run.id,
                attempt.id,
            )
            cancel_run(db, run.id, f"gate-policy-stop:{attempt.id}:{stage}")
            return
        run.state = FlowRunState.WAITING_HUMAN
        payload: dict[str, Any] = {"stage": stage, "state": next_state, "decision": "FAIL"}
        if declared is not None:
            payload["failure_policy"] = declared.as_dict()
        _event(db, run.id, "AUTOMATIC_GATE_REVIEW_REQUIRED", payload, node_run.id, attempt.id)
        return
    if next_state == AttemptState.WAITING_START_CONFIRMATION and run.schedule_id is not None:
        # Scheduled step records have a frozen launch configuration.  They
        # pass through the normal start gate, then the scheduler starts them.
        confirm_start(
            db,
            attempt.id,
            AttemptStartWrite(
                expected_state_version=attempt.state_version,
                startup_mode="PROMPT",
                prompt=attempt.startup_prompt,
            ),
            f"start-scheduled-step:{run.schedule_occurrence_id}:{attempt.state_version}",
        )
        return
    saved_step_configuration = db.scalar(
        select(RunEvent)
        .where(
            RunEvent.flow_run_id == run.id,
            RunEvent.node_run_id == node_run.id,
            RunEvent.attempt_id == attempt.id,
            # Editable stepwise drafts freeze their saved configuration with
            # STEPWISE_NODE_DRAFT_STARTED; legacy records used the saved event.
            RunEvent.event_type.in_(
                ("STEP_RUN_CONFIGURATION_SAVED", "STEPWISE_NODE_DRAFT_STARTED")
            ),
        )
        .limit(1)
    )
    if (
        next_state == AttemptState.WAITING_ACCEPTANCE
        and attempt.startup_mode != "CHAT"
        and saved_step_configuration is not None
    ):
        # Step-by-step runs share the same completion gates and isolated review
        # Agents as continuous runs. A passing gate result is the acceptance
        # boundary: expose the frozen successors, but leave them stopped until
        # the user explicitly starts their saved record.
        attempt.state = AttemptState.ACCEPTED
        node_run.state = NodeRunState.ACCEPTED
        node_run.accepted_attempt_id = attempt.id
        _event(db, run.id, "NODE_RUN_COMPLETED", {}, node_run.id, attempt.id)
        _create_configurable_targets(db, run, node_run)
        _recompute_run(db, run)
        return
    if next_state in {
        AttemptState.WAITING_START_CONFIRMATION,
        AttemptState.WAITING_ACCEPTANCE,
    }:
        run.state = FlowRunState.WAITING_HUMAN
        _event(
            db,
            run.id,
            "HUMAN_CONFIRM_REQUIRED",
            {"stage": stage},
            node_run.id,
            attempt.id,
        )


def _prepare_gate_stage(
    db: Session, attempt: NodeAttempt, stage: str
) -> tuple[dict[str, Any], list[_PreparedGate]]:
    node_run = _node_run(db, attempt.node_run_id)
    node = _node(_snapshot(db, attempt.snapshot_id), node_run.flow_node_snapshot_key)
    context = _gate_context(db, attempt, node_run, node, stage)
    policies = [
        x for x in attempt.gate_policies_json if x["stage"] == stage and x.get("enabled", True)
    ]
    for position, policy in enumerate(policies):
        if not isinstance(policy.get("id"), str) or not policy["id"].strip():
            raise DomainError(
                "GATE_POLICY_ID_MISSING",
                "The frozen gate policy has no stable identity and cannot be executed",
                409,
                {"stage": stage, "position": position},
            )
    if stage == "END":
        # Output acceptance is always reviewed before author-configured end
        # gates.  The latter answer additional policy questions; they cannot
        # substitute for the platform's output-contract decision.
        policies.append(_platform_output_review_policy(db, attempt))
        policies.extend(_business_result_contract_review_policies(policies))
    policies.sort(key=lambda x: int(x["position"]))
    prepared: list[_PreparedGate] = []
    for policy in policies:
        execution_no = (
            db.scalar(
                select(func.max(GateEvaluation.evaluation_attempt)).where(
                    GateEvaluation.attempt_id == attempt.id,
                    GateEvaluation.policy_snapshot_key == policy["id"],
                    GateEvaluation.stage == stage,
                )
            )
            or 0
        ) + 1
        frozen_policy = dict(policy)
        prepared.append(
            _PreparedGate(
                policy=frozen_policy,
                execution_no=execution_no,
                plan=_prepare_gate_plan(
                    db,
                    attempt=attempt,
                    node_run=node_run,
                    policy=frozen_policy,
                    context=context,
                    execution_no=execution_no,
                ),
            )
        )
    return context, prepared


def _prepare_gate_plan(
    db: Session,
    *,
    attempt: NodeAttempt,
    node_run: NodeRun,
    policy: dict[str, Any],
    context: dict[str, Any],
    execution_no: int,
) -> GateExecutionPlan:
    """Prepare a gate without ever attaching it to the primary Agent.

    Every gate receives a separate native Conversation and a model-only,
    independently frozen preset.  It never receives primary-Agent
    capabilities or node context.
    """

    config = dict(policy.get("config") or {})
    timeout = int(policy.get("timeout_seconds", 30))
    if str(policy["gate_type"]) in {"PLATFORM_OUTPUT_CONTRACT", "BUSINESS_RESULT_CONTRACT"}:
        return GateExecutionPlan(str(policy["gate_type"]), config, timeout)
    preset = policy.get("agent_preset")
    if not isinstance(preset, dict):
        return GateExecutionPlan(
            str(policy["gate_type"]),
            config,
            timeout,
            preparation_error=GateResult(
                "ERROR",
                "门禁 Agent 配置缺失",
                ["门禁 Agent 配置缺失"],
                [],
                {},
                error_code="GATE_CONFIG_INVALID",
            ),
        )
    typed_preset = cast(dict[str, object], preset)

    run = _run(db, node_run.flow_run_id)
    snapshot = _snapshot(db, attempt.snapshot_id)
    if (
        not run.environment_version_id
        or snapshot.environment_version_id != run.environment_version_id
    ):
        return GateExecutionPlan(
            str(policy["gate_type"]),
            config,
            timeout,
            preparation_error=GateResult(
                "ERROR",
                "门禁运行环境不可用",
                ["门禁运行环境不可用"],
                [],
                {},
                error_code="GATE_CONFIG_INVALID",
            ),
        )
    environment = lock_referenceable_version(db, run.environment_version_id)
    if environment is None:
        return GateExecutionPlan(
            str(policy["gate_type"]),
            config,
            timeout,
            preparation_error=GateResult(
                "ERROR",
                "门禁运行环境不可用",
                ["门禁运行环境不可用"],
                [],
                {},
                error_code="GATE_CONFIG_INVALID",
            ),
        )
    try:
        workspace = sandboxes.node_attempt_workspace_context(
            db, flow_run_id=run.id, node_attempt_id=attempt.id
        )
        connection = _node_sidecar_connection(db, flow_run_id=run.id, node_attempt_id=attempt.id)
        if config.get("system_owned") is True:
            # The mandatory review must use exactly the model frozen on the
            # execution Conversation.  In particular it must not fall back to
            # a mutable workspace default if that binding is malformed.
            session_config = replace(
                agent_sessions.config_from_binding(
                    db, agent_sessions.flow_node_binding_for_attempt(db, attempt.id)
                ),
                capabilities=(),
            )
        else:
            session_config = agent_sessions.resolve_session_config(
                db,
                model_provider_id=(
                    str(typed_preset["model_provider_id"])
                    if typed_preset.get("model_provider_id")
                    else None
                ),
                model_name=(
                    str(typed_preset["model_name"]) if typed_preset.get("model_name") else None
                ),
                reasoning_effort=(
                    str(typed_preset["reasoning_effort"])
                    if typed_preset.get("reasoning_effort")
                    else None
                ),
                # A gate never inherits the primary Agent's skills, plugins or
                # context. Its only inputs are the explicit gate payload below.
                capability_version_ids=(),
            )
        # The shared Runtime mounts the record store at
        # /runtime/workspace/project. A gate is a Conversation within the
        # Attempt's record, so it must use project/<record-id>, not the
        # physical mount root. Passing the latter makes OpenHands parse
        # "project" as a record UUID and fails before the gate can start.
        sidecar_working_directory = str(workspace.runtime_working_directory)
        binding = agent_sessions.reserve_flow_node_binding(
            db,
            runtime_session_id=connection.runtime_session_id,
            flow_run_id=run.id,
            node_run_id=node_run.id,
            node_attempt_id=attempt.id,
            working_directory=sidecar_working_directory,
            create_idempotency_key=(f"gate-sidecar:{attempt.id}:{policy['id']}:{execution_no}"),
            display_title=f"门禁 {policy['id']} · 第 {execution_no} 次",
            config=session_config,
        )
        provider = agent_sessions.provider_for_config(db, session_config)
        host_root = (
            sandboxes.node_attempt_capability_path(
                attempt.id, snapshot.runtime_manifest_hash, "gate-sidecars", binding.id
            )
            if workspace.attempt_owned
            else sandboxes.flow_run_capability_path(
                sandboxes.runtime_owner_flow_run_id(db, run.id),
                snapshot.runtime_manifest_hash,
                "gate-sidecars",
                binding.id,
            )
        )
        runtime_root = Path(
            sandboxes.openhands_flow_run_capability_path(
                snapshot.runtime_manifest_hash, "gate-sidecars", binding.id
            )
        )
        agent_spec = agent_sessions.build_agent_spec(
            session_config,
            provider=provider,
            binding_id=binding.id,
            working_directory=binding.working_directory or sidecar_working_directory,
            host_root=host_root,
            runtime_root=runtime_root,
            runtime_server_identity=runtime_server_identity(
                environment.manifest_json,
                environment_version_id=environment.id,
                runtime_protocol_profile=environment.runtime_protocol_profile,
            ),
            protocol_profile=environment.runtime_protocol_profile,
            llm_timeout_policy=llm_timeout_policy_for_flow_run_protocol_profile(
                environment.runtime_protocol_profile
            ),
        )
        request = build_runtime_request(
            db,
            flow_run_id=run.id,
            runtime_manifest_hash=snapshot.runtime_manifest_hash,
            attempt_id=binding.id,
            execution_key=f"gate-sidecar:{attempt.id}:{policy['id']}:{execution_no}",
            node={},
            bindings=[],
            workspace_ref=binding.working_directory or sidecar_working_directory,
            interaction_mode="COLLABORATION",
            environment_image=environment.image_digest,
            environment_id=environment.environment_id,
            environment_version_id=environment.id,
            environment_version_no=environment.version_no,
            agent_spec=agent_spec,
            conversation_id=binding.openhands_conversation_id,
            node_attempt_id=attempt.id,
        )
        request = replace(
            request,
            workspace_root=binding.working_directory or sidecar_working_directory,
            runtime_sandbox_id=connection.managed_runtime_id,
            runtime_resource_name=connection.resource_name,
            runtime_base_url=f"http://{connection.resource_name}:8000",
        )
    except Exception as exc:
        return GateExecutionPlan(
            str(policy["gate_type"]),
            config,
            timeout,
            preparation_error=GateResult(
                "ERROR",
                "门禁 Agent 配置不可用",
                ["门禁 Agent 配置不可用"],
                [],
                {},
                log_excerpt=str(exc)[:4000],
                error_code="GATE_CONFIG_INVALID",
            ),
        )

    instructions = str(config.get("prompt") or "").strip()
    code = str(config.get("code") or "").strip()
    evidence_rule = (
        "候选产物识别规则：只能以门禁上下文的 outputs 数组作为本次 END 门禁的候选产物。"
        "若 outputs 非空，必须逐项检查并在 evidence 中引用对应 Artifact ID；"
        "不得声称“没有候选产物”。验收标准是上方门禁判定指令、冻结节点输出声明"
        "和下游输入合同。"
        if str(policy.get("stage") or "") == "END"
        else "启动门禁只能根据 input_bindings、节点输入声明和上方门禁判定指令判断；"
        "不得将不存在的候选输出作为启动条件。"
    )
    question = (
        "你是一个隔离运行的工作流门禁 Agent。不得访问其他会话历史；只能基于"
        "下方提供的门禁上下文进行判断。你的整个回答会被解析为 JSON：只能输出"
        "一个 RFC 8259 JSON 对象，不能包含 Markdown 围栏、前缀或后缀。对象必须"
        "包含 decision（PASS、FAIL 或 ERROR）、summary（字符串）、reasons（数组）、"
        "evidence（数组）和 details（对象）。summary、reasons、evidence 中所有"
        "面向人的文字必须使用中文。若证据不足、不完整、冲突、无法验证或无法证明"
        "通过，decision 必须为 FAIL；不得使用 INSUFFICIENT_EVIDENCE 等其他值。"
        "ERROR 仅表示技术上无法完成审查。"
        "完整编码后的回答不得超过 8 KiB。不得逐字复制"
        "候选产物内容；请引用 Artifact ID 并用中文简要说明观察结果；所有字符串值"
        "必须正确进行 JSON 转义。\n\n"
        f"门禁判定指令：\n{instructions or '（未提供额外的文字判定指令。）'}\n\n"
        + (f"可选 Python 脚本（可作为分析的一部分安全地检查或执行）：\n{code}\n\n" if code else "")
        + evidence_rule
        + "\n\n"
        + "门禁上下文：\n"
        + json.dumps(context, ensure_ascii=False)
    )
    return GateExecutionPlan(
        str(policy["gate_type"]),
        config,
        timeout,
        sidecar_request=request,
        sidecar_question=question,
        sidecar_binding_id=binding.id,
        retain_sidecar=True,
    )


def _execute_gate_stage(
    db: Session, context: dict[str, Any], prepared: list[_PreparedGate]
) -> tuple[list[tuple[_PreparedGate, GateResult]], bool]:
    evaluations: list[tuple[_PreparedGate, GateResult]] = []
    blocked = False
    for position, item in enumerate(prepared):
        result = execute_gate_plan(item.plan, context)
        evaluations.append((item, result))
        if result.decision != "PASS":
            blocked = True
            # All sidecar bindings are reserved before external I/O so their
            # frozen configuration survives a worker failure.  A short-circuit
            # must nevertheless clean reservations for policies never run.
            for remaining in prepared[position + 1 :]:
                if remaining.plan.sidecar_binding_id:
                    agent_sessions.delete_binding_records(db, remaining.plan.sidecar_binding_id)
            break
    return evaluations, blocked


def _run_gates_inline(db: Session, attempt: NodeAttempt, stage: str) -> None:
    context, prepared = _prepare_gate_stage(db, attempt, stage)
    evaluations, blocked = _execute_gate_stage(db, context, prepared)
    attempt.state_version += 1
    _record_gate_results(
        db,
        attempt,
        stage,
        context,
        evaluations,
        _next_gate_state(stage, blocked),
    )


def _run_gates_worker(db: Session, attempt: NodeAttempt, stage: str, lease: Lease) -> None:
    expected_state = AttemptState.START_GATES if stage == "START" else AttemptState.END_GATES
    expected_version = attempt.state_version
    attempt_id = attempt.id
    context, prepared = _prepare_gate_stage(db, attempt, stage)

    # The sidecar binding and its frozen configuration are durable before the
    # isolated Agent performs external I/O.  A gate may be inspected even if a
    # worker dies while the Runtime call is in flight.
    finish(db)
    evaluations, blocked = _execute_gate_stage(db, context, prepared)
    _require_current_lease(db, lease)
    next_state = _next_gate_state(stage, blocked)
    claimed_id = db.scalar(
        update(NodeAttempt)
        .where(
            NodeAttempt.id == attempt_id,
            NodeAttempt.state == expected_state,
            NodeAttempt.state_version == expected_version,
        )
        .values(state=next_state, state_version=NodeAttempt.state_version + 1)
        .returning(NodeAttempt.id)
        .execution_options(synchronize_session=False)
    )
    if claimed_id is None:
        db.expire_all()
        return
    db.expire_all()
    claimed = _attempt(db, attempt_id)
    _record_gate_results(db, claimed, stage, context, evaluations, next_state)


def _finish_transaction(db: Session, commit: bool) -> None:
    if commit:
        finish(db)
    else:
        db.flush()


def _schedule_agent_preset(plan: dict[str, Any]) -> AgentPresetWrite:
    """Project a frozen schedule preset back to the strict launch schema."""

    fields = (
        "capability_version_ids",
        "model_provider_id",
        "model_name",
        "reasoning_effort",
        "fallback_models",
        "node_context_enabled",
        "node_context_prompt",
    )
    return AgentPresetWrite.model_validate({field: plan.get(field) for field in fields})


_CRON_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def _cron_values(field: str, lower: int, upper: int) -> set[int]:
    """Parse one standard five-field cron item without accepting aliases.

    Keeping this small parser in the control plane makes the persisted
    expression deterministic and avoids a scheduler-library-specific dialect.
    """

    values: set[int] = set()
    for item in field.split(","):
        base, separator, step_text = item.partition("/")
        if separator:
            if not step_text.isdigit() or int(step_text) < 1:
                raise ValueError("cron step must be a positive integer")
            step = int(step_text)
        else:
            step = 1
        if base == "*":
            start, end = lower, upper
        elif "-" in base:
            start_text, end_text = base.split("-", 1)
            if not start_text.isdigit() or not end_text.isdigit():
                raise ValueError("cron range is invalid")
            start, end = int(start_text), int(end_text)
        elif base.isdigit():
            start = end = int(base)
        else:
            raise ValueError("cron field is invalid")
        if start < lower or end > upper or start > end:
            raise ValueError("cron value is outside its field range")
        values.update(range(start, end + 1, step))
    # Standard cron accepts both 0 and 7 for Sunday.
    if lower == 0 and upper == 7 and 7 in values:
        values.remove(7)
        values.add(0)
    return values


def _parse_cron(expression: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    fields = expression.split()
    if len(fields) != 5:
        raise ValueError(
            "cron must contain five fields: minute, hour, day-of-month, month and day-of-week"
        )
    return cast(
        tuple[set[int], set[int], set[int], set[int], set[int]],
        tuple(
            _cron_values(field, *bounds) for field, bounds in zip(fields, _CRON_BOUNDS, strict=True)
        ),
    )


def _next_cron_at(expression: str, after: datetime) -> datetime:
    minute, hour, day, month, weekday = _parse_cron(expression)
    candidate = after.astimezone(ZoneInfo("Asia/Shanghai")).replace(
        second=0, microsecond=0
    ) + timedelta(minutes=1)
    # A one-year bound prevents a malformed but syntactically valid expression
    # from turning a Worker scan into an unbounded loop.
    for _ in range(366 * 24 * 60):
        cron_weekday = (candidate.weekday() + 1) % 7
        day_matches = candidate.day in day
        weekday_matches = cron_weekday in weekday
        day_restricted = len(day) != 31
        weekday_restricted = len(weekday) != 7
        calendar_matches = (
            day_matches and weekday_matches
            if not day_restricted or not weekday_restricted
            else day_matches or weekday_matches
        )
        if (
            candidate.minute in minute
            and candidate.hour in hour
            and candidate.month in month
            and calendar_matches
        ):
            return candidate.astimezone(UTC)
        candidate += timedelta(minutes=1)
    raise ValueError("cron has no matching time in the next year")


def list_flow_run_schedule_templates(db: Session) -> list[dict[str, Any]]:
    """Only ready continuous records can become a schedule master."""

    runs = list(
        db.scalars(
            select(FlowRun)
            .where(
                FlowRun.run_mode == "AUTOMATIC",
                FlowRun.parent_flow_run_id.is_not(None),
            )
            .order_by(FlowRun.started_at.desc(), FlowRun.id.desc())
        )
    )
    records: list[dict[str, Any]] = []
    for run in runs:
        parent = db.get(FlowRun, run.parent_flow_run_id) if run.parent_flow_run_id else None
        plan = dict(run.automation_plan_json or {})
        readiness = cast(dict[str, Any], plan.get("readiness") or {})
        if (
            parent is None
            or parent.run_mode != "MANUAL"
            or parent.flow_definition_id != run.flow_definition_id
            or not readiness.get("ready")
            or not run.active_snapshot_id
            or not run.environment_version_id
        ):
            continue
        records.append(
            {
                "id": run.id,
                "name": run.name,
                "flow_definition_id": run.flow_definition_id,
                "flow_name": _active_snapshot(db, run).definition_json.get("name"),
                "parent_flow_run_id": parent.id,
                "parent_flow_run_name": parent.name,
                "parent_flow_run_no": parent.run_no,
                "state": run.state,
                "run_no": run.run_no,
            }
        )
    return records


def _schedule_occurrence_dict(db: Session, occurrence: FlowRunScheduleOccurrence) -> dict[str, Any]:
    run = db.get(FlowRun, occurrence.flow_run_id) if occurrence.flow_run_id else None
    return {
        "id": occurrence.id,
        "config_version": occurrence.config_version,
        "scheduled_for": occurrence.scheduled_for.isoformat() if occurrence.scheduled_for else None,
        "trigger_kind": occurrence.trigger_kind,
        "state": occurrence.state,
        "error_detail": occurrence.error_detail,
        "flow_run": run_detail(db, run.id) if run else None,
    }


def _schedule_dict(db: Session, schedule: FlowRunSchedule) -> dict[str, Any]:
    source = db.get(FlowRun, schedule.source_flow_run_id) if schedule.source_flow_run_id else None
    return {
        "id": schedule.id,
        "flow_definition_id": schedule.flow_definition_id,
        "environment_version_id": schedule.environment_version_id,
        "source_flow_run_id": schedule.source_flow_run_id,
        "source_flow_run": (
            {
                "id": source.id,
                "name": source.name,
                "run_no": source.run_no,
                "state": source.state,
            }
            if source
            else None
        ),
        "name": schedule.name,
        "run_mode": schedule.run_mode,
        "start_node_key": schedule.start_node_key,
        "interval_minutes": schedule.interval_minutes,
        "cron_expression": schedule.cron_expression,
        "status": schedule.status,
        "next_run_at": schedule.next_run_at.isoformat() if schedule.next_run_at else None,
        "config_version": schedule.config_version,
        "last_run_at": schedule.last_run_at.isoformat() if schedule.last_run_at else None,
        "has_execution": schedule.has_execution,
        "row_version": schedule.row_version,
        "created_at": schedule.created_at.isoformat(),
        "updated_at": schedule.updated_at.isoformat(),
    }


def list_flow_run_schedule_occurrences(
    db: Session, schedule_id: str, *, page: int, page_size: int
) -> dict[str, Any]:
    schedule = db.get(FlowRunSchedule, schedule_id)
    if schedule is None:
        raise not_found("flow_run_schedule", schedule_id)
    total = (
        db.scalar(
            select(func.count(FlowRunScheduleOccurrence.id)).where(
                FlowRunScheduleOccurrence.schedule_id == schedule.id
            )
        )
        or 0
    )
    occurrences = list(
        db.scalars(
            select(FlowRunScheduleOccurrence)
            .where(FlowRunScheduleOccurrence.schedule_id == schedule.id)
            .order_by(
                FlowRunScheduleOccurrence.scheduled_for.desc().nulls_last(),
                FlowRunScheduleOccurrence.created_at.desc(),
                FlowRunScheduleOccurrence.id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return {
        "items": [_schedule_occurrence_dict(db, occurrence) for occurrence in occurrences],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def create_flow_run_schedule(db: Session, payload: FlowRunScheduleWrite) -> dict[str, Any]:
    source = _run(db, payload.source_flow_run_id)
    parent = db.get(FlowRun, source.parent_flow_run_id) if source.parent_flow_run_id else None
    plan = copy.deepcopy(dict(source.automation_plan_json or {}))
    plan["git_identity"] = default_git_identity(db)
    readiness = cast(dict[str, Any], plan.get("readiness") or {})
    if (
        source.run_mode != "AUTOMATIC"
        or parent is None
        or parent.run_mode != "MANUAL"
        or parent.flow_definition_id != source.flow_definition_id
        or not readiness.get("ready")
    ):
        raise DomainError(
            "SCHEDULE_TEMPLATE_NOT_READY",
            "Schedule source must be a ready continuous-run record",
            422,
            {"source_flow_run_id": source.id},
        )
    if not source.environment_version_id or not source.active_snapshot_id:
        raise DomainError(
            "SCHEDULE_TEMPLATE_INVALID", "Schedule source is missing its frozen runtime", 409
        )
    snapshot = _active_snapshot(db, source)
    try:
        next_run_at = _next_cron_at(payload.cron_expression, datetime.now(UTC))
    except ValueError as exc:
        raise DomainError("SCHEDULE_CRON_INVALID", str(exc), 422) from exc
    schedule = FlowRunSchedule(
        flow_definition_id=source.flow_definition_id,
        environment_version_id=source.environment_version_id,
        source_flow_run_id=source.id,
        name=payload.name,
        run_mode="AUTOMATIC",
        start_node_key=str(plan.get("start_node_key") or ""),
        # Retained only for historical rows; cron_expression is authoritative.
        interval_minutes=1,
        cron_expression=payload.cron_expression,
        next_run_at=next_run_at,
        plan_json={
            "automation_plan": plan,
            "snapshot": {
                "schema_version": snapshot.schema_version,
                "definition_json": copy.deepcopy(snapshot.definition_json),
                "definition_hash": snapshot.definition_hash,
                "runtime_manifest_json": copy.deepcopy(snapshot.runtime_manifest_json),
                "runtime_manifest_hash": snapshot.runtime_manifest_hash,
            },
        },
    )
    db.add(schedule)
    finish(db)
    return _schedule_dict(db, schedule)


def list_flow_run_schedules(db: Session) -> list[dict[str, Any]]:
    schedules = list(
        db.scalars(
            select(FlowRunSchedule).order_by(
                FlowRunSchedule.created_at.desc(), FlowRunSchedule.id.desc()
            )
        )
    )
    return [_schedule_dict(db, item) for item in schedules]


def set_flow_run_schedule_state(
    db: Session, schedule_id: str, payload: FlowRunScheduleStateWrite
) -> dict[str, Any]:
    schedule = db.scalar(
        select(FlowRunSchedule).where(FlowRunSchedule.id == schedule_id).with_for_update()
    )
    if schedule is None:
        raise not_found("flow_run_schedule", schedule_id)
    if schedule.row_version != payload.expected_row_version:
        raise conflict(
            "schedule was modified",
            expected=payload.expected_row_version,
            actual=schedule.row_version,
        )
    schedule.status = payload.status
    schedule.row_version += 1
    if payload.status == "ACTIVE":
        if not schedule.cron_expression:
            raise DomainError(
                "SCHEDULE_TEMPLATE_REQUIRED",
                "Legacy schedules must be recreated from a ready record",
                409,
            )
        schedule.next_run_at = _next_cron_at(schedule.cron_expression, datetime.now(UTC))
    finish(db)
    return _schedule_dict(db, schedule)


def trigger_flow_run_schedule(db: Session, schedule_id: str) -> dict[str, Any]:
    schedule = db.scalar(
        select(FlowRunSchedule).where(FlowRunSchedule.id == schedule_id).with_for_update()
    )
    if schedule is None:
        raise not_found("flow_run_schedule", schedule_id)
    occurrence = FlowRunScheduleOccurrence(
        schedule_id=schedule.id,
        config_version=schedule.config_version,
        scheduled_for=None,
        trigger_kind="MANUAL",
        state="PENDING",
    )
    db.add(occurrence)
    db.flush()
    enqueue(
        db,
        task_type="MATERIALIZE_FLOW_RUN_SCHEDULE",
        aggregate_type="FLOW_RUN_SCHEDULE_OCCURRENCE",
        aggregate_id=occurrence.id,
        idempotency_key=f"materialize-flow-run-schedule:{occurrence.id}",
    )
    finish(db)
    return _schedule_dict(db, schedule)


def delete_flow_run_schedule(db: Session, schedule_id: str) -> None:
    """Stop a schedule and remove its generated records through their cleanup contract."""

    schedule = db.scalar(
        select(FlowRunSchedule).where(FlowRunSchedule.id == schedule_id).with_for_update()
    )
    if schedule is None:
        raise not_found("flow_run_schedule", schedule_id)
    schedule.status = "PAUSED"
    schedule.next_run_at = None
    schedule.row_version += 1
    runs = list(
        db.scalars(
            select(FlowRun)
            .where(FlowRun.schedule_id == schedule.id)
            .order_by(FlowRun.started_at, FlowRun.id)
        )
    )
    for run in runs:
        if run.parent_flow_run_id:
            delete_nested_automatic_run_record(db, run.parent_flow_run_id, run.id)
        else:
            _delete_run_records(db, run.id, allow_schedule_record=True)
    occurrence_ids = select(FlowRunScheduleOccurrence.id).where(
        FlowRunScheduleOccurrence.schedule_id == schedule.id
    )
    db.execute(
        delete(BackgroundTask).where(
            BackgroundTask.task_type == "MATERIALIZE_FLOW_RUN_SCHEDULE",
            BackgroundTask.aggregate_id.in_(occurrence_ids),
        )
    )
    _enqueue_record_delete(
        db,
        task_type="DELETE_FLOW_RUN_SCHEDULE",
        aggregate_type="FLOW_RUN_SCHEDULE",
        aggregate_id=schedule.id,
        payload={},
    )
    finish(db)


def scan_due_flow_run_schedules(db: Session) -> int:
    now_utc = datetime.now(UTC)
    schedules = list(
        db.scalars(
            select(FlowRunSchedule)
            .where(
                FlowRunSchedule.status == "ACTIVE",
                FlowRunSchedule.next_run_at.is_not(None),
                FlowRunSchedule.next_run_at <= now_utc,
            )
            .order_by(FlowRunSchedule.next_run_at, FlowRunSchedule.id)
            .with_for_update(skip_locked=True)
            .limit(100)
        )
    )
    for schedule in schedules:
        due_at = schedule.next_run_at
        occurrence = FlowRunScheduleOccurrence(
            schedule_id=schedule.id,
            config_version=schedule.config_version,
            scheduled_for=due_at,
            trigger_kind="SCHEDULED",
            state="PENDING",
        )
        db.add(occurrence)
        db.flush()
        enqueue(
            db,
            task_type="MATERIALIZE_FLOW_RUN_SCHEDULE",
            aggregate_type="FLOW_RUN_SCHEDULE_OCCURRENCE",
            aggregate_id=occurrence.id,
            idempotency_key=f"materialize-flow-run-schedule:{occurrence.id}",
        )
        # Do not replay all missed wall-clock slots after an outage. One due slot
        # becomes one auditable occurrence, then the next cron slot resumes.
        if not schedule.cron_expression:
            schedule.status = "PAUSED"
            schedule.next_run_at = None
        else:
            schedule.next_run_at = _next_cron_at(schedule.cron_expression, now_utc)
        schedule.row_version += 1
    db.flush()
    return len(schedules)


def process_flow_run_schedule_occurrence(
    db: Session, occurrence_id: str, *, commit: bool = True
) -> None:
    occurrence = db.scalar(
        select(FlowRunScheduleOccurrence)
        .where(FlowRunScheduleOccurrence.id == occurrence_id)
        .with_for_update()
    )
    if occurrence is None or occurrence.state in {"STARTED", "FAILED"}:
        return
    schedule = db.get(FlowRunSchedule, occurrence.schedule_id)
    if schedule is None:
        occurrence.state = "FAILED"
        occurrence.error_detail = "schedule was deleted before materialization"
        _finish_transaction(db, commit)
        return
    try:
        run = _materialize_scheduled_run(db, schedule, occurrence)
        occurrence.flow_run_id = run.id
        occurrence.state = "STARTED"
        _finalize_schedule_occurrence(db, run)
        schedule.last_run_at = datetime.now(UTC)
        schedule.has_execution = True
    except DomainError as exc:
        occurrence.state = "FAILED"
        occurrence.error_detail = f"{exc.code}: {exc.message}"
    _finish_transaction(db, commit)


def _materialize_scheduled_run(
    db: Session, schedule: FlowRunSchedule, occurrence: FlowRunScheduleOccurrence
) -> FlowRun:
    """Create one continuous record under the source record's parent FlowRun."""

    if not schedule.source_flow_run_id:
        raise DomainError("SCHEDULE_TEMPLATE_REQUIRED", "Schedule has no execution master", 409)
    source = _run(db, schedule.source_flow_run_id)
    parent = db.get(FlowRun, source.parent_flow_run_id) if source.parent_flow_run_id else None
    if (
        parent is None
        or parent.run_mode != "MANUAL"
        or parent.flow_definition_id != schedule.flow_definition_id
    ):
        raise DomainError(
            "SCHEDULE_TEMPLATE_PARENT_INVALID",
            "Schedule execution master is not attached to its original FlowRun",
            409,
        )
    template = dict(schedule.plan_json or {})
    plan = copy.deepcopy(cast(dict[str, Any], template.get("automation_plan") or {}))
    snapshot_template = cast(dict[str, Any], template.get("snapshot") or {})
    readiness = cast(dict[str, Any], plan.get("readiness") or {})
    if not readiness.get("ready") or not snapshot_template:
        raise DomainError("SCHEDULE_TEMPLATE_INVALID", "Frozen schedule master is incomplete", 409)
    run_no = _next_flow_run_number(db, schedule.flow_definition_id, top_level=False)
    run = FlowRun(
        flow_definition_id=schedule.flow_definition_id,
        run_no=run_no,
        name=f"{schedule.name} · {datetime.now(UTC).strftime('%Y-%m-%d %H:%M')}",
        run_mode="AUTOMATIC",
        state=FlowRunState.DRAFT,
        environment_version_id=schedule.environment_version_id,
        parent_flow_run_id=parent.id,
        schedule_id=schedule.id,
        schedule_occurrence_id=occurrence.id,
    )
    db.add(run)
    db.flush()
    # Automatic execution can finish in this transaction, so establish the
    # occurrence link before its terminal state is recomputed.
    occurrence.flow_run_id = run.id
    snapshot = RunSnapshot(
        flow_run_id=run.id,
        version=1,
        schema_version=int(snapshot_template["schema_version"]),
        definition_json=copy.deepcopy(snapshot_template["definition_json"]),
        definition_hash=str(snapshot_template["definition_hash"]),
        runtime_manifest_json=copy.deepcopy(snapshot_template["runtime_manifest_json"]),
        runtime_manifest_hash=str(snapshot_template["runtime_manifest_hash"]),
        environment_version_id=schedule.environment_version_id,
    )
    db.add(snapshot)
    db.flush()
    node_plans = cast(dict[str, Any], plan.get("node_plans") or {})
    for node_key, node_plan in node_plans.items():
        mutable_plan = cast(dict[str, Any], node_plan)
        artifact_ids = cast(dict[str, Any], mutable_plan.get("artifact_ids") or {})
        mutable_plan["artifact_ids"] = {
            str(field_key): _copy_automatic_plan_artifact(
                db, source, run, str(node_key), str(artifact_id), source="SCHEDULE_TEMPLATE_COPY"
            )
            for field_key, artifact_id in artifact_ids.items()
        }
    plan["node_plans"] = node_plans
    plan["status"] = "DRAFT"
    run.automation_plan_json = plan
    run.active_snapshot_id = snapshot.id
    hold_snapshot_memory_references(
        db, snapshot_id=snapshot.id, runtime_manifest=snapshot.runtime_manifest_json
    )
    _event(
        db,
        run.id,
        "SCHEDULE_FLOW_RUN_CREATED",
        {
            "schedule_id": schedule.id,
            "occurrence_id": occurrence.id,
            "source_flow_run_id": source.id,
        },
    )
    start_automatic_run(
        db,
        run.id,
        AutomaticRunStartWrite(expected_row_version=run.row_version),
        f"start-scheduled-automatic:{occurrence.id}",
    )
    return run


def process_readiness(db: Session, attempt_id: str, *, commit: bool = True) -> None:
    attempt = _attempt(db, attempt_id)
    if attempt.state not in {AttemptState.WAITING_INPUT, AttemptState.START_BLOCKED}:
        return
    _evaluate_readiness(db, attempt)
    _finish_transaction(db, commit)


def process_gate_stage(
    db: Session,
    attempt_id: str,
    stage: str,
    lease: Lease | None = None,
    *,
    commit: bool = True,
) -> None:
    attempt = _attempt(db, attempt_id)
    expected = AttemptState.START_GATES if stage == "START" else AttemptState.END_GATES
    if attempt.state != expected:
        return
    if lease is None:
        _run_gates_inline(db, attempt, stage)
    else:
        _run_gates_worker(db, attempt, stage, lease)
    _finish_transaction(db, commit)


def _dispatch_automatic_start(db: Session, attempt: NodeAttempt) -> None:
    # Automatic orchestration always crosses a durable task boundary. Unlike
    # manual inline tests, recursively starting a newly created Attempt inside
    # the draft-start transaction can observe an uncommitted work item. It also
    # would make recovery after a worker restart impossible to audit.
    enqueue(
        db,
        task_type="START_AUTOMATIC_ATTEMPT",
        aggregate_type="ATTEMPT",
        aggregate_id=attempt.id,
        idempotency_key=_task_key("START_AUTOMATIC_ATTEMPT", attempt),
    )


def _dispatch_automatic_advance(db: Session, attempt: NodeAttempt) -> None:
    # Keep platform acceptance/routing durable and replayable for the same
    # reason as automatic starts.
    enqueue(
        db,
        task_type="ADVANCE_AUTOMATIC_ATTEMPT",
        aggregate_type="ATTEMPT",
        aggregate_id=attempt.id,
        idempotency_key=_task_key("ADVANCE_AUTOMATIC_ATTEMPT", attempt),
    )


def process_start_automatic_run(db: Session, run_id: str, *, commit: bool = True) -> None:
    """Materialize one frozen automatic plan through a durable Worker task.

    The HTTP command only freezes the plan. This transition owns every
    scheduling side effect and is safe to replay after a Worker restart.
    """

    run = _locked_run(db, run_id)
    plan = dict(run.automation_plan_json or {})
    if (
        run.run_mode != "AUTOMATIC"
        or run.state != FlowRunState.ACTIVE
        or plan.get("status") != "FROZEN"
    ):
        return
    existing = db.scalar(select(NodeRun.id).where(NodeRun.flow_run_id == run.id).limit(1))
    if existing is not None:
        return
    start_node_key = str(plan.get("start_node_key") or "")
    node_plans = cast(dict[str, Any], plan.get("node_plans") or {})
    invalid_gate_ids = _automatic_plan_gate_id_issues(node_plans)
    if invalid_gate_ids:
        # A historical plan cannot be safely repaired in place because the
        # gate identity participates in immutable audit and sidecar keys.
        # Stop before it allocates a Runtime, materialises URL inputs, or
        # creates a NodeAttempt.
        run.state = FlowRunState.WAITING_HUMAN
        _event(
            db,
            run.id,
            "AUTOMATIC_PLAN_GATE_ID_MISSING",
            {"gates": invalid_gate_ids},
        )
        _finish_transaction(db, commit)
        return
    if run.environment_version_id is None:
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED", "automatic run has no Environment Version", 409
        )
    environment = lock_referenceable_version(db, run.environment_version_id)
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "automatic run Environment Version is unavailable",
            409,
        )
    snapshot = _active_snapshot(db, run)
    runtime_owner_id = sandboxes.runtime_owner_flow_run_id(db, run.id)
    sandboxes.allocate_flow_run_runtime(db, runtime_owner_id)
    allocation = sandboxes.runtime_allocation_for_flow_run(
        db, runtime_owner_id, manifest_digest=snapshot.runtime_manifest_hash
    )
    sandboxes.ensure_flow_run_runtime_session(
        db,
        flow_run_id=runtime_owner_id,
        environment_version_id=environment.id,
        runtime_image_digest=environment.image_digest,
        workspace_allocation=allocation,
        protocol_profile=environment.runtime_protocol_profile,
    )
    if get_settings().runtime_adapter != "mock" and runtime_owner_id == run.id:
        task = enqueue(
            db,
            task_type="PROVISION_FLOW_RUN_RUNTIME",
            aggregate_type="FLOW_RUN",
            aggregate_id=run.id,
            idempotency_key=f"provision-flow-run-runtime:{run.id}",
        )
        task.max_attempts = max(task.max_attempts, 20)
    first_plan = _automatic_node_plan(node_plans, start_node_key)
    first_node = _node(snapshot, start_node_key)
    first_preset = _automatic_attempt_preset(first_node, first_plan)
    artifact_ids = _automatic_plan_artifacts(db, run, start_node_key, first_plan)
    node_run, attempt = _create_node_run(
        db,
        run,
        start_node_key,
        artifact_ids,
        "AUTOMATIC_START",
        cast(list[dict[str, Any]], first_plan.get("gates") or []),
        context_ids=_automatic_context_ids(first_preset),
        agent_preset=first_preset,
        startup_prompt=str(first_plan.get("startup_prompt") or ""),
    )
    _event(
        db,
        run.id,
        "AUTOMATIC_RUN_STARTED",
        {"start_node_key": start_node_key},
        node_run.id,
        attempt.id,
    )
    _finish_transaction(db, commit)


def process_start_automatic_attempt(db: Session, attempt_id: str, *, commit: bool = True) -> None:
    """Start a ready automatic Attempt from its immutable node plan.

    This durable worker transition deliberately delegates the Runtime start to
    the normal Attempt state machine.  Automatic mode therefore has the same
    Conversation, Runtime replacement and output-contract guarantees as a
    manual node execution, without an HTTP caller confirming each node.
    """

    attempt = _attempt(db, attempt_id)
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    plan_root: dict[str, Any] = dict(run.automation_plan_json or {})
    node_plans = cast(dict[str, Any], plan_root.get("node_plans") or {})
    node_plan = _automatic_node_plan(node_plans, node_run.flow_node_snapshot_key)
    node = _node(_snapshot(db, attempt.snapshot_id), node_run.flow_node_snapshot_key)
    frozen_preset = _automatic_attempt_preset(node, node_plan)
    frozen_context_ids = _automatic_context_ids(frozen_preset)
    if attempt.state == AttemptState.WAITING_START_CONFIRMATION:
        # FR-203 repairs Attempts created before automatic node context was
        # projected from the frozen plan. The source remains the immutable
        # Snapshot and plan; no mutable node definition is consulted.
        attempt.agent_preset_json = frozen_preset
        attempt.context_ids_json = frozen_context_ids
        if run.state == FlowRunState.WAITING_HUMAN:
            # Older aggregation classified this machine-driven handoff as a
            # human wait. Recompute before the guard so the next durable task
            # heals the record instead of succeeding as a no-op forever.
            _recompute_run(db, run)
    if (
        run.run_mode != "AUTOMATIC"
        or run.state != FlowRunState.ACTIVE
        or attempt.state != AttemptState.WAITING_START_CONFIRMATION
    ):
        return
    confirm_start(
        db,
        attempt.id,
        AttemptStartWrite(
            expected_state_version=attempt.state_version,
            startup_mode="PROMPT",
            # The attempt has already frozen the prompt, including any
            # platform-injected business-result contract. Reuse it rather
            # than resubmitting the editable plan value at this handoff.
            prompt=None,
        ),
        f"automatic-start:{attempt.id}:v{attempt.state_version}",
    )
    _event(
        db,
        run.id,
        "AUTOMATIC_ATTEMPT_STARTED",
        {"flow_node_key": node_run.flow_node_snapshot_key},
        node_run.id,
        attempt.id,
    )
    _finish_transaction(db, commit)


def process_advance_automatic_attempt(
    db: Session,
    attempt_id: str,
    lease: Lease | None = None,
    *,
    commit: bool = True,
) -> None:
    """Accept one automatic node and deterministically advance its topology.

    This durable platform task owns the acceptance CAS and downstream record
    creation.  The frozen control edges determine every successor; port
    mappings and frozen input/output contracts determine every binding.  It
    never creates a sidecar Conversation or delegates route selection to a
    model.
    """

    attempt = _attempt(db, attempt_id)
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    if (
        run.run_mode != "AUTOMATIC"
        or run.state != FlowRunState.ACTIVE
        or attempt.state != AttemptState.WAITING_ACCEPTANCE
    ):
        return
    expected_version = attempt.state_version
    selected = _automatic_successor_keys(db, run, node_run)
    _require_current_lease(db, lease)

    claimed_id = db.scalar(
        update(NodeAttempt)
        .where(
            NodeAttempt.id == attempt_id,
            NodeAttempt.state == AttemptState.WAITING_ACCEPTANCE,
            NodeAttempt.state_version == expected_version,
        )
        .values(
            state=AttemptState.ACCEPTED,
            state_version=NodeAttempt.state_version + 1,
            error_code=None,
            error_detail=None,
        )
        .returning(NodeAttempt.id)
        .execution_options(synchronize_session=False)
    )
    if claimed_id is None:
        db.expire_all()
        return
    db.expire_all()
    attempt = _attempt(db, attempt_id)
    node_run = _node_run(db, attempt.node_run_id)
    run = _locked_run(db, node_run.flow_run_id)
    node_run.state = NodeRunState.ACCEPTED
    node_run.accepted_attempt_id = attempt.id
    _action(
        db,
        run.id,
        "ADVANCE_AUTOMATIC_ATTEMPT",
        f"automatic-advance:{attempt.id}:v{expected_version}",
        node_run_id=node_run.id,
        attempt_id=attempt.id,
        payload={"selected_node_keys": selected},
    )
    _event(
        db,
        run.id,
        "AUTOMATIC_NODE_ACCEPTED",
        {"selected_node_keys": selected},
        node_run.id,
        attempt.id,
    )
    _advance_automatic_targets(db, run, node_run, selected)
    _recompute_run(db, run)
    _finish_transaction(db, commit)


def _automatic_successor_keys(db: Session, run: FlowRun, node_run: NodeRun) -> list[str]:
    return _successor_keys(_active_snapshot(db, run), node_run.flow_node_snapshot_key)


def _create_node_run(
    db: Session,
    run: FlowRun,
    instance_key: str,
    artifact_ids: dict[str, str],
    created_from: str,
    gate_policies: list[dict[str, Any]] | None = None,
    *,
    session_only: bool = False,
    context_ids: list[str] | None = None,
    agent_preset: dict[str, Any] | None = None,
    startup_prompt: str | None = None,
    allow_existing: bool = False,
    awaiting_start_confirmation: bool = False,
    frozen_snapshot: RunSnapshot | None = None,
    reuse_workspace_ref: str | None = None,
) -> tuple[NodeRun, NodeAttempt]:
    startup_prompt = _startup_prompt_with_business_result_contract(
        startup_prompt, gate_policies or []
    )
    snapshot = frozen_snapshot or _active_snapshot(db, run)
    node = _node(snapshot, instance_key)
    asset = cast(dict[str, Any], node.get("asset") or {})
    asset_id = str(asset.get("id") or "")
    if not asset_id:
        raise DomainError("SNAPSHOT_INVALID", "node asset id is missing", 409)
    _validate_input_bindings(db, run, node, artifact_ids)
    # Only a downstream work item created by flow transition occupies a graph
    # transition slot. A user may select the same node from the neutral canvas
    # and save another independent step record while an earlier record is
    # waiting to start or already executing. Cancelled records remain history.
    existing = db.scalar(
        select(NodeRun).where(
            NodeRun.flow_run_id == run.id,
            NodeRun.flow_node_snapshot_key == instance_key,
            NodeRun.created_from == "FLOW_TRANSITION",
            NodeRun.state != NodeRunState.CANCELLED,
        )
    )
    if existing and not allow_existing:
        latest = db.scalar(
            select(NodeAttempt)
            .where(NodeAttempt.node_run_id == existing.id)
            .order_by(NodeAttempt.attempt_no.desc())
        )
        if latest is None:
            raise DomainError("RUN_STATE_INVALID", "node work item has no attempt", 409)
        if latest.state != AttemptState.WAITING_INPUT:
            raise illegal("node already exists in this manual run group", state=latest.state)
        if session_only:
            latest.startup_mode = "CHAT"
            latest.context_ids_json = []
            latest.agent_preset_json = agent_preset
            latest.gate_policies_json = gate_policies or []
            latest.state = AttemptState.WAITING_START_CONFIRMATION
            latest.state_version += 1
            run.state = FlowRunState.WAITING_HUMAN
            _event(
                db,
                run.id,
                "ATTEMPT_SESSION_READY",
                {"flow_node_key": instance_key},
                existing.id,
                latest.id,
            )
            return existing, latest
        current_bindings = {row.input_field_key: row for row in _bindings(db, latest.id)}
        for field_key, artifact_id in artifact_ids.items():
            binding = current_bindings.get(field_key)
            if binding:
                if (
                    binding.binding_source == "PORT_MAPPING"
                    and binding.artifact_version_id != artifact_id
                ):
                    raise DomainError(
                        "INPUT_BINDING_IMMUTABLE",
                        "a frozen port mapping cannot be replaced by manual input",
                        409,
                        {"field": field_key},
                    )
                binding.artifact_version_id = artifact_id
                binding.binding_source = created_from
            else:
                db.add(
                    AttemptInputBinding(
                        attempt_id=latest.id,
                        input_field_key=field_key,
                        artifact_version_id=artifact_id,
                        binding_source=created_from,
                    )
                )
        latest.context_ids_json = context_ids
        latest.agent_preset_json = agent_preset
        latest.gate_policies_json = gate_policies or []
        latest.startup_prompt = startup_prompt
        latest.state_version += 1
        latest.error_code = None
        latest.error_detail = None
        db.flush()
        _dispatch_readiness(db, latest)
        _event(
            db,
            run.id,
            "REACHED_NODE_CONFIGURED",
            {"fields": sorted(artifact_ids), "flow_node_key": instance_key},
            existing.id,
            latest.id,
        )
        return existing, latest
    sequence = (
        db.scalar(select(func.max(NodeRun.sequence_no)).where(NodeRun.flow_run_id == run.id)) or 0
    ) + 1
    node_run = NodeRun(
        flow_run_id=run.id,
        flow_node_snapshot_key=instance_key,
        sequence_no=sequence,
        created_from=created_from,
    )
    db.add(node_run)
    db.flush()
    attempt = NodeAttempt(
        node_run_id=node_run.id,
        attempt_no=1,
        snapshot_id=snapshot.id,
        state=(
            AttemptState.WAITING_START_CONFIRMATION
            if session_only or awaiting_start_confirmation
            else AttemptState.WAITING_INPUT
        ),
        startup_mode="CHAT" if session_only else "PROMPT",
        startup_prompt=startup_prompt,
        context_ids_json=context_ids,
        agent_preset_json=agent_preset,
        gate_policies_json=gate_policies or [],
    )
    db.add(attempt)
    db.flush()
    attempt.workspace_ref = reuse_workspace_ref or str(
        ensure_node_attempt_workspace(
            db,
            flow_run_id=run.id,
            node_attempt_id=attempt.id,
            asset_id=asset_id,
            node_run_id=node_run.id,
            attempt_no=attempt.attempt_no,
        )
    )
    for field_key, artifact_id in artifact_ids.items():
        db.add(
            AttemptInputBinding(
                attempt_id=attempt.id,
                input_field_key=field_key,
                artifact_version_id=artifact_id,
                binding_source=created_from,
            )
        )
    # AsyncSession uses autoflush=False; readiness queries must see new bindings.
    db.flush()
    _event(
        db,
        run.id,
        "ATTEMPT_CREATED",
        {"attempt_no": 1, "flow_node_key": instance_key},
        node_run.id,
        attempt.id,
    )
    if session_only or awaiting_start_confirmation:
        run.state = FlowRunState.WAITING_HUMAN
        _event(
            db,
            run.id,
            "ATTEMPT_SESSION_READY" if session_only else "ATTEMPT_START_CONFIRMATION_REQUIRED",
            {"flow_node_key": instance_key},
            node_run.id,
            attempt.id,
        )
    else:
        _dispatch_readiness(db, attempt)
    return node_run, attempt


def _copy_initial_node_configuration(
    db: Session,
    source_run: FlowRun,
    target_run: FlowRun,
    source_node: NodeRun,
    initial: NodeAttempt,
    *,
    copy_input_bindings: bool = True,
) -> tuple[NodeRun, NodeAttempt, int]:
    """Copy one first-node configuration without execution state or outputs."""

    artifact_ids: dict[str, str] = {}
    if copy_input_bindings and initial.startup_mode == "PROMPT":
        for binding in _bindings(db, initial.id):
            artifact = db.get(ArtifactVersion, binding.artifact_version_id)
            if (
                binding.binding_source == "PORT_MAPPING"
                or artifact is None
                or artifact.producer_attempt_id is not None
            ):
                continue
            artifact_ids[binding.input_field_key] = _copy_automatic_plan_artifact(
                db,
                source_run,
                target_run,
                source_node.flow_node_snapshot_key,
                artifact.id,
                source="RECORD_COPY",
            )

    copied, copied_attempt = _create_node_run(
        db,
        target_run,
        source_node.flow_node_snapshot_key,
        artifact_ids,
        "RECORD_COPY",
        copy.deepcopy(initial.gate_policies_json or []),
        session_only=initial.startup_mode == "CHAT",
        context_ids=copy.deepcopy(initial.context_ids_json or []),
        agent_preset=copy.deepcopy(initial.agent_preset_json),
        allow_existing=True,
        awaiting_start_confirmation=initial.startup_mode == "PROMPT",
        reuse_workspace_ref=initial.workspace_ref if source_run.id == target_run.id else None,
    )
    copied_attempt.startup_mode = initial.startup_mode
    copied_attempt.startup_prompt = initial.startup_prompt
    copied_attempt.startup_capability_key = initial.startup_capability_key
    if copied_attempt.startup_mode == "PROMPT" and copied_attempt.startup_prompt is not None:
        _event(
            db,
            target_run.id,
            "STEP_RUN_CONFIGURATION_SAVED",
            {"flow_node_key": copied.flow_node_snapshot_key, "copied": True},
            copied.id,
            copied_attempt.id,
        )
    return copied, copied_attempt, len(artifact_ids)


def copy_node_run(
    db: Session, flow_run_id: str, source_node_run_id: str, payload: NodeRunCopyWrite
) -> dict[str, Any]:
    """Copy only a manual record's launch configuration into a fresh record.

    The source's first Attempt is the sole configuration authority.  Runtime
    state, conversations, output targets, generated Artifacts, gate results,
    errors, and acceptance are intentionally not projected into the copy.
    Only direct human launch inputs are duplicated; mapped upstream outputs are
    execution results and therefore excluded.
    """

    run = _locked_run(db, flow_run_id)
    if run.run_mode != "MANUAL":
        raise illegal("only manual node records can be copied", state=run.state)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("terminal run cannot copy node record", state=run.state)
    source = _node_run(db, source_node_run_id)
    if source.flow_run_id != run.id:
        raise not_found("node_run", source_node_run_id)
    initial = db.scalar(
        select(NodeAttempt)
        .where(NodeAttempt.node_run_id == source.id)
        .order_by(NodeAttempt.attempt_no)
        .limit(1)
    )
    if initial is None:
        raise DomainError("RUN_STATE_INVALID", "node record has no initial attempt", 409)

    if payload.source_version == "TEMPLATE":
        environment = lock_referenceable_version(db, run.environment_version_id or "")
        if environment is None:
            raise DomainError(
                "RUN_ENVIRONMENT_VERSION_INVALID",
                "The FlowRun Environment Version is unavailable",
                409,
                {"environment_version_id": run.environment_version_id},
            )
        definition = _snapshot_definition(
            db, run.flow_definition_id, environment_version_id=run.environment_version_id
        )
        if not any(
            node.get("instance_key") == source.flow_node_snapshot_key
            for node in definition["nodes"]
        ):
            raise not_found("flow_node", source.flow_node_snapshot_key)
        identity = runtime_server_identity(
            environment.manifest_json,
            environment_version_id=environment.id,
            runtime_protocol_profile=environment.runtime_protocol_profile,
        )
        snapshot = RunSnapshot(
            flow_run_id=run.id,
            version=(
                (
                    db.scalar(
                        select(func.max(RunSnapshot.version)).where(
                            RunSnapshot.flow_run_id == run.id
                        )
                    )
                    or 0
                )
                + 1
            ),
            schema_version=3,
            definition_json=definition,
            definition_hash=_hash(definition),
            runtime_manifest_json=_compile_runtime_manifest(
                definition,
                server_identity=identity,
                protocol_profile=environment.runtime_protocol_profile,
            ),
            runtime_manifest_hash="",
            environment_version_id=run.environment_version_id,
        )
        snapshot.runtime_manifest_hash = _runtime_manifest_hash(snapshot.runtime_manifest_json)
        db.add(snapshot)
        db.flush()
        hold_snapshot_memory_references(
            db, snapshot_id=snapshot.id, runtime_manifest=snapshot.runtime_manifest_json
        )
        copied, copied_attempt = _create_node_run(
            db,
            run,
            source.flow_node_snapshot_key,
            {},
            "RECORD_COPY_TEMPLATE",
            [],
            context_ids=[],
            agent_preset=None,
            startup_prompt=None,
            allow_existing=True,
            awaiting_start_confirmation=True,
            frozen_snapshot=snapshot,
        )
        copied_input_count = 0
    else:
        copied, copied_attempt, copied_input_count = _copy_initial_node_configuration(
            db,
            run,
            run,
            source,
            initial,
            copy_input_bindings=payload.artifact_mode != "RULES_ONLY",
        )
    copied.name = (payload.name or "").strip() or None
    _event(
        db,
        run.id,
        "NODE_RUN_COPIED",
        {
            "source_node_run_id": source.id,
            "source_attempt_id": initial.id,
            "source_version": payload.source_version,
            "artifact_mode": payload.artifact_mode,
            "name": copied.name,
            "copied_input_count": copied_input_count,
        },
        copied.id,
    )
    finish(db)
    return node_run_detail(db, copied.id)


def _require_startable_flow(db: Session, flow_id: str) -> None:
    nodes = db.scalars(select(FlowNode).where(FlowNode.flow_id == flow_id)).all()
    if not nodes:
        raise DomainError(
            "FLOW_START_NODE_MISSING",
            "Flow has no start node. Add at least one node before starting it.",
            422,
        )
    target_ids = set(
        db.scalars(select(FlowEdge.target_flow_node_id).where(FlowEdge.flow_id == flow_id))
    )
    if not any(node.id not in target_ids for node in nodes):
        raise DomainError(
            "FLOW_START_NODE_MISSING",
            "Flow has no start node. Keep at least one node without an incoming flow edge.",
            422,
        )


def start_flow(
    db: Session,
    flow_id: str,
    payload: RunStart,
) -> dict[str, Any]:
    flow = load_flow(db, flow_id)
    _require_startable_flow(db, flow_id)
    environment = lock_referenceable_version(db, payload.environment_version_id)
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The selected FlowRun Environment Version is not READY",
            422,
            {"environment_version_id": payload.environment_version_id},
        )
    server_identity = runtime_server_identity(
        environment.manifest_json,
        environment_version_id=environment.id,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )
    definition = _snapshot_definition(db, flow_id, environment_version_id=environment.id)
    run_no = _next_flow_run_number(db, flow_id, top_level=True)
    run_name = payload.name or f"{flow.name} · Run #{run_no}"
    run = FlowRun(
        flow_definition_id=flow_id,
        run_no=run_no,
        name=run_name,
        run_mode="MANUAL",
        environment_version_id=environment.id,
        lark_folder_token=None,
        lark_folder_url=None,
    )
    db.add(run)
    db.flush()
    runtime_manifest = _compile_runtime_manifest(
        definition,
        server_identity=server_identity,
        protocol_profile=environment.runtime_protocol_profile,
    )
    snapshot = RunSnapshot(
        flow_run_id=run.id,
        version=1,
        schema_version=2,
        definition_json=definition,
        definition_hash=_hash(definition),
        runtime_manifest_json=runtime_manifest,
        runtime_manifest_hash=_runtime_manifest_hash(runtime_manifest),
        environment_version_id=environment.id,
    )
    run.automation_plan_json = {"git_identity": default_git_identity(db)}
    db.add(snapshot)
    db.flush()
    sandboxes.allocate_flow_run_runtime(db, run.id)
    runtime_allocation = sandboxes.runtime_allocation_for_flow_run(
        db, run.id, manifest_digest=snapshot.runtime_manifest_hash
    )
    sandboxes.ensure_flow_run_runtime_session(
        db,
        flow_run_id=run.id,
        environment_version_id=environment.id,
        runtime_image_digest=environment.image_digest,
        workspace_allocation=runtime_allocation,
        protocol_profile=environment.runtime_protocol_profile,
    )
    if get_settings().runtime_adapter != "mock":
        task = enqueue(
            db,
            task_type="PROVISION_FLOW_RUN_RUNTIME",
            aggregate_type="FLOW_RUN",
            aggregate_id=run.id,
            idempotency_key=f"provision-flow-run-runtime:{run.id}",
        )
        task.max_attempts = max(task.max_attempts, 20)
    hold_snapshot_memory_references(
        db,
        snapshot_id=snapshot.id,
        runtime_manifest=runtime_manifest,
    )
    run.active_snapshot_id = snapshot.id
    _event(
        db,
        run.id,
        "FLOW_RUN_CREATED",
        {
            "snapshot_version": 1,
            "environment_version_id": environment.id,
        },
    )
    if payload.flow_node_key:
        artifact_ids = dict(payload.input_bindings)
        for artifact_payload in payload.artifacts:
            prepared = prepare_artifact(artifact_payload)
            artifact = _register_artifact(
                db,
                run.id,
                prepared,
                source="HUMAN_INPUT",
                consumer_node_key=payload.flow_node_key,
            )
            artifact_ids[artifact.field_key] = artifact.id
        _create_node_run(
            db,
            run,
            payload.flow_node_key,
            artifact_ids,
            "RUN_START",
        )
    finish(db)
    return run_detail(db, run.id)


def _create_stepwise_record_runtime(
    db: Session, run: FlowRun, environment: EnvironmentVersion, snapshot: RunSnapshot
) -> None:
    """Ensure the physical Runtime owned by the parent FlowRun.

    A stepwise record is a complete execution record, not a NodeRun label.
    Its logical project workspace remains record-specific, while a nested
    record shares its parent's physical Runtime allocation and Session.
    """

    runtime_owner_id = sandboxes.runtime_owner_flow_run_id(db, run.id)
    sandboxes.allocate_flow_run_runtime(db, runtime_owner_id)
    allocation = sandboxes.runtime_allocation_for_flow_run(
        db, runtime_owner_id, manifest_digest=snapshot.runtime_manifest_hash
    )
    sandboxes.ensure_flow_run_runtime_session(
        db,
        flow_run_id=runtime_owner_id,
        environment_version_id=environment.id,
        runtime_image_digest=environment.image_digest,
        workspace_allocation=allocation,
        protocol_profile=environment.runtime_protocol_profile,
    )
    if get_settings().runtime_adapter != "mock" and runtime_owner_id == run.id:
        task = enqueue(
            db,
            task_type="PROVISION_FLOW_RUN_RUNTIME",
            aggregate_type="FLOW_RUN",
            aggregate_id=runtime_owner_id,
            idempotency_key=f"provision-flow-run-runtime:{runtime_owner_id}",
        )
        task.max_attempts = max(task.max_attempts, 20)


def _create_nested_stepwise_run_record(
    db: Session,
    parent_run_id: str,
    payload: StepwiseRunRecordWrite,
    *,
    allow_terminal_parent: bool = False,
) -> FlowRun:
    """Create one empty, manually advanced execution record.

    The parent is only the workbench directory. The returned child is the
    execution authority for all of its NodeRuns, Attempts, Conversations,
    Artifacts and workspace data. It intentionally creates neither a NodeRun
    nor a Conversation, so the user still configures and explicitly starts N1.
    """

    parent = _locked_run(db, parent_run_id)
    if parent.run_mode != "MANUAL" or parent.parent_flow_run_id is not None:
        raise illegal("stepwise records require a top-level standard FlowRun", state=parent.state)
    if not allow_terminal_parent and parent.state in {
        FlowRunState.COMPLETED,
        FlowRunState.CANCELLED,
    }:
        raise illegal("terminal FlowRun cannot create a stepwise record", state=parent.state)
    if not parent.environment_version_id:
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED", "parent FlowRun has no Environment Version", 409
        )
    environment = lock_referenceable_version(db, parent.environment_version_id)
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The parent FlowRun Environment Version is unavailable",
            409,
            {"environment_version_id": parent.environment_version_id},
        )
    source_snapshot = _active_snapshot(db, parent)
    run_no = _next_flow_run_number(db, parent.flow_definition_id, top_level=False)
    record = FlowRun(
        flow_definition_id=parent.flow_definition_id,
        run_no=run_no,
        name=(payload.name or "").strip() or f"{parent.name} · 逐步运行 #{run_no}",
        run_mode="MANUAL",
        # A stepwise record has no execution until a user explicitly starts
        # its first configured node. Keep its list projection out of ACTIVE.
        state=FlowRunState.DRAFT,
        environment_version_id=environment.id,
        parent_flow_run_id=parent.id,
        lark_folder_token=None,
        lark_folder_url=None,
    )
    db.add(record)
    db.flush()
    snapshot = RunSnapshot(
        flow_run_id=record.id,
        version=1,
        schema_version=source_snapshot.schema_version,
        definition_json=copy.deepcopy(source_snapshot.definition_json),
        definition_hash=source_snapshot.definition_hash,
        runtime_manifest_json=copy.deepcopy(source_snapshot.runtime_manifest_json),
        runtime_manifest_hash=source_snapshot.runtime_manifest_hash,
        environment_version_id=environment.id,
    )
    db.add(snapshot)
    db.flush()
    _node(snapshot, payload.start_node_key)
    record.active_snapshot_id = snapshot.id
    record.automation_plan_json = {
        "start_node_key": payload.start_node_key,
        "git_identity": default_git_identity(db),
    }
    hold_snapshot_memory_references(
        db, snapshot_id=snapshot.id, runtime_manifest=snapshot.runtime_manifest_json
    )
    _event(
        db,
        record.id,
        "STEPWISE_RUN_RECORD_CREATED",
        {
            "parent_flow_run_id": parent.id,
            "snapshot_version": snapshot.version,
            "start_node_key": payload.start_node_key,
        },
    )
    _event(
        db,
        parent.id,
        "STEPWISE_RUN_RECORD_CREATED",
        {"record_id": record.id, "start_node_key": payload.start_node_key},
    )
    return record


def create_nested_stepwise_run_record(
    db: Session, parent_run_id: str, payload: StepwiseRunRecordWrite
) -> dict[str, Any]:
    record = _create_nested_stepwise_run_record(db, parent_run_id, payload)
    finish(db)
    return run_detail(db, record.id)


def nested_stepwise_run_record(db: Session, parent_run_id: str, record_id: str) -> FlowRun:
    record = _run(db, record_id)
    if (
        record.parent_flow_run_id != parent_run_id
        or record.run_mode != "MANUAL"
        or record.parent_flow_run_id is None
    ):
        raise not_found("stepwise_run_record", record_id)
    return record


def _stepwise_initial_node(db: Session, record: FlowRun) -> tuple[str, NodeRun | None]:
    """Resolve a stepwise record's start node and optional first NodeRun.

    Records created before ``start_node_key`` was persisted can still have a
    durable first NodeRun. Recover that key from the NodeRun sequence and
    persist it so later reads and operations use the same authority. A record
    created with a start node but no saved configuration returns that node with
    no NodeRun. This mirrors a continuous draft: copy/export can preserve the
    selected start node without inventing execution state. A record with a
    different NodeRun but no matching start node remains invalid instead of
    guessing from events or from the flow definition.
    """

    # Before stepwise records became child FlowRuns, their prompt-driven
    # NodeRuns lived directly on the top-level parent. Keep that history
    # usable for configuration export/copy without treating direct CHAT
    # sessions as stepwise records.
    if record.parent_flow_run_id is None:
        if record.run_mode != "MANUAL":
            raise DomainError(
                "RUN_STATE_INVALID", "stepwise record has no initial node configuration", 409
            )
        candidates = list(
            db.scalars(
                select(NodeRun)
                .where(NodeRun.flow_run_id == record.id)
                .order_by(NodeRun.sequence_no, NodeRun.id)
            )
        )
        for candidate in candidates:
            if candidate.created_from == "HUMAN_CHAT":
                continue
            latest_attempt = db.scalar(
                select(NodeAttempt)
                .where(NodeAttempt.node_run_id == candidate.id)
                .order_by(NodeAttempt.attempt_no.desc())
                .limit(1)
            )
            if latest_attempt is None or latest_attempt.startup_mode == "CHAT":
                continue
            return candidate.flow_node_snapshot_key, candidate
        raise DomainError(
            "RUN_STATE_INVALID", "stepwise record has no initial node configuration", 409
        )

    plan = dict(record.automation_plan_json or {})
    raw_start_node_key = plan.get("start_node_key")
    if isinstance(raw_start_node_key, str) and raw_start_node_key:
        start_node_key = raw_start_node_key
        source_node = db.scalar(
            select(NodeRun)
            .where(
                NodeRun.flow_run_id == record.id,
                NodeRun.flow_node_snapshot_key == start_node_key,
            )
            .order_by(NodeRun.sequence_no, NodeRun.id)
            .limit(1)
        )
    else:
        source_node = db.scalar(
            select(NodeRun)
            .where(NodeRun.flow_run_id == record.id)
            .order_by(NodeRun.sequence_no, NodeRun.id)
            .limit(1)
        )
        if source_node is None:
            raise DomainError(
                "RUN_STATE_INVALID", "stepwise record has no initial node configuration", 409
            )
        start_node_key = source_node.flow_node_snapshot_key
        plan["start_node_key"] = start_node_key
        record.automation_plan_json = plan

    if source_node is None:
        has_other_node = db.scalar(
            select(NodeRun.id).where(NodeRun.flow_run_id == record.id).limit(1)
        )
        if has_other_node is not None:
            raise DomainError(
                "RUN_STATE_INVALID", "stepwise record has no initial node configuration", 409
            )
    return start_node_key, source_node


def _stepwise_node_drafts(record: FlowRun) -> dict[str, dict[str, Any]]:
    plan = dict(record.automation_plan_json or {})
    raw_drafts = plan.get("node_drafts")
    if not isinstance(raw_drafts, dict):
        return {}
    return {
        str(node_key): copy.deepcopy(cast(dict[str, Any], draft))
        for node_key, draft in raw_drafts.items()
        if isinstance(node_key, str) and isinstance(draft, dict)
    }


def _save_stepwise_node_drafts(record: FlowRun, drafts: dict[str, dict[str, Any]]) -> None:
    plan = dict(record.automation_plan_json or {})
    plan["node_drafts"] = drafts
    record.automation_plan_json = plan


def _stepwise_draft_bindings(draft: dict[str, Any]) -> dict[str, dict[str, str]]:
    raw_bindings = draft.get("input_bindings")
    if not isinstance(raw_bindings, dict):
        return {}
    return {
        str(field_key): {
            "artifact_version_id": str(binding.get("artifact_version_id") or ""),
            "binding_source": str(binding.get("binding_source") or "HUMAN_START"),
        }
        for field_key, binding in raw_bindings.items()
        if isinstance(field_key, str)
        and isinstance(binding, dict)
        and str(binding.get("artifact_version_id") or "")
    }


def _stepwise_draft_projection(draft: dict[str, Any]) -> dict[str, Any]:
    bindings = _stepwise_draft_bindings(draft)
    return {
        "row_version": int(draft.get("row_version") or 1),
        "rerun_source_node_run_id": draft.get("rerun_source_node_run_id"),
        "startup_mode": str(draft.get("startup_mode") or "PROMPT"),
        "startup_prompt": draft.get("startup_prompt"),
        "agent_preset": draft.get("agent_preset"),
        "gates": list(draft.get("gates") or []),
        "context_ids": draft.get("context_ids"),
        "input_bindings": [
            {
                "input_field_key": field_key,
                "artifact_version_id": binding["artifact_version_id"],
                "binding_source": binding["binding_source"],
            }
            for field_key, binding in sorted(bindings.items())
        ],
    }


def _stepwise_draft_ready(
    snapshot: RunSnapshot, node: dict[str, Any], draft: dict[str, Any]
) -> bool:
    if str(draft.get("startup_mode") or "PROMPT") != "PROMPT":
        return False
    preset = draft.get("agent_preset")
    if (
        not str(draft.get("startup_prompt") or "").strip()
        or not isinstance(preset, dict)
        or not str(preset.get("model_provider_id") or "").strip()
        or not str(preset.get("model_name") or "").strip()
    ):
        return False
    bindings = _stepwise_draft_bindings(draft)
    return all(
        not field.required or field.key in bindings
        for field in _effective_input_fields(snapshot, node)
    )


def _stepwise_node_draft(record: FlowRun, node_key: str) -> dict[str, Any] | None:
    return _stepwise_node_drafts(record).get(node_key)


def stepwise_record_template_readiness(db: Session, run_id: str) -> dict[str, Any]:
    """Project complete Case-template readiness without changing the stepwise record."""

    record = _run(db, run_id)
    if record.run_mode != "MANUAL" or record.parent_flow_run_id is None:
        raise illegal("stepwise templates must be configured stepwise records", state=record.state)
    snapshot = _active_snapshot(db, record)
    start_node_key, _source_node = _stepwise_initial_node(db, record)
    reachable = _reachable_node_keys(snapshot.definition_json, start_node_key)
    drafts = _stepwise_node_drafts(record)
    mappings_by_target: dict[str, set[str]] = {}
    for mapping in snapshot.definition_json.get("port_mappings", []):
        source = str(mapping.get("source_instance_key") or "")
        target = str(mapping.get("target_instance_key") or "")
        field = str(mapping.get("target_input_key") or "")
        if source in reachable and target in reachable and field:
            mappings_by_target.setdefault(target, set()).add(field)
    node_readiness: list[dict[str, Any]] = []
    missing: list[str] = []
    incomplete: dict[str, list[str]] = {}
    for node_key in reachable:
        node = _node(snapshot, node_key)
        draft = drafts.get(node_key)
        if draft is None:
            missing.append(node_key)
            node_readiness.append(
                {
                    "node_key": node_key,
                    "node_name": str(node.get("alias") or node_key),
                    "status": "MISSING_DRAFT",
                    "missing_fields": [],
                    "has_prompt": False,
                    "has_agent": False,
                    "gate_count": 0,
                    "mapped_input_fields": sorted(mappings_by_target.get(node_key, set())),
                }
            )
            continue
        missing_fields = [
            field.key
            for field in _input_fields(node)
            if field.required
            and field.key not in _stepwise_draft_bindings(draft)
            and field.key not in mappings_by_target.get(node_key, set())
        ]
        preset = draft.get("agent_preset")
        has_prompt = bool(str(draft.get("startup_prompt") or "").strip())
        has_agent = bool(
            isinstance(preset, dict)
            and str(preset.get("model_provider_id") or "").strip()
            and str(preset.get("model_name") or "").strip()
        )
        complete = (
            str(draft.get("startup_mode") or "") == "PROMPT"
            and has_prompt
            and has_agent
            and not missing_fields
        )
        if not complete:
            incomplete[node_key] = missing_fields
        node_readiness.append(
            {
                "node_key": node_key,
                "node_name": str(node.get("alias") or node_key),
                "status": "READY" if complete else "INCOMPLETE",
                "missing_fields": missing_fields,
                "has_prompt": has_prompt,
                "has_agent": has_agent,
                "gate_count": len(list(draft.get("gates") or [])),
                "mapped_input_fields": sorted(mappings_by_target.get(node_key, set())),
            }
        )
    return {
        "ready": not missing and not incomplete,
        "start_node_key": start_node_key,
        "reachable_node_keys": reachable,
        "missing_node_keys": missing,
        "incomplete": incomplete,
        "nodes": node_readiness,
    }


def validate_stepwise_record_template(db: Session, run_id: str) -> dict[str, Any]:
    """Require every reachable node to have a reusable stepwise configuration."""

    readiness = stepwise_record_template_readiness(db, run_id)
    if not readiness["ready"]:
        raise DomainError(
            "STEPWISE_TEMPLATE_INCOMPLETE",
            "every reachable stepwise node must be configured before Case launch",
            422,
            {
                "start_node_key": readiness["start_node_key"],
                "missing_node_keys": readiness["missing_node_keys"],
                "incomplete": readiness["incomplete"],
            },
        )
    return {
        "start_node_key": readiness["start_node_key"],
        "reachable_node_keys": readiness["reachable_node_keys"],
    }


def _copy_stepwise_draft_from_attempt(
    db: Session,
    source_run: FlowRun,
    target_run: FlowRun,
    source_node: NodeRun,
    attempt: NodeAttempt,
) -> tuple[dict[str, Any], int]:
    """Convert a legacy frozen first Attempt into an editable record draft."""

    if attempt.startup_mode != "PROMPT":
        raise DomainError(
            "STEPWISE_DRAFT_MODE_INVALID",
            "only prompt attempts can be copied into a stepwise draft",
            409,
        )
    bindings: dict[str, dict[str, str]] = {}
    for binding in _bindings(db, attempt.id):
        artifact = db.get(ArtifactVersion, binding.artifact_version_id)
        if (
            binding.binding_source == "PORT_MAPPING"
            or artifact is None
            or artifact.producer_attempt_id is not None
        ):
            continue
        bindings[binding.input_field_key] = {
            "artifact_version_id": _copy_automatic_plan_artifact(
                db,
                source_run,
                target_run,
                source_node.flow_node_snapshot_key,
                artifact.id,
                source="STEPWISE_DRAFT_COPY",
            ),
            "binding_source": "HUMAN_START",
        }
    return (
        {
            "row_version": 1,
            "startup_mode": "PROMPT",
            "startup_prompt": attempt.startup_prompt,
            "agent_preset": copy.deepcopy(attempt.agent_preset_json),
            "gates": copy.deepcopy(attempt.gate_policies_json or []),
            "context_ids": copy.deepcopy(attempt.context_ids_json or []),
            "input_bindings": bindings,
        },
        len(bindings),
    )


def _copy_stepwise_draft(
    db: Session,
    source_run: FlowRun,
    target_run: FlowRun,
    node_key: str,
    draft: dict[str, Any],
) -> tuple[dict[str, Any], int]:
    """Copy an editable stepwise draft without carrying execution artifacts."""

    bindings: dict[str, dict[str, str]] = {}
    for field_key, binding in _stepwise_draft_bindings(draft).items():
        artifact = db.get(ArtifactVersion, binding["artifact_version_id"])
        if (
            binding["binding_source"] == "PORT_MAPPING"
            or artifact is None
            or artifact.producer_attempt_id is not None
        ):
            continue
        bindings[field_key] = {
            "artifact_version_id": _copy_automatic_plan_artifact(
                db,
                source_run,
                target_run,
                node_key,
                artifact.id,
                source="STEPWISE_DRAFT_COPY",
            ),
            "binding_source": "HUMAN_START",
        }
    return (
        {
            "row_version": 1,
            "startup_mode": "PROMPT",
            "startup_prompt": draft.get("startup_prompt"),
            "agent_preset": copy.deepcopy(draft.get("agent_preset")),
            "gates": copy.deepcopy(list(draft.get("gates") or [])),
            "context_ids": copy.deepcopy(list(draft.get("context_ids") or [])),
            "input_bindings": bindings,
        },
        len(bindings),
    )


def save_stepwise_node_draft(
    db: Session,
    run_id: str,
    instance_key: str,
    payload: StepwiseNodeDraftWrite,
) -> dict[str, Any]:
    """Save editable stepwise configuration without creating an Attempt."""

    run = _locked_run(db, run_id)
    if run.run_mode != "MANUAL" or run.parent_flow_run_id is None:
        raise illegal("only a stepwise record can save a node draft", state=run.state)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("terminal stepwise record cannot save configuration", state=run.state)
    if payload.startup_mode != "PROMPT":
        raise DomainError(
            "STEPWISE_DRAFT_MODE_INVALID", "stepwise drafts require PROMPT startup", 422
        )
    snapshot = _active_snapshot(db, run)
    node = _node(snapshot, instance_key)
    drafts = _stepwise_node_drafts(run)
    existing = drafts.get(instance_key)
    existing_version = int(existing.get("row_version") or 1) if existing else 1
    if payload.expected_row_version != existing_version:
        raise conflict(
            "stepwise node draft was modified",
            expected=payload.expected_row_version,
            actual=existing_version,
        )
    # Match continuous plans: reject unavailable model configuration while the
    # draft is still editable, then persist the resolved immutable identities.
    preset = _freeze_draft_agent_preset(db, payload.agent_preset.model_dump())
    frozen_gates: list[dict[str, Any]] = []
    for gate in payload.gates:
        gate_config = agent_sessions.resolve_session_config(
            db,
            model_provider_id=gate.agent_preset.model_provider_id,
            model_name=gate.agent_preset.model_name,
            reasoning_effort=gate.agent_preset.reasoning_effort,
            fallback_models=(),
            capability_version_ids=(),
        )
        frozen_gates.append(
            {
                "id": str(uuid4()),
                "stage": gate.stage,
                "position": gate.position,
                "gate_type": gate.gate_type,
                "enabled": gate.enabled,
                "timeout_seconds": gate.timeout_seconds,
                "config": copy.deepcopy(gate.config),
                "agent_preset": {
                    "model_provider_id": gate_config.model_provider_id,
                    "model_name": gate_config.model_name,
                    "reasoning_effort": gate_config.reasoning_effort,
                },
            }
        )
    existing_bindings = _stepwise_draft_bindings(existing or {})
    artifact_ids = dict(payload.artifact_ids)
    for field_key, binding in existing_bindings.items():
        if binding["binding_source"] != "PORT_MAPPING":
            continue
        requested = artifact_ids.get(field_key)
        if requested is not None and requested != binding["artifact_version_id"]:
            raise DomainError(
                "INPUT_BINDING_IMMUTABLE",
                "a mapped upstream input cannot be replaced by manual input",
                409,
                {"field": field_key},
            )
        artifact_ids[field_key] = binding["artifact_version_id"]
    input_fields = {field.key: field.data_type for field in _input_fields(node)}
    unknown_urls = sorted(set(payload.input_urls) - set(input_fields))
    non_url_inputs = sorted(
        field_key for field_key in payload.input_urls if input_fields[field_key] != "URL"
    )
    if unknown_urls or non_url_inputs:
        raise DomainError(
            "INPUT_BINDING_INVALID",
            "input URL does not match the target node input",
            422,
            {"fields": unknown_urls or non_url_inputs},
        )
    for field_key, uri in payload.input_urls.items():
        artifact = _register_artifact(
            db,
            run.id,
            prepare_artifact(
                ArtifactWrite(
                    field_key=field_key,
                    artifact_type="URL",
                    uri=uri,
                    metadata={"source": "STEPWISE_DRAFT"},
                )
            ),
            source="STEPWISE_DRAFT",
            consumer_node_key=instance_key,
        )
        artifact_ids[field_key] = artifact.id
    _validate_input_bindings(db, run, node, artifact_ids)
    required_inputs = {
        field.key for field in _effective_input_fields(snapshot, node) if field.required
    }
    missing_inputs = sorted(required_inputs - set(artifact_ids))
    if missing_inputs:
        raise DomainError(
            "STEPWISE_DRAFT_INPUTS_INCOMPLETE",
            "required node inputs must be configured before saving the stepwise draft",
            422,
            {"fields": missing_inputs},
        )
    executor = cast(dict[str, Any], node.get("asset", {}).get("executor") or {})
    effective_context_prompt = (
        str(preset["node_context_prompt"])
        if preset.get("node_context_prompt") is not None
        else str(executor.get("context_prompt") or "")
    )
    drafts[instance_key] = {
        "row_version": existing_version + 1,
        "rerun_source_node_run_id": (existing or {}).get("rerun_source_node_run_id"),
        "rerun_workspace_ref": (existing or {}).get("rerun_workspace_ref"),
        "startup_mode": "PROMPT",
        "startup_prompt": payload.startup_prompt,
        "agent_preset": preset,
        "gates": frozen_gates,
        "context_ids": (
            [_MANUAL_NODE_CONTEXT_ID]
            if preset["node_context_enabled"] and effective_context_prompt.strip()
            else []
        ),
        "input_bindings": {
            field_key: {
                "artifact_version_id": artifact_id,
                "binding_source": (
                    existing_bindings[field_key]["binding_source"]
                    if field_key in existing_bindings
                    and existing_bindings[field_key]["binding_source"] == "PORT_MAPPING"
                    else "HUMAN_START"
                ),
            }
            for field_key, artifact_id in artifact_ids.items()
        },
    }
    _save_stepwise_node_drafts(run, drafts)
    run.row_version += 1
    _event(
        db,
        run.id,
        "STEPWISE_NODE_DRAFT_SAVED",
        {"flow_node_key": instance_key, "row_version": existing_version + 1},
    )
    finish(db)
    return _stepwise_draft_projection(drafts[instance_key])


def save_stepwise_runtime_ports(
    db: Session, run_id: str, payload: StepwiseRuntimePortsWrite
) -> dict[str, Any]:
    """Freeze run-level ports for unstarted nodes in one stepwise record."""

    run = _locked_run(db, run_id)
    if run.run_mode != "MANUAL" or run.parent_flow_run_id is None:
        raise illegal("only a stepwise record can change runtime ports", state=run.state)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("terminal stepwise record cannot change runtime ports", state=run.state)
    active = _active_snapshot(db, run)
    if active.version != payload.expected_active_snapshot_version:
        raise conflict(
            "stepwise runtime ports were modified",
            expected=payload.expected_active_snapshot_version,
            actual=active.version,
        )
    definition = copy.deepcopy(active.definition_json)
    nodes = {
        str(node.get("instance_key") or ""): node
        for node in definition.get("nodes", [])
        if isinstance(node, dict) and str(node.get("instance_key") or "")
    }
    unknown_nodes = sorted(set(payload.node_ports) - set(nodes))
    if unknown_nodes:
        raise DomainError(
            "RUN_PORTS_INVALID",
            "runtime ports reference an unknown node",
            422,
            {"nodes": unknown_nodes},
        )
    started_nodes = {
        str(key)
        for key in db.scalars(
            select(NodeRun.flow_node_snapshot_key).where(NodeRun.flow_run_id == run.id)
        )
    }
    changed_started = sorted(set(payload.node_ports) & started_nodes)
    if changed_started:
        raise DomainError(
            "RUN_PORTS_STARTED_NODE_IMMUTABLE",
            "runtime ports cannot change nodes that already have execution records",
            409,
            {"node_keys": changed_started},
        )
    for node_key, ports in payload.node_ports.items():
        inputs = [field.model_dump() for field in ports.get("inputs", [])]
        outputs = [field.model_dump() for field in ports.get("outputs", [])]
        for field in inputs:
            field.update(required=False, runtime_port=True)
            field.pop("template_url", None)
        for field in outputs:
            field["runtime_port"] = True
            field.pop("template_url", None)
        nodes[node_key]["runtime_port_overrides"] = {"inputs": inputs, "outputs": outputs}

    def _identity(item: Any) -> tuple[str, str, str, str]:
        get = item.get if isinstance(item, dict) else lambda key: getattr(item, key)
        return (
            str(get("source_instance_key") or ""),
            str(get("source_output_key") or ""),
            str(get("target_instance_key") or ""),
            str(get("target_input_key") or ""),
        )

    runtime_mappings: list[dict[str, Any]] = [
        {**item.model_dump(), "runtime_port": True} for item in payload.port_mappings
    ]
    removals = {_identity(item) for item in payload.remove_port_mappings}
    touched_nodes = {item["source_instance_key"] for item in runtime_mappings} | {
        item["target_instance_key"] for item in runtime_mappings
    }
    touched_nodes |= {key for identity in removals for key in (identity[0], identity[2])}
    unknown_mapping_nodes = sorted(touched_nodes - set(nodes))
    if unknown_mapping_nodes:
        raise DomainError(
            "RUN_PORTS_INVALID",
            "runtime mappings reference an unknown node",
            422,
            {"nodes": unknown_mapping_nodes},
        )
    changed_mapping_nodes = sorted(touched_nodes & started_nodes)
    if changed_mapping_nodes:
        raise DomainError(
            "RUN_PORTS_STARTED_NODE_IMMUTABLE",
            "runtime mappings cannot change nodes that already have execution records",
            409,
            {"node_keys": changed_mapping_nodes},
        )
    existing_runtime = {
        _identity(item)
        for item in definition.get("port_mappings", [])
        if isinstance(item, dict) and item.get("runtime_port")
    }
    missing_removals = sorted(removals - existing_runtime)
    if missing_removals:
        raise DomainError(
            "RUN_PORTS_INVALID",
            "a runtime mapping to remove does not exist",
            422,
            {"mappings": [list(identity) for identity in missing_removals]},
        )

    def _port_exists(node_key: str, key: str, *, output: bool) -> bool:
        node = nodes.get(node_key) or {}
        fields = _runtime_output_fields(node) if output else _runtime_input_fields(node)
        return any(str(field.get("field_key") or "") == key for field in fields)

    configured_nodes = set(payload.node_ports)
    kept: list[dict[str, Any]] = []
    for item in definition.get("port_mappings", []):
        if isinstance(item, dict) and item.get("runtime_port"):
            identity = _identity(item)
            replaced = bool(runtime_mappings) and (
                identity[0] in configured_nodes or identity[2] in configured_nodes
            )
            # Deleting a run-level port also deletes the connections that used it.
            dangling = not _port_exists(identity[0], identity[1], output=True) or not _port_exists(
                identity[2], identity[3], output=False
            )
            if identity in removals or replaced or dangling:
                continue
        kept.append(item)
    definition["port_mappings"] = kept + runtime_mappings
    _validate_runtime_definition_ports(definition)
    environment = lock_referenceable_version(db, run.environment_version_id or "")
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The FlowRun Environment Version is unavailable",
            409,
            {"environment_version_id": run.environment_version_id},
        )
    identity = runtime_server_identity(
        environment.manifest_json,
        environment_version_id=environment.id,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )
    manifest = _compile_runtime_manifest(
        definition,
        server_identity=identity,
        protocol_profile=environment.runtime_protocol_profile,
    )
    snapshot = RunSnapshot(
        flow_run_id=run.id,
        version=active.version + 1,
        schema_version=active.schema_version,
        definition_json=definition,
        definition_hash=_hash(definition),
        runtime_manifest_json=manifest,
        runtime_manifest_hash=_runtime_manifest_hash(manifest),
        environment_version_id=run.environment_version_id,
    )
    db.add(snapshot)
    db.flush()
    hold_snapshot_memory_references(db, snapshot_id=snapshot.id, runtime_manifest=manifest)
    run.active_snapshot_id = snapshot.id
    run.row_version += 1
    _event(
        db,
        run.id,
        "STEPWISE_RUNTIME_PORTS_SAVED",
        {
            "snapshot_version": snapshot.version,
            "node_keys": sorted(payload.node_ports),
            "mapping_count": len(runtime_mappings),
        },
    )
    finish(db)
    return run_detail(db, run.id)


def reactivate_stepwise_node_for_rerun(
    db: Session,
    run_id: str,
    instance_key: str,
    source_node_run_id: str,
) -> dict[str, Any]:
    """Reopen one accepted predecessor while its direct successor is still unstarted."""

    run = _locked_run(db, run_id)
    if run.run_mode != "MANUAL" or run.parent_flow_run_id is None:
        raise illegal("only a stepwise record can rerun a node", state=run.state)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("terminal stepwise record cannot rerun a node", state=run.state)
    source = _node_run(db, source_node_run_id)
    if source.flow_run_id != run.id or source.flow_node_snapshot_key != instance_key:
        raise not_found("node_run", source_node_run_id)
    if source.state != NodeRunState.ACCEPTED or source.accepted_attempt_id is None:
        raise illegal("only an accepted node can be rerun", state=source.state)
    snapshot = _active_snapshot(db, run)
    successors = _successor_keys(snapshot, instance_key)
    if not successors:
        raise conflict("final node cannot be rerun", flow_node_key=instance_key)
    drafts = _stepwise_node_drafts(run)
    unstarted_successors = [
        key
        for key in successors
        if key in drafts
        and db.scalar(
            select(NodeRun.id).where(
                NodeRun.flow_run_id == run.id,
                NodeRun.flow_node_snapshot_key == key,
            )
        )
        is None
    ]
    if len(unstarted_successors) != len(successors):
        raise conflict(
            "node can rerun only before its next node starts", flow_node_key=instance_key
        )
    attempt = _attempt(db, source.accepted_attempt_id)
    draft = {
        "row_version": 1,
        "startup_mode": "PROMPT",
        "startup_prompt": attempt.startup_prompt,
        "agent_preset": copy.deepcopy(attempt.agent_preset_json),
        "gates": copy.deepcopy(attempt.gate_policies_json or []),
        "context_ids": copy.deepcopy(attempt.context_ids_json or []),
        "input_bindings": {
            binding.input_field_key: {
                "artifact_version_id": binding.artifact_version_id,
                "binding_source": binding.binding_source,
            }
            for binding in _bindings(db, attempt.id)
        },
        "rerun_source_node_run_id": source.id,
        "rerun_workspace_ref": attempt.workspace_ref,
    }
    for successor_key in successors:
        drafts.pop(successor_key, None)
    drafts[instance_key] = draft
    _save_stepwise_node_drafts(run, drafts)
    run.row_version += 1
    _event(
        db,
        run.id,
        "STEPWISE_NODE_RERUN_EDITABLE",
        {
            "flow_node_key": instance_key,
            "source_node_run_id": source.id,
            "unstarted_successor_keys": unstarted_successors,
        },
        source.id,
        attempt.id,
    )
    finish(db)
    return _stepwise_draft_projection(draft)


def cancel_stepwise_node_rerun_edit(db: Session, run_id: str, instance_key: str) -> dict[str, Any]:
    """Discard an unstarted rerun edit without altering its accepted history."""

    run = _locked_run(db, run_id)
    if run.run_mode != "MANUAL" or run.parent_flow_run_id is None:
        raise illegal("only a stepwise record can cancel a rerun edit", state=run.state)
    drafts = _stepwise_node_drafts(run)
    draft = drafts.get(instance_key)
    if draft is None or not draft.get("rerun_source_node_run_id"):
        raise DomainError("STEPWISE_RERUN_EDIT_MISSING", "node has no active rerun edit", 409)
    source = _node_run(db, str(draft["rerun_source_node_run_id"]))
    if source.flow_run_id != run.id or source.flow_node_snapshot_key != instance_key:
        raise DomainError(
            "STEPWISE_RERUN_EDIT_INVALID", "rerun edit no longer matches its source node", 409
        )
    drafts.pop(instance_key)
    _save_stepwise_node_drafts(run, drafts)
    run.row_version += 1
    _event(
        db,
        run.id,
        "STEPWISE_NODE_RERUN_EDIT_CANCELLED",
        {"flow_node_key": instance_key, "source_node_run_id": source.id},
        source.id,
        source.accepted_attempt_id,
    )
    finish(db)
    return run_detail(db, run.id)


def start_stepwise_node_draft(
    db: Session,
    run_id: str,
    instance_key: str,
    payload: StepwiseNodeDraftStartWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    """Freeze the saved draft into an Attempt, then use normal start semantics."""

    run = _locked_run(db, run_id)
    if run.run_mode != "MANUAL" or run.parent_flow_run_id is None:
        raise illegal("only a stepwise record can start a node draft", state=run.state)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("terminal stepwise record cannot start a node draft", state=run.state)
    snapshot = _active_snapshot(db, run)
    node = _node(snapshot, instance_key)
    draft = _stepwise_node_draft(run, instance_key)
    if draft is None:
        raise DomainError(
            "STEPWISE_DRAFT_MISSING", "stepwise node configuration has not been saved", 409
        )
    draft_version = int(draft.get("row_version") or 1)
    if draft_version != payload.expected_row_version:
        raise conflict(
            "stepwise node draft was modified",
            expected=payload.expected_row_version,
            actual=draft_version,
        )
    if not _stepwise_draft_ready(snapshot, node, draft):
        raise DomainError(
            "STEPWISE_DRAFT_NOT_READY",
            "stepwise node configuration is incomplete",
            422,
            {"flow_node_key": instance_key},
        )
    start_node_key, _initial_node = _stepwise_initial_node(db, run)
    if instance_key != start_node_key:
        predecessors = {
            str(edge.get("source_instance_key") or "")
            for edge in snapshot.definition_json.get("edges", [])
            if str(edge.get("target_instance_key") or "") == instance_key
        }
        accepted_predecessors = {
            node_run.flow_node_snapshot_key
            for node_run in db.scalars(select(NodeRun).where(NodeRun.flow_run_id == run.id))
            if node_run.state == NodeRunState.ACCEPTED
        }
        if not predecessors.issubset(accepted_predecessors):
            raise DomainError(
                "STEPWISE_NODE_NOT_READY",
                "all direct predecessor nodes must be accepted before this node starts",
                409,
                {
                    "flow_node_key": instance_key,
                    "waiting_predecessor_keys": sorted(predecessors - accepted_predecessors),
                },
            )

    action = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if action is not None:
        if action.action_type != "START_STEPWISE_NODE_DRAFT" or not action.attempt_id:
            raise conflict("stepwise start idempotency key is already used")
        return attempt_detail(db, action.attempt_id)
    environment_id = run.environment_version_id
    if environment_id is None:
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED", "stepwise record has no Environment Version", 409
        )
    environment = lock_referenceable_version(db, environment_id)
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "stepwise record Environment Version is unavailable",
            409,
        )
    _create_stepwise_record_runtime(db, run, environment, snapshot)
    bindings = _stepwise_draft_bindings(draft)
    node_run, attempt = _create_node_run(
        db,
        run,
        instance_key,
        {field_key: value["artifact_version_id"] for field_key, value in bindings.items()},
        "STEPWISE_DRAFT_START",
        copy.deepcopy(cast(list[dict[str, Any]], draft["gates"])),
        context_ids=copy.deepcopy(cast(list[str], draft["context_ids"])),
        agent_preset=copy.deepcopy(cast(dict[str, Any], draft["agent_preset"])),
        startup_prompt=str(draft["startup_prompt"]),
        awaiting_start_confirmation=True,
        reuse_workspace_ref=(
            str(draft["rerun_workspace_ref"]) if draft.get("rerun_workspace_ref") else None
        ),
    )
    for binding in _bindings(db, attempt.id):
        binding.binding_source = bindings[binding.input_field_key]["binding_source"]
    _action(
        db,
        run.id,
        "START_STEPWISE_NODE_DRAFT",
        idempotency_key,
        {
            "flow_node_key": instance_key,
            "draft_row_version": draft_version,
            "rerun_source_node_run_id": draft.get("rerun_source_node_run_id"),
        },
        node_run.id,
        attempt.id,
    )
    _event(
        db,
        run.id,
        "STEPWISE_NODE_DRAFT_STARTED",
        {
            "flow_node_key": instance_key,
            "draft_row_version": draft_version,
            "rerun_source_node_run_id": draft.get("rerun_source_node_run_id"),
        },
        node_run.id,
        attempt.id,
    )
    return confirm_start(
        db,
        attempt.id,
        AttemptStartWrite(
            expected_state_version=attempt.state_version,
            startup_mode="PROMPT",
            prompt=attempt.startup_prompt,
        ),
        f"stepwise-draft-start:{attempt.id}",
    )


def copy_nested_stepwise_run_record(
    db: Session,
    parent_run_id: str,
    source_record_id: str,
    payload: StepwiseRunRecordCopyWrite,
    *,
    as_template: bool = False,
) -> dict[str, Any]:
    """Copy a stepwise record's first-node initial configuration into a new record.

    ``as_template`` is for cloning a Case launch template. A template is only a configuration
    source and is never executed in place, so the parent being COMPLETED/CANCELLED is no
    obstacle; the copy is still a DRAFT record that starts no node.
    """

    parent = _locked_run(db, parent_run_id)
    if parent.run_mode != "MANUAL" or parent.parent_flow_run_id is not None:
        raise illegal("stepwise records require a top-level standard FlowRun", state=parent.state)
    if not as_template and parent.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("terminal FlowRun cannot copy a stepwise record", state=parent.state)
    source = _locked_run(db, source_record_id)
    is_legacy_parent_record = source.id == parent.id
    if not is_legacy_parent_record and (
        source.parent_flow_run_id != parent.id
        or source.run_mode != "MANUAL"
        or source.parent_flow_run_id is None
    ):
        raise not_found("stepwise_run_record", source_record_id)
    source_start_node_key, source_node = _stepwise_initial_node(db, source)
    copied_record = _create_nested_stepwise_run_record(
        db,
        parent.id,
        StepwiseRunRecordWrite(name=payload.name, start_node_key=source_start_node_key),
        allow_terminal_parent=as_template,
    )
    source_drafts = _stepwise_node_drafts(source)
    copied_input_count = 0
    source_attempt_id: str | None = None
    source_node_id: str | None = None
    copied_drafts: dict[str, dict[str, Any]] = {}
    if source_drafts:
        for node_key, source_draft in source_drafts.items():
            copied_draft, copied_inputs = _copy_stepwise_draft(
                db, source, copied_record, node_key, source_draft
            )
            copied_drafts[node_key] = copied_draft
            copied_input_count += copied_inputs
    elif source_node is not None:
        initial = db.scalar(
            select(NodeAttempt)
            .where(NodeAttempt.node_run_id == source_node.id)
            .order_by(NodeAttempt.attempt_no)
            .limit(1)
        )
        if initial is None:
            raise DomainError(
                "RUN_STATE_INVALID", "stepwise record has no initial node attempt", 409
            )
        copied_draft, copied_input_count = _copy_stepwise_draft_from_attempt(
            db, source, copied_record, source_node, initial
        )
        copied_drafts[source_start_node_key] = copied_draft
        source_node_id = source_node.id
        source_attempt_id = initial.id
    if copied_drafts:
        _save_stepwise_node_drafts(copied_record, copied_drafts)
    event_payload = {
        "source_record_id": source.id,
        "source_node_run_id": source_node_id,
        "source_attempt_id": source_attempt_id,
        "copied_input_count": copied_input_count,
        "copied_node_draft_keys": sorted(copied_drafts),
    }
    _event(db, copied_record.id, "STEPWISE_RUN_RECORD_COPIED", event_payload)
    _event(db, parent.id, "STEPWISE_RUN_RECORD_COPIED", event_payload)
    finish(db)
    return run_detail(db, copied_record.id)


def list_nested_stepwise_run_records(db: Session, parent_run_id: str) -> list[dict[str, Any]]:
    parent = _run(db, parent_run_id)
    records = list(
        db.scalars(
            select(FlowRun)
            .where(
                FlowRun.parent_flow_run_id == parent.id,
                FlowRun.run_mode == "MANUAL",
            )
            .order_by(FlowRun.started_at.desc(), FlowRun.id.desc())
        )
    )
    return [run_detail(db, record.id) for record in records]


def delete_nested_stepwise_run_record(db: Session, parent_run_id: str, record_id: str) -> None:
    parent = _locked_run(db, parent_run_id)
    record = nested_stepwise_run_record(db, parent.id, record_id)
    _assert_run_not_schedule_template(db, record.id)
    _delete_run_records(db, record.id)
    _event(db, parent.id, "STEPWISE_RUN_RECORD_DELETED", {"record_id": record_id})
    finish(db)


def create_automatic_run_draft(
    db: Session,
    flow_id: str,
    payload: AutomaticRunDraftWrite,
    *,
    parent_flow_run_id: str | None = None,
) -> dict[str, Any]:
    flow = load_flow(db, flow_id)
    _require_startable_flow(db, flow_id)
    environment = lock_referenceable_version(db, payload.environment_version_id)
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The selected automatic-run Environment Version is not READY",
            422,
            {"environment_version_id": payload.environment_version_id},
        )
    server_identity = runtime_server_identity(
        environment.manifest_json,
        environment_version_id=environment.id,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )
    definition = _snapshot_definition(db, flow_id, environment_version_id=environment.id)
    run_no = _next_flow_run_number(db, flow_id, top_level=parent_flow_run_id is None)
    run = FlowRun(
        flow_definition_id=flow_id,
        run_no=run_no,
        name=(payload.name or "").strip() or f"{flow.name} · 连续运行 #{run_no}",
        run_mode="AUTOMATIC",
        state=FlowRunState.DRAFT,
        environment_version_id=environment.id,
        parent_flow_run_id=parent_flow_run_id,
    )
    db.add(run)
    db.flush()
    plan = _freeze_automatic_plan(
        db,
        run,
        definition,
        start_node_key=payload.start_node_key,
        node_plans=payload.node_plans,
    )
    plan["git_identity"] = default_git_identity(db)
    run.automation_plan_json = plan
    runtime_manifest = _compile_runtime_manifest(
        definition,
        server_identity=server_identity,
        protocol_profile=environment.runtime_protocol_profile,
    )
    snapshot = RunSnapshot(
        flow_run_id=run.id,
        version=1,
        schema_version=2,
        definition_json=definition,
        definition_hash=_hash(definition),
        runtime_manifest_json=runtime_manifest,
        runtime_manifest_hash=_runtime_manifest_hash(runtime_manifest),
        environment_version_id=environment.id,
    )
    db.add(snapshot)
    db.flush()
    hold_snapshot_memory_references(db, snapshot_id=snapshot.id, runtime_manifest=runtime_manifest)
    run.active_snapshot_id = snapshot.id
    _event(
        db,
        run.id,
        "AUTOMATIC_RUN_DRAFT_CREATED",
        {
            "snapshot_version": 1,
            "environment_version_id": environment.id,
            "start_node_key": payload.start_node_key,
        },
    )
    finish(db)
    return run_detail(db, run.id)


def create_nested_automatic_run_draft(
    db: Session, parent_run_id: str, payload: AutomaticRunDraftWrite
) -> dict[str, Any]:
    parent = _run(db, parent_run_id)
    if parent.run_mode != "MANUAL":
        raise illegal("automatic records require a standard parent FlowRun", state=parent.state)
    if parent.environment_version_id != payload.environment_version_id:
        raise DomainError(
            "RUN_ENVIRONMENT_MISMATCH",
            "Automatic records must use their parent FlowRun Environment Version",
            422,
        )
    return create_automatic_run_draft(
        db, parent.flow_definition_id, payload, parent_flow_run_id=parent.id
    )


def list_nested_automatic_runs(db: Session, parent_run_id: str) -> list[dict[str, Any]]:
    parent = _run(db, parent_run_id)
    children = list(
        db.scalars(
            select(FlowRun)
            .where(
                FlowRun.parent_flow_run_id == parent.id,
                FlowRun.run_mode == "AUTOMATIC",
                ~select(RunEvent.cursor)
                .where(
                    RunEvent.flow_run_id == FlowRun.id,
                    RunEvent.event_type == "AUTOMATIC_RUN_DELETE_REQUESTED",
                )
                .exists(),
            )
            .order_by(FlowRun.started_at.desc())
        )
    )
    return [run_detail(db, child.id) for child in children]


def _automatic_run_summary(
    run: FlowRun,
    schedule: FlowRunSchedule | None,
    node_state_counts: dict[str, int],
    usage: dict[str, int | float | str | None],
) -> dict[str, Any]:
    """Project only the fields required by the automatic-record rail."""

    plan = run.automation_plan_json or {}
    node_plans = plan.get("node_plans")
    reachable_node_keys = plan.get("reachable_node_keys")
    readiness = plan.get("readiness")
    readiness_issues = readiness.get("issues") if isinstance(readiness, dict) else []
    total = sum(node_state_counts.values())
    accepted = node_state_counts.get(NodeRunState.ACCEPTED, 0)
    terminal = sum(
        node_state_counts.get(state, 0)
        for state in (NodeRunState.ACCEPTED, NodeRunState.FAILED, NodeRunState.CANCELLED)
    )
    return {
        "id": run.id,
        "flow_run_id": run.parent_flow_run_id,
        "run_no": run.run_no,
        "name": run.name,
        "git_identity": record_git_identity(run),
        "state": run.state,
        "row_version": run.row_version,
        "schedule_id": run.schedule_id,
        "schedule_name": schedule.name if schedule else None,
        "schedule_occurrence_id": run.schedule_occurrence_id,
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "plan": {
            "start_node_key": str(plan.get("start_node_key") or ""),
            "reachable_node_count": (
                len(reachable_node_keys) if isinstance(reachable_node_keys, list) else 0
            ),
            "configured_node_count": len(node_plans) if isinstance(node_plans, dict) else 0,
            "readiness": {
                "ready": bool(readiness.get("ready")) if isinstance(readiness, dict) else False,
                "issue_count": len(readiness_issues) if isinstance(readiness_issues, list) else 0,
            },
        },
        "progress": {
            "node_runs": total,
            "accepted": accepted,
            "terminal": terminal,
            "active": total - terminal,
        },
        "usage": usage,
    }


def list_nested_automatic_run_summaries(db: Session, parent_run_id: str) -> list[dict[str, Any]]:
    """List nested continuous-run summaries without loading execution history."""

    parent = _run(db, parent_run_id)
    children = list(
        db.scalars(
            select(FlowRun)
            .where(
                FlowRun.parent_flow_run_id == parent.id,
                FlowRun.run_mode == "AUTOMATIC",
                ~select(RunEvent.cursor)
                .where(
                    RunEvent.flow_run_id == FlowRun.id,
                    RunEvent.event_type == "AUTOMATIC_RUN_DELETE_REQUESTED",
                )
                .exists(),
            )
            .order_by(FlowRun.started_at.desc())
        )
    )
    if not children:
        return []
    child_ids = [child.id for child in children]
    schedule_ids = [child.schedule_id for child in children if child.schedule_id]
    schedules = (
        list(db.scalars(select(FlowRunSchedule).where(FlowRunSchedule.id.in_(schedule_ids))))
        if schedule_ids
        else []
    )
    schedules_by_id = {schedule.id: schedule for schedule in schedules}
    usage_by_run = usage_projection.for_scope(db, field="flow_run_id", ids=child_ids)
    counts_by_run: dict[str, dict[str, int]] = {child.id: {} for child in children}
    for flow_run_id, state, count in db.execute(
        select(NodeRun.flow_run_id, NodeRun.state, func.count(NodeRun.id))
        .where(NodeRun.flow_run_id.in_(child_ids))
        .group_by(NodeRun.flow_run_id, NodeRun.state)
    ):
        counts_by_run[flow_run_id][state] = int(count)
    return [
        _automatic_run_summary(
            child,
            schedules_by_id.get(child.schedule_id),
            counts_by_run[child.id],
            usage_by_run.get(child.id, usage_projection.empty()),
        )
        for child in children
    ]


def nested_automatic_run(db: Session, parent_run_id: str, run_id: str) -> FlowRun:
    child = _run(db, run_id)
    if child.parent_flow_run_id != parent_run_id or child.run_mode != "AUTOMATIC":
        raise not_found("automatic_run", run_id)
    return child


def update_automatic_run_draft(
    db: Session, run_id: str, payload: AutomaticRunDraftUpdateWrite
) -> dict[str, Any]:
    run = _run(db, run_id)
    if run.run_mode != "AUTOMATIC" or run.state != FlowRunState.DRAFT:
        raise illegal("only an automatic run draft can be edited", state=run.state)
    if run.row_version != payload.expected_row_version:
        raise conflict(
            "automatic run draft was modified",
            expected=payload.expected_row_version,
            actual=run.row_version,
        )
    snapshot = _active_snapshot(db, run)
    run.automation_plan_json = _freeze_automatic_plan(
        db,
        run,
        snapshot.definition_json,
        start_node_key=payload.start_node_key,
        node_plans=payload.node_plans,
    )
    if payload.name is not None:
        run.name = payload.name.strip() or run.name
    run.row_version += 1
    _event(
        db,
        run.id,
        "AUTOMATIC_RUN_DRAFT_UPDATED",
        {"start_node_key": payload.start_node_key, "row_version": run.row_version},
    )
    finish(db)
    return run_detail(db, run.id)


def copy_automatic_run_draft(
    db: Session, source_run_id: str, payload: AutomaticRunCopyWrite
) -> dict[str, Any]:
    """Create an independent editable draft from any frozen automatic plan.

    The new FlowRun deliberately reuses the immutable Flow snapshot, but it
    never retains an ArtifactVersion identifier from the source FlowRun.
    This keeps input ownership, deletion protection, and future edits scoped
    to the copied plan.
    """

    source = _run(db, source_run_id)
    if source.run_mode != "AUTOMATIC":
        raise illegal("only an automatic run can be copied", state=source.state)
    if source.environment_version_id is None:
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED", "automatic run has no Environment Version", 409
        )
    source_snapshot = _active_snapshot(db, source)
    source_plan = copy.deepcopy(dict(source.automation_plan_json or {}))
    if not source_plan.get("start_node_key"):
        raise DomainError("AUTOMATION_PLAN_INVALID", "automatic plan is missing a start node", 409)
    run_no = _next_flow_run_number(
        db,
        source.flow_definition_id,
        top_level=source.parent_flow_run_id is None,
    )
    copied = FlowRun(
        flow_definition_id=source.flow_definition_id,
        run_no=run_no,
        name=(payload.name or "").strip() or f"{source.name} · 副本 #{run_no}",
        run_mode="AUTOMATIC",
        state=FlowRunState.DRAFT,
        environment_version_id=source.environment_version_id,
        parent_flow_run_id=source.parent_flow_run_id,
    )
    db.add(copied)
    db.flush()
    snapshot = RunSnapshot(
        flow_run_id=copied.id,
        version=1,
        schema_version=source_snapshot.schema_version,
        definition_json=copy.deepcopy(source_snapshot.definition_json),
        definition_hash=source_snapshot.definition_hash,
        runtime_manifest_json=copy.deepcopy(source_snapshot.runtime_manifest_json),
        runtime_manifest_hash=source_snapshot.runtime_manifest_hash,
        environment_version_id=source.environment_version_id,
    )
    db.add(snapshot)
    db.flush()
    copied.active_snapshot_id = snapshot.id
    node_plans = cast(dict[str, Any], source_plan.get("node_plans") or {})
    for node_key in node_plans:
        plan = _automatic_node_plan(node_plans, str(node_key))
        raw_ids = cast(dict[str, Any], plan.get("artifact_ids") or {})
        copied_ids: dict[str, str] = {}
        for field_key, artifact_id in raw_ids.items():
            copied_ids[str(field_key)] = _copy_automatic_plan_artifact(
                db, source, copied, str(node_key), str(artifact_id)
            )
        plan["artifact_ids"] = copied_ids
        node_plans[str(node_key)] = plan
    source_plan["node_plans"] = node_plans
    source_plan["git_identity"] = default_git_identity(db)
    upgraded_gate_ids = _upgrade_legacy_automatic_plan_gate_ids(source_plan)
    source_plan["status"] = "DRAFT"
    copied.automation_plan_json = source_plan
    hold_snapshot_memory_references(
        db, snapshot_id=snapshot.id, runtime_manifest=snapshot.runtime_manifest_json
    )
    _event(
        db,
        copied.id,
        "AUTOMATIC_RUN_DRAFT_COPIED",
        {"source_run_id": source.id, "snapshot_version": snapshot.version},
    )
    if upgraded_gate_ids:
        _event(
            db,
            copied.id,
            "AUTOMATIC_RUN_COPY_GATE_IDS_UPGRADED",
            {"gates": upgraded_gate_ids, "source_run_id": source.id},
        )
    finish(db)
    return run_detail(db, copied.id)


def _portable_automatic_agent_preset(raw: object) -> dict[str, Any]:
    preset = cast(dict[str, Any], raw if isinstance(raw, dict) else {})
    return {
        "capability_version_ids": list(preset.get("capability_version_ids") or []),
        "model_provider_id": preset.get("model_provider_id"),
        "model_name": preset.get("model_name"),
        "reasoning_effort": preset.get("reasoning_effort"),
        "fallback_models": copy.deepcopy(list(preset.get("fallback_models") or [])),
        "node_context_enabled": bool(preset.get("node_context_enabled")),
        "node_context_prompt": preset.get("node_context_prompt"),
    }


def _portable_automatic_gate(raw: object) -> dict[str, Any]:
    gate = cast(dict[str, Any], raw if isinstance(raw, dict) else {})
    preset = cast(dict[str, Any], gate.get("agent_preset") or {})
    return {
        "stage": gate.get("stage"),
        "position": gate.get("position"),
        "gate_type": gate.get("gate_type", "PROMPT"),
        "enabled": bool(gate.get("enabled", True)),
        "timeout_seconds": gate.get("timeout_seconds", 300),
        "config": copy.deepcopy(dict(gate.get("config") or {})),
        "agent_preset": {
            "model_provider_id": preset.get("model_provider_id"),
            "model_name": preset.get("model_name"),
            "reasoning_effort": preset.get("reasoning_effort"),
        },
    }


def _portable_automatic_node_plans(raw: object) -> dict[str, Any]:
    plans = cast(dict[str, Any], raw if isinstance(raw, dict) else {})
    portable: dict[str, Any] = {}
    for node_key, raw_plan in plans.items():
        plan = cast(dict[str, Any], raw_plan if isinstance(raw_plan, dict) else {})
        # Artifact IDs are FlowRun-scoped and files cannot be safely represented
        # in clipboard JSON. Keep only explicit URL inputs.
        portable[str(node_key)] = {
            "startup_prompt": plan.get("startup_prompt"),
            "agent_preset": _portable_automatic_agent_preset(plan.get("agent_preset")),
            "gates": [_portable_automatic_gate(gate) for gate in list(plan.get("gates") or [])],
            "artifact_ids": {},
            "input_urls": copy.deepcopy(dict(plan.get("input_urls") or {})),
        }
    return portable


def export_nested_automatic_run_configs(
    db: Session, parent_run_id: str, payload: AutomaticRecordConfigExportWrite
) -> dict[str, Any]:
    """Export only portable initial metadata from selected continuous records.

    Environments, artifacts, files, runtime details, conversations, events and
    all execution outcomes intentionally remain outside this document.
    """

    parent = _run(db, parent_run_id)
    records = [nested_automatic_run(db, parent.id, record_id) for record_id in payload.record_ids]
    return {
        "format": "flowweave.continuous-record-config",
        "version": 1,
        "exported_at": now().isoformat(),
        "source": {
            "flow_definition_id": parent.flow_definition_id,
            "flow_run_id": parent.id,
        },
        "records": [
            {
                "name": record.name,
                "start_node_key": str(
                    (record.automation_plan_json or {}).get("start_node_key") or ""
                ),
                "node_plans": _portable_automatic_node_plans(
                    (record.automation_plan_json or {}).get("node_plans")
                ),
            }
            for record in records
        ],
    }


def import_nested_automatic_run_configs(
    db: Session, parent_run_id: str, payload: AutomaticRecordConfigImportWrite
) -> list[dict[str, Any]]:
    """Create clean continuous-record drafts beneath the current FlowRun.

    The target parent supplies the Environment Version. Imported documents do
    not select or replace an Environment and never restore execution state.
    """

    parent = _run(db, parent_run_id)
    if parent.run_mode != "MANUAL":
        raise illegal("continuous records require a standard parent FlowRun", state=parent.state)
    if parent.environment_version_id is None:
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED", "parent FlowRun has no Environment Version", 409
        )
    imported: list[dict[str, Any]] = []
    for record in payload.records:
        imported.append(
            create_nested_automatic_run_draft(
                db,
                parent.id,
                AutomaticRunDraftWrite(
                    name=record.name,
                    environment_version_id=parent.environment_version_id,
                    start_node_key=record.start_node_key,
                    node_plans=record.node_plans,
                ),
            )
        )
    _event(
        db,
        parent.id,
        "AUTOMATIC_RECORD_CONFIG_IMPORTED",
        {"record_count": len(imported), "format": payload.format, "version": payload.version},
    )
    finish(db)
    return imported


def export_nested_stepwise_run_configs(
    db: Session, parent_run_id: str, payload: StepwiseRecordConfigExportWrite
) -> dict[str, Any]:
    """Export the portable initial configuration of selected stepwise records."""

    parent = _run(db, parent_run_id)
    records: list[dict[str, Any]] = []
    for record_id in payload.record_ids:
        record = (
            parent
            if record_id == parent.id
            else nested_stepwise_run_record(db, parent.id, record_id)
        )
        start_node_key, source_node = _stepwise_initial_node(db, record)
        draft = _stepwise_node_draft(record, start_node_key)
        if draft is not None:
            startup_prompt = draft.get("startup_prompt")
            preset = cast(dict[str, Any] | None, draft.get("agent_preset"))
            gates = list(draft.get("gates") or [])
            bindings = _stepwise_draft_bindings(draft)
        elif source_node is not None:
            initial = db.scalar(
                select(NodeAttempt)
                .where(NodeAttempt.node_run_id == source_node.id)
                .order_by(NodeAttempt.attempt_no)
                .limit(1)
            )
            if initial is None:
                raise DomainError(
                    "RUN_STATE_INVALID", "stepwise record has no initial node attempt", 409
                )
            startup_prompt = initial.startup_prompt
            preset = initial.agent_preset_json
            gates = list(initial.gate_policies_json or [])
            bindings = {
                binding.input_field_key: {
                    "artifact_version_id": binding.artifact_version_id,
                    "binding_source": binding.binding_source,
                }
                for binding in _bindings(db, initial.id)
            }
        else:
            startup_prompt = None
            preset = None
            gates = []
            bindings = {}
        input_urls: dict[str, str] = {}
        for field_key, binding in bindings.items():
            if binding["binding_source"] == "PORT_MAPPING":
                continue
            artifact = db.get(ArtifactVersion, binding["artifact_version_id"])
            if (
                artifact is None
                or artifact.producer_attempt_id is not None
                or artifact.artifact_type != "URL"
                or not artifact.uri
            ):
                continue
            input_urls[field_key] = artifact.uri
        records.append(
            {
                "name": record.name,
                "start_node_key": start_node_key,
                "initial_configuration": {
                    "startup_prompt": startup_prompt,
                    "agent_preset": _portable_automatic_agent_preset(preset),
                    "gates": [_portable_automatic_gate(gate) for gate in gates],
                    "input_urls": input_urls,
                },
            }
        )
    return {
        "format": "flowweave.stepwise-record-config",
        "version": 1,
        "exported_at": now().isoformat(),
        "source": {"flow_definition_id": parent.flow_definition_id, "flow_run_id": parent.id},
        "records": records,
    }


def import_nested_stepwise_run_configs(
    db: Session, parent_run_id: str, payload: StepwiseRecordConfigImportWrite
) -> list[dict[str, Any]]:
    """Create stepwise records from portable first-node configuration."""

    parent = _locked_run(db, parent_run_id)
    if parent.run_mode != "MANUAL" or parent.parent_flow_run_id is not None:
        raise illegal("stepwise records require a top-level standard FlowRun", state=parent.state)
    if parent.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("terminal FlowRun cannot import a stepwise record", state=parent.state)
    if parent.environment_version_id is None:
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED", "parent FlowRun has no Environment Version", 409
        )
    imported: list[dict[str, Any]] = []
    for config in payload.records:
        record = _create_nested_stepwise_run_record(
            db,
            parent.id,
            StepwiseRunRecordWrite(name=config.name, start_node_key=config.start_node_key),
        )
        snapshot = _active_snapshot(db, record)
        node = _node(snapshot, config.start_node_key)
        input_types = {field.key: field.data_type for field in _input_fields(node)}
        input_urls = dict(config.initial_configuration.input_urls)
        invalid_fields = sorted(
            field_key for field_key in input_urls if input_types.get(field_key) != "URL"
        )
        if invalid_fields:
            raise DomainError(
                "INPUT_BINDING_INVALID",
                "input URL field is not a URL input of the target node",
                422,
                {"fields": invalid_fields},
            )
        artifact_ids: dict[str, str] = {}
        for field_key, uri in input_urls.items():
            prepared = prepare_artifact(
                ArtifactWrite(
                    field_key=field_key,
                    artifact_type="URL",
                    uri=uri,
                    metadata={"source": "STEPWISE_RECORD_CONFIG_IMPORT"},
                )
            )
            artifact = _register_artifact(
                db,
                record.id,
                prepared,
                source="STEPWISE_RECORD_CONFIG_IMPORT",
                consumer_node_key=config.start_node_key,
            )
            artifact_ids[field_key] = artifact.id
        gates = []
        for gate in config.initial_configuration.gates:
            gate_data = gate.model_dump()
            gate_data["id"] = str(uuid4())
            gates.append(gate_data)
        preset = config.initial_configuration.agent_preset.model_dump()
        node_asset = cast(dict[str, Any], node.get("asset") or {})
        node_executor = cast(dict[str, Any], node_asset.get("executor") or {})
        effective_context_prompt = (
            preset.get("node_context_prompt")
            if preset.get("node_context_prompt") is not None
            else node_executor.get("context_prompt") or ""
        )
        context_ids = (
            [_MANUAL_NODE_CONTEXT_ID]
            if preset.get("node_context_enabled") and str(effective_context_prompt).strip()
            else []
        )
        _save_stepwise_node_drafts(
            record,
            {
                config.start_node_key: {
                    "row_version": 1,
                    "startup_mode": "PROMPT",
                    "startup_prompt": config.initial_configuration.startup_prompt,
                    "agent_preset": preset,
                    "gates": gates,
                    "context_ids": context_ids,
                    "input_bindings": {
                        field_key: {
                            "artifact_version_id": artifact_id,
                            "binding_source": "HUMAN_START",
                        }
                        for field_key, artifact_id in artifact_ids.items()
                    },
                }
            },
        )
        _event(
            db,
            record.id,
            "STEPWISE_RECORD_CONFIG_IMPORTED",
            {"parent_flow_run_id": parent.id, "start_node_key": config.start_node_key},
        )
        imported.append(run_detail(db, record.id))
    _event(
        db,
        parent.id,
        "STEPWISE_RECORD_CONFIG_IMPORTED",
        {"record_count": len(imported), "format": payload.format, "version": payload.version},
    )
    finish(db)
    return imported


def _copy_automatic_plan_artifact(
    db: Session,
    source_run: FlowRun,
    copied_run: FlowRun,
    node_key: str,
    artifact_id: str,
    *,
    source: str = "AUTOMATIC_PLAN_COPY",
) -> str:
    artifact = db.get(ArtifactVersion, artifact_id)
    if artifact is None or artifact.flow_run_id != source_run.id:
        raise DomainError(
            "AUTOMATION_PLAN_INPUT_INVALID",
            "automatic plan references an artifact outside its source run",
            409,
            {"artifact_id": artifact_id},
        )
    metadata = dict(artifact.metadata_json or {})
    if artifact.artifact_type == "URL":
        prepared = prepare_artifact(
            ArtifactWrite(
                field_key=artifact.field_key,
                artifact_type="URL",
                uri=artifact.uri,
                metadata=metadata,
            )
        )
    else:
        if artifact.inline_content is not None:
            content = artifact.inline_content.encode("utf-8")
        elif artifact.storage_key:
            try:
                content = get_artifact_store().read(artifact.storage_key)
            except FileNotFoundError as exc:
                raise DomainError(
                    "ARTIFACT_UNAVAILABLE", "Artifact content is unavailable", 409
                ) from exc
        else:
            raise DomainError("ARTIFACT_UNAVAILABLE", "Artifact content is unavailable", 409)
        prepared = prepare_file_artifact(
            field_key=artifact.field_key,
            filename=str(metadata.get("filename") or f"{artifact.field_key}.bin"),
            mime_type=artifact.mime_type,
            content=content,
            metadata=metadata,
        )
    copied_artifact = _register_artifact(
        db,
        copied_run.id,
        prepared,
        source=source,
        consumer_node_key=node_key,
    )
    return copied_artifact.id


def start_automatic_run(
    db: Session,
    run_id: str,
    payload: AutomaticRunStartWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    """Freeze a ready plan and durably request Worker scheduling."""

    run = _locked_run(db, run_id)
    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.flow_run_id != run.id or existing.action_type != "FREEZE_AUTOMATIC_RUN":
            raise conflict(
                "automatic-run idempotency key is already used",
                flow_run_id=existing.flow_run_id,
            )
        if existing.payload_json.get("expected_row_version") != payload.expected_row_version:
            raise conflict(
                "automatic-run freeze request does not match the idempotent request",
                flow_run_id=run.id,
            )
        return run_detail(db, run.id)
    if run.run_mode != "AUTOMATIC" or run.state != FlowRunState.DRAFT:
        raise illegal("only an editable automatic run draft can be frozen", state=run.state)
    if run.row_version != payload.expected_row_version:
        raise conflict(
            "automatic run draft was modified",
            expected=payload.expected_row_version,
            actual=run.row_version,
        )
    plan = copy.deepcopy(dict(run.automation_plan_json or {}))
    readiness = cast(dict[str, Any], plan.get("readiness") or {})
    if not readiness.get("ready"):
        raise DomainError(
            "AUTOMATION_PLAN_NOT_READY",
            "Automatic run cannot be frozen until every reachable node is configured",
            422,
            {"issues": readiness.get("issues", [])},
        )
    if plan.get("status") != "DRAFT":
        raise illegal("automatic run plan is already frozen", state=run.state)
    _action(
        db,
        run.id,
        "FREEZE_AUTOMATIC_RUN",
        idempotency_key,
        {"expected_row_version": payload.expected_row_version},
    )
    plan["status"] = "FROZEN"
    run.automation_plan_json = plan
    run.state = FlowRunState.ACTIVE
    run.row_version += 1
    enqueue(
        db,
        task_type="START_AUTOMATIC_RUN",
        aggregate_type="FLOW_RUN",
        aggregate_id=run.id,
        idempotency_key=f"start-automatic-run:{run.id}:v{run.row_version}",
    )
    _event(
        db,
        run.id,
        "AUTOMATIC_RUN_PLAN_FROZEN",
        {"start_node_key": plan.get("start_node_key"), "row_version": run.row_version},
    )
    finish(db)
    return run_detail(db, run.id)


def upgrade_legacy_automatic_run_plan(
    db: Session,
    run_id: str,
    payload: AutomaticRunLegacyPlanRecoveryWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    """Repair the one legacy plan shape that FR-221 intentionally blocked.

    The command is deliberately unavailable for ordinary human-blocked
    records. A pre-FR-221 missing-ID event plus an untouched frozen plan proves
    that generating stable policy IDs cannot rewrite existing execution audit.
    """

    run = _locked_run(db, run_id)
    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        if (
            existing.flow_run_id != run.id
            or existing.action_type != "UPGRADE_LEGACY_AUTOMATIC_PLAN"
        ):
            raise conflict(
                "automatic legacy-plan recovery idempotency key is already used",
                flow_run_id=existing.flow_run_id,
            )
        if existing.payload_json.get("expected_row_version") != payload.expected_row_version:
            raise conflict(
                "automatic legacy-plan recovery request does not match the idempotent request",
                flow_run_id=run.id,
            )
        return run_detail(db, run.id)
    if run.run_mode != "AUTOMATIC" or run.state != FlowRunState.WAITING_HUMAN:
        raise illegal("only a blocked automatic run can upgrade a legacy plan", state=run.state)
    if run.row_version != payload.expected_row_version:
        raise conflict(
            "automatic run was modified",
            expected=payload.expected_row_version,
            actual=run.row_version,
        )
    plan = copy.deepcopy(dict(run.automation_plan_json or {}))
    if plan.get("status") != "FROZEN":
        raise illegal("only a frozen automatic plan can be upgraded", state=run.state)
    if db.scalar(select(NodeRun.id).where(NodeRun.flow_run_id == run.id).limit(1)) is not None:
        raise illegal(
            "legacy plan upgrade is unavailable after node execution starts", state=run.state
        )
    blocked_event = db.scalar(
        select(RunEvent.cursor)
        .where(
            RunEvent.flow_run_id == run.id,
            RunEvent.node_run_id.is_(None),
            RunEvent.attempt_id.is_(None),
            RunEvent.event_type == "AUTOMATIC_PLAN_GATE_ID_MISSING",
        )
        .limit(1)
    )
    if blocked_event is None:
        raise illegal("automatic run was not blocked by a legacy gate identity", state=run.state)
    upgraded_gate_ids = _upgrade_legacy_automatic_plan_gate_ids(plan)
    remaining_issues = _automatic_plan_gate_id_issues(
        cast(dict[str, Any], plan.get("node_plans") or {})
    )
    if not upgraded_gate_ids or remaining_issues:
        raise DomainError(
            "AUTOMATIC_LEGACY_PLAN_RECOVERY_UNAVAILABLE",
            "The frozen automatic plan cannot be safely upgraded",
            409,
            {"remaining_gates": remaining_issues},
        )
    _action(
        db,
        run.id,
        "UPGRADE_LEGACY_AUTOMATIC_PLAN",
        idempotency_key,
        {"expected_row_version": payload.expected_row_version, "gates": upgraded_gate_ids},
    )
    run.automation_plan_json = plan
    run.state = FlowRunState.ACTIVE
    run.row_version += 1
    enqueue(
        db,
        task_type="START_AUTOMATIC_RUN",
        aggregate_type="FLOW_RUN",
        aggregate_id=run.id,
        idempotency_key=f"start-automatic-run:{run.id}:v{run.row_version}",
    )
    _event(
        db,
        run.id,
        "AUTOMATIC_PLAN_GATE_IDS_UPGRADED",
        {"gates": upgraded_gate_ids, "row_version": run.row_version},
    )
    finish(db)
    return run_detail(db, run.id)


def _automatic_plan_artifacts(
    db: Session, run: FlowRun, node_key: str, plan: dict[str, Any]
) -> dict[str, str]:
    """Materialize explicit automatic URL inputs as frozen Artifacts once."""

    artifact_ids = {
        str(key): str(value) for key, value in dict(plan.get("artifact_ids") or {}).items()
    }
    for field_key, uri in dict(plan.get("input_urls") or {}).items():
        prepared = prepare_artifact(
            ArtifactWrite(
                field_key=str(field_key),
                artifact_type="URL",
                uri=str(uri),
                metadata={"source": "AUTOMATIC_PLAN"},
            )
        )
        artifact = _register_artifact(
            db,
            run.id,
            prepared,
            source="AUTOMATIC_PLAN",
            consumer_node_key=node_key,
        )
        artifact_ids[str(field_key)] = artifact.id
    return artifact_ids


def _automatic_node_plan(node_plans: dict[str, Any], node_key: str) -> dict[str, Any]:
    raw_plan = node_plans.get(node_key)
    if not isinstance(raw_plan, dict):
        raise DomainError(
            "AUTOMATION_PLAN_INVALID",
            "automatic node plan is missing",
            409,
            {"node_key": node_key},
        )
    return dict(cast(dict[str, Any], raw_plan))


def _automatic_attempt_preset(node: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Return the exact launch preset frozen for an automatic Attempt.

    Enabling node-owned context means using the launch override when it has
    content, otherwise the context frozen in the Run Snapshot. Disabling it is
    the only way to deliberately omit node prose.
    """

    preset = copy.deepcopy(cast(dict[str, Any], plan.get("agent_preset") or {}))
    if not preset.get("node_context_enabled"):
        return preset
    override = str(preset.get("node_context_prompt") or "").strip()
    if override:
        return preset
    asset = cast(dict[str, Any], node.get("asset") or {})
    executor = cast(dict[str, Any], asset.get("executor") or {})
    frozen_prompt = str(executor.get("context_prompt") or "").strip()
    if frozen_prompt:
        preset["node_context_prompt"] = frozen_prompt
    return preset


def _automatic_context_ids(preset: dict[str, Any]) -> list[str]:
    if preset.get("node_context_enabled") and str(preset.get("node_context_prompt") or "").strip():
        return [_MANUAL_NODE_CONTEXT_ID]
    return []


def process_provision_flow_run_runtime(
    db: Session,
    run_id: str,
    lease: Lease,
    *,
    commit: bool = True,
) -> None:
    """Provision a FlowRun Agent Server through the Worker controller principal."""

    run = _run(db, run_id)
    if run.state == FlowRunState.DRAFT:
        raise illegal("automatic run draft cannot provision a Runtime", state=run.state)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        _finish_transaction(db, commit)
        return
    if not run.environment_version_id:
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED",
            "The FlowRun must freeze an Environment Version before Runtime provisioning",
            409,
            {"flow_run_id": run.id},
        )
    environment = lock_referenceable_version(db, run.environment_version_id)
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The frozen FlowRun Environment Version is unavailable",
            409,
            {"environment_version_id": run.environment_version_id},
        )
    validate_runtime_manifest(
        environment.manifest_json,
        environment_version_id=environment.id,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )
    if not lease_is_current(db, lease):
        raise RuntimeError("task lease was lost before Runtime provisioning")
    # The sandbox provider owns its own short control transactions and can
    # block on Docker or the controller. Drop this handler's read transaction
    # before entering it so provisioning cannot reserve a delivery connection.
    flow_run_id = run.id
    environment_image = environment.image_digest
    environment_id = environment.environment_id
    environment_version_id = environment.id
    environment_version_no = environment.version_no
    server_identity = runtime_server_identity(
        environment.manifest_json,
        environment_version_id=environment.id,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )
    _release_worker_read_transaction(db, lease)
    sandboxes.ensure_flow_run_runtime(
        db,
        flow_run_id=flow_run_id,
        image=environment_image,
        environment_id=environment_id,
        environment_version_id=environment_version_id,
        environment_version_no=environment_version_no,
        runtime_server_identity=server_identity,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )
    if not lease_is_current(db, lease):
        raise RuntimeError("task lease was lost during Runtime provisioning")
    _finish_transaction(db, commit)


def start_node_run(
    db: Session, run_id: str, instance_key: str, payload: NodeRunStart
) -> dict[str, Any]:
    # Serializing on the FlowRun closes the application-level race between two
    # starts or two branch completions that target the same frozen node.
    run = _locked_run(db, run_id)
    if run.run_mode != "MANUAL":
        raise illegal("automatic runs cannot use the manual node start command", state=run.state)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        raise illegal("terminal run cannot activate node", state=run.state)
    existing_node = db.scalar(
        select(NodeRun).where(
            NodeRun.flow_run_id == run.id,
            NodeRun.flow_node_snapshot_key == instance_key,
            NodeRun.created_from != "HUMAN_CHAT",
            NodeRun.state != NodeRunState.CANCELLED,
        )
    )
    has_group_work = (
        db.scalar(
            select(NodeRun.id)
            .where(
                NodeRun.flow_run_id == run.id,
                NodeRun.created_from == "FLOW_TRANSITION",
                NodeRun.state != NodeRunState.CANCELLED,
            )
            .limit(1)
        )
        is not None
    )
    if payload.startup_mode != "CHAT" and has_group_work and existing_node is None:
        raise DomainError(
            "NODE_NOT_REACHED",
            "node is not available in this manual run group",
            409,
            {"flow_node_key": instance_key},
        )
    # Once every prior record is cancelled, the manual Workbench is neutral
    # again and any frozen node may start a fresh independent NodeRun.
    if payload.startup_mode == "CHAT":
        # A session-only launch is human-directed collaboration, not an
        # automated node execution. Its Attempt is only an authorization and
        # Snapshot context for the shared Agent Workbench: it must not add or
        # replace declared node inputs, run either gate stage, reserve output
        # targets, enqueue Runtime work, or trigger flow port propagation.
        # A reached node can already carry immutable PORT_MAPPING bindings;
        # those remain attached as transition audit facts but are not consumed
        # by this session-only launch.
        node = _node(_active_snapshot(db, run), instance_key)
        completion_gates: list[dict[str, Any]] = []
        for frozen_gate in cast(list[dict[str, Any]], node.get("gates") or []):
            if frozen_gate.get("stage") != "END":
                continue
            completion_gate = copy.deepcopy(frozen_gate)
            # Flow-definition gates predate the per-Attempt Gate Agent
            # contract. CHAT does not expose a gate editor, so retain the
            # frozen END policy with an explicit zero-capability/default-model
            # preset instead of inheriting the primary Conversation.
            completion_gate["agent_preset"] = dict(
                cast(dict[str, Any], completion_gate.get("agent_preset") or {})
            )
            completion_gates.append(completion_gate)
        node_run, _ = _create_node_run(
            db,
            run,
            instance_key,
            {},
            "HUMAN_CHAT",
            completion_gates,
            session_only=True,
            context_ids=[],
            agent_preset=(payload.agent_preset.model_dump() if payload.agent_preset else None),
            allow_existing=True,
        )
        finish(db)
        return node_run_detail(db, node_run.id)
    node = _node(_active_snapshot(db, run), instance_key)
    # Node-owned prose is selected exclusively by the launch Agent preset.
    # Repository Context is represented by its frozen capability versions.
    if payload.agent_preset is None:
        raise DomainError(
            "AGENT_PRESET_REQUIRED",
            "Prompt node execution requires an Agent configuration",
            422,
        )
    preset = payload.agent_preset.model_dump()
    node_context_prompt = preset.get("node_context_prompt")
    node_asset = cast(dict[str, Any], node.get("asset") or {})
    node_executor = cast(dict[str, Any], node_asset.get("executor") or {})
    effective_context_prompt = (
        str(node_context_prompt)
        if node_context_prompt is not None
        else str(node_executor.get("context_prompt") or "")
    )
    context_ids = (
        [_MANUAL_NODE_CONTEXT_ID]
        if preset["node_context_enabled"] and effective_context_prompt.strip()
        else []
    )
    artifact_ids = dict(payload.artifact_ids)
    if payload.input_urls:
        input_fields = {field.key for field in _input_fields(node)}
        unknown_fields = sorted(set(payload.input_urls) - input_fields)
        if unknown_fields:
            raise DomainError(
                "INPUT_BINDING_INVALID",
                "input URL field is not an input of the target node",
                422,
                {"fields": unknown_fields},
            )
        for field_key, uri in payload.input_urls.items():
            prepared = prepare_artifact(
                ArtifactWrite(
                    field_key=field_key,
                    artifact_type="URL",
                    uri=uri,
                    metadata={"source": "HUMAN_INPUT"},
                )
            )
            artifact = _register_artifact(
                db,
                run.id,
                prepared,
                source="HUMAN_INPUT",
                consumer_node_key=instance_key,
            )
            artifact_ids[field_key] = artifact.id
    gates = [
        {
            "id": str(uuid4()),
            "stage": gate.stage,
            "position": gate.position,
            "gate_type": gate.gate_type,
            "enabled": gate.enabled,
            "timeout_seconds": gate.timeout_seconds,
            "config": gate.config,
            "agent_preset": gate.agent_preset.model_dump(),
        }
        for gate in payload.gates
    ]
    node_run, attempt = _create_node_run(
        db,
        run,
        instance_key,
        artifact_ids,
        "HUMAN_START",
        gates,
        context_ids=context_ids,
        agent_preset=preset,
        startup_prompt=payload.startup_prompt,
    )
    if payload.startup_prompt is not None:
        _event(
            db,
            run.id,
            "STEP_RUN_CONFIGURATION_SAVED",
            {"flow_node_key": instance_key},
            node_run.id,
            attempt.id,
        )
    finish(db)
    return node_run_detail(db, node_run.id)


def _claim_attempt_version(
    db: Session,
    attempt_id: str,
    expected_version: int,
    allowed_states: set[str],
    *,
    next_state: str | None = None,
    runtime_phase: str | None = None,
) -> NodeAttempt:
    values: dict[str, Any] = {"state_version": NodeAttempt.state_version + 1}
    if next_state is not None:
        values["state"] = next_state
    if runtime_phase is not None:
        values["runtime_phase"] = runtime_phase
    claimed_id = db.scalar(
        update(NodeAttempt)
        .where(
            NodeAttempt.id == attempt_id,
            NodeAttempt.state_version == expected_version,
            NodeAttempt.state.in_(allowed_states),
        )
        .values(**values)
        .returning(NodeAttempt.id)
        .execution_options(synchronize_session=False)
    )
    if claimed_id is None:
        db.rollback()
        current = _attempt(db, attempt_id)
        if current.state_version != expected_version:
            raise conflict(
                "attempt was modified",
                expected=expected_version,
                actual=current.state_version,
            )
        raise illegal("attempt does not allow this command", state=current.state)
    attempt = _attempt(db, attempt_id)
    db.refresh(attempt)
    return attempt


def confirm_start(
    db: Session,
    attempt_id: str,
    payload: AttemptStartWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    current = _attempt(db, attempt_id)
    frozen_prompt = current.startup_prompt
    if frozen_prompt is not None and payload.prompt is not None and payload.prompt != frozen_prompt:
        raise DomainError(
            "START_CONFIGURATION_IMMUTABLE",
            "the saved startup prompt cannot be changed while starting the record",
            409,
        )
    effective_prompt = frozen_prompt if frozen_prompt is not None else payload.prompt
    current_node_run = _node_run(db, current.node_run_id)
    node = _node(_snapshot(db, current.snapshot_id), current_node_run.flow_node_snapshot_key)
    host = agent_sessions.resolve_flow_node_session_host(
        db,
        flow_run_id=current_node_run.flow_run_id,
        attempt_id=current.id,
        require_start_permission=True,
        defer_runtime_provisioning=True,
    )
    preset = current.agent_preset_json
    session_config = agent_sessions.resolve_session_config(
        db,
        model_provider_id=(
            str(preset["model_provider_id"]) if preset and preset.get("model_provider_id") else None
        ),
        model_name=(str(preset["model_name"]) if preset and preset.get("model_name") else None),
        reasoning_effort=(
            str(preset["reasoning_effort"]) if preset and preset.get("reasoning_effort") else None
        ),
        fallback_models=(tuple(preset.get("fallback_models", [])) if preset is not None else ()),
        capability_version_ids=(
            tuple(str(value) for value in preset.get("capability_version_ids", []))
            if preset is not None
            else None
        ),
    )
    if payload.startup_mode == "SKILL" and not any(
        item.capability_type == "SKILL" and item.capability_key == payload.capability_key
        for item in session_config.capabilities
    ):
        raise DomainError(
            "STARTUP_CAPABILITY_INVALID",
            "Selected Skill is not available on this node",
            422,
            {"capability_key": payload.capability_key},
        )
    attempt = _claim_attempt_version(
        db,
        attempt_id,
        payload.expected_state_version,
        {AttemptState.WAITING_START_CONFIRMATION},
        next_state=AttemptState.EXECUTING,
        runtime_phase="STARTING",
    )
    attempt.startup_mode = payload.startup_mode
    attempt.startup_capability_key = payload.capability_key
    attempt.startup_prompt = effective_prompt
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    agent_sessions.reserve_flow_node_binding(
        db,
        runtime_session_id=host.runtime_session_id,
        flow_run_id=run.id,
        node_run_id=node_run.id,
        node_attempt_id=attempt.id,
        working_directory=host.session.working_directory,
        create_idempotency_key=f"attempt-runtime:{attempt.id}",
        # The startup prompt is this Conversation's first question; title it
        # the same way an Agent Workspace session is titled.
        display_title=(
            agent_sessions.conversations.normalized_first_sentence(effective_prompt)
            if effective_prompt
            else "节点会话"
        ),
        config=session_config,
    )
    # Starting an attempt must not call a provider or acquire capability credentials.
    # Skills/MCPs request their own dependencies only when they are actually invoked.
    attempt.output_targets_json = _create_output_targets(db, run, attempt, node)
    _action(
        db,
        run.id,
        "CONFIRM_START",
        idempotency_key,
        node_run_id=node_run.id,
        attempt_id=attempt.id,
    )
    run.state = FlowRunState.ACTIVE
    _event(db, run.id, "ATTEMPT_EXECUTING", {}, node_run.id, attempt.id)
    if not _inline_execution():
        enqueue(
            db,
            task_type="START_RUNTIME",
            aggregate_type="ATTEMPT",
            aggregate_id=attempt.id,
            idempotency_key=f"start-runtime:{attempt.id}",
        )
    finish(db)
    if _inline_execution():
        process_start_runtime(db, attempt.id)
    return attempt_detail(db, attempt.id)


def _create_output_targets(
    db: Session, run: FlowRun, attempt: NodeAttempt, node: dict[str, Any]
) -> dict[str, dict[str, str]]:
    """Freeze the node's declared output fields and their exact artifact types."""

    del db, attempt

    asset = cast(dict[str, Any], node.get("asset") or {})
    raw_outputs = _runtime_output_fields(node)
    if not raw_outputs:
        return {}
    targets: dict[str, dict[str, str]] = {}
    node_name = str(node.get("alias") or asset.get("name") or "Node")
    for output in raw_outputs:
        field_key = str(output.get("field_key") or "")
        if not field_key:
            continue
        display_name = str(output.get("display_name") or field_key)
        title = f"{node_name} · {display_name}"
        targets[field_key] = {
            "run_name": run.name,
            "title": title,
            "display_name": display_name,
            "description": str(output.get("description") or ""),
            "artifact_type": str(output.get("data_type") or "URL"),
            "output_scope": str(output.get("output_scope") or "FLOW"),
        }
    return targets


def recover_runtime_tasks(db: Session) -> int:
    """Restore missing runtime work for attempts left in an executable phase.

    Attempt rows are the source of truth. Task rows only provide delivery, so a
    deleted or terminal delivery record must not strand a persisted runtime.
    Rows are locked with SKIP LOCKED so multiple workers may recover concurrently.
    """

    recovered = recover_terminal_flow_run_runtime_stops(db)
    recovered += recover_exhausted_transient_flow_run_provision_tasks(db)
    recovered += _recover_automatic_run_starts(db)
    recovered += _recover_automatic_attempt_tasks(db)
    attempts = list(
        db.scalars(
            select(NodeAttempt)
            .where(
                (
                    (NodeAttempt.state == AttemptState.EXECUTING)
                    & NodeAttempt.runtime_phase.in_(["STARTING", "RUNNING", "RESUMING"])
                )
                | (
                    (NodeAttempt.state == AttemptState.CANCELLED)
                    & (NodeAttempt.runtime_phase == "CANCELLING")
                )
                | (
                    (NodeAttempt.state == AttemptState.WAITING_CONFIRMATION)
                    & (NodeAttempt.runtime_phase == "CONFIRMING")
                )
                | (
                    (NodeAttempt.state == AttemptState.END_BLOCKED)
                    & NodeAttempt.conversation_id.is_not(None)
                )
            )
            .order_by(NodeAttempt.updated_at, NodeAttempt.id)
            .with_for_update(skip_locked=True)
        )
    )
    now_utc = datetime.now(UTC)
    active_states = [TaskState.PENDING, TaskState.RETRY, TaskState.RUNNING]
    for attempt in attempts:
        task_type: str
        payload: dict[str, Any] = {}
        if attempt.runtime_phase == "STARTING":
            task_type = "START_RUNTIME"
        elif attempt.runtime_phase == "RUNNING":
            # Event wakeups are the normal driver. Recovery only reinstates the
            # long-poll subscription; it does not restore the old poll loop.
            task_type = "WAIT_RUNTIME_WAKEUP"
            payload = {"wakeup_no": 1}
        elif attempt.state == AttemptState.END_BLOCKED:
            # Do not retry the failed operation.  Retain only the formal
            # OpenHands event subscription, which can later prove a native
            # continuation independently of why FlowWeave blocked the node.
            task_type = "WAIT_RUNTIME_WAKEUP"
            payload = {"wakeup_no": 1}
        elif attempt.runtime_phase == "CANCELLING":
            task_type = "CANCEL_RUNTIME"
            latest_cancel_task = db.scalar(
                select(BackgroundTask)
                .where(
                    BackgroundTask.aggregate_id == attempt.id,
                    BackgroundTask.task_type == "CANCEL_RUNTIME",
                )
                .order_by(BackgroundTask.created_at.desc(), BackgroundTask.id.desc())
                .limit(1)
            )
            previous_payload: dict[str, Any] = (
                latest_cancel_task.payload_json if latest_cancel_task is not None else {}
            )
            frozen_sandbox_ids = previous_payload.get("sandbox_ids")
            sandbox_ids: set[str] = (
                {
                    str(item)
                    for item in cast(list[object], frozen_sandbox_ids)
                    if isinstance(item, str) and item
                }
                if isinstance(frozen_sandbox_ids, list)
                else set()
            )
            sandbox_ids.update(_managed_runtime_sandbox_ids(db, attempt))
            payload = {"sandbox_ids": sorted(sandbox_ids)}
            recovery_action = db.scalar(
                select(HumanAction)
                .where(
                    HumanAction.attempt_id == attempt.id,
                    HumanAction.action_type == "RETRY_RUNTIME_CANCEL",
                )
                .order_by(HumanAction.created_at.desc(), HumanAction.id.desc())
                .limit(1)
            )
            recovery_mode = (
                str((recovery_action.payload_json or {}).get("mode") or "")
                if recovery_action is not None
                else ""
            )
            if recovery_mode in {"RECONCILE_PARENT", "DELETE_MANAGED_RUNTIME"}:
                payload["recovery_mode"] = recovery_mode
        elif attempt.runtime_phase == "CONFIRMING":
            confirmation = db.scalar(
                select(RuntimeConfirmationApproval)
                .where(
                    RuntimeConfirmationApproval.attempt_id == attempt.id,
                    RuntimeConfirmationApproval.state == "DECIDING",
                )
                .order_by(RuntimeConfirmationApproval.created_at.desc())
                .limit(1)
            )
            if confirmation is None:
                continue
            task_type = "RESPOND_RUNTIME_CONFIRMATION"
            payload = {"confirmation_batch_id": confirmation.id}
        else:
            action = db.scalar(
                select(HumanAction)
                .where(
                    HumanAction.attempt_id == attempt.id,
                    HumanAction.action_type == "HUMAN_INPUT",
                )
                .order_by(HumanAction.created_at.desc(), HumanAction.id.desc())
                .limit(1)
            )
            if action is None:
                continue
            task_type = "RESUME_RUNTIME"
            payload = {"action_id": action.id}

        aggregate_id = (
            str(payload["confirmation_batch_id"])
            if task_type == "RESPOND_RUNTIME_CONFIRMATION"
            else attempt.id
        )
        active = db.scalar(
            select(BackgroundTask.id).where(
                BackgroundTask.aggregate_id == aggregate_id,
                BackgroundTask.task_type == task_type,
                BackgroundTask.state.in_(active_states),
            )
        )
        if active is not None:
            continue

        recovery_key = f"recovery:{task_type.lower()}:{attempt.id}:v{attempt.state_version}"
        existing = db.scalar(
            select(BackgroundTask).where(BackgroundTask.idempotency_key == recovery_key)
        )
        if existing is None:
            recovered_task = enqueue(
                db,
                task_type=task_type,
                aggregate_type=(
                    "RUNTIME_CONFIRMATION"
                    if task_type == "RESPOND_RUNTIME_CONFIRMATION"
                    else "ATTEMPT"
                ),
                aggregate_id=aggregate_id,
                idempotency_key=recovery_key,
                payload=payload,
                available_at=now_utc,
            )
            if task_type == "CANCEL_RUNTIME":
                recovered_task.max_attempts = 20
        else:
            existing.state = TaskState.RETRY
            existing.available_at = now_utc
            existing.lease_owner = None
            existing.lease_until = None
            existing.last_error = "STARTUP_RECOVERY"
            existing.payload_json = payload
            if task_type == "CANCEL_RUNTIME":
                existing.max_attempts = 20
        recovered += 1
        if _observes_native_conversation(attempt):
            wakeup_active = db.scalar(
                select(BackgroundTask.id).where(
                    BackgroundTask.aggregate_id == attempt.id,
                    BackgroundTask.task_type == "WAIT_RUNTIME_WAKEUP",
                    BackgroundTask.state.in_(active_states),
                )
            )
            if wakeup_active is None:
                _dispatch_runtime_wakeup(db, attempt, 1)
                recovered += 1
    finish(db)
    return recovered


def recover_exhausted_transient_flow_run_provision_tasks(db: Session) -> int:
    """Give a still-safe initial Runtime intent one bounded retry budget.

    FR-336 preserves a ``PROVISIONING`` generation when the Provider transport
    is temporarily unavailable.  A long outage can nevertheless consume the
    normal task retry budget.  Only that exact persisted intent is eligible:
    no active writer, no terminal Run, no deleted/failed generation, and one
    recorded recovery marker.  Consequently this does not turn deterministic
    errors or deleted FlowRuns into an infinite delivery loop.
    """

    candidates = list(
        db.scalars(
            select(BackgroundTask)
            .where(
                BackgroundTask.task_type == "PROVISION_FLOW_RUN_RUNTIME",
                BackgroundTask.aggregate_type == "FLOW_RUN",
                BackgroundTask.state == TaskState.DEAD,
                BackgroundTask.attempts >= BackgroundTask.max_attempts,
                BackgroundTask.last_error.like("SANDBOX_BACKEND_UNAVAILABLE:%"),
            )
            .order_by(BackgroundTask.updated_at, BackgroundTask.id)
            .limit(100)
            .with_for_update(skip_locked=True)
        )
    )
    recovered = 0
    now_utc = datetime.now(UTC)
    for task in candidates:
        payload = dict(task.payload_json or {})
        if payload.get("transient_provision_recovery_attempted") is True:
            continue
        run = db.scalar(
            select(FlowRun).where(FlowRun.id == task.aggregate_id).with_for_update(skip_locked=True)
        )
        if run is None or run.state in {
            FlowRunState.DRAFT,
            FlowRunState.COMPLETED,
            FlowRunState.CANCELLED,
        }:
            continue
        runtimes = list(
            db.scalars(
                select(FlowRunRuntime)
                .where(
                    FlowRunRuntime.flow_run_id == run.id,
                    FlowRunRuntime.node_attempt_id.is_(None),
                    FlowRunRuntime.active_generation.is_(None),
                    FlowRunRuntime.status == "STARTING",
                )
                .with_for_update(skip_locked=True)
            )
        )
        if len(runtimes) != 1:
            continue
        runtime = runtimes[0]
        generations = list(
            db.scalars(
                select(RuntimeGeneration)
                .where(
                    RuntimeGeneration.runtime_session_id == runtime.id,
                    RuntimeGeneration.state == "PROVISIONING",
                )
                .with_for_update(skip_locked=True)
            )
        )
        if len(generations) != 1 or generations[0].managed_runtime_id is None:
            continue
        generation = generations[0]
        resource = db.scalar(
            select(ManagedSandbox)
            .where(ManagedSandbox.id == generation.managed_runtime_id)
            .with_for_update(skip_locked=True)
        )
        if (
            resource is None
            or resource.kind != "AGENT_RUNTIME"
            or resource.owner_type != "FLOW_RUN"
            or resource.owner_id != run.id
            or resource.generation != generation.generation
            or resource.desired_state != "RUNNING"
            or resource.last_error_code != "SANDBOX_BACKEND_UNAVAILABLE"
        ):
            continue
        payload["transient_provision_recovery_attempted"] = True
        task.payload_json = payload
        task.state = TaskState.RETRY
        task.attempts = 0
        task.max_attempts += 20
        task.available_at = now_utc
        task.lease_owner = None
        task.lease_until = None
        task.last_error = "RECOVERED_TRANSIENT_PROVIDER_OUTAGE"
        recovered += 1
    return recovered


def recover_terminal_flow_run_runtime_stops(db: Session) -> int:
    """Restore terminal Runtime-stop delivery for historical FlowRuns.

    The durable Run and Runtime Session are authoritative: a completed or
    cancelled Run with a live session must eventually have its stop delivery,
    even if the Run reached its terminal state before that task existed.  Lock
    each candidate Run so concurrent Workers cannot repeatedly revive the same
    ledger record.
    """

    runs = list(
        db.scalars(
            select(FlowRun)
            .where(
                FlowRun.state.in_([FlowRunState.COMPLETED, FlowRunState.CANCELLED]),
                FlowRun.id.in_(
                    select(FlowRunRuntime.flow_run_id).where(
                        FlowRunRuntime.status.notin_(["STOPPED", "DELETING"])
                    )
                ),
            )
            .order_by(FlowRun.finished_at, FlowRun.id)
            .with_for_update(skip_locked=True)
        )
    )
    recovered = 0
    for run in runs:
        idempotency_key = f"stop-flow-run-runtimes:{run.id}"
        task = db.scalar(
            select(BackgroundTask).where(BackgroundTask.idempotency_key == idempotency_key)
        )
        if task is None:
            _enqueue_terminal_runtime_stop(db, run.id)
            recovered += 1
    return recovered


def _recover_automatic_attempt_tasks(db: Session) -> int:
    """Restore orchestration deliveries from durable automatic Attempt state.

    A WAITING_INPUT row is recoverable only before readiness has recorded a
    result. INPUTS_MISSING/INPUTS_INCOMPATIBLE are stable operator-visible
    outcomes and must not generate a task on every maintenance sweep.
    """

    attempts = list(
        db.scalars(
            select(NodeAttempt)
            .join(NodeRun, NodeRun.id == NodeAttempt.node_run_id)
            .join(FlowRun, FlowRun.id == NodeRun.flow_run_id)
            .where(
                FlowRun.run_mode == "AUTOMATIC",
                FlowRun.state.in_([FlowRunState.ACTIVE, FlowRunState.WAITING_HUMAN]),
                NodeRun.state == NodeRunState.ACTIVE,
                NodeAttempt.state.in_(
                    [
                        AttemptState.WAITING_INPUT,
                        AttemptState.START_GATES,
                        AttemptState.WAITING_START_CONFIRMATION,
                        AttemptState.END_GATES,
                        AttemptState.WAITING_ACCEPTANCE,
                    ]
                ),
            )
            .order_by(NodeAttempt.updated_at, NodeAttempt.id)
            .with_for_update(skip_locked=True)
        )
    )
    active_states = [TaskState.PENDING, TaskState.RETRY, TaskState.RUNNING]
    now_utc = datetime.now(UTC)
    recovered = 0
    for attempt in attempts:
        task_type: str
        payload: dict[str, Any] = {}
        suffix = ""
        if attempt.state == AttemptState.WAITING_INPUT:
            if attempt.error_code is not None:
                continue
            task_type = "EVALUATE_READINESS"
        elif attempt.state == AttemptState.START_GATES:
            task_type = "RUN_GATE_POLICY"
            payload = {"stage": "START"}
            suffix = ":start"
        elif attempt.state == AttemptState.WAITING_START_CONFIRMATION:
            task_type = "START_AUTOMATIC_ATTEMPT"
        elif attempt.state == AttemptState.END_GATES:
            task_type = "RUN_GATE_POLICY"
            payload = {"stage": "END"}
            suffix = ":end"
        else:
            task_type = "ADVANCE_AUTOMATIC_ATTEMPT"

        active = db.scalar(
            select(BackgroundTask.id).where(
                BackgroundTask.aggregate_id == attempt.id,
                BackgroundTask.task_type == task_type,
                BackgroundTask.state.in_(active_states),
            )
        )
        if active is not None:
            continue
        key = f"recovery:{task_type.lower()}:{attempt.id}:v{attempt.state_version}{suffix}"
        existing = db.scalar(select(BackgroundTask).where(BackgroundTask.idempotency_key == key))
        if existing is None:
            enqueue(
                db,
                task_type=task_type,
                aggregate_type="ATTEMPT",
                aggregate_id=attempt.id,
                idempotency_key=key,
                payload=payload,
                available_at=now_utc,
            )
        else:
            existing.state = TaskState.RETRY
            existing.available_at = now_utc
            existing.lease_owner = None
            existing.lease_until = None
            existing.last_error = "STARTUP_RECOVERY"
            existing.payload_json = payload
        recovered += 1
    return recovered


def _recover_automatic_run_starts(db: Session) -> int:
    """Restore the Worker handoff for frozen plans with no materialized work."""

    active_states = [TaskState.PENDING, TaskState.RETRY, TaskState.RUNNING]
    recovered = 0
    runs = list(
        db.scalars(
            select(FlowRun)
            .where(
                FlowRun.run_mode == "AUTOMATIC",
                FlowRun.state == FlowRunState.ACTIVE,
            )
            .order_by(FlowRun.started_at, FlowRun.id)
            .with_for_update(skip_locked=True)
        )
    )
    for run in runs:
        if (run.automation_plan_json or {}).get("status") != "FROZEN":
            continue
        if db.scalar(select(NodeRun.id).where(NodeRun.flow_run_id == run.id).limit(1)):
            continue
        if db.scalar(
            select(BackgroundTask.id).where(
                BackgroundTask.aggregate_id == run.id,
                BackgroundTask.task_type == "START_AUTOMATIC_RUN",
                BackgroundTask.state.in_(active_states),
            )
        ):
            continue
        key = f"recovery:start-automatic-run:{run.id}:v{run.row_version}"
        existing = db.scalar(select(BackgroundTask).where(BackgroundTask.idempotency_key == key))
        if existing is None:
            enqueue(
                db,
                task_type="START_AUTOMATIC_RUN",
                aggregate_type="FLOW_RUN",
                aggregate_id=run.id,
                idempotency_key=key,
            )
        else:
            existing.state = TaskState.RETRY
            existing.available_at = datetime.now(UTC)
            existing.lease_owner = None
            existing.lease_until = None
            existing.last_error = "STARTUP_RECOVERY"
        recovered += 1
    return recovered


def _runtime_request(db: Session, attempt: NodeAttempt) -> StartAttemptRequest:
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    snapshot = _snapshot(db, attempt.snapshot_id)
    if (
        not run.environment_version_id
        or not snapshot.environment_version_id
        or snapshot.environment_version_id != run.environment_version_id
    ):
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED",
            "The FlowRun and Snapshot must share one frozen Environment Version",
            409,
            {"flow_run_id": run.id, "snapshot_id": snapshot.id},
        )
    environment = lock_referenceable_version(db, run.environment_version_id)
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The frozen FlowRun Environment Version is unavailable",
            409,
            {"environment_version_id": run.environment_version_id},
        )
    server_identity = runtime_server_identity(
        environment.manifest_json,
        environment_version_id=environment.id,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )
    preset = attempt.agent_preset_json or {}
    node_context_prompt = preset.get("node_context_prompt")
    node = _node_with_selected_context(
        _runtime_node(
            snapshot,
            node_run.flow_node_snapshot_key,
        ),
        attempt.context_ids_json,
        node_context_prompt=(str(node_context_prompt) if node_context_prompt is not None else None),
    )
    session_binding = agent_sessions.flow_node_binding_for_attempt(
        db, attempt.id, require_provisioning=True
    )
    session_config = agent_sessions.config_from_binding(db, session_binding)
    provider = agent_sessions.provider_for_config(db, session_config)
    workspace = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=run.id, node_attempt_id=attempt.id
    )
    runtime_owner_id = sandboxes.runtime_owner_flow_run_id(db, run.id)
    memory_capability_root = (
        sandboxes.node_attempt_capability_path(attempt.id, snapshot.runtime_manifest_hash)
        if workspace.attempt_owned
        else sandboxes.flow_run_capability_path(runtime_owner_id, snapshot.runtime_manifest_hash)
    )
    memory_enabled = agent_sessions.materialize_frozen_memory(
        db,
        session_config,
        runtime_scope="ATTEMPT",
        snapshot_id=snapshot.id,
        flow_run_id=run.id if workspace.attempt_owned else runtime_owner_id,
        manifest_digest=snapshot.runtime_manifest_hash,
        workspace_ref=str(workspace.host_working_directory),
        project_root=workspace.host_mount_root,
        capability_root=memory_capability_root,
    )
    host_root = (
        sandboxes.node_attempt_capability_path(
            attempt.id,
            snapshot.runtime_manifest_hash,
            "conversations",
            session_binding.id,
        )
        if workspace.attempt_owned
        else sandboxes.flow_run_capability_path(
            runtime_owner_id,
            snapshot.runtime_manifest_hash,
            "conversations",
            session_binding.id,
        )
    )
    runtime_root = Path(
        sandboxes.openhands_flow_run_capability_path(
            snapshot.runtime_manifest_hash, "conversations", session_binding.id
        )
    )
    agent_spec = agent_sessions.build_agent_spec(
        session_config,
        provider=provider,
        binding_id=session_binding.id,
        working_directory=(
            session_binding.working_directory or str(workspace.runtime_working_directory)
        ),
        host_root=host_root,
        runtime_root=runtime_root,
        runtime_server_identity=server_identity,
        protocol_profile=environment.runtime_protocol_profile,
        load_memory=memory_enabled,
        llm_timeout_policy=llm_timeout_policy_for_flow_run_protocol_profile(
            environment.runtime_protocol_profile
        ),
        subagent_policy=subagent_policy_for_flow_run_protocol_profile(
            environment.runtime_protocol_profile
        ),
    )
    asset = cast(dict[str, Any], node.get("asset") or {})
    input_contracts = {
        str(item.get("field_key") or ""): item
        for raw in cast(list[object], asset.get("inputs") or [])
        if isinstance(raw, dict)
        for item in [cast(dict[str, Any], raw)]
    }
    bindings: list[dict[str, Any]] = []
    for binding in _bindings(db, attempt.id):
        artifact = db.get(ArtifactVersion, binding.artifact_version_id)
        if artifact is None:
            raise DomainError(
                "ARTIFACT_UNAVAILABLE",
                "A bound artifact is no longer available",
                409,
                {"artifact_version_id": binding.artifact_version_id},
            )
        contract = input_contracts.get(binding.input_field_key, {})
        bindings.append(
            {
                "field_key": binding.input_field_key,
                "display_name": contract.get("display_name"),
                "description": contract.get("description"),
                "artifact": _artifact_dict(artifact),
            }
        )
    gate_context = _gate_context(db, attempt, node_run, node, "START")
    startup_prompt = _startup_prompt_with_upstream_gate_audit(
        attempt.startup_prompt,
        cast(dict[str, Any], gate_context["upstream_gate_audit"]),
    )
    request = build_runtime_request(
        db,
        # ``run.id`` is the Attempt's logical owner even when this nested
        # automatic record shares its parent's physical Runtime.  Passing the
        # parent ID here makes the request builder reject the Attempt before
        # the Runtime can start.
        flow_run_id=run.id,
        runtime_owner_flow_run_id=runtime_owner_id,
        runtime_manifest_hash=snapshot.runtime_manifest_hash,
        attempt_id=attempt.id,
        execution_key=f"attempt:{attempt.id}:start",
        node=node,
        bindings=bindings,
        workspace_ref=attempt.workspace_ref or "",
        startup_prompt=startup_prompt,
        startup_capability_key=attempt.startup_capability_key,
        output_targets=cast(dict[str, dict[str, str]], attempt.output_targets_json or {}),
        environment_image=environment.image_digest,
        environment_id=environment.environment_id,
        environment_version_id=environment.id,
        environment_version_no=environment.version_no,
        agent_spec=agent_spec,
        conversation_id=session_binding.openhands_conversation_id,
        # A new Attempt uses the FlowRun Runtime but still needs its resolved
        # record-scoped workspace context.  Omitting the Attempt id makes the
        # request builder apply the historical nodes/<asset>/sessions layout.
        node_attempt_id=attempt.id,
    )
    return replace(
        request,
        output_workspace_root=(
            session_binding.working_directory or str(workspace.runtime_working_directory)
        ),
    )


def _ensure_attempt_runtime_for_native_observation(db: Session, attempt: NodeAttempt) -> None:
    """Recreate a lost physical generation before reading a native Conversation.

    A FlowWeave Attempt keeps only the OpenHands locator.  Its Runtime
    generation is replaceable and may disappear while the Conversation state
    remains in the external persistent workspace.  Native-event observation
    must therefore ensure the immutable, Attempt-owned Runtime first; the
    provider provisions generation N+1 and OpenHands reloads the original
    Conversation ID through the normal handle path.
    """

    flow_run_id = _node_run(db, attempt.node_run_id).flow_run_id
    workspace = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=flow_run_id, node_attempt_id=attempt.id
    )
    if get_settings().runtime_adapter == "mock":
        return
    runtime_owner_id = (
        flow_run_id
        if workspace.attempt_owned
        else sandboxes.runtime_owner_flow_run_id(db, flow_run_id)
    )
    session = db.scalar(
        select(FlowRunRuntime).where(
            FlowRunRuntime.flow_run_id == runtime_owner_id,
            (
                FlowRunRuntime.node_attempt_id == attempt.id
                if workspace.attempt_owned
                else FlowRunRuntime.node_attempt_id.is_(None)
            ),
        )
    )
    if session is None:
        raise DomainError(
            "RUNTIME_SESSION_NOT_ACTIVE",
            "The Attempt has no immutable Runtime Session to reconnect",
            409,
            {"attempt_id": attempt.id},
        )
    environment = read_referenced_version(
        db,
        flow_run_id=session.flow_run_id,
        version_id=session.environment_version_id,
        image_digest=session.runtime_image_digest,
        protocol_profile=session.protocol_profile,
    )
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The Runtime Session's frozen Environment Version is unavailable",
            409,
            {"environment_version_id": session.environment_version_id},
        )
    if workspace.attempt_owned:
        sandboxes.ensure_node_attempt_runtime(
            db,
            flow_run_id=flow_run_id,
            node_attempt_id=attempt.id,
            image=session.runtime_image_digest,
            environment_id=environment.environment_id,
            environment_version_id=environment.id,
            environment_version_no=environment.version_no,
            runtime_server_identity=runtime_server_identity(
                environment.manifest_json,
                environment_version_id=environment.id,
                runtime_protocol_profile=environment.runtime_protocol_profile,
            ),
            runtime_protocol_profile=session.protocol_profile,
        )
        return
    sandboxes.ensure_flow_run_runtime(
        db,
        flow_run_id=flow_run_id,
        image=session.runtime_image_digest,
        environment_id=environment.environment_id,
        environment_version_id=environment.id,
        environment_version_no=environment.version_no,
        runtime_server_identity=runtime_server_identity(
            environment.manifest_json,
            environment_version_id=environment.id,
            runtime_protocol_profile=environment.runtime_protocol_profile,
        ),
        runtime_protocol_profile=session.protocol_profile,
    )


def _upload_runtime_input_attachments(
    db: Session,
    request: StartAttemptRequest,
) -> StartAttemptRequest:
    """Upload frozen FILE artifacts through OpenHands' formal workspace API."""

    # Verify that this exact Attempt has an already-frozen execution binding
    # before materializing its Artifact inputs. The binding is intentionally
    # not the Artifact owner: gate sidecars have different bindings.
    agent_sessions.flow_node_binding_for_attempt(db, request.attempt_id, require_provisioning=True)
    handle = _runtime_input_upload_handle(request)
    runtime = get_runtime()
    attachments: list[dict[str, Any]] = []
    bindings: list[dict[str, Any]] = []
    for original in request.bindings:
        item = copy.deepcopy(original)
        artifact = cast(dict[str, Any], item.get("artifact") or {})
        if artifact.get("artifact_type") != "FILE":
            bindings.append(item)
            continue
        storage_key = str(artifact.get("storage_key") or "")
        inline_content = artifact.get("inline_content")
        if storage_key:
            try:
                content = get_artifact_store().read(storage_key)
            except FileNotFoundError as exc:
                raise DomainError(
                    "ARTIFACT_UNAVAILABLE", "A bound file artifact is unavailable", 409
                ) from exc
        elif isinstance(inline_content, str):
            content = inline_content.encode()
        else:
            raise DomainError("ARTIFACT_UNAVAILABLE", "A bound file artifact has no content", 409)
        metadata = cast(dict[str, Any], artifact.get("metadata") or {})
        filename = str(metadata.get("filename") or f"{item.get('field_key')}.bin")
        mime_type = str(artifact.get("mime_type") or "application/octet-stream")
        path = runtime.upload_workspace_file(
            handle,
            filename=filename,
            content_type=mime_type,
            content=content,
            # A formal FILE Artifact is an Attempt input, not a private
            # interactive Conversation upload.  The Attempt is stable while
            # its execution Conversation and isolated gate sidecars have
            # distinct binding IDs inside the same record workspace.
            attachment_owner_id=request.attempt_id,
        )
        attachment: dict[str, Any] = {
            "path": path,
            "filename": filename,
            "mime_type": mime_type,
            "byte_size": len(content),
        }
        if mime_type.startswith("image/"):
            attachment["image_data_url"] = (
                f"data:{mime_type};base64,{base64.b64encode(content).decode()}"
            )
        attachments.append(attachment)
        artifact["runtime_path"] = path
        artifact.pop("storage_key", None)
        artifact.pop("inline_content", None)
        item["artifact"] = artifact
        bindings.append(item)
    return replace(
        request,
        bindings=bindings,
        input_attachments=tuple(attachments),
    )


def _runtime_input_upload_handle(request: StartAttemptRequest) -> RuntimeHandle:
    """Route pre-start input uploads through the frozen FlowRun generation."""

    try:
        conversation_id = str(UUID(request.conversation_id or ""))
    except ValueError as exc:
        raise DomainError(
            "RUNTIME_CONVERSATION_ID_INVALID",
            "The frozen Attempt Conversation identity is invalid",
            409,
            {"attempt_id": request.attempt_id},
        ) from exc
    if conversation_id != request.conversation_id:
        raise DomainError(
            "RUNTIME_CONVERSATION_ID_INVALID",
            "The frozen Attempt Conversation identity is not canonical",
            409,
            {"attempt_id": request.attempt_id},
        )
    if request.runtime_resource_name and request.runtime_sandbox_id:
        return RuntimeHandle(
            job_id=f"env-exec:{request.runtime_resource_name}",
            conversation_id=conversation_id,
            runtime_resource_id=request.runtime_sandbox_id,
            runtime_resource_name=request.runtime_resource_name,
            workspace_root=request.workspace_root,
        )
    if get_settings().runtime_adapter == "mock":
        return RuntimeHandle(
            job_id=f"mock-job-{request.attempt_id}",
            conversation_id=conversation_id,
            workspace_root=request.workspace_root,
        )
    raise DomainError(
        "RUNTIME_SANDBOX_REQUIRED",
        "Runtime input attachments require the active FlowRun generation",
        409,
        {"attempt_id": request.attempt_id},
    )


def _release_worker_read_transaction(db: Session, lease: Lease | None) -> None:
    """End a worker read transaction before potentially slow external runtime I/O.

    Inline API execution keeps its outer command transaction intact. Worker handlers
    pass a lease and can safely discard their read-only transaction because all
    durable writes happen after lease validation and Attempt CAS.
    """

    if lease is not None and db.in_transaction():
        db.rollback()


def _claim_runtime_phase(
    db: Session,
    attempt_id: str,
    expected_version: int,
    expected_state: str,
    expected_phase: str | None,
    **values: object,
) -> NodeAttempt | None:
    """Atomically fence a runtime callback against concurrent Attempt changes."""

    claimed_id = db.scalar(
        update(NodeAttempt)
        .where(
            NodeAttempt.id == attempt_id,
            NodeAttempt.state == expected_state,
            NodeAttempt.runtime_phase == expected_phase,
            NodeAttempt.state_version == expected_version,
        )
        .values(state_version=NodeAttempt.state_version + 1, **values)
        .returning(NodeAttempt.id)
        .execution_options(synchronize_session=False)
    )
    if claimed_id is None:
        db.expire_all()
        return None
    db.expire_all()
    return _attempt(db, attempt_id)


def _title_node_conversation(
    db: Session, binding: AgentConversationBinding, first_message: str | None
) -> None:
    """Title the Attempt's first question exactly like an Agent Workspace session.

    The reserved locator carries only a placeholder. Once the startup prompt
    is the Conversation's first question, show its first sentence and let the
    shared metadata task generate the title, instead of exposing an ID.
    """

    if not first_message or not first_message.strip() or binding.title_state != "FALLBACK":
        return
    binding.display_title = agent_sessions.conversations.normalized_first_sentence(first_message)
    binding.title_state = "PENDING"
    agent_sessions.conversations.enqueue_title_task(db, binding, first_message)


def process_start_runtime(
    db: Session,
    attempt_id: str,
    lease: Lease | None = None,
    *,
    commit: bool = True,
) -> None:
    attempt = _attempt(db, attempt_id)
    if attempt.state != AttemptState.EXECUTING or attempt.runtime_phase != "STARTING":
        return
    expected_version = attempt.state_version
    if attempt.conversation_id:
        claimed = _claim_runtime_phase(
            db,
            attempt.id,
            expected_version,
            AttemptState.EXECUTING,
            "STARTING",
            runtime_phase="RUNNING",
        )
        if claimed is None:
            return
        if _inline_execution():
            process_poll_runtime(db, claimed.id, 1, lease, commit=commit)
        else:
            _dispatch_poll(db, claimed, 1, delayed=False)
            _dispatch_runtime_wakeup(db, claimed, 1)
            _finish_transaction(db, commit)
        return

    current_attempt_id = attempt.id
    flow_run_id = _node_run(db, attempt.node_run_id).flow_run_id
    request = _runtime_request(db, attempt)
    allocation = None
    governed_parent = False
    if request.environment_image and get_settings().runtime_adapter != "mock":
        environment = lock_referenceable_version(db, request.environment_version_id)
        if environment is None:
            raise DomainError(
                "RUN_ENVIRONMENT_VERSION_INVALID",
                "The Runtime request's frozen Environment Version is unavailable",
                409,
                {"environment_version_id": request.environment_version_id},
            )
        server_identity = runtime_server_identity(
            environment.manifest_json,
            environment_version_id=environment.id,
            runtime_protocol_profile=environment.runtime_protocol_profile,
        )
        workspace = sandboxes.node_attempt_workspace_context(
            db, flow_run_id=flow_run_id, node_attempt_id=attempt.id
        )
        allocation = (
            sandboxes.ensure_node_attempt_runtime(
                db,
                flow_run_id=flow_run_id,
                node_attempt_id=attempt.id,
                image=request.environment_image,
                environment_id=request.environment_id,
                environment_version_id=request.environment_version_id,
                environment_version_no=request.environment_version_no,
                runtime_server_identity=server_identity,
                runtime_protocol_profile=environment.runtime_protocol_profile,
            )
            if workspace.attempt_owned
            else sandboxes.ensure_flow_run_runtime(
                db,
                flow_run_id=flow_run_id,
                image=request.environment_image,
                environment_id=request.environment_id,
                environment_version_id=request.environment_version_id,
                environment_version_no=request.environment_version_no,
                runtime_server_identity=server_identity,
                runtime_protocol_profile=environment.runtime_protocol_profile,
            )
        )
        request = replace(
            request,
            runtime_sandbox_id=allocation.id,
            runtime_resource_name=allocation.resource_name,
            runtime_base_url=allocation.base_url,
        )
        if environment.runtime_protocol_profile in {"OH_FW_V3", "OH_FW_V4", "OH_FW_V5"}:
            from flowweave.modules.agent_sessions.application.child_parent import (
                attach_parent_capability,
            )

            parent = agent_sessions.flow_node_binding_for_attempt(
                db, attempt.id, require_provisioning=True
            )
            snapshot = _snapshot(db, attempt.snapshot_id)
            connection = sandboxes.active_node_runtime_connection(
                db, flow_run_id=flow_run_id, node_attempt_id=attempt.id
            )
            if connection.runtime_session_id != parent.runtime_session_id:
                raise DomainError(
                    "RUNTIME_CONVERSATION_SESSION_DRIFT", "父会话 Runtime 身份已变化", 409
                )
            request = replace(
                request,
                agent_spec=attach_parent_capability(
                    db,
                    parent,
                    request.agent_spec,
                    profile=environment.runtime_protocol_profile,
                    identity=server_identity,
                    generation=connection.generation,
                    runtime_image_digest=environment.image_digest,
                    runtime_manifest=snapshot.runtime_manifest_json or {},
                    expected_manifest_digest=snapshot.runtime_manifest_hash,
                ),
            )
            governed_parent = environment.runtime_protocol_profile in {"OH_FW_V4", "OH_FW_V5"}
            if lease is not None or governed_parent:
                # This new immutable write must survive the read-transaction
                # rollback below, before the native parent can call its gateway.
                _require_current_lease(db, lease)
                db.commit()
    if request.input_attachments or any(
        cast(dict[str, Any], item.get("artifact") or {}).get("artifact_type") == "FILE"
        for item in request.bindings
    ):
        request = _upload_runtime_input_attachments(db, request)
    if governed_parent:
        # Attachment preparation may have opened another transaction. The
        # first native Tool must never wait on its own parent transaction.
        _require_current_lease(db, lease)
        db.commit()
    _release_worker_read_transaction(db, lease)
    handle: RuntimeHandle | None = None
    try:
        handle = get_runtime().start(request)
        _require_current_lease(db, lease)
    except BaseException:
        if handle is not None:
            try:
                get_runtime().cancel(handle)
            except Exception:
                pass
        raise
    claimed = _claim_runtime_phase(
        db,
        current_attempt_id,
        expected_version,
        AttemptState.EXECUTING,
        "STARTING",
        conversation_id=handle.conversation_id,
        runtime_phase="RUNNING",
    )
    if claimed is None:
        _release_worker_read_transaction(db, lease)
        get_runtime().cancel(handle)
        _require_current_lease(db, lease)
        return
    binding = agent_sessions.flow_node_locator.bind_openhands_conversation(
        db,
        flow_run_id=flow_run_id,
        openhands_conversation_id=handle.conversation_id,
        node_run_id=claimed.node_run_id,
        node_attempt_id=claimed.id,
        working_directory=request.runtime_working_directory or request.workspace_ref,
        allow_inactive_session=get_settings().runtime_adapter == "mock",
    )
    _title_node_conversation(db, binding, claimed.startup_prompt)
    input_event_id = handle.cursor
    if request.input_attachments and not input_event_id:
        input_event_id = get_runtime().reload_conversation(handle).event_id
    if request.input_attachments and input_event_id:
        agent_sessions.flow_node_conversations.record_attempt_input_attachments(
            db,
            attempt_id=claimed.id,
            event_id=input_event_id,
            attachments=request.input_attachments,
            workspace_root=request.workspace_root,
        )
    if _inline_execution():
        process_poll_runtime(db, claimed.id, 1, lease, commit=commit)
    else:
        _dispatch_poll(db, claimed, 1, delayed=False)
        _dispatch_runtime_wakeup(db, claimed, 1)
        _finish_transaction(db, commit)


def _apply_runtime_result(
    db: Session,
    attempt: NodeAttempt,
    result: RuntimeResult,
    *,
    prepared_outputs: list[PreparedArtifact],
    result_key: str,
    pending_confirmation: RuntimePendingConfirmation | None = None,
    failure_code: str = "RUNTIME_FAILED",
    commit: bool = True,
) -> dict[str, Any]:
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    if result.status == "CONFIRMATION_REQUIRED":
        if pending_confirmation is None:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands requested confirmation without a pending action batch",
                502,
            )
        confirmation = _freeze_runtime_confirmation(db, attempt, pending_confirmation)
        attempt.state = AttemptState.WAITING_CONFIRMATION
        attempt.runtime_phase = "WAITING_CONFIRMATION"
        run.state = FlowRunState.WAITING_HUMAN
        _event(
            db,
            run.id,
            "RUNTIME_CONFIRMATION_REQUIRED",
            {
                "confirmation_batch_id": confirmation.id,
                "pending_actions_digest": confirmation.pending_actions_digest,
                "action_count": confirmation.action_count,
            },
            node_run.id,
            attempt.id,
        )
    elif result.status == "HUMAN_INPUT_REQUIRED":
        attempt.state = AttemptState.WAITING_HUMAN
        attempt.error_detail = result.human_question
        run.state = FlowRunState.WAITING_HUMAN
        _event(
            db,
            run.id,
            "RUNTIME_HUMAN_INPUT_REQUIRED",
            {"question": result.human_question},
            node_run.id,
            attempt.id,
        )
    elif result.status == "COMPLETED":
        current_candidate = _current_candidate_output_set(db, attempt)
        if (
            current_candidate is not None
            and current_candidate.status == "GATE_PASSED"
            and (
                attempt.state in {AttemptState.WAITING_ACCEPTANCE, AttemptState.ACCEPTED}
                or node_run.accepted_attempt_id == attempt.id
            )
        ):
            discard_prepared_artifacts(prepared_outputs)
            _finish_transaction(db, commit)
            return attempt_detail(db, attempt.id)
        completion_identity = _completion_event_identity(result)
        if completion_identity is None:
            raise DomainError(
                "RUNTIME_COMPLETION_IDENTITY_MISSING",
                "OpenHands completed without a formal completion event identity",
                502,
            )
        completion_event_id, completion_event_kind = completion_identity
        existing_candidate = db.scalar(
            select(CandidateOutputSet).where(
                CandidateOutputSet.attempt_id == attempt.id,
                CandidateOutputSet.completion_event_id == completion_event_id,
            )
        )
        if existing_candidate is not None:
            discard_prepared_artifacts(prepared_outputs)
            if existing_candidate.status != "SUPERSEDED":
                attempt.current_candidate_output_set_id = existing_candidate.id
            _finish_transaction(db, commit)
            return attempt_detail(db, attempt.id)
        growth_violations = _runtime_output_growth_violations(db, attempt, prepared_outputs)
        if growth_violations:
            _block_runtime_output_growth(db, attempt, prepared_outputs, growth_violations)
            _finish_transaction(db, commit)
            return attempt_detail(db, attempt.id)
        registered: list[ArtifactVersion] = []
        for prepared in prepared_outputs:
            registered.append(
                _register_artifact(
                    db,
                    run.id,
                    prepared,
                    source="RUNTIME",
                    attempt_id=attempt.id,
                    runtime_completion_event_id=completion_event_id,
                )
            )
        previous_candidate = _current_candidate_output_set(db, attempt)
        if previous_candidate is not None:
            previous_candidate.status = "SUPERSEDED"
            previous_candidate.superseded_at = now()
        candidate = CandidateOutputSet(
            attempt_id=attempt.id,
            completion_event_id=completion_event_id,
            status="PENDING_REVIEW",
            artifact_ids_json=[item.id for item in registered],
        )
        db.add(candidate)
        db.flush()
        attempt.current_candidate_output_set_id = candidate.id
        attempt.state = AttemptState.END_GATES
        attempt.runtime_phase = "COMPLETED"
        _event(
            db,
            run.id,
            "RUNTIME_COMPLETION_PROJECTED",
            {
                "completion_event_id": completion_event_id,
                "completion_event_kind": completion_event_kind,
            },
            node_run.id,
            attempt.id,
        )
        _dispatch_gates(db, attempt, "END")
    elif result.status == "RUNNING":
        attempt.runtime_phase = "RUNNING"
    elif result.status == "FAILED":
        attempt.state = AttemptState.END_BLOCKED
        attempt.runtime_phase = "FAILED"
        attempt.error_code = failure_code
        attempt.error_detail = result.error
        run.state = FlowRunState.WAITING_HUMAN
        _event(db, run.id, "RUNTIME_FAILED", {"error": result.error}, node_run.id, attempt.id)
    _finish_transaction(db, commit)
    return attempt_detail(db, attempt.id)


def _prepare_runtime_outputs(
    result: RuntimeResult, output_targets: dict[str, Any], handle: RuntimeHandle
) -> list[PreparedArtifact]:
    if result.status != "COMPLETED":
        return []
    required_outputs = {
        field_key
        for field_key, target in output_targets.items()
        if str(cast(dict[str, Any], target).get("output_scope") or "FLOW") == "FLOW"
    }
    missing = sorted(required_outputs - set(result.outputs))
    if missing:
        raise DomainError(
            "RUNTIME_OUTPUT_MISSING",
            "The Agent completed without returning every required flow output",
            422,
            {"fields": missing},
        )
    prepared: list[PreparedArtifact] = []
    try:
        for field_key, target in output_targets.items():
            raw_output = result.outputs.get(field_key)
            if raw_output is None:
                if str(cast(dict[str, Any], target).get("output_scope") or "FLOW") != "FLOW":
                    continue
                raise DomainError(
                    "RUNTIME_OUTPUT_MISSING",
                    "The Agent completed without returning a required flow output",
                    422,
                    {"fields": [field_key]},
                )
            artifact_type, content = raw_output
            expected_type = str(
                cast(dict[str, Any], output_targets.get(field_key) or {}).get("artifact_type")
                or "URL"
            )
            if artifact_type != expected_type or not content.strip():
                raise DomainError(
                    "RUNTIME_OUTPUT_INVALID",
                    "The Agent returned an invalid output type or value",
                    422,
                    {"field": field_key},
                )
            if artifact_type == "URL":
                prepared.append(
                    prepare_artifact(
                        ArtifactWrite(
                            field_key=field_key,
                            artifact_type="URL",
                            uri=content.strip(),
                            metadata={"runtime_artifact_type": "URL"},
                        )
                    )
                )
                continue
            if artifact_type != "FILE":
                raise DomainError("RUNTIME_OUTPUT_INVALID", "Unsupported runtime output type", 422)
            path = content.strip()
            workspace_path = PurePosixPath(path)
            if not handle.workspace_root:
                raise DomainError(
                    "RUNTIME_WORKSPACE_INVALID",
                    "The Agent Conversation has no managed workspace",
                    409,
                    {"conversation_id": handle.conversation_id},
                )
            project_root = PurePosixPath(handle.workspace_root)
            if (
                not workspace_path.is_absolute()
                or ".." in workspace_path.parts
                or not workspace_path.is_relative_to(project_root)
                or workspace_path == project_root
            ):
                raise DomainError(
                    "RUNTIME_OUTPUT_INVALID",
                    "The Agent returned a file outside the managed project workspace",
                    422,
                    {"field": field_key},
                )
            workspace_file = get_runtime().download_workspace_file(handle, path)
            prepared.append(
                prepare_file_artifact(
                    field_key=field_key,
                    filename=workspace_file.filename,
                    mime_type=workspace_file.content_type,
                    content=workspace_file.content,
                    metadata={"runtime_artifact_type": "FILE", "runtime_path": path},
                )
            )
    except BaseException:
        discard_prepared_artifacts(prepared)
        raise
    return prepared


def process_poll_runtime(
    db: Session,
    attempt_id: str,
    poll_no: int,
    lease: Lease | None = None,
    *,
    commit: bool = True,
) -> None:
    attempt = _attempt(db, attempt_id)
    observing_blocked_attempt = attempt.state == AttemptState.END_BLOCKED
    if not _observes_native_conversation(attempt):
        return
    expected_version = attempt.state_version
    current_attempt_id = attempt.id
    _ensure_attempt_runtime_for_native_observation(db, attempt)
    handle = _active_attempt_runtime_handle(db, attempt)
    _release_worker_read_transaction(db, lease)
    runtime = get_runtime()
    # Execution reconciliation must follow the native OpenHands HEAD.  The
    # full event history can contain a prior FinishAction/ERROR from a blocked
    # turn; projecting that stale terminal event would flip the Attempt back
    # to END_BLOCKED on every wake-up while a later native turn is running.
    read_active_events = getattr(runtime, "read_active_events", None)
    if callable(read_active_events):
        batch = read_active_events(handle)
    else:
        batch = runtime.read_events(handle)
    # ``inspect`` reports the current terminal state and may replay the
    # previous completion forever; it cannot prove a new turn while an
    # Attempt is already END_BLOCKED.
    observed_result = batch.result
    result = observed_result or runtime.inspect(
        replace(handle, cursor=batch.cursor or handle.cursor)
    )
    completion_identity = _completion_event_identity(result)
    completion_event_id = completion_identity[0] if completion_identity is not None else None
    # Keep the native leaf cursor as a read/navigation anchor. It is distinct
    # from the formal completion event ID used for Artifact projection idempotency.
    if result.cursor is None and batch.cursor is not None:
        result = replace(result, cursor=batch.cursor)
    native_execution_status = (
        runtime.input_readiness(handle).execution_status.lower()
        if observing_blocked_attempt
        else ""
    )
    pending_confirmation = (
        runtime.get_pending_confirmation(replace(handle, cursor=batch.cursor or handle.cursor))
        if result.status == "CONFIRMATION_REQUIRED"
        else None
    )
    _require_current_lease(db, lease)
    if observing_blocked_attempt:
        current = _attempt(db, current_attempt_id)
        if (
            not _observes_native_conversation(current)
            or current.state != AttemptState.END_BLOCKED
            or current.state_version != expected_version
        ):
            return
        # ``END_BLOCKED`` is only FlowWeave's projection of the prior
        # operation. A formal completion event that is now the active native
        # terminal event proves a later completed turn, even if OpenHands is
        # already ``finished`` when the worker observes it. Project it through
        # the ordinary Artifact and END-gate path. An old result is not
        # accepted here: the native active branch returns FAILED while its
        # error remains terminal, until a later formal completion supersedes it.
        if result.status == "COMPLETED" and observed_result is not None:
            if completion_event_id is None:
                _block_missing_completion_identity(db, current, observed_completion_event_id=None)
                _finish_transaction(db, commit)
                return
            if _completion_already_projected(db, current.id, completion_event_id):
                # A wake-up may repeatedly return the active terminal event.
                # Its earlier projection already owns the Artifacts and END
                # gate task, so retaining END_BLOCKED is the only safe action.
                _finish_transaction(db, commit)
                return
            resumed = _claim_runtime_phase(
                db,
                current_attempt_id,
                expected_version,
                AttemptState.END_BLOCKED,
                current.runtime_phase,
                state=AttemptState.EXECUTING,
                runtime_phase="RUNNING",
                error_code=None,
                error_detail=None,
            )
            if resumed is None:
                return
            node_run = _node_run(db, resumed.node_run_id)
            run = _run(db, node_run.flow_run_id)
            run.state = FlowRunState.ACTIVE
            _event(
                db,
                run.id,
                "ATTEMPT_RESUMED",
                {"reason": "NATIVE_COMPLETION_AFTER_BLOCKED_PROJECTION"},
                node_run.id,
                resumed.id,
            )
            prepared_outputs = _prepare_runtime_outputs(
                result, resumed.output_targets_json or {}, handle
            )
            _apply_runtime_result(
                db,
                resumed,
                result,
                prepared_outputs=prepared_outputs,
                result_key=f"poll:{poll_no}:{result.cursor or batch.cursor or '0'}",
                pending_confirmation=pending_confirmation,
                failure_code="RUNTIME_FAILED",
                commit=commit,
            )
            return
        if native_execution_status not in {"starting", "running", "executing"}:
            # A historical terminal event is not proof of a new turn.  Keep
            # the event subscription, but wait until OpenHands itself reports
            # that this primary Conversation is executing again.
            _finish_transaction(db, commit)
            return
        resumed = _claim_runtime_phase(
            db,
            current_attempt_id,
            expected_version,
            AttemptState.END_BLOCKED,
            current.runtime_phase,
            state=AttemptState.EXECUTING,
            runtime_phase="RUNNING",
            error_code=None,
            error_detail=None,
        )
        if resumed is None:
            return
        node_run = _node_run(db, resumed.node_run_id)
        run = _run(db, node_run.flow_run_id)
        run.state = FlowRunState.ACTIVE
        _event(
            db,
            run.id,
            "ATTEMPT_RESUMED",
            {"reason": "NATIVE_CONVERSATION_EVENT_AFTER_BLOCKED_PROJECTION"},
            node_run.id,
            resumed.id,
        )
        _dispatch_runtime_wakeup(db, resumed, 1)
        _finish_transaction(db, commit)
        return
    if result.status == "RUNNING":
        # A reconciliation observation is not an Attempt command or business
        # transition.  In particular, it must not consume ``state_version``
        # and race a user pause/cancel/accept action merely because the Runtime
        # has not changed.  ``WAIT_RUNTIME_WAKEUP`` is the normal driver for
        # the next projection; a periodic recovery/reconciliation task may
        # later invoke this function, but this observation must never recreate
        # a tight polling loop.
        current = _attempt(db, current_attempt_id)
        if (
            current.state == AttemptState.EXECUTING
            and current.runtime_phase == "RUNNING"
            and current.state_version == expected_version
        ):
            _finish_transaction(db, commit)
        return
    claimed = _claim_runtime_phase(
        db,
        current_attempt_id,
        expected_version,
        AttemptState.EXECUTING,
        "RUNNING",
    )
    if claimed is None:
        return
    prepared_outputs = _prepare_runtime_outputs(result, claimed.output_targets_json or {}, handle)
    failure_code = "RUNTIME_FAILED"
    _apply_runtime_result(
        db,
        claimed,
        result,
        prepared_outputs=prepared_outputs,
        result_key=f"poll:{poll_no}:{result.cursor or batch.cursor or '0'}",
        pending_confirmation=pending_confirmation,
        failure_code=failure_code,
        commit=commit,
    )


def reconcile_runtime_completion(
    db: Session,
    attempt_id: str,
    payload: RuntimeCompletionReconciliationWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    """Re-project one verified native completion after a historical projection loss.

    The operator supplies neither an event ID nor a file path. FlowWeave
    rereads the active OpenHands branch and reuses the ordinary projection
    path, whose CandidateOutputSet and Artifact uniqueness constraints make
    this compensation idempotent.
    """

    current = _attempt(db, attempt_id)
    permitted_errors = {
        "RUNTIME_COMPLETION_IDENTITY_UNKNOWN",
        "RUNTIME_COMPLETION_IDENTITY_MISSING",
    }
    if current.state != AttemptState.END_BLOCKED or current.error_code not in permitted_errors:
        raise illegal(
            "only a completion-projection-blocked attempt can be reconciled",
            state=current.state,
            error_code=current.error_code,
        )
    if current.state_version != payload.expected_state_version:
        raise conflict(
            "attempt was modified",
            expected=payload.expected_state_version,
            actual=current.state_version,
        )
    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        if (
            existing.action_type != "RECONCILE_RUNTIME_COMPLETION"
            or existing.attempt_id != attempt_id
        ):
            raise conflict("runtime completion reconciliation idempotency key is already used")
        return attempt_detail(db, attempt_id)

    _ensure_attempt_runtime_for_native_observation(db, current)
    handle = _active_attempt_runtime_handle(db, current)
    runtime = get_runtime()
    read_active_events = getattr(runtime, "read_active_events", None)
    batch = (
        read_active_events(handle) if callable(read_active_events) else runtime.read_events(handle)
    )
    result = batch.result
    completion_identity = _completion_event_identity(result) if result is not None else None
    if result is None or result.status != "COMPLETED" or completion_identity is None:
        raise DomainError(
            "RUNTIME_COMPLETION_RECONCILIATION_UNAVAILABLE",
            (
                "The active OpenHands branch has no formal completed reply available "
                "for reconciliation"
            ),
            409,
        )
    completion_event_id, completion_event_kind = completion_identity
    prepared = _prepare_runtime_outputs(result, current.output_targets_json or {}, handle)
    claimed = _claim_runtime_phase(
        db,
        current.id,
        payload.expected_state_version,
        AttemptState.END_BLOCKED,
        current.runtime_phase,
        state=AttemptState.EXECUTING,
        runtime_phase="RUNNING",
        error_code=None,
        error_detail=None,
    )
    if claimed is None:
        discard_prepared_artifacts(prepared)
        raise conflict("attempt was modified")
    node_run = _node_run(db, claimed.node_run_id)
    run = _run(db, node_run.flow_run_id)
    _action(
        db,
        run.id,
        "RECONCILE_RUNTIME_COMPLETION",
        idempotency_key,
        {
            "completion_event_id": completion_event_id,
            "completion_event_kind": completion_event_kind,
        },
        node_run.id,
        claimed.id,
    )
    run.state = FlowRunState.ACTIVE
    _event(
        db,
        run.id,
        "RUNTIME_COMPLETION_RECONCILIATION_STARTED",
        {
            "completion_event_id": completion_event_id,
            "completion_event_kind": completion_event_kind,
        },
        node_run.id,
        claimed.id,
    )
    return _apply_runtime_result(
        db,
        claimed,
        result,
        prepared_outputs=prepared,
        result_key=f"reconcile:{completion_event_id}",
        pending_confirmation=None,
        failure_code="RUNTIME_FAILED",
        commit=True,
    )


def human_input(
    db: Session, attempt_id: str, payload: HumanInputWrite, idempotency_key: str
) -> dict[str, Any]:
    attempt = _claim_attempt_version(
        db,
        attempt_id,
        payload.expected_state_version,
        {AttemptState.WAITING_HUMAN},
        next_state=AttemptState.EXECUTING,
        runtime_phase="RESUMING",
    )
    node_run = _node_run(db, attempt.node_run_id)
    action = _action(
        db,
        node_run.flow_run_id,
        "HUMAN_INPUT",
        idempotency_key,
        {"content": payload.content},
        node_run.id,
        attempt.id,
    )
    if not _inline_execution():
        enqueue(
            db,
            task_type="RESUME_RUNTIME",
            aggregate_type="ATTEMPT",
            aggregate_id=attempt.id,
            idempotency_key=f"resume-runtime:{action.id}",
            payload={"action_id": action.id},
        )
    finish(db)
    if _inline_execution():
        process_resume_runtime(db, attempt.id, action.id)
    return attempt_detail(db, attempt.id)


def submit_manual_outputs(
    db: Session,
    attempt_id: str,
    payload: ManualAttemptOutputsWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    """Freeze explicit outputs for a CHAT session or an exhausted automatic repair.

    Conversation text remains OpenHands-owned and is never interpreted here.
    The operator supplies the frozen output contract values explicitly; files
    are re-authorized in the Attempt's shared project scope and copied into the
    immutable Artifact store before the workflow can advance.
    """

    current = _attempt(db, attempt_id)
    forced_automatic_override = (
        current.state == AttemptState.END_BLOCKED
        and current.error_code == "AUTOMATIC_OUTPUT_REMEDIATION_EXHAUSTED"
    )
    if current.startup_mode != "CHAT" and not forced_automatic_override:
        raise illegal("only a CHAT attempt accepts manual session outputs", state=current.state)
    node_run = _node_run(db, current.node_run_id)
    run = _locked_run(db, node_run.flow_run_id)
    action_type = (
        "AUTOMATIC_OUTPUT_OVERRIDE" if forced_automatic_override else "SUBMIT_MANUAL_OUTPUTS"
    )
    action_payload = {
        "expected_state_version": payload.expected_state_version,
        "outputs": {
            field_key: payload.outputs[field_key].model_dump(mode="json")
            for field_key in sorted(payload.outputs)
        },
        "force_advance": payload.force_advance,
    }
    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.action_type != action_type or existing.attempt_id != attempt_id:
            raise conflict("manual output idempotency key is already used", attempt_id=attempt_id)
        if existing.payload_json != action_payload:
            raise conflict(
                "manual output request does not match the idempotent request", attempt_id=attempt_id
            )
        return attempt_detail(db, attempt_id)
    if run.run_mode != "MANUAL" and not forced_automatic_override:
        raise illegal(
            "automatic attempts cannot submit manual session outputs", state=current.state
        )
    if payload.force_advance != forced_automatic_override:
        raise illegal(
            "force output submission is only available after automatic output repairs "
            "are exhausted",
            state=current.state,
            error_code=current.error_code,
        )
    node = _node(_snapshot(db, current.snapshot_id), node_run.flow_node_snapshot_key)
    targets = _create_output_targets(db, run, current, node)
    expected_fields = set(targets)
    provided_fields = set(payload.outputs)
    if provided_fields != expected_fields:
        raise DomainError(
            "MANUAL_OUTPUT_CONTRACT_INVALID",
            "Manual session outputs must match every declared output field",
            422,
            {
                "missing_fields": sorted(expected_fields - provided_fields),
                "unknown_fields": sorted(provided_fields - expected_fields),
            },
        )

    prepared: list[PreparedArtifact] = []
    try:
        for field_key, value in payload.outputs.items():
            expected_type = str(targets[field_key]["artifact_type"])
            if value.artifact_type != expected_type:
                raise DomainError(
                    "MANUAL_OUTPUT_CONTRACT_INVALID",
                    "Manual session output type does not match the declared field",
                    422,
                    {"field": field_key, "expected_type": expected_type},
                )
            if value.artifact_id:
                source_artifact = db.get(ArtifactVersion, value.artifact_id)
                node_attempt_ids = set(
                    db.scalars(select(NodeAttempt.id).where(NodeAttempt.node_run_id == node_run.id))
                )
                if (
                    source_artifact is None
                    or source_artifact.flow_run_id != run.id
                    or source_artifact.field_key != field_key
                    or source_artifact.artifact_type != expected_type
                    or source_artifact.producer_attempt_id not in node_attempt_ids
                ):
                    raise DomainError(
                        "MANUAL_OUTPUT_ARTIFACT_INVALID",
                        "所选节点输出不属于当前节点执行记录",
                        422,
                        {"field": field_key},
                    )
                if expected_type == "URL":
                    prepared.append(
                        prepare_artifact(
                            ArtifactWrite(
                                field_key=field_key,
                                artifact_type="URL",
                                uri=source_artifact.uri,
                                metadata={
                                    "manual_session_output": True,
                                    "source_artifact_id": source_artifact.id,
                                },
                            )
                        )
                    )
                else:
                    reference = artifact_content_reference(db, source_artifact.id)
                    content, mime_type, filename = read_artifact_content(reference)
                    prepared.append(
                        prepare_file_artifact(
                            field_key=field_key,
                            filename=filename,
                            mime_type=mime_type,
                            content=content,
                            metadata={
                                "manual_session_output": True,
                                "source_artifact_id": source_artifact.id,
                            },
                        )
                    )
                continue
            if value.artifact_type == "URL":
                prepared.append(
                    prepare_artifact(
                        ArtifactWrite(
                            field_key=field_key,
                            artifact_type="URL",
                            uri=value.uri,
                            metadata={"manual_session_output": True},
                        )
                    )
                )
                continue
            content, mime_type, filename = agent_sessions.flow_node_workspace.read_file(
                db,
                flow_run_id=run.id,
                attempt_id=current.id,
                binding_id=None,
                work_directory_id=None,
                path=value.path or "",
            )
            prepared.append(
                prepare_file_artifact(
                    field_key=field_key,
                    filename=filename,
                    mime_type=mime_type,
                    content=content,
                    metadata={
                        "manual_session_output": True,
                        "runtime_path": value.path,
                    },
                )
            )

        attempt = _claim_attempt_version(
            db,
            attempt_id,
            payload.expected_state_version,
            (
                {AttemptState.END_BLOCKED}
                if forced_automatic_override
                else {AttemptState.WAITING_START_CONFIRMATION}
            ),
            next_state=(
                AttemptState.WAITING_ACCEPTANCE
                if forced_automatic_override
                else AttemptState.END_GATES
            ),
            runtime_phase=(
                "FORCED_OUTPUTS_SUBMITTED"
                if forced_automatic_override
                else "MANUAL_OUTPUTS_SUBMITTED"
            ),
        )
        attempt.output_targets_json = targets
        _action(
            db,
            run.id,
            action_type,
            idempotency_key,
            action_payload,
            node_run.id,
            attempt.id,
        )
        for item in prepared:
            _register_artifact(
                db,
                run.id,
                item,
                source=("HUMAN_OVERRIDE" if forced_automatic_override else "HUMAN_SESSION"),
                attempt_id=attempt.id,
            )
        run.state = FlowRunState.ACTIVE
        _event(
            db,
            run.id,
            (
                "AUTOMATIC_OUTPUT_OVERRIDE_SUBMITTED"
                if forced_automatic_override
                else "MANUAL_SESSION_OUTPUTS_SUBMITTED"
            ),
            {"fields": sorted(payload.outputs), "force_advance": forced_automatic_override},
            node_run.id,
            attempt.id,
        )
        if forced_automatic_override:
            _dispatch_automatic_advance(db, attempt)
        else:
            _dispatch_gates(db, attempt, "END")
        finish(db)
        # The Artifact rows and their object-store references are committed.
        # From this point onward, an unexpected response-projection failure
        # must not compensate storage that is already durably referenced.
        prepared = []
        return attempt_detail(db, attempt.id)
    except BaseException:
        discard_prepared_artifacts(prepared)
        raise


def decide_runtime_confirmation(
    db: Session,
    batch_id: str,
    payload: RuntimeConfirmationDecisionWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    """Durably freeze one batch-level decision before external Runtime I/O."""

    duplicate = db.scalar(
        select(RuntimeConfirmationApproval).where(
            RuntimeConfirmationApproval.decision_idempotency_key == idempotency_key
        )
    )
    if duplicate is not None:
        if duplicate.id != batch_id:
            raise conflict(
                "confirmation idempotency key is already used",
                confirmation_batch_id=duplicate.id,
            )
        if (
            duplicate.decision_accept != payload.accept
            or duplicate.decision_reason != payload.reason
        ):
            raise conflict(
                "confirmation decision does not match the idempotent request",
                confirmation_batch_id=batch_id,
            )
        return _confirmation_dict(duplicate)

    batch = db.scalar(
        select(RuntimeConfirmationApproval)
        .where(RuntimeConfirmationApproval.id == batch_id)
        .with_for_update()
    )
    if batch is None:
        raise not_found("runtime_confirmation_batch", batch_id)
    if batch.state != "PENDING":
        raise conflict(
            "runtime confirmation batch is no longer pending",
            confirmation_batch_id=batch.id,
            state=batch.state,
        )
    attempt = db.scalar(
        select(NodeAttempt).where(NodeAttempt.id == batch.attempt_id).with_for_update()
    )
    if attempt is None:
        raise not_found("node_attempt", batch.attempt_id)
    if (
        attempt.state != AttemptState.WAITING_CONFIRMATION
        or attempt.runtime_phase != "WAITING_CONFIRMATION"
    ):
        raise conflict(
            "attempt is no longer waiting for this confirmation",
            attempt_id=attempt.id,
            state=attempt.state,
            runtime_phase=attempt.runtime_phase,
        )

    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    batch.state = "DECIDING"
    batch.decision_accept = payload.accept
    batch.decision_reason = payload.reason
    batch.decision_idempotency_key = idempotency_key
    batch.decided_by = "API_USER"
    batch.decided_at = now()
    batch.state_version += 1
    attempt.runtime_phase = "CONFIRMING"
    attempt.state_version += 1
    _action(
        db,
        run.id,
        "RUNTIME_CONFIRMATION_DECISION",
        idempotency_key,
        {
            "confirmation_batch_id": batch.id,
            "accept": payload.accept,
            "reason": payload.reason,
            "pending_actions_digest": batch.pending_actions_digest,
        },
        node_run.id,
        attempt.id,
    )
    enqueue(
        db,
        task_type="RESPOND_RUNTIME_CONFIRMATION",
        aggregate_type="RUNTIME_CONFIRMATION",
        aggregate_id=batch.id,
        idempotency_key=f"respond-runtime-confirmation:{batch.id}:v{batch.state_version}",
    )
    _event(
        db,
        run.id,
        "RUNTIME_CONFIRMATION_DECISION_RECORDED",
        {
            "confirmation_batch_id": batch.id,
            "accept": payload.accept,
            "pending_actions_digest": batch.pending_actions_digest,
        },
        node_run.id,
        attempt.id,
    )
    finish(db)
    if _inline_execution():
        process_runtime_confirmation(db, batch.id)
    return _confirmation_dict(db.get(RuntimeConfirmationApproval, batch.id) or batch)


def process_runtime_confirmation(
    db: Session,
    batch_id: str,
    lease: Lease | None = None,
    *,
    commit: bool = True,
) -> None:
    batch = db.get(RuntimeConfirmationApproval, batch_id)
    if batch is None or batch.state != "DECIDING":
        return
    attempt = _attempt(db, batch.attempt_id)
    if attempt.state != AttemptState.WAITING_CONFIRMATION or attempt.runtime_phase != "CONFIRMING":
        return
    if batch.decision_accept is None or batch.decision_reason is None:
        raise DomainError(
            "RUNTIME_CONFIRMATION_INVALID",
            "Runtime confirmation decision is incomplete",
            409,
        )

    batch_version = batch.state_version
    attempt_version = attempt.state_version
    attempt_id = attempt.id
    handle = _active_attempt_runtime_handle(
        db,
        attempt,
        conversation_id=attempt.conversation_id,
    )
    expected_digest = batch.pending_actions_digest
    accept = batch.decision_accept
    reason = batch.decision_reason
    _release_worker_read_transaction(db, lease)
    runtime = get_runtime()
    pending = runtime.get_pending_confirmation(handle)
    response_cursor = pending.cursor if pending is not None else handle.cursor
    if pending is not None and pending.pending_actions_digest != expected_digest:
        _require_current_lease(db, lease)
        current = db.scalar(
            select(RuntimeConfirmationApproval)
            .where(
                RuntimeConfirmationApproval.id == batch_id,
                RuntimeConfirmationApproval.state == "DECIDING",
                RuntimeConfirmationApproval.state_version == batch_version,
            )
            .with_for_update()
        )
        current_attempt = db.scalar(
            select(NodeAttempt).where(NodeAttempt.id == attempt_id).with_for_update()
        )
        if current_attempt is None:
            db.rollback()
            return
        if current is None or current_attempt.state_version != attempt_version:
            db.rollback()
            return
        current.state = "EXPIRED"
        current.state_version += 1
        current_attempt.runtime_phase = "WAITING_CONFIRMATION"
        current_attempt.state_version += 1
        replacement = _freeze_runtime_confirmation(db, current_attempt, pending)
        node_run = _node_run(db, current_attempt.node_run_id)
        _event(
            db,
            node_run.flow_run_id,
            "RUNTIME_CONFIRMATION_DRIFTED",
            {
                "expired_batch_id": current.id,
                "replacement_batch_id": replacement.id,
                "expected_pending_digest": expected_digest,
                "actual_pending_digest": pending.pending_actions_digest,
            },
            node_run.id,
            current_attempt.id,
        )
        _finish_transaction(db, commit)
        return

    runtime_decision_reconciled = pending is None
    if pending is not None:
        result = runtime.respond_to_confirmation(handle, expected_digest, accept, reason)
        response_cursor = result.cursor or response_cursor
    # OpenHands 1.40.0 restarts automatically on accept. Reject only appends
    # UserRejectObservation, so continue through the formal run endpoint.
    if not accept:
        result = runtime.run(replace(handle, cursor=response_cursor))
        response_cursor = result.cursor or response_cursor
    _require_current_lease(db, lease)

    current = db.scalar(
        select(RuntimeConfirmationApproval)
        .where(
            RuntimeConfirmationApproval.id == batch_id,
            RuntimeConfirmationApproval.state == "DECIDING",
            RuntimeConfirmationApproval.state_version == batch_version,
        )
        .with_for_update()
    )
    if current is None:
        db.rollback()
        return
    claimed = _claim_runtime_phase(
        db,
        attempt_id,
        attempt_version,
        AttemptState.WAITING_CONFIRMATION,
        "CONFIRMING",
        state=AttemptState.EXECUTING,
        runtime_phase="RUNNING",
    )
    if claimed is None:
        db.rollback()
        return
    current.state = "APPROVED" if accept else "REJECTED"
    current.state_version += 1
    node_run = _node_run(db, claimed.node_run_id)
    run = _run(db, node_run.flow_run_id)
    run.state = FlowRunState.ACTIVE
    _event(
        db,
        run.id,
        "RUNTIME_CONFIRMATION_RESOLVED",
        {
            "confirmation_batch_id": current.id,
            "accept": accept,
            "pending_actions_digest": expected_digest,
            "runtime_decision_reconciled": runtime_decision_reconciled,
        },
        node_run.id,
        claimed.id,
    )
    _dispatch_poll(db, claimed, 1, delayed=True)
    _finish_transaction(db, commit)


def process_resume_runtime(
    db: Session,
    attempt_id: str,
    action_id: str,
    lease: Lease | None = None,
    *,
    commit: bool = True,
) -> None:
    attempt = _attempt(db, attempt_id)
    if attempt.state != AttemptState.EXECUTING or attempt.runtime_phase != "RESUMING":
        return
    expected_version = attempt.state_version
    action = db.get(HumanAction, action_id)
    if not action or action.attempt_id != attempt.id:
        raise not_found("human_action", action_id)
    current_attempt_id = attempt.id
    content = str(action.payload_json.get("content", ""))
    handle = _active_attempt_runtime_handle(db, attempt)
    _release_worker_read_transaction(db, lease)
    runtime = get_runtime()
    result = runtime.resume(handle, content)
    try:
        _require_current_lease(db, lease)
    except Exception:
        raise
    claimed = _claim_runtime_phase(
        db,
        current_attempt_id,
        expected_version,
        AttemptState.EXECUTING,
        "RESUMING",
        runtime_phase="RUNNING",
    )
    if claimed is None:
        return
    prepared_outputs = _prepare_runtime_outputs(result, claimed.output_targets_json or {}, handle)
    action.payload_json = {
        "content_digest": hashlib.sha256(content.encode()).hexdigest(),
        "content_length": len(content),
    }
    _apply_runtime_result(
        db,
        claimed,
        result,
        prepared_outputs=prepared_outputs,
        result_key=f"resume:{action.id}",
        commit=commit,
    )
    if result.status == "RUNNING":
        _dispatch_poll(db, claimed, 1, delayed=True)
        _finish_transaction(db, commit)


def _runtime_cancel_targets(
    db: Session, attempt: NodeAttempt
) -> list[tuple[str | None, RuntimeHandle, str | None]]:
    if not attempt.conversation_id:
        return []
    return [(None, _active_attempt_runtime_handle(db, attempt), None)]


def _managed_runtime_sandbox_ids(db: Session, attempt: NodeAttempt) -> set[str]:
    # A FlowRun Runtime can host other Conversations and is never an Attempt
    # cancellation target.
    return set()


def _runtime_cancel_recovery_modes(db: Session, attempt: NodeAttempt) -> list[str]:
    if attempt.state != AttemptState.CANCELLED or attempt.runtime_phase != "CANCEL_FAILED":
        return []
    return ["RECONCILE_PARENT"]


def process_cancel_runtime(
    db: Session,
    attempt_id: str,
    lease: Lease | None = None,
    *,
    recovery_mode: str | None = None,
    sandbox_ids: tuple[str, ...] = (),
    commit: bool = True,
) -> None:
    attempt = _attempt(db, attempt_id)
    if attempt.state != AttemptState.CANCELLED or attempt.runtime_phase != "CANCELLING":
        return
    expected_version = attempt.state_version
    current_attempt_id = attempt.id
    if recovery_mode == "DELETE_MANAGED_RUNTIME" or sandbox_ids:
        raise DomainError(
            "FLOW_RUN_RUNTIME_DELETE_FORBIDDEN",
            "Attempt cancellation cannot delete the shared FlowRun Runtime",
            409,
        )
    targets = _runtime_cancel_targets(db, attempt)
    if targets:
        _release_worker_read_transaction(db, lease)
        for adapter, handle, _ in targets:
            runtime_for(adapter, handle).cancel(handle)
        _require_current_lease(db, lease)
    claimed = _claim_runtime_phase(
        db,
        current_attempt_id,
        expected_version,
        AttemptState.CANCELLED,
        "CANCELLING",
        runtime_phase="CANCELLED",
    )
    if claimed is not None:
        claimed.error_code = None
        claimed.error_detail = None
        _finish_transaction(db, commit)


def record_runtime_task_failure(
    db: Session, attempt_id: str, error: str, *, terminal: bool
) -> None:
    if not terminal:
        return
    attempt = _attempt(db, attempt_id)
    if attempt.state != AttemptState.CANCELLED or attempt.runtime_phase != "CANCELLING":
        return
    attempt.runtime_phase = "CANCEL_FAILED"
    attempt.error_code = "EXECUTOR_CANCEL_FAILED"
    attempt.error_detail = error[:2000]
    attempt.state_version += 1
    node_run = _node_run(db, attempt.node_run_id)
    _event(
        db,
        node_run.flow_run_id,
        "ATTEMPT_CANCEL_FAILED",
        {"error": attempt.error_detail},
        node_run.id,
        attempt.id,
    )
    db.flush()


def record_automatic_task_failure(
    db: Session,
    aggregate_id: str,
    task_type: str,
    payload: dict[str, Any],
    error: str,
) -> None:
    """Project an exhausted automatic delivery into visible workflow state."""

    if task_type == "START_AUTOMATIC_RUN":
        run = db.get(FlowRun, aggregate_id)
        if (
            run is None
            or run.run_mode != "AUTOMATIC"
            or run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}
        ):
            return
        run.state = FlowRunState.WAITING_HUMAN
        _event(
            db,
            run.id,
            "AUTOMATIC_SCHEDULER_FAILED",
            {"task_type": task_type, "error": error[:2000]},
        )
        db.flush()
        return

    attempt = db.get(NodeAttempt, aggregate_id)
    if attempt is None:
        return
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    if (
        run.run_mode != "AUTOMATIC"
        or run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}
        or attempt.state
        in {
            AttemptState.ACCEPTED,
            AttemptState.REJECTED,
            AttemptState.CANCELLED,
        }
    ):
        return
    start_side = task_type in {
        "EVALUATE_READINESS",
        "START_AUTOMATIC_ATTEMPT",
        "START_RUNTIME",
    } or (task_type == "RUN_GATE_POLICY" and payload.get("stage") == "START")
    if task_type == "RUN_GATE_POLICY":
        error_code = "AUTOMATIC_GATE_DELIVERY_FAILED"
    elif task_type == "START_AUTOMATIC_ATTEMPT":
        error_code = "AUTOMATIC_START_DELIVERY_FAILED"
    elif task_type == "ADVANCE_AUTOMATIC_ATTEMPT":
        error_code = "AUTOMATIC_TRANSITION_DELIVERY_FAILED"
    elif task_type == "EVALUATE_READINESS":
        error_code = "AUTOMATIC_READINESS_DELIVERY_FAILED"
    else:
        error_code = "AUTOMATIC_RUNTIME_DELIVERY_FAILED"
    attempt.state = AttemptState.START_BLOCKED if start_side else AttemptState.END_BLOCKED
    attempt.error_code = error_code
    attempt.error_detail = error[:2000]
    attempt.state_version += 1
    run.state = FlowRunState.WAITING_HUMAN
    _event(
        db,
        run.id,
        "AUTOMATIC_SCHEDULER_FAILED",
        {"task_type": task_type, "error": attempt.error_detail},
        node_run.id,
        attempt.id,
    )
    db.flush()


def record_stepwise_runtime_task_failure(
    db: Session,
    attempt_id: str,
    task_type: str,
    payload: dict[str, Any],
    error: str,
) -> None:
    """Expose a terminal manual delivery failure on its current Attempt.

    Manual and automatic runs share the same native completion, Artifact, and
    END-gate path.  They differ only after a successful acceptance: automatic
    runs advance the frozen graph, while manual runs leave the next node for a
    user to start.  Their exhausted worker deliveries must consequently
    converge to the same visible blocked boundary rather than leaving a
    manual Attempt in an in-flight state after its task dies.
    """

    lifecycle_tasks = {
        "EVALUATE_READINESS",
        "RUN_GATE_POLICY",
        "START_RUNTIME",
        "POLL_RUNTIME",
        "WAIT_RUNTIME_WAKEUP",
        "RESUME_RUNTIME",
        "RESPOND_RUNTIME_CONFIRMATION",
    }
    if task_type not in lifecycle_tasks:
        return
    attempt = db.get(NodeAttempt, attempt_id)
    if attempt is None or attempt.state in {
        AttemptState.ACCEPTED,
        AttemptState.REJECTED,
        AttemptState.CANCELLED,
    }:
        return
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    if run.run_mode == "AUTOMATIC" or run.state in {
        FlowRunState.COMPLETED,
        FlowRunState.CANCELLED,
    }:
        return
    start_side = task_type in {"EVALUATE_READINESS", "START_RUNTIME"} or (
        task_type == "RUN_GATE_POLICY" and payload.get("stage") == "START"
    )
    output_projection_error = task_type == "POLL_RUNTIME" and error.startswith(
        (
            "RUNTIME_OUTPUT_MISSING:",
            "RUNTIME_OUTPUT_INVALID:",
            "RUNTIME_OUTPUT_FILE_NOT_FOUND:",
            "ARTIFACT_FILE_INVALID:",
            "ARTIFACT_FILE_TOO_LARGE:",
        )
    )
    attempt.state = AttemptState.START_BLOCKED if start_side else AttemptState.END_BLOCKED
    attempt.runtime_phase = "FAILED"
    attempt.error_code = (
        "RUNTIME_OUTPUT_PROJECTION_FAILED" if output_projection_error else "RUNTIME_DELIVERY_FAILED"
    )
    attempt.error_detail = error[:2000]
    attempt.state_version += 1
    run.state = FlowRunState.WAITING_HUMAN
    _event(
        db,
        run.id,
        "RUNTIME_DELIVERY_FAILED",
        {"task_type": task_type, "error": attempt.error_detail},
        node_run.id,
        attempt.id,
    )
    db.flush()


def retry_runtime_cancel(
    db: Session, attempt_id: str, payload: RuntimeCancelRecoveryWrite, idempotency_key: str
) -> dict[str, Any]:
    existing_action = db.scalar(
        select(HumanAction).where(HumanAction.idempotency_key == idempotency_key)
    )
    if existing_action is not None:
        return attempt_detail(db, attempt_id)
    attempt = _attempt(db, attempt_id)
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    available_modes = _runtime_cancel_recovery_modes(db, attempt)
    if payload.mode not in available_modes:
        raise illegal(
            "attempt runtime cancellation recovery mode is unavailable",
            mode=payload.mode,
            available_modes=available_modes,
        )
    _action(
        db,
        run.id,
        "RETRY_RUNTIME_CANCEL",
        idempotency_key,
        node_run_id=node_run.id,
        payload={"mode": payload.mode},
        attempt_id=attempt.id,
    )
    claimed_id = db.scalar(
        update(NodeAttempt)
        .where(
            NodeAttempt.id == attempt.id,
            NodeAttempt.state == AttemptState.CANCELLED,
            NodeAttempt.runtime_phase == "CANCEL_FAILED",
            NodeAttempt.state_version == payload.expected_state_version,
        )
        .values(
            runtime_phase="CANCELLING",
            error_code=None,
            error_detail=None,
            state_version=NodeAttempt.state_version + 1,
        )
        .returning(NodeAttempt.id)
        .execution_options(synchronize_session=False)
    )
    if claimed_id is None:
        db.rollback()
        current = _attempt(db, attempt_id)
        if current.state_version != payload.expected_state_version:
            raise conflict(
                "attempt was modified",
                expected=payload.expected_state_version,
                actual=current.state_version,
            )
        raise illegal(
            "attempt runtime cancellation is not retryable", runtime_phase=current.runtime_phase
        )
    db.expire_all()
    claimed = _attempt(db, attempt_id)
    managed_sandbox_ids = _managed_runtime_sandbox_ids(db, claimed)
    enqueue(
        db,
        task_type="CANCEL_RUNTIME",
        aggregate_type="ATTEMPT",
        aggregate_id=claimed.id,
        idempotency_key=f"retry-cancel-runtime:{claimed.id}:v{claimed.state_version}",
        payload={
            "recovery_mode": payload.mode,
            "sandbox_ids": sorted(managed_sandbox_ids),
        },
    ).max_attempts = 20
    if payload.mode == "DELETE_MANAGED_RUNTIME":
        for sandbox_id in managed_sandbox_ids:
            sandboxes.request_delete_durable(db, sandbox_id)
    _event(
        db,
        run.id,
        "ATTEMPT_CANCEL_RECOVERY_REQUESTED",
        {"mode": payload.mode},
        node_run.id,
        claimed.id,
    )
    finish(db)
    return attempt_detail(db, claimed.id)


def cancel_attempt(
    db: Session, attempt_id: str, payload: AttemptVersionWrite, idempotency_key: str
) -> dict[str, Any]:
    """Cancel one node Attempt without cancelling the entire flow run."""

    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        return attempt_detail(db, attempt_id)
    attempt = _attempt(db, attempt_id)
    if attempt.state in {
        AttemptState.ACCEPTED,
        AttemptState.REJECTED,
        AttemptState.CANCELLED,
    }:
        return attempt_detail(db, attempt.id)
    if attempt.state_version != payload.expected_state_version:
        raise conflict(
            "attempt was modified",
            expected=payload.expected_state_version,
            actual=attempt.state_version,
        )
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    _action(
        db,
        run.id,
        "CANCEL_NODE_ATTEMPT",
        idempotency_key,
        node_run_id=node_run.id,
        attempt_id=attempt.id,
    )
    targets = _runtime_cancel_targets(db, attempt)
    attempt.state = AttemptState.CANCELLED
    attempt.state_version += 1
    for confirmation in db.scalars(
        select(RuntimeConfirmationApproval).where(
            RuntimeConfirmationApproval.attempt_id == attempt.id,
            RuntimeConfirmationApproval.state.in_(["PENDING", "DECIDING"]),
        )
    ):
        confirmation.state = "CANCELLED"
        confirmation.state_version += 1
    node_run.state = NodeRunState.CANCELLED
    if targets:
        attempt.runtime_phase = "CANCELLING"
        sandbox_ids = _managed_runtime_sandbox_ids(db, attempt)
        enqueue(
            db,
            task_type="CANCEL_RUNTIME",
            aggregate_type="ATTEMPT",
            aggregate_id=attempt.id,
            idempotency_key=f"cancel-runtime:{attempt.id}:v{attempt.state_version}",
            payload={"sandbox_ids": sorted(sandbox_ids)},
        ).max_attempts = 20
    else:
        attempt.runtime_phase = "CANCELLED"
    _event(db, run.id, "ATTEMPT_CANCELLED", {}, node_run.id, attempt.id)
    if run.run_mode == "MANUAL":
        # A manual FlowRun is a reusable neutral workspace. Cancelling one
        # node execution must not terminate the parent run.
        run.state = FlowRunState.ACTIVE
        run.completion_mode = None
        run.finished_at = None
    else:
        _recompute_run(db, run)
    finish(db)
    return attempt_detail(db, attempt.id)


def _recompute_run(db: Session, run: FlowRun) -> None:
    node_runs = list(db.scalars(select(NodeRun).where(NodeRun.flow_run_id == run.id)))
    terminal_states = {NodeRunState.ACCEPTED, NodeRunState.CANCELLED}
    pending_stepwise_draft = (
        run.run_mode == "MANUAL"
        and run.parent_flow_run_id is not None
        and any(
            not any(node_run.flow_node_snapshot_key == node_key for node_run in node_runs)
            for node_key in _stepwise_node_drafts(run)
        )
    )
    if pending_stepwise_draft:
        # Port-mapped successors are deliberately drafts until the user starts
        # them. They are live flow positions even though no Attempt exists yet.
        run.state = FlowRunState.WAITING_HUMAN
        run.completion_mode = None
        run.finished_at = None
    elif node_runs and all(x.state in terminal_states for x in node_runs):
        run.state = FlowRunState.COMPLETED
        run.completion_mode = "AUTO"
        run.finished_at = now()
        _event(db, run.id, "FLOW_RUN_COMPLETED", {"mode": "AUTO"})
        _finalize_schedule_occurrence(db, run)
        _enqueue_terminal_runtime_stop(db, run.id)
    elif any(x.state == NodeRunState.ACTIVE for x in node_runs):
        attempts = list(
            db.scalars(
                select(NodeAttempt).where(NodeAttempt.node_run_id.in_([x.id for x in node_runs]))
            )
        )
        human_wait_states = {
            AttemptState.WAITING_HUMAN,
            AttemptState.WAITING_CONFIRMATION,
            AttemptState.START_BLOCKED,
            AttemptState.END_BLOCKED,
        }
        if run.run_mode == "MANUAL":
            human_wait_states.update(
                {
                    AttemptState.WAITING_INPUT,
                    AttemptState.WAITING_START_CONFIRMATION,
                    AttemptState.WAITING_ACCEPTANCE,
                }
            )
        needs_human = any(x.state in human_wait_states for x in attempts) or any(
            x.state == AttemptState.WAITING_INPUT and x.error_code is not None for x in attempts
        )
        if needs_human:
            run.state = FlowRunState.WAITING_HUMAN
        else:
            run.state = FlowRunState.ACTIVE


def _finalize_schedule_occurrence(db: Session, run: FlowRun) -> None:
    """Keep a generated schedule occurrence aligned with its terminal FlowRun."""

    if not run.schedule_occurrence_id or run.state not in {
        FlowRunState.COMPLETED,
        FlowRunState.CANCELLED,
    }:
        return
    db.execute(
        update(FlowRunScheduleOccurrence)
        .where(
            FlowRunScheduleOccurrence.id == run.schedule_occurrence_id,
            FlowRunScheduleOccurrence.state != "FAILED",
        )
        .values(
            state="COMPLETED" if run.state == FlowRunState.COMPLETED else "CANCELLED",
            error_detail=None,
        )
        .execution_options(synchronize_session=False)
    )


def _enqueue_terminal_runtime_stop(db: Session, flow_run_id: str) -> None:
    task = enqueue(
        db,
        task_type="STOP_FLOW_RUN_RUNTIMES",
        aggregate_type="FLOW_RUN",
        aggregate_id=flow_run_id,
        idempotency_key=f"stop-flow-run-runtimes:{flow_run_id}",
    )
    task.max_attempts = max(task.max_attempts, 20)


def _record_workspace_paths_for_deletion(attempts: list[NodeAttempt]) -> set[Path]:
    """Return only record-owned workspace roots that may be removed post-commit.

    ``workspace_ref`` is server-derived, but it is durable historical data. Do
    not let a malformed old value broaden a record delete into a workspace-root
    delete. A missing path is harmless; an existing non-directory or link fails
    closed before the database graph is changed.
    """

    workspace_root = Path(get_settings().workspace_root).resolve()
    paths: set[Path] = set()
    for attempt in attempts:
        raw_path = (attempt.workspace_ref or "").strip()
        if not raw_path:
            continue
        candidate = Path(raw_path)
        if candidate.is_symlink() or (candidate.exists() and not candidate.is_dir()):
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                "The execution record workspace is not a plain directory",
                409,
                {"attempt_id": attempt.id},
            )
        if not candidate.exists():
            continue
        path = candidate.resolve()
        if path == workspace_root or not path.is_relative_to(workspace_root):
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                "The execution record workspace is outside the managed workspace root",
                409,
                {"attempt_id": attempt.id},
            )
        paths.add(path)
    return paths


def _node_run_artifacts(db: Session, attempts: list[NodeAttempt]) -> list[ArtifactVersion]:
    attempt_ids = [attempt.id for attempt in attempts]
    return (
        list(
            db.scalars(
                select(ArtifactVersion).where(ArtifactVersion.producer_attempt_id.in_(attempt_ids))
            )
        )
        if attempt_ids
        else []
    )


def _assert_node_run_artifacts_unreferenced(
    db: Session, attempts: list[NodeAttempt], artifacts: list[ArtifactVersion]
) -> None:
    attempt_ids = [attempt.id for attempt in attempts]
    artifact_ids = [item.id for item in artifacts]
    if artifact_ids and db.scalar(
        select(AttemptInputBinding.id)
        .where(
            AttemptInputBinding.artifact_version_id.in_(artifact_ids),
            AttemptInputBinding.attempt_id.not_in(attempt_ids),
        )
        .limit(1)
    ):
        raise DomainError(
            "NODE_RUN_DELETE_HAS_DOWNSTREAM_REFERENCES",
            "该逐步运行记录的产物仍被其他执行引用，不能删除",
            409,
        )


def _cancel_attempt_for_record_delete(
    db: Session, run: FlowRun, node_run: NodeRun, attempt: NodeAttempt
) -> None:
    if attempt.state in {
        AttemptState.ACCEPTED,
        AttemptState.REJECTED,
        AttemptState.CANCELLED,
    }:
        return
    targets = _runtime_cancel_targets(db, attempt)
    attempt.state = AttemptState.CANCELLED
    attempt.state_version += 1
    for confirmation in db.scalars(
        select(RuntimeConfirmationApproval).where(
            RuntimeConfirmationApproval.attempt_id == attempt.id,
            RuntimeConfirmationApproval.state.in_(["PENDING", "DECIDING"]),
        )
    ):
        confirmation.state = "CANCELLED"
        confirmation.state_version += 1
    if targets:
        attempt.runtime_phase = "CANCELLING"
        enqueue(
            db,
            task_type="CANCEL_RUNTIME",
            aggregate_type="ATTEMPT",
            aggregate_id=attempt.id,
            idempotency_key=f"delete-cancel-runtime:{attempt.id}:v{attempt.state_version}",
        ).max_attempts = 20
    else:
        attempt.runtime_phase = "CANCELLED"
    _event(
        db,
        run.id,
        "ATTEMPT_CANCELLED",
        {"reason": "RECORD_DELETE_REQUESTED"},
        node_run.id,
        attempt.id,
    )


def _enqueue_record_delete(
    db: Session,
    *,
    task_type: str,
    aggregate_type: str,
    aggregate_id: str,
    payload: dict[str, Any],
) -> None:
    task = enqueue(
        db,
        task_type=task_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        idempotency_key=f"{task_type.lower()}:{aggregate_id}",
        payload=payload,
    )
    if task.state in {TaskState.DEAD, TaskState.SUCCEEDED}:
        task.state = TaskState.RETRY
        task.attempts = 0
        task.available_at = datetime.now(UTC)
        task.last_error = None
    task.max_attempts = max(task.max_attempts, 20)


def delete_node_run(db: Session, flow_run_id: str, node_run_id: str) -> None:
    """Accept durable deletion of one manual record, cancelling it if active."""

    run = _locked_run(db, flow_run_id)
    if run.run_mode != "MANUAL":
        raise illegal("automatic execution records are deleted through their automatic run")
    node_run = db.scalar(select(NodeRun).where(NodeRun.id == node_run_id).with_for_update())
    if node_run is None or node_run.flow_run_id != run.id:
        raise not_found("node_run", node_run_id)
    attempts = list(
        db.scalars(
            select(NodeAttempt)
            .where(NodeAttempt.node_run_id == node_run.id)
            .order_by(NodeAttempt.attempt_no)
            .with_for_update()
        )
    )
    artifacts = _node_run_artifacts(db, attempts)
    _assert_node_run_artifacts_unreferenced(db, attempts, artifacts)
    _record_workspace_paths_for_deletion(attempts)
    for attempt in attempts:
        _cancel_attempt_for_record_delete(db, run, node_run, attempt)
    if any(attempt.state == AttemptState.CANCELLED for attempt in attempts):
        node_run.state = NodeRunState.CANCELLED
    run.state = FlowRunState.ACTIVE
    run.completion_mode = None
    run.finished_at = None
    run.row_version += 1
    _event(db, run.id, "NODE_RUN_DELETE_REQUESTED", {}, node_run.id)
    _enqueue_record_delete(
        db,
        task_type="DELETE_NODE_RUN_RECORD",
        aggregate_type="NODE_RUN",
        aggregate_id=node_run.id,
        payload={"flow_run_id": run.id},
    )
    finish(db)


def process_delete_node_run_record(
    db: Session, node_run_id: str, flow_run_id: str, *, commit: bool = True
) -> None:
    node_run = db.scalar(select(NodeRun).where(NodeRun.id == node_run_id).with_for_update())
    if node_run is None:
        _finish_transaction(db, commit)
        return
    run = _locked_run(db, flow_run_id)
    if run.run_mode != "MANUAL" or node_run.flow_run_id != run.id:
        raise DomainError("NODE_RUN_DELETE_SCOPE_INVALID", "Record delete scope changed", 409)
    attempts = list(
        db.scalars(
            select(NodeAttempt)
            .where(NodeAttempt.node_run_id == node_run.id)
            .order_by(NodeAttempt.attempt_no)
            .with_for_update()
        )
    )
    if any(
        attempt.state
        not in {
            AttemptState.ACCEPTED,
            AttemptState.REJECTED,
            AttemptState.CANCELLED,
        }
        or attempt.runtime_phase in {"CANCELLING", "CANCEL_FAILED"}
        for attempt in attempts
    ):
        raise RuntimeError("record Runtime cancellation is not confirmed")
    _delete_node_run_records(db, run, node_run, attempts, commit=commit)


def _delete_node_run_records(
    db: Session,
    run: FlowRun,
    node_run: NodeRun,
    attempts: list[NodeAttempt],
    *,
    commit: bool,
) -> None:
    workspace_paths = _record_workspace_paths_for_deletion(attempts)
    attempt_ids = [attempt.id for attempt in attempts]
    bindings = list(
        db.scalars(
            select(AgentConversationBinding).where(
                AgentConversationBinding.host_kind == "FLOW_NODE",
                AgentConversationBinding.flow_run_id == run.id,
                AgentConversationBinding.node_run_id == node_run.id,
            )
        )
    )
    for binding in bindings:
        agent_sessions.flow_node_conversations.delete_flow_node_conversation_for_record_cleanup(
            db,
            flow_run_id=run.id,
            binding_id=binding.id,
            expected_node_run_id=node_run.id,
        )

    work_directories = (
        list(
            db.scalars(
                select(AgentWorkDirectory).where(
                    AgentWorkDirectory.flow_run_id == run.id,
                    AgentWorkDirectory.node_attempt_id.in_(attempt_ids),
                )
            )
        )
        if attempt_ids
        else []
    )
    work_directory_ids = [item.id for item in work_directories]
    work_directory_version_ids = (
        list(
            db.scalars(
                select(AgentWorkDirectoryVersion.id).where(
                    AgentWorkDirectoryVersion.work_directory_id.in_(work_directory_ids)
                )
            )
        )
        if work_directory_ids
        else []
    )
    if work_directory_version_ids:
        db.execute(
            delete(AgentWorkDirectoryPath).where(
                AgentWorkDirectoryPath.version_id.in_(work_directory_version_ids)
            )
        )
        db.execute(
            delete(AgentWorkDirectoryVersion).where(
                AgentWorkDirectoryVersion.id.in_(work_directory_version_ids)
            )
        )
    if work_directory_ids:
        db.execute(delete(AgentWorkDirectory).where(AgentWorkDirectory.id.in_(work_directory_ids)))

    artifacts = _node_run_artifacts(db, attempts)
    artifact_ids = [item.id for item in artifacts]
    _assert_node_run_artifacts_unreferenced(db, attempts, artifacts)

    if attempt_ids:
        db.execute(delete(BackgroundTask).where(BackgroundTask.aggregate_id.in_(attempt_ids)))
        db.execute(
            delete(RuntimeConfirmationApproval).where(
                RuntimeConfirmationApproval.attempt_id.in_(attempt_ids)
            )
        )
        db.execute(
            delete(AttemptInputBinding).where(AttemptInputBinding.attempt_id.in_(attempt_ids))
        )
        db.execute(delete(GateEvaluation).where(GateEvaluation.attempt_id.in_(attempt_ids)))
        db.execute(delete(CandidateOutputSet).where(CandidateOutputSet.attempt_id.in_(attempt_ids)))
    db.execute(delete(HumanAction).where(HumanAction.node_run_id == node_run.id))
    db.execute(delete(RunEvent).where(RunEvent.node_run_id == node_run.id))
    if artifact_ids:
        db.execute(delete(ArtifactVersion).where(ArtifactVersion.id.in_(artifact_ids)))
    if attempt_ids:
        db.execute(delete(NodeAttempt).where(NodeAttempt.id.in_(attempt_ids)))
    db.delete(node_run)
    run.state = FlowRunState.ACTIVE
    run.completion_mode = None
    run.finished_at = None
    run.row_version += 1

    store = get_artifact_store()
    for artifact in artifacts:
        if artifact.storage_key:
            register_commit_action(db, lambda key=artifact.storage_key: store.delete(key))
    for path in workspace_paths:
        # The path was constrained to the managed workspace root and verified
        # before deleting rows. Reclaim it only after a successful commit.
        register_commit_action(db, lambda path=path: shutil.rmtree(path, ignore_errors=True))
    _finish_transaction(db, commit)


def _accepted_transition_outputs(
    db: Session, accepted_attempt: NodeAttempt
) -> list[ArtifactVersion]:
    """Return the immutable outputs allowed to reach a frozen successor."""

    candidate = _current_candidate_output_set(db, accepted_attempt)
    if candidate is None or candidate.status != "GATE_PASSED":
        raise DomainError(
            "ATTEMPT_OUTPUT_NOT_ACCEPTED",
            "only a passing candidate output set can flow downstream",
            409,
        )
    return _candidate_artifacts(db, candidate)


def _successor_keys(snapshot: RunSnapshot, source_node_key: str) -> list[str]:
    return sorted(
        {
            str(edge["target_instance_key"])
            for edge in snapshot.definition_json.get("edges", [])
            if edge.get("source_instance_key") == source_node_key
        }
    )


def _transition_bindings(
    snapshot: RunSnapshot,
    source_node_key: str,
    target_node_key: str,
    source_artifacts: list[ArtifactVersion],
) -> dict[str, str]:
    by_field: dict[str, str] = {}
    for item in source_artifacts:
        by_field.setdefault(item.field_key, item.id)
    return {
        str(mapping["target_input_key"]): artifact_id
        for mapping in snapshot.definition_json.get("port_mappings", [])
        if mapping.get("source_instance_key") == source_node_key
        and mapping.get("target_instance_key") == target_node_key
        and (artifact_id := by_field.get(str(mapping.get("source_output_key") or "")))
    }


def _bind_transition_artifacts(
    db: Session,
    attempt: NodeAttempt,
    bindings: dict[str, str],
    *,
    binding_source: str,
) -> None:
    current = {item.input_field_key: item for item in _bindings(db, attempt.id)}
    for field_key, artifact_id in bindings.items():
        binding = current.get(field_key)
        if binding is None:
            db.add(
                AttemptInputBinding(
                    attempt_id=attempt.id,
                    input_field_key=field_key,
                    artifact_version_id=artifact_id,
                    binding_source=binding_source,
                )
            )
        else:
            binding.artifact_version_id = artifact_id
            binding.binding_source = binding_source
    attempt.state_version += 1


def _create_configurable_targets(db: Session, run: FlowRun, accepted: NodeRun) -> None:
    """Advance manual work without executing the successor.

    Nested records are the product's stepwise mode: accepted outputs populate
    editable downstream drafts and an explicit start later materialises the
    Attempt. Top-level manual FlowRuns retain the historical NodeRun/Attempt
    placeholder contract for compatibility with direct workbench APIs.
    """

    snapshot = _active_snapshot(db, run)
    accepted_attempt = _attempt(db, accepted.accepted_attempt_id or "")
    source_artifacts = _accepted_transition_outputs(db, accepted_attempt)
    if run.parent_flow_run_id is not None:
        drafts = _stepwise_node_drafts(run)
        for target_key in _successor_keys(snapshot, accepted.flow_node_snapshot_key):
            mapped = _transition_bindings(
                snapshot, accepted.flow_node_snapshot_key, target_key, source_artifacts
            )
            node = _node(snapshot, target_key)
            _validate_input_bindings(db, run, node, mapped)
            draft = drafts.get(target_key, {"row_version": 1, "input_bindings": {}})
            draft_bindings = _stepwise_draft_bindings(draft)
            for field_key, artifact_id in mapped.items():
                draft_bindings[field_key] = {
                    "artifact_version_id": artifact_id,
                    "binding_source": "PORT_MAPPING",
                }
            draft["input_bindings"] = draft_bindings
            draft["row_version"] = int(draft.get("row_version") or 1) + 1
            drafts[target_key] = draft
            _event(
                db,
                run.id,
                "DOWNSTREAM_NODE_DRAFT_AVAILABLE",
                {
                    "fields": sorted(mapped),
                    "source_node_key": accepted.flow_node_snapshot_key,
                    "target_node_key": target_key,
                    "row_version": draft["row_version"],
                },
            )
        _save_stepwise_node_drafts(run, drafts)
        run.row_version += 1
        return

    for target_key in _successor_keys(snapshot, accepted.flow_node_snapshot_key):
        bindings = _transition_bindings(
            snapshot, accepted.flow_node_snapshot_key, target_key, source_artifacts
        )
        existing = db.scalar(
            select(NodeRun).where(
                NodeRun.flow_run_id == run.id,
                NodeRun.flow_node_snapshot_key == target_key,
                NodeRun.created_from == "FLOW_TRANSITION",
                NodeRun.state != NodeRunState.CANCELLED,
            )
        )
        if existing is not None:
            attempt = db.scalar(
                select(NodeAttempt)
                .where(NodeAttempt.node_run_id == existing.id)
                .order_by(NodeAttempt.attempt_no.desc())
            )
            if attempt is None:
                raise DomainError("RUN_STATE_INVALID", "node work item has no attempt", 409)
            if attempt.state != AttemptState.WAITING_INPUT:
                raise DomainError(
                    "MANUAL_FLOW_CYCLE_UNSUPPORTED",
                    "manual run groups cannot revisit a node",
                    409,
                    {"flow_node_key": target_key},
                )
            _bind_transition_artifacts(db, attempt, bindings, binding_source="PORT_MAPPING")
            _event(
                db,
                run.id,
                "DOWNSTREAM_INPUTS_BOUND",
                {"fields": sorted(bindings), "source_node_key": accepted.flow_node_snapshot_key},
                existing.id,
                attempt.id,
            )
            continue
        node = _node(snapshot, target_key)
        asset = cast(dict[str, Any], node.get("asset") or {})
        asset_id = str(asset.get("id") or "")
        if not asset_id:
            raise DomainError("SNAPSHOT_INVALID", "node asset id is missing", 409)
        _validate_input_bindings(db, run, node, bindings)
        sequence = (
            db.scalar(select(func.max(NodeRun.sequence_no)).where(NodeRun.flow_run_id == run.id))
            or 0
        ) + 1
        node_run = NodeRun(
            flow_run_id=run.id,
            flow_node_snapshot_key=target_key,
            sequence_no=sequence,
            created_from="FLOW_TRANSITION",
        )
        db.add(node_run)
        db.flush()
        attempt = NodeAttempt(
            node_run_id=node_run.id,
            attempt_no=1,
            snapshot_id=snapshot.id,
            state=AttemptState.WAITING_INPUT,
        )
        db.add(attempt)
        db.flush()
        attempt.workspace_ref = str(
            ensure_node_attempt_workspace(
                db,
                flow_run_id=run.id,
                node_attempt_id=attempt.id,
                asset_id=asset_id,
                node_run_id=node_run.id,
                attempt_no=attempt.attempt_no,
            )
        )
        for field_key, artifact_id in bindings.items():
            db.add(
                AttemptInputBinding(
                    attempt_id=attempt.id,
                    input_field_key=field_key,
                    artifact_version_id=artifact_id,
                    binding_source="PORT_MAPPING",
                )
            )
        _event(
            db,
            run.id,
            "DOWNSTREAM_NODE_AVAILABLE",
            {"source_node_key": accepted.flow_node_snapshot_key, "target_node_key": target_key},
            node_run.id,
            attempt.id,
        )


def _advance_automatic_targets(
    db: Session, run: FlowRun, accepted: NodeRun, selected_targets: list[str]
) -> None:
    """Advance only frozen graph successors after an automatic acceptance.

    This is intentionally platform-owned: the primary Agent cannot select an
    arbitrary target or write bindings.  Multiple predecessors merge into one
    durable waiting NodeRun, and the regular readiness pipeline starts it only
    when every declared input has a valid Artifact.
    """

    snapshot = _active_snapshot(db, run)
    plan: dict[str, Any] = dict(run.automation_plan_json or {})
    node_plans = cast(dict[str, Any], plan.get("node_plans") or {})
    accepted_attempt = _attempt(db, accepted.accepted_attempt_id or "")
    source_artifacts = _accepted_transition_outputs(db, accepted_attempt)
    allowed = set(_successor_keys(snapshot, accepted.flow_node_snapshot_key))
    unauthorized = sorted(set(selected_targets) - allowed)
    if unauthorized:
        raise DomainError(
            "AUTOMATIC_TRANSITION_UNAUTHORIZED",
            "automatic transition selected a node outside the frozen topology",
            409,
            {"node_keys": unauthorized},
        )
    for target_key in selected_targets:
        target_plan = _automatic_node_plan(node_plans, target_key)
        mapped = _transition_bindings(
            snapshot, accepted.flow_node_snapshot_key, target_key, source_artifacts
        )
        existing = db.scalar(
            select(NodeRun).where(
                NodeRun.flow_run_id == run.id,
                NodeRun.flow_node_snapshot_key == target_key,
            )
        )
        if existing is None:
            explicit = _automatic_plan_artifacts(db, run, target_key, target_plan)
            # A mapped source is authoritative for its frozen target port.
            explicit.update(mapped)
            target_node = _node(snapshot, target_key)
            target_preset = _automatic_attempt_preset(target_node, target_plan)
            created, created_attempt = _create_node_run(
                db,
                run,
                target_key,
                explicit,
                "AUTOMATIC_TRANSITION",
                cast(list[dict[str, Any]], target_plan.get("gates") or []),
                context_ids=_automatic_context_ids(target_preset),
                agent_preset=target_preset,
                startup_prompt=str(target_plan.get("startup_prompt") or ""),
            )
            # Keep the mapped fields auditable as platform-owned port flow;
            # explicit plan inputs retain their original creation provenance.
            for binding in _bindings(db, created_attempt.id):
                if binding.input_field_key in mapped:
                    binding.binding_source = "PORT_MAPPING"
            _event(
                db,
                run.id,
                "AUTOMATIC_DOWNSTREAM_AVAILABLE",
                {
                    "source_node_key": accepted.flow_node_snapshot_key,
                    "target_node_key": target_key,
                },
                created.id,
                created_attempt.id,
            )
            continue
        current_attempt = db.scalar(
            select(NodeAttempt)
            .where(NodeAttempt.node_run_id == existing.id)
            .order_by(NodeAttempt.attempt_no.desc())
        )
        if current_attempt is None:
            raise DomainError("RUN_STATE_INVALID", "automatic node has no Attempt", 409)
        if current_attempt.state != AttemptState.WAITING_INPUT:
            # A completed/started target cannot be retroactively re-bound by a
            # late predecessor.  The topology itself remains immutable.
            continue
        _bind_transition_artifacts(
            db,
            current_attempt,
            mapped,
            binding_source="PORT_MAPPING",
        )
        _event(
            db,
            run.id,
            "AUTOMATIC_DOWNSTREAM_INPUTS_BOUND",
            {"fields": sorted(mapped)},
            existing.id,
            current_attempt.id,
        )
        db.flush()
        _dispatch_readiness(db, current_attempt)


def accept_attempt(
    db: Session,
    attempt_id: str,
    payload: AttemptVersionWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    current = _attempt(db, attempt_id)
    current_node_run = _node_run(db, current.node_run_id)
    run = _locked_run(db, current_node_run.flow_run_id)
    if run.run_mode == "AUTOMATIC":
        raise illegal(
            "automatic attempts are accepted only by the platform scheduler",
            state=current.state,
        )
    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.action_type != "ACCEPT_ATTEMPT" or existing.attempt_id != attempt_id:
            raise conflict(
                "accept idempotency key is already used",
                attempt_id=existing.attempt_id,
            )
        if existing.payload_json.get("expected_state_version") != payload.expected_state_version:
            raise conflict(
                "accept request does not match the idempotent request",
                attempt_id=attempt_id,
            )
        return run_detail(db, run.id)
    attempt = _claim_attempt_version(
        db,
        attempt_id,
        payload.expected_state_version,
        {AttemptState.WAITING_ACCEPTANCE},
        next_state=AttemptState.ACCEPTED,
    )
    node_run = _node_run(db, attempt.node_run_id)
    _action(
        db,
        run.id,
        "ACCEPT_ATTEMPT",
        idempotency_key,
        {"expected_state_version": payload.expected_state_version},
        node_run_id=node_run.id,
        attempt_id=attempt.id,
    )
    node_run.state = NodeRunState.ACCEPTED
    node_run.accepted_attempt_id = attempt.id
    _event(db, run.id, "NODE_RUN_COMPLETED", {}, node_run.id, attempt.id)
    if node_run.created_from != "HUMAN_CHAT":
        _create_configurable_targets(db, run, node_run)
    _recompute_run(db, run)
    finish(db)
    from flowweave.modules.cases.public import advance_case_stepwise_execution

    advance_case_stepwise_execution(db, run.id)
    return run_detail(db, run.id)


def accept_gate_risk(
    db: Session,
    attempt_id: str,
    payload: GateRiskAcceptanceWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    """Accept failed END-gate risk without rewriting the Agent decision."""

    current = _attempt(db, attempt_id)
    node_run = _node_run(db, current.node_run_id)
    run = _locked_run(db, node_run.flow_run_id)
    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.action_type != "ACCEPT_GATE_RISK" or existing.attempt_id != attempt_id:
            raise conflict("gate risk acceptance idempotency key is already used")
        if (
            existing.payload_json.get("expected_state_version") != payload.expected_state_version
            or existing.payload_json.get("reason") != payload.reason
        ):
            raise conflict("gate risk acceptance request does not match the idempotent request")
        return run_detail(db, run.id)
    if current.state != AttemptState.END_BLOCKED or current.error_code is not None:
        raise illegal(
            "only an END gate decision can be accepted as human risk",
            state=current.state,
            error_code=current.error_code,
        )
    failed = db.scalar(
        select(GateEvaluation)
        .where(
            GateEvaluation.attempt_id == attempt_id,
            GateEvaluation.stage == "END",
            GateEvaluation.decision == "FAIL",
        )
        .order_by(
            GateEvaluation.created_at.desc(),
            GateEvaluation.evaluation_attempt.desc(),
            GateEvaluation.id.desc(),
        )
        .limit(1)
    )
    if failed is None:
        raise illegal("attempt has no failed END gate evaluation", state=current.state)

    next_state = (
        AttemptState.WAITING_ACCEPTANCE if run.run_mode == "AUTOMATIC" else AttemptState.ACCEPTED
    )
    attempt = _claim_attempt_version(
        db,
        attempt_id,
        payload.expected_state_version,
        {AttemptState.END_BLOCKED},
        next_state=next_state,
    )
    failed_ids = [failed.id]
    _action(
        db,
        run.id,
        "ACCEPT_GATE_RISK",
        idempotency_key,
        {
            "expected_state_version": payload.expected_state_version,
            "reason": payload.reason,
            "gate_evaluation_ids": failed_ids,
        },
        node_run.id,
        attempt.id,
    )
    _event(
        db,
        run.id,
        "GATE_RISK_ACCEPTED",
        {"reason": payload.reason, "gate_evaluation_ids": failed_ids},
        node_run.id,
        attempt.id,
    )
    if run.run_mode == "AUTOMATIC":
        run.state = FlowRunState.ACTIVE
        _dispatch_automatic_advance(db, attempt)
    else:
        node_run.state = NodeRunState.ACCEPTED
        node_run.accepted_attempt_id = attempt.id
        _event(
            db,
            run.id,
            "NODE_RUN_COMPLETED",
            {"gate_risk_accepted": True},
            node_run.id,
            attempt.id,
        )
        if node_run.created_from != "HUMAN_CHAT":
            _create_configurable_targets(db, run, node_run)
        _recompute_run(db, run)
    finish(db)
    return run_detail(db, run.id)


def _gate_remediation_prompt(
    db: Session, attempt: NodeAttempt, node_run: NodeRun
) -> tuple[str, list[str]]:
    """Render a bounded, evidence-preserving repair instruction for the main Agent."""

    latest_failed_round = db.scalar(
        select(func.max(GateEvaluation.evaluation_attempt)).where(
            GateEvaluation.attempt_id == attempt.id,
            GateEvaluation.stage == "END",
            GateEvaluation.decision == "FAIL",
        )
    )
    failed = list(
        db.scalars(
            select(GateEvaluation)
            .where(
                GateEvaluation.attempt_id == attempt.id,
                GateEvaluation.stage == "END",
                GateEvaluation.decision == "FAIL",
                GateEvaluation.evaluation_attempt == latest_failed_round,
            )
            .order_by(GateEvaluation.policy_position, GateEvaluation.evaluation_attempt)
        )
    )
    if not failed:
        raise illegal("attempt has no failed END gate evaluation", state=attempt.state)
    node = _node(_snapshot(db, attempt.snapshot_id), node_run.flow_node_snapshot_key)
    fields: list[str] = []
    for item in cast(list[dict[str, Any]], node.get("asset", {}).get("outputs", [])):
        field_key = str(item.get("field_key") or "")
        if field_key:
            display_name = str(item.get("display_name") or field_key)
            fields.append(f"- {display_name}（{str(item.get('data_type') or '')}）")
    sections: list[str] = []
    evaluation_ids: list[str] = []

    def output_issue(value: object) -> str:
        text = " ".join(str(value).split()).strip()
        for source, replacement in (
            ("FlowWeave", ""),
            ("平台", ""),
            ("门禁", "输出要求"),
            ("Gate", ""),
        ):
            text = text.replace(source, replacement)
        return " ".join(text.split()).strip(" ：:;；")

    for evaluation in failed:
        evaluation_ids.append(evaluation.id)
        result = cast(dict[str, Any], evaluation.result_json or {})
        reasons = result.get("reasons")
        reason_lines = (
            [output_issue(value) for value in cast(list[object], reasons) if output_issue(value)]
            if isinstance(reasons, list)
            else []
        )
        summary = output_issue(result.get("summary") or "")
        if reason_lines:
            sections.extend(f"- {reason}" for reason in reason_lines[:20])
        elif summary:
            sections.append(f"- {summary}")
    if not sections:
        sections.append("- 请核对并补齐本轮需要提交的全部输出。")
    prompt = "\n".join(
        [
            "请修订当前交付物并重新提交完整输出。",
            "待修订项：",
            *sections,
            "本轮需要提交的输出：",
            *(fields or ["- 请按节点冻结输出合同提交全部输出。"]),
        ]
    )
    if isinstance(getattr(node_run, "flow_run_id", None), str):
        audit = _gate_context(db, attempt, node_run, node, "START").get("upstream_gate_audit")
        if isinstance(audit, dict):
            prompt = _startup_prompt_with_upstream_gate_audit(prompt, audit) or prompt
    return prompt[:16_000], evaluation_ids


def _automatic_gate_remediation_round(db: Session, attempt: NodeAttempt) -> int:
    """Count failed END-gate rounds, never individual policies.

    A gate stage may execute several policies.  They share one
    ``evaluation_attempt`` number, so this remains a three-repair bound even
    when a node has multiple end gates.
    """

    return int(
        db.scalar(
            select(func.max(GateEvaluation.evaluation_attempt)).where(
                GateEvaluation.attempt_id == attempt.id,
                GateEvaluation.stage == "END",
                GateEvaluation.decision == "FAIL",
            )
        )
        or 0
    )


def _remediate_gate_failure(
    db: Session,
    current: NodeAttempt,
    node_run: NodeRun,
    run: FlowRun,
    *,
    expected_state_version: int,
    idempotency_key: str,
    automatic: bool,
) -> tuple[NodeAttempt, str]:
    """Native-fork the failed execution Conversation and send one gate report.

    The Attempt is the FlowWeave projection of a logical node execution; its
    Conversation can legitimately move to a new OpenHands branch.  Keeping
    the Attempt (and its gate history) is what lets the worker count repair
    rounds without inventing a new execution or copying a workspace.
    """

    if current.state != AttemptState.END_BLOCKED or current.error_code is not None:
        raise illegal(
            "only a failed END gate can be remediated through a conversation fork",
            state=current.state,
            error_code=current.error_code,
        )
    if current.state_version != expected_state_version:
        raise conflict(
            "attempt was modified",
            expected=expected_state_version,
            actual=current.state_version,
        )
    if not current.conversation_id:
        raise illegal("failed attempt has no primary execution conversation")
    source_binding = agent_sessions.flow_node_locator.conversation_binding(
        db,
        flow_run_id=run.id,
        openhands_conversation_id=current.conversation_id,
    )
    source_handle = _active_attempt_runtime_handle(db, current)
    runtime = get_runtime()
    if not runtime.can_accept_input(source_handle):
        raise DomainError("AGENT_CONVERSATION_BUSY", "主执行会话仍在运行，暂不能创建返工分支", 409)
    source_identity = runtime.reload_conversation(source_handle)
    if not source_identity.event_id:
        raise DomainError("RUNTIME_EVENT_IDENTITY_INVALID", "主执行会话缺少可分叉的完成边界", 409)
    instruction, failed_ids = _gate_remediation_prompt(db, current, node_run)
    previous_candidate = _current_candidate_output_set(db, current)
    if previous_candidate is not None:
        previous_candidate.status = "SUPERSEDED"
        previous_candidate.superseded_at = now()
        current.current_candidate_output_set_id = None
    forked = agent_sessions.flow_node_conversations.fork_node_conversation(
        db,
        flow_run_id=run.id,
        attempt_id=current.id,
        binding_id=source_binding.id,
        event_id=source_identity.event_id,
        title=f"输出修订 · 第 {_automatic_gate_remediation_round(db, current)} 轮",
        idempotency_key=idempotency_key,
    )
    target_binding_id = str(forked["id"])
    # The shared Workbench DTO deliberately omits the physical OpenHands
    # locator. Resolve the fork in its server-side scope instead of depending
    # on a removed browser-facing field.
    target_binding = agent_sessions.flow_node_conversations.node_conversation_binding(
        db,
        flow_run_id=run.id,
        attempt_id=current.id,
        binding_id=target_binding_id,
    )
    target_conversation_id = target_binding.openhands_conversation_id
    current.conversation_id = target_conversation_id
    agent_sessions.flow_node_conversations.send_node_message(
        db,
        flow_run_id=run.id,
        attempt_id=current.id,
        binding_id=target_binding_id,
        content=instruction,
    )
    _event(
        db,
        run.id,
        "GATE_REMEDIATION_FORKED",
        {
            "automatic": automatic,
            "source_attempt_id": current.id,
            "source_conversation_id": source_binding.openhands_conversation_id,
            "target_conversation_id": target_conversation_id,
            "fork_event_id": source_identity.event_id,
            "failed_gate_evaluation_ids": failed_ids,
            "failed_gate_round": _automatic_gate_remediation_round(db, current),
        },
        node_run.id,
        current.id,
    )
    return current, target_binding_id


def remediate_gate_failure(
    db: Session,
    attempt_id: str,
    payload: GateRemediationWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    """Manually request the same native-Fork repair available to auto-run."""

    current = _attempt(db, attempt_id)
    node_run = _node_run(db, current.node_run_id)
    run = _locked_run(db, node_run.flow_run_id)
    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.action_type != "FORK_GATE_REMEDIATION" or existing.attempt_id != attempt_id:
            raise conflict("gate remediation idempotency key is already used")
        binding_id = str(existing.payload_json.get("binding_id") or "")
        if not binding_id:
            # Actions created before the command-result contract did not save
            # the safe FlowWeave binding identity. Reconstruct it from the
            # Attempt's current native locator so an in-flight HTTP retry can
            # still recover the already-created conversation.
            if not current.conversation_id:
                raise conflict("gate remediation result is missing its conversation binding")
            binding_id = str(
                agent_sessions.flow_node_locator.conversation_binding(
                    db,
                    flow_run_id=run.id,
                    openhands_conversation_id=current.conversation_id,
                ).id
            )
        return {"attempt": attempt_detail(db, attempt_id), "binding_id": binding_id}
    current, binding_id = _remediate_gate_failure(
        db,
        current,
        node_run,
        run,
        expected_state_version=payload.expected_state_version,
        idempotency_key=idempotency_key,
        automatic=False,
    )
    _action(
        db,
        run.id,
        "FORK_GATE_REMEDIATION",
        idempotency_key,
        {
            "expected_state_version": payload.expected_state_version,
            "attempt_id": current.id,
            "binding_id": binding_id,
        },
        node_run.id,
        current.id,
    )
    finish(db)
    return {"attempt": attempt_detail(db, current.id), "binding_id": binding_id}


def gate_evaluation_events(
    db: Session,
    attempt_id: str,
    evaluation_id: str,
    cursor: str | None = None,
    history_cursor: str | None = None,
) -> dict[str, Any]:
    """Read an immutable Gate Agent conversation through its evaluation."""

    attempt = _attempt(db, attempt_id)
    evaluation = db.get(GateEvaluation, evaluation_id)
    if evaluation is None or evaluation.attempt_id != attempt.id:
        raise not_found("gate_evaluation", evaluation_id)
    binding_id = evaluation.result_json.get("_gate_conversation_binding_id")
    if not isinstance(binding_id, str) or not binding_id:
        raise not_found("gate_evaluation_conversation", evaluation_id)
    node_run = _node_run(db, attempt.node_run_id)
    return agent_sessions.flow_node_conversations.read_gate_sidecar_events(
        db,
        flow_run_id=node_run.flow_run_id,
        attempt_id=attempt.id,
        binding_id=binding_id,
        cursor=cursor,
        history_cursor=history_cursor,
    )


def reject_attempt(
    db: Session, attempt_id: str, payload: RejectWrite, idempotency_key: str
) -> dict[str, Any]:
    attempt = _claim_attempt_version(
        db,
        attempt_id,
        payload.expected_state_version,
        {AttemptState.WAITING_ACCEPTANCE, AttemptState.END_BLOCKED},
        next_state=AttemptState.REJECTED,
    )
    node_run = _node_run(db, attempt.node_run_id)
    run = _run(db, node_run.flow_run_id)
    rejection = _action(
        db,
        run.id,
        "REJECT_ATTEMPT",
        idempotency_key,
        {"reason": payload.reason},
        node_run.id,
        attempt.id,
    )
    next_no = (
        db.scalar(
            select(func.max(NodeAttempt.attempt_no)).where(NodeAttempt.node_run_id == node_run.id)
        )
        or 0
    ) + 1
    if not run.active_snapshot_id:
        raise DomainError("SNAPSHOT_INVALID", "active snapshot is missing", 409)
    next_node = _node(_snapshot(db, run.active_snapshot_id), node_run.flow_node_snapshot_key)
    next_asset = cast(dict[str, Any], next_node.get("asset") or {})
    next_asset_id = str(next_asset.get("id") or "")
    if not next_asset_id:
        raise DomainError("SNAPSHOT_INVALID", "node asset id is missing", 409)
    next_attempt = NodeAttempt(
        node_run_id=node_run.id,
        attempt_no=next_no,
        snapshot_id=run.active_snapshot_id,
        context_ids_json=attempt.context_ids_json,
        agent_preset_json=attempt.agent_preset_json,
    )
    db.add(next_attempt)
    db.flush()
    next_attempt.workspace_ref = str(
        ensure_node_attempt_workspace(
            db,
            flow_run_id=run.id,
            node_attempt_id=next_attempt.id,
            asset_id=next_asset_id,
            node_run_id=node_run.id,
            attempt_no=next_attempt.attempt_no,
        )
    )
    if payload.copy_input_bindings:
        for binding in _bindings(db, attempt.id):
            db.add(
                AttemptInputBinding(
                    attempt_id=next_attempt.id,
                    input_field_key=binding.input_field_key,
                    artifact_version_id=binding.artifact_version_id,
                    binding_source="COPIED_FROM_REJECTED",
                )
            )
    db.flush()
    _event(
        db,
        run.id,
        "ATTEMPT_CREATED",
        {"attempt_no": next_no, "reason": payload.reason},
        node_run.id,
        next_attempt.id,
    )
    _event(
        db,
        run.id,
        "ATTEMPT_REJECTED",
        {"action_id": rejection.id, "replacement_attempt_id": next_attempt.id},
        node_run.id,
        attempt.id,
    )
    _dispatch_readiness(db, next_attempt)
    finish(db)
    return attempt_detail(db, next_attempt.id)


def _stepwise_gate_failure_event(db: Session, attempt: NodeAttempt) -> RunEvent | None:
    """Return the latest delivery failure when it came from the END gate task."""

    event = db.scalar(
        select(RunEvent)
        .where(RunEvent.attempt_id == attempt.id, RunEvent.event_type == "RUNTIME_DELIVERY_FAILED")
        .order_by(RunEvent.cursor.desc())
        .limit(1)
    )
    payload = event.payload_json if event is not None else {}
    return (
        event
        if isinstance(payload, dict) and payload.get("task_type") == "RUN_GATE_POLICY"
        else None
    )


def retry_gates(db: Session, attempt_id: str, payload: AttemptVersionWrite) -> dict[str, Any]:
    current = _attempt(db, attempt_id)
    if current.error_code == "AUTOMATIC_RUNTIME_DELIVERY_FAILED":
        # START_BLOCKED with this error code is exclusively projected when a
        # START_RUNTIME delivery exhausts.  Re-queuing that same Attempt is
        # idempotent and rematerializes only its frozen bindings.  Historic
        # error text is not a durable contract: task workers may truncate or
        # normalize their nested provider failure, so do not make recovery
        # depend on matching a particular old diagnostic string.
        runtime_start_compatibility_failure = current.state == AttemptState.START_BLOCKED
        if runtime_start_compatibility_failure:
            node_run = _node_run(db, current.node_run_id)
            run = _run(db, node_run.flow_run_id)
            if run.run_mode != "AUTOMATIC":
                raise illegal("runtime start recovery requires an automatic attempt")
            attempt = _claim_attempt_version(
                db,
                attempt_id,
                payload.expected_state_version,
                {AttemptState.START_BLOCKED},
                next_state=AttemptState.EXECUTING,
                runtime_phase="STARTING",
            )
            attempt.error_code = None
            attempt.error_detail = None
            task = enqueue(
                db,
                task_type="START_RUNTIME",
                aggregate_type="ATTEMPT",
                aggregate_id=attempt.id,
                idempotency_key=(
                    f"retry-runtime-start-compatibility:{attempt.id}:v{attempt.state_version}"
                ),
            )
            task.max_attempts = max(task.max_attempts, 10)
            _action(
                db,
                run.id,
                "RETRY_RUNTIME_START_COMPATIBILITY",
                f"retry-runtime-start-compatibility:{attempt.id}:v{attempt.state_version}",
                node_run_id=node_run.id,
                attempt_id=attempt.id,
            )
            _event(
                db,
                run.id,
                "RUNTIME_START_COMPATIBILITY_RETRY_SCHEDULED",
                {},
                node_run.id,
                attempt.id,
            )
            _recompute_run(db, run)
            finish(db)
            return attempt_detail(db, attempt.id)
        if current.state != AttemptState.END_BLOCKED or not (current.error_detail or "").startswith(
            "RUNTIME_OUTPUT_MISSING:"
        ):
            raise illegal(
                "attempt runtime delivery failure is not safely recoverable",
                state=current.state,
                error_code=current.error_code,
            )
        attempt = _claim_attempt_version(
            db,
            attempt_id,
            payload.expected_state_version,
            {AttemptState.END_BLOCKED},
            next_state=AttemptState.EXECUTING,
            runtime_phase="RUNNING",
        )
        attempt.error_code = None
        attempt.error_detail = None
        task = enqueue(
            db,
            task_type="POLL_RUNTIME",
            aggregate_type="ATTEMPT",
            aggregate_id=attempt.id,
            idempotency_key=f"retry-runtime-output:{attempt.id}:v{attempt.state_version}",
            payload={"poll_no": 0},
        )
        task.max_attempts = max(task.max_attempts, 10)
        finish(db)
        return attempt_detail(db, attempt.id)
    # A stepwise gate task that exhausted its delivery retries is projected as
    # RUNTIME_DELIVERY_FAILED. Gates are deterministic and idempotent, so the
    # blocked stage can be run again once the transient cause is gone.
    stepwise_gate_delivery_failure = (
        current.error_code == "RUNTIME_DELIVERY_FAILED"
        and current.state == AttemptState.END_BLOCKED
        and _stepwise_gate_failure_event(db, current) is not None
    )
    retryable_error_codes = {
        None,
        "GATE_CONFIG_INVALID",
        "AUTOMATIC_GATE_EXECUTION_FAILED",
        "AUTOMATIC_GATE_DELIVERY_FAILED",
        "AUTOMATIC_START_DELIVERY_FAILED",
        "AUTOMATIC_TRANSITION_DELIVERY_FAILED",
        "AUTOMATIC_TRANSITION_INVALID",
    }
    if current.error_code not in retryable_error_codes and not stepwise_gate_delivery_failure:
        raise illegal(
            "attempt failure cannot be recovered by rerunning gates",
            state=current.state,
            error_code=current.error_code,
        )
    if current.state == AttemptState.START_BLOCKED:
        next_state, stage = AttemptState.START_GATES, "START"
    elif current.state == AttemptState.END_BLOCKED:
        next_state, stage = AttemptState.END_GATES, "END"
    else:
        raise illegal("attempt has no blocked gate stage", state=current.state)
    attempt = _claim_attempt_version(
        db,
        attempt_id,
        payload.expected_state_version,
        {current.state},
        next_state=next_state,
    )
    if stepwise_gate_delivery_failure:
        attempt.error_code = None
        attempt.error_detail = None
        attempt.runtime_phase = "COMPLETED"
        node_run = _node_run(db, attempt.node_run_id)
        _event(
            db,
            node_run.flow_run_id,
            "GATE_DELIVERY_RETRY_SCHEDULED",
            {"stage": stage},
            node_run.id,
            attempt.id,
        )
    _dispatch_gates(db, attempt, stage)
    finish(db)
    return attempt_detail(db, attempt.id)


def retry_gate_with_provider(
    db: Session, attempt_id: str, payload: GateRetryWithProviderWrite
) -> dict[str, Any]:
    """Retry a Gate ERROR with the current Attempt's editable policy copy.

    The policy belongs to this Attempt, having been copied from the node preset
    at creation. Existing GateEvaluation rows retain their copied config and
    model preset, so this cannot rewrite history or later node copies.
    """

    current = _attempt(db, attempt_id)
    evaluation = db.get(GateEvaluation, payload.evaluation_id)
    if evaluation is None or evaluation.attempt_id != current.id:
        raise not_found("gate_evaluation", payload.evaluation_id)
    if evaluation.decision != "ERROR":
        raise illegal("only a gate execution error can be retried", decision=evaluation.decision)
    expected_stage = (
        "START"
        if current.state == AttemptState.START_BLOCKED
        else "END"
        if current.state == AttemptState.END_BLOCKED
        else None
    )
    if expected_stage is None or evaluation.stage != expected_stage:
        raise illegal("gate evaluation is not in the current blocked stage", state=current.state)
    policies = copy.deepcopy(current.gate_policies_json or [])
    target = next(
        (
            item
            for item in policies
            if isinstance(item, dict)
            and item.get("id") == evaluation.policy_snapshot_key
            and item.get("stage") == evaluation.stage
        ),
        None,
    )
    if target is None:
        raise illegal("platform-owned or historical gate cannot be edited and retried")
    config = dict(target.get("config") or {})
    if config.get("system_owned") is True:
        raise illegal("platform-owned gate cannot be edited and retried")
    resolved = agent_sessions.resolve_session_config(
        db,
        model_provider_id=payload.agent_preset.model_provider_id,
        model_name=payload.agent_preset.model_name,
        reasoning_effort=payload.agent_preset.reasoning_effort,
        capability_version_ids=(),
    )
    previous = dict(target.get("agent_preset") or {})
    previous_prompt = str(config.get("prompt") or "")
    previous_code = str(config.get("code") or "")
    config["prompt"] = payload.prompt.strip()
    if payload.code and payload.code.strip():
        config["code"] = payload.code
    else:
        config.pop("code", None)
    # Imported filenames identify source content.  They cannot describe newly
    # typed Attempt-only text, so avoid retaining misleading provenance.
    config.pop("source_filename", None)
    config.pop("script_filename", None)
    target["config"] = config
    target["agent_preset"] = {
        "model_provider_id": resolved.model_provider_id,
        "model_name": resolved.model_name,
        "reasoning_effort": resolved.reasoning_effort,
    }
    current.gate_policies_json = policies
    node_run = _node_run(db, current.node_run_id)
    _event(
        db,
        _run(db, node_run.flow_run_id).id,
        "GATE_RETRY_CONFIGURED",
        {
            "evaluation_id": evaluation.id,
            "stage": evaluation.stage,
            "policy_snapshot_key": evaluation.policy_snapshot_key,
            "previous_model_provider_id": previous.get("model_provider_id"),
            "previous_model_name": previous.get("model_name"),
            "model_provider_id": resolved.model_provider_id,
            "model_name": resolved.model_name,
            "reasoning_effort": resolved.reasoning_effort,
            "prompt_changed": previous_prompt != config["prompt"],
            "script_changed": previous_code != str(config.get("code") or ""),
        },
        node_run.id,
        current.id,
    )
    return retry_gates(db, attempt_id, payload)


def sync_snapshot(
    db: Session, run_id: str, payload: SyncSnapshotWrite, idempotency_key: str
) -> dict[str, Any]:
    run = _run(db, run_id)
    if run.run_mode == "AUTOMATIC":
        raise illegal(
            "automatic runs keep their creation snapshot and cannot use manual snapshot sync",
            state=run.state,
        )
    current = _active_snapshot(db, run)
    if (
        payload.expected_active_version is not None
        and current.version != payload.expected_active_version
    ):
        raise conflict(
            "active snapshot changed",
            expected=payload.expected_active_version,
            actual=current.version,
        )
    if not run.environment_version_id:
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED",
            "This historical FlowRun has no Environment Version and cannot create snapshots",
            409,
            {"flow_run_id": run.id},
        )
    environment = lock_referenceable_version(db, run.environment_version_id)
    if environment is None:
        raise DomainError(
            "RUN_ENVIRONMENT_VERSION_INVALID",
            "The FlowRun Environment Version is unavailable",
            409,
            {"environment_version_id": run.environment_version_id},
        )
    server_identity = runtime_server_identity(
        environment.manifest_json,
        environment_version_id=environment.id,
        runtime_protocol_profile=environment.runtime_protocol_profile,
    )
    definition = _snapshot_definition(
        db,
        run.flow_definition_id,
        environment_version_id=run.environment_version_id,
    )
    if _hash(definition) == current.definition_hash:
        return run_detail(db, run.id)
    action = _action(db, run.id, "SYNC_SNAPSHOT", idempotency_key)
    runtime_manifest = _compile_runtime_manifest(
        definition,
        server_identity=server_identity,
        protocol_profile=environment.runtime_protocol_profile,
    )
    snapshot = RunSnapshot(
        flow_run_id=run.id,
        version=current.version + 1,
        schema_version=2,
        definition_json=definition,
        definition_hash=_hash(definition),
        runtime_manifest_json=runtime_manifest,
        runtime_manifest_hash=_runtime_manifest_hash(runtime_manifest),
        environment_version_id=run.environment_version_id,
        created_by_action_id=action.id,
    )
    db.add(snapshot)
    db.flush()
    # Nested stepwise records keep their own snapshots but share the parent's
    # physical Runtime allocation and Session.
    runtime_owner_id = sandboxes.runtime_owner_flow_run_id(db, run.id)
    sandboxes.allocate_flow_run_runtime(db, runtime_owner_id)
    runtime_allocation = sandboxes.runtime_allocation_for_flow_run(
        db, runtime_owner_id, manifest_digest=snapshot.runtime_manifest_hash
    )
    sandboxes.ensure_flow_run_runtime_session(
        db,
        flow_run_id=runtime_owner_id,
        environment_version_id=environment.id,
        runtime_image_digest=environment.image_digest,
        workspace_allocation=runtime_allocation,
        protocol_profile=environment.runtime_protocol_profile,
    )
    hold_snapshot_memory_references(
        db,
        snapshot_id=snapshot.id,
        runtime_manifest=runtime_manifest,
    )
    run.active_snapshot_id = snapshot.id
    run.row_version += 1
    _event(db, run.id, "SNAPSHOT_SYNCED", {"version": snapshot.version})
    finish(db)
    return run_detail(db, run.id)


def complete_run(db: Session, run_id: str, idempotency_key: str) -> dict[str, Any]:
    run = _run(db, run_id)
    if run.run_mode == "AUTOMATIC":
        raise illegal(
            "automatic runs can only be completed by the platform scheduler",
            state=run.state,
        )
    attempts = list(
        db.scalars(
            select(NodeAttempt)
            .join(NodeRun, NodeRun.id == NodeAttempt.node_run_id)
            .where(NodeRun.flow_run_id == run.id)
        )
    )
    if any(x.state == AttemptState.EXECUTING for x in attempts):
        raise illegal("cannot complete while attempt is executing")
    _action(db, run.id, "COMPLETE_FLOW_RUN", idempotency_key)
    for node_run in db.scalars(select(NodeRun).where(NodeRun.flow_run_id == run.id)):
        if node_run.state == NodeRunState.ACTIVE:
            node_run.state = NodeRunState.CANCELLED
    for attempt in attempts:
        if attempt.state not in {
            AttemptState.ACCEPTED,
            AttemptState.REJECTED,
            AttemptState.CANCELLED,
        }:
            attempt.state = AttemptState.CANCELLED
    run.state = FlowRunState.COMPLETED
    run.completion_mode = "HUMAN"
    run.finished_at = now()
    _event(db, run.id, "FLOW_RUN_COMPLETED", {"mode": "HUMAN"})
    _enqueue_terminal_runtime_stop(db, run.id)
    finish(db)
    return run_detail(db, run.id)


def cancel_run(db: Session, run_id: str, idempotency_key: str) -> dict[str, Any]:
    run = _run(db, run_id)
    if run.state in {FlowRunState.COMPLETED, FlowRunState.CANCELLED}:
        return run_detail(db, run.id)
    _action(db, run.id, "CANCEL_FLOW_RUN", idempotency_key)
    run.state = FlowRunState.CANCELLED
    run.finished_at = now()
    node_runs = list(db.scalars(select(NodeRun).where(NodeRun.flow_run_id == run.id)))
    attempts = (
        list(
            db.scalars(
                select(NodeAttempt).where(
                    NodeAttempt.node_run_id.in_([item.id for item in node_runs])
                )
            )
        )
        if node_runs
        else []
    )
    for node_run in node_runs:
        if node_run.state == NodeRunState.ACTIVE:
            node_run.state = NodeRunState.CANCELLED
    for attempt in attempts:
        if attempt.state in {
            AttemptState.ACCEPTED,
            AttemptState.REJECTED,
            AttemptState.CANCELLED,
        }:
            continue
        attempt.state = AttemptState.CANCELLED
        attempt.state_version += 1
        if _runtime_cancel_targets(db, attempt):
            attempt.runtime_phase = "CANCELLING"
            sandbox_ids = _managed_runtime_sandbox_ids(db, attempt)
            enqueue(
                db,
                task_type="CANCEL_RUNTIME",
                aggregate_type="ATTEMPT",
                aggregate_id=attempt.id,
                idempotency_key=f"cancel-runtime:{attempt.id}:{attempt.conversation_id}",
                payload={"sandbox_ids": sorted(sandbox_ids)},
            ).max_attempts = 20
        else:
            attempt.runtime_phase = "CANCELLED"
    _event(db, run.id, "FLOW_RUN_CANCELLED")
    _finalize_schedule_occurrence(db, run)
    _enqueue_terminal_runtime_stop(db, run.id)
    finish(db)
    return run_detail(db, run.id)


def _assert_run_not_schedule_template(db: Session, run_id: str) -> None:
    from flowweave.modules.cases.public import assert_no_case_artifact_references

    assert_no_case_artifact_references(db, run_id)
    template_schedule_ids = list(
        db.scalars(select(FlowRunSchedule.id).where(FlowRunSchedule.source_flow_run_id == run_id))
    )
    if template_schedule_ids:
        raise DomainError(
            "FLOW_RUN_SCHEDULE_TEMPLATE_IN_USE",
            "Delete schedules that use this FlowRun as their execution master first",
            409,
            {"schedule_ids": template_schedule_ids},
        )


def delete_nested_automatic_run_record(db: Session, parent_run_id: str, run_id: str) -> None:
    """Accept durable deletion of one continuous record, cancelling it if active."""

    parent = _locked_run(db, parent_run_id)
    run = db.scalar(select(FlowRun).where(FlowRun.id == run_id).with_for_update())
    if run is None or run.parent_flow_run_id != parent.id or run.run_mode != "AUTOMATIC":
        raise not_found("flow_run", run_id)
    _assert_run_not_schedule_template(db, run.id)
    node_runs = list(
        db.scalars(
            select(NodeRun)
            .where(NodeRun.flow_run_id == run.id)
            .order_by(NodeRun.sequence_no)
            .with_for_update()
        )
    )
    attempts = (
        list(
            db.scalars(
                select(NodeAttempt)
                .where(NodeAttempt.node_run_id.in_([item.id for item in node_runs]))
                .order_by(NodeAttempt.created_at, NodeAttempt.id)
                .with_for_update()
            )
        )
        if node_runs
        else []
    )
    attempts_by_node: dict[str, list[NodeAttempt]] = {}
    for attempt in attempts:
        attempts_by_node.setdefault(attempt.node_run_id, []).append(attempt)
    for node_run in node_runs:
        for attempt in attempts_by_node.get(node_run.id, []):
            _cancel_attempt_for_record_delete(db, run, node_run, attempt)
        if node_run.state == NodeRunState.ACTIVE:
            node_run.state = NodeRunState.CANCELLED
    run.state = FlowRunState.CANCELLED
    run.finished_at = now()
    run.row_version += 1
    _event(db, run.id, "AUTOMATIC_RUN_DELETE_REQUESTED", {})
    _enqueue_record_delete(
        db,
        task_type="DELETE_AUTOMATIC_RUN_RECORD",
        aggregate_type="FLOW_RUN",
        aggregate_id=run.id,
        payload={"parent_flow_run_id": parent.id},
    )
    finish(db)


def process_delete_flow_run_schedule(db: Session, schedule_id: str, *, commit: bool = True) -> None:
    schedule = db.scalar(
        select(FlowRunSchedule).where(FlowRunSchedule.id == schedule_id).with_for_update()
    )
    if schedule is None:
        _finish_transaction(db, commit)
        return
    remaining_runs = db.scalar(
        select(func.count(FlowRun.id)).where(FlowRun.schedule_id == schedule.id)
    )
    if remaining_runs:
        raise RuntimeError("schedule record cleanup is not confirmed")
    occurrence_ids = select(FlowRunScheduleOccurrence.id).where(
        FlowRunScheduleOccurrence.schedule_id == schedule.id
    )
    db.execute(
        delete(BackgroundTask).where(
            BackgroundTask.aggregate_type == "FLOW_RUN_SCHEDULE_OCCURRENCE",
            BackgroundTask.aggregate_id.in_(occurrence_ids),
        )
    )
    db.execute(
        delete(FlowRunScheduleOccurrence).where(
            FlowRunScheduleOccurrence.schedule_id == schedule.id
        )
    )
    db.delete(schedule)
    _finish_transaction(db, commit)


def process_delete_automatic_run_record(
    db: Session, run_id: str, parent_flow_run_id: str, *, commit: bool = True
) -> None:
    run = db.scalar(select(FlowRun).where(FlowRun.id == run_id).with_for_update())
    if run is None:
        _finish_transaction(db, commit)
        return
    if run.parent_flow_run_id != parent_flow_run_id or run.run_mode != "AUTOMATIC":
        raise DomainError("AUTOMATIC_RUN_DELETE_SCOPE_INVALID", "Record delete scope changed", 409)
    node_run_ids = list(db.scalars(select(NodeRun.id).where(NodeRun.flow_run_id == run.id)))
    attempts = (
        list(db.scalars(select(NodeAttempt).where(NodeAttempt.node_run_id.in_(node_run_ids))))
        if node_run_ids
        else []
    )
    if any(
        attempt.state
        not in {
            AttemptState.ACCEPTED,
            AttemptState.REJECTED,
            AttemptState.CANCELLED,
        }
        or attempt.runtime_phase in {"CANCELLING", "CANCEL_FAILED"}
        for attempt in attempts
    ):
        raise RuntimeError("record Runtime cancellation is not confirmed")
    _delete_run_records(db, run.id, allow_schedule_record=True)
    _finish_transaction(db, commit)


def _delete_run_records(db: Session, run_id: str, *, allow_schedule_record: bool = False) -> None:
    """Permanently remove a run and all durable execution data it owns.

    The Runtime Provider owns physical cleanup. The application explicitly
    removes Conversation bindings and their children before the FlowRun row.
    """

    run = _run(db, run_id)
    if run.schedule_id and not allow_schedule_record:
        raise DomainError(
            "SCHEDULE_RUN_DELETE_REQUIRES_SCHEDULE",
            "Delete scheduled runs through their schedule so all records are removed together",
            409,
            {"schedule_id": run.schedule_id},
        )
    _assert_run_not_schedule_template(db, run.id)
    child_run_ids = list(
        db.scalars(
            select(FlowRun.id)
            .where(FlowRun.parent_flow_run_id == run.id)
            .order_by(FlowRun.started_at, FlowRun.id)
        )
    )
    for child_run_id in child_run_ids:
        _delete_run_records(db, child_run_id)
    node_run_ids = list(db.scalars(select(NodeRun.id).where(NodeRun.flow_run_id == run.id)))
    attempt_ids = (
        list(db.scalars(select(NodeAttempt.id).where(NodeAttempt.node_run_id.in_(node_run_ids))))
        if node_run_ids
        else []
    )
    attempts = (
        list(db.scalars(select(NodeAttempt).where(NodeAttempt.id.in_(attempt_ids))))
        if attempt_ids
        else []
    )
    from flowweave.modules.agent_sessions.application.child_relations import (
        ordinary_conversation_clause,
    )

    conversations = list(
        db.scalars(
            select(AgentConversationBinding).where(
                AgentConversationBinding.host_kind == "FLOW_NODE",
                AgentConversationBinding.flow_run_id == run.id,
                ordinary_conversation_clause(),
            )
        )
    )
    conversation_ids = [item.id for item in conversations]
    work_directory_ids = list(
        db.scalars(select(AgentWorkDirectory.id).where(AgentWorkDirectory.flow_run_id == run.id))
    )
    work_directory_version_ids = (
        list(
            db.scalars(
                select(AgentWorkDirectoryVersion.id).where(
                    AgentWorkDirectoryVersion.work_directory_id.in_(work_directory_ids)
                )
            )
        )
        if work_directory_ids
        else []
    )
    artifacts = list(
        db.scalars(select(ArtifactVersion).where(ArtifactVersion.flow_run_id == run.id))
    )
    storage_keys = [item.storage_key for item in artifacts if item.storage_key]
    workspace_paths = _record_workspace_paths_for_deletion(attempts)
    for binding in conversations:
        agent_sessions.flow_node_conversations.delete_flow_node_conversation_for_record_cleanup(
            db,
            flow_run_id=run.id,
            binding_id=binding.id,
            expected_node_run_id=binding.node_run_id,
            allow_inactive_runtime=True,
        )
    # Nested records borrow their parent's physical Runtime and network. Only
    # the owner may remove those resources; deleting a child must not contact
    # the Runtime Provider for a network it never created.
    if sandboxes.runtime_owner_flow_run_id(db, run.id) == run.id:
        sandboxes.delete_flow_run_runtimes_now(db, run.id)
    task_aggregate_ids = [*attempt_ids, *conversation_ids]
    if task_aggregate_ids:
        db.execute(
            delete(BackgroundTask).where(BackgroundTask.aggregate_id.in_(task_aggregate_ids))
        )
    if conversation_ids:
        db.execute(
            delete(RuntimeConfirmationApproval).where(
                RuntimeConfirmationApproval.flow_run_conversation_binding_id.in_(conversation_ids)
            )
        )
        db.execute(
            delete(AgentConversationMessageAttachment).where(
                AgentConversationMessageAttachment.binding_id.in_(conversation_ids)
            )
        )
        db.execute(
            delete(AgentConversationCapability).where(
                AgentConversationCapability.binding_id.in_(conversation_ids)
            )
        )
        db.execute(
            delete(AgentConversationCommand).where(
                AgentConversationCommand.binding_id.in_(conversation_ids)
            )
        )
        db.execute(
            delete(AgentConversationBinding).where(
                AgentConversationBinding.id.in_(conversation_ids)
            )
        )
    # Logical work directories are FlowRun-owned product records.  Delete their
    # complete graph explicitly before deleting Attempts so that the service,
    # rather than a database cascade or RESTRICT constraint, defines the
    # FlowRun deletion contract.
    if work_directory_version_ids:
        db.execute(
            delete(AgentWorkDirectoryPath).where(
                AgentWorkDirectoryPath.version_id.in_(work_directory_version_ids)
            )
        )
        db.execute(
            delete(AgentWorkDirectoryVersion).where(
                AgentWorkDirectoryVersion.id.in_(work_directory_version_ids)
            )
        )
    if work_directory_ids:
        db.execute(delete(AgentWorkDirectory).where(AgentWorkDirectory.id.in_(work_directory_ids)))
    if attempt_ids:
        db.execute(
            delete(RuntimeConfirmationApproval).where(
                RuntimeConfirmationApproval.attempt_id.in_(attempt_ids)
            )
        )
        db.execute(
            delete(AttemptInputBinding).where(AttemptInputBinding.attempt_id.in_(attempt_ids))
        )
        db.execute(delete(GateEvaluation).where(GateEvaluation.attempt_id.in_(attempt_ids)))
    db.execute(delete(HumanAction).where(HumanAction.flow_run_id == run.id))
    db.execute(delete(RunEvent).where(RunEvent.flow_run_id == run.id))
    db.execute(delete(ArtifactVersion).where(ArtifactVersion.flow_run_id == run.id))
    if attempt_ids:
        db.execute(delete(NodeAttempt).where(NodeAttempt.id.in_(attempt_ids)))
    if node_run_ids:
        db.execute(delete(NodeRun).where(NodeRun.id.in_(node_run_ids)))
    db.execute(delete(RunSnapshot).where(RunSnapshot.flow_run_id == run.id))
    sandboxes.delete_flow_run_runtime_allocation(db, run.id)
    db.delete(run)
    store = get_artifact_store()
    for key in storage_keys:
        register_commit_action(db, lambda key=key: store.delete(key))
    for path in workspace_paths:
        register_commit_action(db, lambda path=path: shutil.rmtree(path, ignore_errors=True))


def case_execution_run_delete_blocker(db: Session, run_ids: Sequence[str]) -> str | None:
    """Return an active Case execution whose Runtime has not been stopped.

    Stopping a FlowRun Runtime fences the native Agent Server and leaves its
    conversations read-only.  A Case deletion can then use the normal durable
    FlowRun cleanup path to remove the stopped execution and all of its
    bindings.  Before that fence is in place, retain the existing fail-closed
    protection for in-flight model and tool work.
    """

    if not run_ids:
        return None
    active_ids = set(
        db.scalars(
            select(FlowRun.id).where(
                FlowRun.id.in_(run_ids),
                FlowRun.state.in_((FlowRunState.ACTIVE, FlowRunState.WAITING_HUMAN)),
            )
        )
    )
    unsettled_attempt_ids = set(
        db.scalars(
            select(NodeRun.flow_run_id)
            .join(NodeAttempt, NodeAttempt.node_run_id == NodeRun.id)
            .where(
                NodeRun.flow_run_id.in_(run_ids),
                or_(
                    NodeAttempt.state.not_in(
                        (AttemptState.ACCEPTED, AttemptState.REJECTED, AttemptState.CANCELLED)
                    ),
                    NodeAttempt.runtime_phase.in_(("CANCELLING", "CANCEL_FAILED")),
                ),
            )
        )
    )
    candidate_ids = active_ids | unsettled_attempt_ids
    if not candidate_ids:
        return None
    runtime_rows = list(
        db.scalars(select(FlowRunRuntime).where(FlowRunRuntime.flow_run_id.in_(candidate_ids)))
    )
    runtime_ids = {runtime.flow_run_id for runtime in runtime_rows}
    active_runtime = next(
        (
            runtime.flow_run_id
            for runtime in runtime_rows
            if runtime.status not in {"STOPPED", "DELETING"}
        ),
        None,
    )
    # A run without a Runtime may still have queued execution work.  Keep the
    # previous protection for it; only a confirmed stopped Runtime unlocks
    # deletion of an otherwise active Case execution.
    return active_runtime or next(
        (run_id for run_id in candidate_ids if run_id not in runtime_ids), None
    )


def delete_case_execution_runs(db: Session, run_ids: Sequence[str]) -> None:
    """Delete settled Case execution copies inside the caller's transaction.

    The caller owns the commit, so a failure leaves the Case and every run intact.
    Records nested under another deleted run are removed with their parent.
    """

    for run_id in run_ids:
        run = db.scalar(select(FlowRun).where(FlowRun.id == run_id).with_for_update())
        if run is None:
            continue
        parent_id = run.parent_flow_run_id
        _delete_run_records(db, run.id)
        if parent_id and run.run_mode == "MANUAL" and db.get(FlowRun, parent_id) is not None:
            _event(db, parent_id, "STEPWISE_RUN_RECORD_DELETED", {"record_id": run_id})
    db.flush()


def delete_run(db: Session, run_id: str) -> None:
    """Permanently remove a run and every nested execution record it owns."""
    _delete_run_records(db, run_id)
    # A schedule is a persistent configuration directory, not an execution
    # record. Deleting its final generated FlowRun must not silently remove the
    # Cron task or its frozen master; explicit schedule deletion owns that.
    finish(db)


_AUTOMATIC_PROGRESS_STAGES: dict[str, tuple[str, tuple[str, ...]]] = {
    AttemptState.WAITING_INPUT: ("INPUT_READINESS", ("EVALUATE_READINESS",)),
    AttemptState.START_GATES: ("START_GATES", ("RUN_GATE_POLICY",)),
    AttemptState.WAITING_START_CONFIRMATION: (
        "START_HANDOFF",
        ("START_AUTOMATIC_ATTEMPT",),
    ),
    AttemptState.WAITING_CONFIRMATION: (
        "RUNTIME_CONFIRMATION",
        ("RESPOND_RUNTIME_CONFIRMATION",),
    ),
    AttemptState.END_GATES: ("END_GATES", ("RUN_GATE_POLICY",)),
    AttemptState.WAITING_ACCEPTANCE: (
        "FLOW_ADVANCE",
        ("ADVANCE_AUTOMATIC_ATTEMPT",),
    ),
}


def _automatic_progress(db: Session, attempt: NodeAttempt, run: FlowRun) -> dict[str, Any] | None:
    if run.run_mode != "AUTOMATIC":
        return None
    if attempt.state == AttemptState.EXECUTING:
        if attempt.runtime_phase == "STARTING":
            stage, task_types = "RUNTIME_START", ("START_RUNTIME",)
        else:
            stage, task_types = "AGENT_RUNNING", ("WAIT_RUNTIME_WAKEUP", "POLL_RUNTIME")
    elif attempt.state == AttemptState.PAUSED:
        stage, task_types = "PAUSED", ()
    elif attempt.state in {AttemptState.START_BLOCKED, AttemptState.END_BLOCKED}:
        stage, task_types = "NEEDS_ATTENTION", ()
    elif attempt.state in {AttemptState.ACCEPTED, AttemptState.REJECTED, AttemptState.CANCELLED}:
        stage, task_types = "FINISHED", ()
    else:
        stage, task_types = _AUTOMATIC_PROGRESS_STAGES.get(attempt.state, ("WAITING_HUMAN", ()))

    task = None
    runtime_wakeup_task = None
    runtime_poll_task = None
    if task_types:
        aggregate_ids = [attempt.id]
        if stage == "RUNTIME_CONFIRMATION":
            confirmation_id = db.scalar(
                select(RuntimeConfirmationApproval.id)
                .where(RuntimeConfirmationApproval.attempt_id == attempt.id)
                .order_by(
                    RuntimeConfirmationApproval.created_at.desc(),
                    RuntimeConfirmationApproval.id.desc(),
                )
                .limit(1)
            )
            if confirmation_id is not None:
                aggregate_ids.append(confirmation_id)
        candidates = list(
            db.scalars(
                select(BackgroundTask)
                .where(
                    BackgroundTask.aggregate_id.in_(aggregate_ids),
                    BackgroundTask.task_type.in_(task_types),
                )
                .order_by(BackgroundTask.updated_at.desc(), BackgroundTask.created_at.desc())
            )
        )
        expected_gate_stage = (
            "START" if stage == "START_GATES" else "END" if stage == "END_GATES" else None
        )
        task = next(
            (
                candidate
                for candidate in candidates
                if expected_gate_stage is None
                or str((candidate.payload_json or {}).get("stage") or "") == expected_gate_stage
            ),
            None,
        )
        if stage == "AGENT_RUNNING":
            runtime_wakeup_task = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate.task_type == "WAIT_RUNTIME_WAKEUP"
                ),
                None,
            )
            runtime_poll_task = next(
                (candidate for candidate in candidates if candidate.task_type == "POLL_RUNTIME"),
                None,
            )
    task_error: str | None = None
    if task is not None and task.last_error:
        if task.last_error == "LEASE_EXPIRED":
            task_error = "后台任务租约已过期，平台正在重新领取。"
        elif task.last_error != "STARTUP_RECOVERY":
            task_error = "后台任务执行失败，平台将按重试策略继续处理。"
    needs_attention = bool(
        task is not None
        and task.state == TaskState.SUCCEEDED
        and task.updated_at > attempt.updated_at
        and attempt.state
        in {
            AttemptState.WAITING_INPUT,
            AttemptState.START_GATES,
            AttemptState.WAITING_START_CONFIRMATION,
            AttemptState.END_GATES,
            AttemptState.WAITING_ACCEPTANCE,
        }
    )
    return {
        "stage": stage,
        "task_type": task.task_type if task is not None else None,
        "task_state": task.state if task is not None else None,
        "attempts": task.attempts if task is not None else 0,
        "max_attempts": task.max_attempts if task is not None else 0,
        "last_processed_at": task.updated_at.isoformat() if task is not None else None,
        "next_retry_at": (
            task.available_at.isoformat()
            if task is not None and task.state == TaskState.RETRY
            else None
        ),
        "task_error": task_error,
        "needs_attention": needs_attention,
        "runtime_wakeup": _automatic_task_progress(runtime_wakeup_task),
        "runtime_poll": _automatic_task_progress(runtime_poll_task),
    }


def _automatic_task_progress(task: BackgroundTask | None) -> dict[str, Any] | None:
    if task is None:
        return None
    return {
        "task_state": task.state,
        "attempts": task.attempts,
        "max_attempts": task.max_attempts,
        "last_processed_at": task.updated_at.isoformat(),
        "next_retry_at": task.available_at.isoformat() if task.state == TaskState.RETRY else None,
    }


def _attempt_launch_capabilities(
    db: Session,
    attempt: NodeAttempt,
    session_binding: AgentConversationBinding | None,
) -> list[dict[str, Any]]:
    preset = attempt.agent_preset_json or {}
    raw_frozen = preset.get("capabilities")
    identities: list[dict[str, str]] = []
    if isinstance(raw_frozen, list):
        for raw_value in cast(list[object], raw_frozen):
            if not isinstance(raw_value, dict):
                continue
            raw = cast(dict[str, Any], raw_value)
            version_id = str(raw.get("version_id") or "")
            capability_type = str(raw.get("capability_type") or "")
            capability_key = str(raw.get("capability_key") or "")
            digest = str(raw.get("digest") or "")
            if version_id and capability_type and capability_key and digest:
                identities.append(
                    {
                        "id": version_id,
                        "capability_type": capability_type,
                        "capability_key": capability_key,
                        "digest": digest,
                    }
                )
    elif session_binding is not None:
        identities = [
            {
                "id": item.capability_version_id,
                "capability_type": item.capability_type,
                "capability_key": item.capability_key,
                "digest": item.digest,
            }
            for item in db.scalars(
                select(AgentConversationCapability)
                .where(AgentConversationCapability.binding_id == session_binding.id)
                .order_by(AgentConversationCapability.position)
            )
        ]
    else:
        for version_id in cast(list[str], preset.get("capability_version_ids") or []):
            published = resolve_version(db, str(version_id), include_retired=True)
            identities.append(
                {
                    "id": published.version.id,
                    "capability_type": published.package.capability_type,
                    "capability_key": published.package.capability_key,
                    "digest": published.version.digest,
                }
            )

    projected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for identity in identities:
        if identity["id"] in seen:
            continue
        seen.add(identity["id"])
        item: dict[str, Any] = dict(identity)
        if identity["capability_type"] == "CONTEXT":
            published = resolve_version(db, identity["id"], include_retired=True)
            if (
                published.package.capability_type != identity["capability_type"]
                or published.package.capability_key != identity["capability_key"]
                or published.version.digest != identity["digest"]
            ):
                raise DomainError(
                    "AGENT_CONVERSATION_CAPABILITY_IDENTITY_DRIFT",
                    "会话冻结能力身份校验失败",
                    409,
                )
            text = str(published.runtime_config().get("text") or "").strip()
            if not text:
                raise DomainError(
                    "AGENT_CONTEXT_CAPABILITY_INVALID",
                    "已冻结的 Context 内容缺失",
                    409,
                    {"capability_version_id": identity["id"]},
                )
            item["text"] = text
        projected.append(item)
    return projected


def attempt_detail(
    db: Session, attempt_id: str, *, include_artifacts: bool = True
) -> dict[str, Any]:
    attempt = _attempt(db, attempt_id)
    node_run = _node_run(db, attempt.node_run_id)
    session_binding = db.scalar(
        select(AgentConversationBinding)
        .where(
            AgentConversationBinding.host_kind == "FLOW_NODE",
            AgentConversationBinding.node_attempt_id == attempt.id,
            AgentConversationBinding.create_idempotency_key == f"attempt-runtime:{attempt.id}",
        )
        .order_by(AgentConversationBinding.created_at.desc())
    )
    launch_capabilities = _attempt_launch_capabilities(db, attempt, session_binding)
    frozen_session_contexts: list[dict[str, str]] = []
    if session_binding is not None:
        for reference in db.scalars(
            select(AgentConversationCapability)
            .where(
                AgentConversationCapability.binding_id == session_binding.id,
                AgentConversationCapability.capability_type == "CONTEXT",
            )
            .order_by(AgentConversationCapability.position)
        ):
            published = resolve_version(db, reference.capability_version_id, include_retired=True)
            if (
                published.package.capability_type != reference.capability_type
                or published.package.capability_key != reference.capability_key
                or published.version.digest != reference.digest
            ):
                raise DomainError(
                    "AGENT_CONVERSATION_CAPABILITY_IDENTITY_DRIFT",
                    "会话冻结能力身份校验失败",
                    409,
                )
            text = str(published.runtime_config().get("text") or "").strip()
            if not text:
                raise DomainError(
                    "AGENT_CONTEXT_CAPABILITY_INVALID",
                    "已冻结的 Context 内容缺失",
                    409,
                    {"capability_version_id": reference.capability_version_id},
                )
            frozen_session_contexts.append(
                {
                    "id": reference.capability_version_id,
                    "capability_key": reference.capability_key,
                    "digest": reference.digest,
                    "text": text,
                }
            )
    known_contexts = {item["id"] for item in frozen_session_contexts}
    frozen_session_contexts.extend(
        {
            "id": str(item["id"]),
            "capability_key": str(item["capability_key"]),
            "digest": str(item["digest"]),
            "text": str(item["text"]),
        }
        for item in launch_capabilities
        if item["capability_type"] == "CONTEXT"
        and item["id"] not in known_contexts
        and item.get("text")
    )
    bindings = _bindings(db, attempt.id)
    candidate = _current_candidate_output_set(db, attempt)
    artifacts = _candidate_artifacts(db, candidate) if include_artifacts else []
    gates = list(
        db.scalars(
            select(GateEvaluation)
            .where(GateEvaluation.attempt_id == attempt.id)
            .order_by(GateEvaluation.stage, GateEvaluation.policy_position)
        )
    )
    attempt_usage = usage_projection.for_scope(db, field="node_attempt_id", ids=(attempt.id,)).get(
        attempt.id, usage_projection.empty()
    )
    confirmation_batches = list(
        db.scalars(
            select(RuntimeConfirmationApproval)
            .where(RuntimeConfirmationApproval.attempt_id == attempt.id)
            .order_by(RuntimeConfirmationApproval.created_at.desc())
        )
    )

    def gate_agent_preset(evaluation: GateEvaluation) -> dict[str, Any] | None:
        recorded = evaluation.result_json.get("_gate_agent_preset")
        if isinstance(recorded, dict):
            return {
                key: recorded.get(key)
                for key in ("model_provider_id", "model_name", "reasoning_effort")
            }
        # Earlier results did not record a per-execution configuration. Their
        # only truthful fallback is the Attempt's frozen gate policy; do not
        # look up a workspace default or a currently selected node model.
        policy = next(
            (
                item
                for item in attempt.gate_policies_json or []
                if isinstance(item, dict) and item.get("id") == evaluation.policy_snapshot_key
            ),
            None,
        )
        preset = policy.get("agent_preset") if isinstance(policy, dict) else None
        return dict(preset) if isinstance(preset, dict) else None

    def gate_review_projection(evaluation: GateEvaluation) -> dict[str, Any] | None:
        """Return only the frozen, safe Gate explanation projection.

        Full prompts/answers remain OpenHands-native events. This projection
        intentionally excludes Artifact inline content, storage keys, URLs and
        all other unrestricted Artifact handles.
        """

        value = evaluation.result_json.get("_gate_review")
        return value if isinstance(value, dict) else None

    return {
        "id": attempt.id,
        "node_run_id": attempt.node_run_id,
        "attempt_no": attempt.attempt_no,
        "snapshot_id": attempt.snapshot_id,
        "state": attempt.state,
        "state_version": attempt.state_version,
        "runtime_phase": attempt.runtime_phase,
        "conversation_id": attempt.conversation_id,
        "binding_id": session_binding.id if session_binding is not None else None,
        "workspace_ref": attempt.workspace_ref,
        "startup_mode": attempt.startup_mode,
        "startup_capability_key": attempt.startup_capability_key,
        "startup_prompt": attempt.startup_prompt,
        "context_ids": attempt.context_ids_json,
        "frozen_session_contexts": frozen_session_contexts,
        "frozen_agent_capabilities": launch_capabilities,
        "agent_preset": attempt.agent_preset_json,
        "gate_policies": attempt.gate_policies_json,
        "usage": attempt_usage,
        "output_targets": attempt.output_targets_json,
        "candidate_output_set": (
            {
                "id": candidate.id,
                "completion_event_id": candidate.completion_event_id,
                "status": candidate.status,
                "artifact_ids": list(candidate.artifact_ids_json or []),
                "gate_error_code": candidate.gate_error_code,
                "created_at": candidate.created_at.isoformat(),
            }
            if candidate is not None
            else None
        ),
        "error_code": attempt.error_code,
        "error_detail": attempt.error_detail,
        "automatic_progress": _automatic_progress(db, attempt, _run(db, node_run.flow_run_id)),
        "runtime_cancel_recovery_modes": _runtime_cancel_recovery_modes(db, attempt),
        "input_bindings": [
            {
                "id": x.id,
                "input_field_key": x.input_field_key,
                "artifact_version_id": x.artifact_version_id,
                "binding_source": x.binding_source,
            }
            for x in bindings
        ],
        "artifacts": [_artifact_dict(x) for x in artifacts] if include_artifacts else [],
        "gate_evaluations": [
            {
                "id": x.id,
                "stage": x.stage,
                "policy_snapshot_key": x.policy_snapshot_key,
                "policy_position": x.policy_position,
                "candidate_output_set_id": x.candidate_output_set_id,
                # The mandatory output-contract review is a platform-owned
                # sidecar, not an author-configured END gate.  Project it as
                # such so clients never expose its internal negative sort
                # position as a user-facing gate number.
                "is_platform_output_review": (
                    x.policy_snapshot_key == _PLATFORM_OUTPUT_REVIEW_POLICY_ID
                ),
                # These immutable Artifacts are the evidence supplied to the
                # platform reviewer.  The sidecar transcript carries the
                # bounded previews; this projection lets the result UI state
                # exactly which frozen output files were reviewed.
                "reviewed_artifacts": (
                    [
                        {
                            "id": item.id,
                            "field_key": item.field_key,
                            "filename": str(item.metadata_json.get("filename") or item.field_key),
                            "artifact_type": item.artifact_type,
                            "byte_size": item.byte_size,
                        }
                        for item in artifacts
                    ]
                    if x.policy_snapshot_key == _PLATFORM_OUTPUT_REVIEW_POLICY_ID
                    else []
                ),
                # Expose the same immutable successor contracts that were
                # supplied to the platform reviewer.  This makes a PASS/FAIL
                # explainable without granting the browser access to an
                # unfenced workspace or to the reviewer's private handle.
                "reviewed_downstream_consumers": (
                    _downstream_consumers(
                        _snapshot(db, attempt.snapshot_id), node_run.flow_node_snapshot_key
                    )
                    if x.policy_snapshot_key == _PLATFORM_OUTPUT_REVIEW_POLICY_ID
                    else []
                ),
                "evaluation_attempt": x.evaluation_attempt,
                "state": x.state,
                "decision": x.decision,
                "result": {
                    key: value
                    for key, value in x.result_json.items()
                    if not key.startswith("_gate_")
                },
                "review_projection": gate_review_projection(x),
                "conversation_available": bool(
                    isinstance(x.result_json.get("_gate_conversation_binding_id"), str)
                    and db.get(
                        AgentConversationBinding,
                        x.result_json.get("_gate_conversation_binding_id"),
                    )
                    is not None
                ),
                "usage": usage_projection.for_binding(
                    db, str(x.result_json.get("_gate_conversation_binding_id") or "")
                ),
                "agent_preset": gate_agent_preset(x),
                "error_code": x.error_code,
                "log_excerpt": x.log_excerpt,
                "created_at": x.created_at.isoformat(),
            }
            for x in gates
        ],
        "runtime_confirmation_batches": [_confirmation_dict(item) for item in confirmation_batches],
        "created_at": attempt.created_at.isoformat(),
        "updated_at": attempt.updated_at.isoformat(),
    }


def node_run_detail(
    db: Session, node_run_id: str, *, include_artifacts: bool = True
) -> dict[str, Any]:
    item = _node_run(db, node_run_id)
    attempts = list(
        db.scalars(
            select(NodeAttempt)
            .where(NodeAttempt.node_run_id == item.id)
            .order_by(NodeAttempt.attempt_no)
        )
    )
    usage = usage_projection.for_scope(db, field="node_run_id", ids=(item.id,)).get(
        item.id, usage_projection.empty()
    )
    return {
        "id": item.id,
        "flow_run_id": item.flow_run_id,
        "flow_node_snapshot_key": item.flow_node_snapshot_key,
        "sequence_no": item.sequence_no,
        "name": item.name,
        "state": item.state,
        "accepted_attempt_id": item.accepted_attempt_id,
        "created_from": item.created_from,
        "activated_at": item.activated_at.isoformat(),
        "usage": usage,
        "attempts": [
            attempt_detail(db, x.id, include_artifacts=include_artifacts) for x in attempts
        ],
    }


def run_detail(db: Session, run_id: str, *, include_artifacts: bool = True) -> dict[str, Any]:
    run = _run(db, run_id)
    automation_plan = dict(run.automation_plan_json or {})
    start_node_key = automation_plan.get("start_node_key")
    if (
        run.parent_flow_run_id is not None
        and run.run_mode == "MANUAL"
        and not (isinstance(start_node_key, str) and start_node_key)
    ):
        # Project the first durable node for pre-FR-490 stepwise records. The
        # command paths use _stepwise_initial_node to persist the repair; this
        # read projection keeps an old record selectable before that happens.
        legacy_initial_node = db.scalar(
            select(NodeRun)
            .where(NodeRun.flow_run_id == run.id)
            .order_by(NodeRun.sequence_no, NodeRun.id)
            .limit(1)
        )
        if legacy_initial_node is not None:
            start_node_key = legacy_initial_node.flow_node_snapshot_key
    schedule = db.get(FlowRunSchedule, run.schedule_id) if run.schedule_id else None
    environment = (
        db.get(EnvironmentVersion, run.environment_version_id)
        if run.environment_version_id
        else None
    )
    snapshots = list(
        db.scalars(
            select(RunSnapshot)
            .where(RunSnapshot.flow_run_id == run.id)
            .order_by(RunSnapshot.version)
        )
    )
    node_runs = list(
        db.scalars(
            select(NodeRun).where(NodeRun.flow_run_id == run.id).order_by(NodeRun.sequence_no)
        )
    )
    artifacts = (
        list(
            db.scalars(
                select(ArtifactVersion)
                .where(ArtifactVersion.flow_run_id == run.id)
                .order_by(ArtifactVersion.created_at)
            )
        )
        if include_artifacts
        else []
    )
    accepted = sum(x.state == NodeRunState.ACCEPTED for x in node_runs)
    terminal = sum(
        x.state in {NodeRunState.ACCEPTED, NodeRunState.FAILED, NodeRunState.CANCELLED}
        for x in node_runs
    )
    stepwise_node_drafts = (
        {
            node_key: _stepwise_draft_projection(draft)
            for node_key, draft in _stepwise_node_drafts(run).items()
        }
        if run.run_mode == "MANUAL" and run.parent_flow_run_id is not None
        else {}
    )
    automatic_block = None
    if run.run_mode == "AUTOMATIC" and run.state == FlowRunState.WAITING_HUMAN:
        blocked_event = db.scalar(
            select(RunEvent)
            .where(
                RunEvent.flow_run_id == run.id,
                RunEvent.node_run_id.is_(None),
                RunEvent.attempt_id.is_(None),
            )
            .order_by(RunEvent.cursor.desc())
            .limit(1)
        )
        if (
            blocked_event is not None
            and blocked_event.event_type == "AUTOMATIC_PLAN_GATE_ID_MISSING"
        ):
            raw_gates = blocked_event.payload_json.get("gates")
            gates = (
                [
                    {"node_key": str(item["node_key"]), "position": int(item["position"])}
                    for item in raw_gates
                    if isinstance(item, dict)
                    and isinstance(item.get("node_key"), str)
                    and isinstance(item.get("position"), int)
                ]
                if isinstance(raw_gates, list)
                else []
            )
            automatic_block = {
                "code": "AUTOMATIC_PLAN_GATE_ID_MISSING",
                "gates": gates,
            }
    usage = usage_projection.for_scope(db, field="flow_run_id", ids=(run.id,)).get(
        run.id, usage_projection.empty()
    )
    return {
        "id": run.id,
        "flow_definition_id": run.flow_definition_id,
        "flow_name": (snapshots[-1].definition_json.get("name") if snapshots else None),
        "flow_row_version": (
            snapshots[-1].definition_json.get("row_version") if snapshots else None
        ),
        "run_no": run.run_no,
        "name": run.name,
        "run_mode": run.run_mode,
        "automation_plan": run.automation_plan_json,
        "git_identity": record_git_identity(run),
        "stepwise_node_drafts": stepwise_node_drafts,
        "start_node_key": start_node_key if isinstance(start_node_key, str) else None,
        "parent_flow_run_id": run.parent_flow_run_id,
        "schedule_id": run.schedule_id,
        "schedule_name": schedule.name if schedule else None,
        "schedule_occurrence_id": run.schedule_occurrence_id,
        "state": run.state,
        "automatic_block": automatic_block,
        "row_version": run.row_version,
        "completion_mode": run.completion_mode,
        "environment_version_id": run.environment_version_id,
        "environment_version": (
            {
                "id": environment.id,
                "environment_id": environment.environment_id,
                "version_no": environment.version_no,
                "state": environment.state,
                "image_reference": environment.image_reference,
                "image_digest": environment.image_digest,
                "manifest": environment.manifest_json or {},
                "created_at": environment.created_at.isoformat(),
            }
            if environment
            else None
        ),
        "lark_folder_token": run.lark_folder_token,
        "lark_folder_url": run.lark_folder_url,
        "active_snapshot_id": run.active_snapshot_id,
        "active_snapshot_version": next(
            (x.version for x in snapshots if x.id == run.active_snapshot_id), None
        ),
        "progress": {"accepted": accepted, "terminal": terminal, "active": len(node_runs)},
        "usage": usage,
        "snapshots": [
            {
                "id": x.id,
                "version": x.version,
                "schema_version": x.schema_version,
                "definition_hash": x.definition_hash,
                "definition": x.definition_json,
                "runtime_manifest_hash": x.runtime_manifest_hash,
                "runtime_manifest": x.runtime_manifest_json,
                "environment_version_id": x.environment_version_id,
                "created_at": x.created_at.isoformat(),
            }
            for x in snapshots
        ],
        "node_runs": [
            node_run_detail(db, x.id, include_artifacts=include_artifacts) for x in node_runs
        ],
        "artifacts": [_artifact_dict(x) for x in artifacts],
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def list_runs(db: Session) -> list[dict[str, Any]]:
    # The outer Runs page remains the historical FlowRun overview. Automatic
    # executions are managed only inside their owning FlowRun workbench.
    runs = list(
        db.scalars(
            select(FlowRun)
            .where(FlowRun.parent_flow_run_id.is_(None))
            .order_by(FlowRun.started_at.desc())
        )
    )
    if not runs:
        return []

    run_ids = [item.id for item in runs]
    snapshot_ids = [item.active_snapshot_id for item in runs if item.active_snapshot_id]
    snapshots = (
        list(db.scalars(select(RunSnapshot).where(RunSnapshot.id.in_(snapshot_ids))))
        if snapshot_ids
        else []
    )
    runtime_readiness = sandboxes.runtime_readiness_by_flow_run(db, run_ids)
    usage_by_run = usage_projection.for_scope(db, field="flow_run_id", ids=run_ids)
    snapshots_by_id = {item.id: item for item in snapshots}

    result: list[dict[str, Any]] = []
    for run in runs:
        runtime = runtime_readiness.get(run.id)
        snapshot = snapshots_by_id.get(run.active_snapshot_id or "")
        activity_times = [run.started_at]
        if runtime and isinstance(runtime.get("updated_at"), datetime):
            activity_times.append(cast(datetime, runtime["updated_at"]))
        if run.finished_at:
            activity_times.append(run.finished_at)
        result.append(
            {
                "id": run.id,
                "flow_definition_id": run.flow_definition_id,
                "flow_name": (snapshot.definition_json.get("name") if snapshot else None),
                "flow_row_version": (
                    snapshot.definition_json.get("row_version") if snapshot else None
                ),
                "run_no": run.run_no,
                "name": run.name,
                "run_mode": run.run_mode,
                "automation_plan": run.automation_plan_json,
                "git_identity": record_git_identity(run),
                "state": run.state,
                "completion_mode": run.completion_mode,
                "environment_version_id": run.environment_version_id,
                "active_snapshot_version": snapshot.version if snapshot else None,
                "runtime_status": (
                    "DRAFT"
                    if run.run_mode == "AUTOMATIC" and run.state == FlowRunState.DRAFT
                    else runtime.get("status")
                    if runtime
                    else "ARCHIVED"
                ),
                "runtime_write_available": bool(
                    run.state != FlowRunState.DRAFT and runtime and runtime.get("write_available")
                ),
                "runtime_message": (
                    "连续运行尚未启动，可继续编辑编排"
                    if run.run_mode == "AUTOMATIC" and run.state == FlowRunState.DRAFT
                    else runtime.get("message")
                    if runtime
                    else None
                ),
                "usage": usage_by_run.get(run.id, usage_projection.empty()),
                "started_at": run.started_at.isoformat(),
                "updated_at": max(activity_times).isoformat(),
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            }
        )
    return result


def events(db: Session, run_id: str, after: int = 0, *, limit: int = 500) -> list[dict[str, Any]]:
    _run(db, run_id)
    bounded_limit = max(1, min(limit, 500))
    rows = list(
        db.scalars(
            select(RunEvent)
            .where(RunEvent.flow_run_id == run_id, RunEvent.cursor > after)
            .order_by(RunEvent.cursor)
            .limit(bounded_limit)
        )
    )
    return [
        {
            "cursor": x.cursor,
            "flow_run_id": x.flow_run_id,
            "node_run_id": x.node_run_id,
            "attempt_id": x.attempt_id,
            "event_type": x.event_type,
            "payload": x.payload_json,
            "occurred_at": x.occurred_at.isoformat(),
        }
        for x in rows
    ]

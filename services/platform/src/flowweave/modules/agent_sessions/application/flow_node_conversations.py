from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions import public as agent_sessions
from flowweave.modules.agent_sessions.application import (
    child_activity,
    child_sessions,
    message_submissions,
    resumable_attachments,
)
from flowweave.modules.agent_sessions.application import usage as usage_projection
from flowweave.modules.agent_sessions.application.activity_reconciliation import (
    read_activity_completion,
)
from flowweave.modules.agent_sessions.application.capability_marketplaces import (
    registered_marketplace_paths,
)
from flowweave.modules.agent_sessions.application.capability_snapshots import (
    published_snapshot_fields,
)
from flowweave.modules.agent_sessions.application.capability_versions import (
    current_capabilities,
    validate_skill_upgrade,
)
from flowweave.modules.agent_sessions.application.child_relations import (
    guard_main_route,
    ordinary_conversation_clause,
    require_ordinary_binding,
    require_unlinked_deletion,
)
from flowweave.modules.agent_sessions.application.condensation import (
    condensation_task_failure_reason,
    enqueue_manual_condensation,
)
from flowweave.modules.agent_sessions.application.conversation_cache import ConversationCacheKey
from flowweave.modules.agent_sessions.application.conversation_diagnostics import (
    log_conversation_diagnostic,
)
from flowweave.modules.agent_sessions.application.conversations import (
    ATTACHMENT_PATH,
    enqueue_title_task,
    final_reply_preview,
    frozen_runtime_capability,
    hydration_context_snapshot,
    initial_user_event_id,
    message_payload,
    normalized_first_sentence,
    project_answered_question,
    project_conversation_references,
    record_message_attachments,
    resolve_conversation_references,
    validate_attachment_owners,
    validated_user_message_event,
    validated_workspace_references,
)
from flowweave.modules.agent_sessions.application.credential_sync import (
    ensure_credential_sync_schema,
    list_credential_sync_state,
    record_initial_credential_sync,
    synchronize_credentials,
)
from flowweave.modules.agent_sessions.application.deletion import delete_binding_records
from flowweave.modules.agent_sessions.application.draft_attachments import (
    assert_attachment_owner_unbound,
    delete_draft_attachment_cleanup_tasks,
    delete_owned_attachment_files,
    enqueue_draft_attachment_cleanup,
)
from flowweave.modules.agent_sessions.application.draft_attachments import (
    delete_pending_attachment as delete_pending_attachment_file,
)
from flowweave.modules.agent_sessions.application.event_branch import (
    complete_active_branch,
    complete_latest_user_turn,
    terminal_assistant_message_ids,
)
from flowweave.modules.agent_sessions.application.flow_node_locator import (
    active_runtime_handle,
    bind_openhands_conversation,
    binding_locator,
)
from flowweave.modules.agent_sessions.application.runtime_config import (
    FrozenSessionConfig,
    build_agent_spec,
    config_from_binding,
    materialize_frozen_memory,
    provider_for_config,
    reserve_flow_node_binding,
)
from flowweave.modules.agent_sessions.application.workspace_file_links import (
    is_runtime_workspace_directory,
    project_sandbox_file_links,
)
from flowweave.modules.agent_sessions.public import (
    AgentConversationBinding,
    AgentConversationCapability,
    AgentConversationCommand,
    AgentConversationMessageAttachment,
)
from flowweave.modules.agent_workspaces import public as agent_workspace_host
from flowweave.modules.catalog.application import mcp_authentication
from flowweave.modules.catalog.application.platform_capabilities import (
    require_user_configurable_capability,
)
from flowweave.modules.catalog.public import resolve_version
from flowweave.modules.credentials.application.service import credentials_for_agent
from flowweave.modules.environments.public import (
    lock_referenceable_version,
    runtime_server_identity,
)
from flowweave.modules.model_providers.public import has_connected_default_model
from flowweave.modules.sandboxes import public as sandboxes
from flowweave.modules.tasks.public import enqueue
from flowweave.modules.users.application.security import (
    FLOWWEAVE_USER_ID,
    current_principal,
    current_user_id,
)
from flowweave.runtime.base import (
    RuntimeEventBatch,
    RuntimeHandle,
    RuntimeProvider,
    RuntimeResult,
)
from flowweave.runtime.dependencies import get_runtime
from flowweave.runtime.manifest import runtime_node
from flowweave.runtime.protocol_profiles import (
    llm_timeout_policy_for_flow_run_protocol_profile,
)
from flowweave.runtime.request import (
    build_runtime_request,
    runtime_provider,
)
from flowweave.runtime.workspace import (
    agent_workspace_capability_marketplace_name,
    materialize_agent_workspace_capability_marketplace,
)
from flowweave.shared.application.transactions import finish
from flowweave.shared.database import now
from flowweave.shared.domain.event_monitoring import activity_timestamp_is_stale
from flowweave.shared.errors import DomainError, conflict, not_found
from flowweave.shared.models import (
    AgentWorkDirectoryVersion,
    AttemptState,
    BackgroundTask,
    FlowRun,
    FlowRunState,
    HumanAction,
    ManagedSandbox,
    NodeAttempt,
    NodeRun,
    RunEvent,
    RunSnapshot,
    TaskState,
)
from flowweave.shared.schemas import (
    ConversationCreateWrite,
    ConversationQuestionWrite,
    FlowRunConversationCreateWrite,
)
from flowweave.shared.settings import get_settings


@dataclass(frozen=True, slots=True)
class PreparedRunningNodeMessage:
    """An authorized FlowNode message that can be dispatched without DB I/O."""

    flow_run_id: str
    attempt_id: str
    binding_id: str
    openhands_conversation_id: str
    handle: RuntimeHandle
    provider: RuntimeProvider | None
    provider_error: DomainError | None
    content: str
    attachments: tuple[dict[str, str | int], ...]
    references: tuple[dict[str, str], ...]
    workspace_references: tuple[dict[str, str], ...]
    annotations: tuple[dict[str, Any], ...]
    child_references: tuple[tuple[child_sessions.ChildLocator, str], ...] = ()


def _observe_task_watchdogs_after_send(
    db: Session, binding: AgentConversationBinding, handle: RuntimeHandle
) -> None:
    """Observe formal OpenHands state without issuing control actions."""

    from flowweave.modules.agent_workspaces.application.task_watchdog import (
        observe_task_watchdogs_from_runtime,
    )

    observe_task_watchdogs_from_runtime(db, binding, handle)


def _accepts_queued_user_message(execution_status: str) -> bool:
    """Whether OpenHands may consume a formal user event after this turn.

    Only an active standard-Agent turn has the upstream async-step rescan
    contract.  Confirmation, interruption and lifecycle transitions retain
    their explicit product controls and must fail closed.
    """

    return execution_status.strip().lower() in {"running", "executing"}


def _requires_native_condensation(runtime: Any, handle: RuntimeHandle) -> bool:
    """Use only OpenHands' verified, frozen condenser threshold.

    The model's physical context window is intentionally irrelevant here. The
    native Conversation owns its current View usage and its frozen condenser
    policy, so FlowWeave only decides whether it is safe to call the formal
    ``condense`` endpoint at an idle delivery boundary.
    """

    context = runtime.conversation_context(handle)
    used_tokens = context.get("used_tokens")
    max_tokens = context.get("condenser_max_tokens")
    if not isinstance(used_tokens, int) or isinstance(used_tokens, bool) or used_tokens < 0:
        return False
    if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens <= 0:
        return False
    return used_tokens >= max_tokens


def _condense_before_node_message(runtime: Any, handle: RuntimeHandle) -> bool:
    """Complete one native condensation before appending a new user event.

    ``POST /condense`` is OpenHands' only supported compaction operation. Its
    HTTP response merely accepts the request, therefore require a newer formal
    ``CONDENSATION_COMPLETED`` event before the current message may be sent.
    This preserves the native event tree and guarantees that the next turn is
    evaluated against the compacted View.
    """

    if not _requires_native_condensation(runtime, handle):
        return False
    before = complete_active_branch(runtime.read_active_events, handle)
    before_cursor = before.cursor
    runtime.condense(handle)
    after = complete_active_branch(runtime.read_active_events, handle)
    if not after.cursor or after.cursor == before_cursor:
        raise DomainError(
            "AGENT_CONDENSATION_PENDING",
            "OpenHands 正在压缩上下文，请稍后自动继续当前消息",
            503,
        )
    if not any(
        event.event_type == "CONDENSATION_COMPLETED" and event.cursor != before_cursor
        for event in after.events
    ):
        raise DomainError(
            "AGENT_CONDENSATION_PENDING",
            "OpenHands 尚未确认上下文压缩完成，请稍后自动继续当前消息",
            503,
        )
    if not runtime.can_accept_input(handle):
        raise DomainError(
            "AGENT_CONDENSATION_PENDING",
            "OpenHands 已完成上下文压缩，正在恢复会话，请稍后自动继续当前消息",
            503,
        )
    return True


def _attempt(db: Session, attempt_id: str) -> NodeAttempt:
    item = db.get(NodeAttempt, attempt_id)
    if item is None:
        raise not_found("node_attempt", attempt_id)
    return item


def _assert_node_session_writable(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str | None = None
) -> NodeAttempt:
    """Apply the node fence only to conversations still owned by that node.

    A Fork is a native OpenHands branch with a copied history and frozen
    directory, but it deliberately clears its node lineage.  Its URL remains
    reachable from the source node workspace, while its subsequent writes
    must never reopen or mutate the completed node Attempt.
    """

    if binding_id is not None:
        binding = _binding_for_attempt(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        )
        if binding.lifecycle == "DELETE_PENDING":
            raise DomainError("AGENT_CONVERSATION_DELETE_PENDING", "会话正在删除，无法交互", 409)
        if binding.node_attempt_id is None:
            attempt = _attempt(db, attempt_id)
            run = db.get(FlowRun, flow_run_id)
            if (
                run is not None
                and run.state != "CANCELLED"
                and attempt.state != AttemptState.CANCELLED
            ):
                return attempt
        attempt = _attempt(db, attempt_id)
        if attempt.state == AttemptState.ACCEPTED:
            raise DomainError(
                "NODE_ATTEMPT_COMPLETED",
                "节点已完成，原始会话仅可查看；请新建或分叉会话继续",
                409,
                {"node_attempt_id": attempt.id},
            )
    return agent_sessions.assert_flow_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )


def _assert_node_session_forkable(db: Session, *, flow_run_id: str, attempt_id: str) -> NodeAttempt:
    """Keep native forks available for accepted nodes in every run mode."""

    return agent_sessions.assert_flow_node_session_forkable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id
    )


def _attempt_context(db: Session, attempt: NodeAttempt) -> tuple[NodeRun, FlowRun, RunSnapshot]:
    node_run = db.get(NodeRun, attempt.node_run_id)
    snapshot = db.get(RunSnapshot, attempt.snapshot_id)
    if node_run is None:
        raise not_found("node_run", attempt.node_run_id)
    run = db.get(FlowRun, node_run.flow_run_id)
    if run is None:
        raise not_found("flow_run", node_run.flow_run_id)
    if snapshot is None:
        raise DomainError("SNAPSHOT_INVALID", "Attempt Snapshot is unavailable", 409)
    return node_run, run, snapshot


_FLOW_NODE = "FLOW_NODE"
_MANUAL_NODE_CONTEXT_ID = "__node_context_prompt__"
_UNREADY_EXECUTION_STATUSES = (
    "starting",
    "running",
    "executing",
    "stopping",
    "waiting_for_confirmation",
)
_RUNTIME_PROJECT = PurePosixPath("/runtime/workspace/project")
_RUNTIME_WORKSPACE_PATH = r"/runtime/workspace/(?:project(?:/users/[0-9a-f-]{36})?|[0-9a-f-]{36})"
_RELATIVE_MARKDOWN_IMAGE = re.compile(
    r"(!\[[^\]\r\n]*\]\()([A-Za-z0-9][A-Za-z0-9._/-]*\.(?:avif|gif|jpe?g|png|svg|webp))(\))",
    re.IGNORECASE,
)
_ABSOLUTE_WORKSPACE_MARKDOWN_IMAGE = re.compile(
    rf"(!\[[^\]\r\n]*\]\()https?://[^/\s)]+({_RUNTIME_WORKSPACE_PATH}/[A-Za-z0-9.][A-Za-z0-9._/-]*\.(?:avif|gif|jpe?g|png|svg|webp))(\))",
    re.IGNORECASE,
)


def project_sandbox_images(
    content: str,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    working_directory: str,
) -> str:
    """Map Runtime-local files and safe relative images to the scoped FlowRun endpoint.

    Only node-workspace paths are projected. The endpoint still validates the
    FlowRun, Attempt and Conversation before returning the inline image.
    """

    def file_url(path: str) -> str:
        query = urlencode({"path": path, "binding_id": binding_id})
        return (
            f"/api/v1/flow-runs/{flow_run_id}/node-attempts/{attempt_id}"
            f"/agent-sessions/workspace/file?{query}"
        )

    def replace_relative_url(match: re.Match[str]) -> str:
        relative_path = match.group(2)
        parts = relative_path.split("/")
        if any(part in {"", ".", ".."} or part.startswith(".") for part in parts):
            return match.group(0)
        if not is_runtime_workspace_directory(working_directory):
            return match.group(0)
        return f"{match.group(1)}{file_url(f'{working_directory}/{relative_path}')}{match.group(3)}"

    def replace_absolute_workspace_url(match: re.Match[str]) -> str:
        return f"{match.group(1)}{file_url(match.group(2))}{match.group(3)}"

    projected = project_sandbox_file_links(content, file_url)
    projected = _ABSOLUTE_WORKSPACE_MARKDOWN_IMAGE.sub(replace_absolute_workspace_url, projected)
    return _RELATIVE_MARKDOWN_IMAGE.sub(replace_relative_url, projected)


def _node_context_suffix(
    db: Session,
    *,
    snapshot: RunSnapshot,
    attempt_id: str | None,
) -> str:
    """Render the node's already-frozen Context into the native system suffix."""

    if not attempt_id:
        return ""
    attempt = _attempt(db, attempt_id)
    node_run_id = attempt.node_run_id
    node_run = db.get(NodeRun, node_run_id)
    if node_run is None:
        raise DomainError("NODE_RUN_NOT_FOUND", "节点执行记录不可用", 409)
    node = runtime_node(
        definition=snapshot.definition_json,
        manifest=snapshot.runtime_manifest_json or {},
        expected_hash=snapshot.runtime_manifest_hash,
        snapshot_id=snapshot.id,
        instance_key=node_run.flow_node_snapshot_key,
    )
    asset = cast(dict[str, Any], node.get("asset") or {})
    executor = cast(dict[str, Any], asset.get("executor") or {})
    selected = set(attempt.context_ids_json) if attempt.context_ids_json is not None else None
    parts = [
        str(executor.get("context_prompt") or "").strip()
        if selected is None or _MANUAL_NODE_CONTEXT_ID in selected
        else ""
    ]
    raw_contexts = asset.get("context_capabilities")
    if isinstance(raw_contexts, list):
        for raw_context in cast(list[object], raw_contexts):
            if not isinstance(raw_context, dict):
                raise DomainError("SNAPSHOT_CONTEXT_INVALID", "节点 Context Snapshot 无效", 409)
            item = cast(dict[str, Any], raw_context)
            if selected is not None and str(item.get("id") or "") not in selected:
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                raise DomainError("SNAPSHOT_CONTEXT_INVALID", "节点 Context 内容缺失", 409)
            parts.append(f"[{str(item.get('capability_key') or 'Context')}]\n{text}")
    rendered = [part for part in parts if part]
    return "\n\n".join(("节点上下文（仅作系统级会话背景）：", *rendered)) if rendered else ""


def _node_capability_root(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    manifest_digest: str,
    relative_parts: tuple[str, ...],
) -> Path:
    """Resolve capability storage from the persisted workspace ownership."""

    workspace = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
    )
    if workspace.attempt_owned:
        sandboxes.runtime_allocation_for_node_attempt(
            db,
            flow_run_id=flow_run_id,
            node_attempt_id=attempt_id,
            manifest_digest=manifest_digest,
        )
        return sandboxes.node_attempt_capability_path(attempt_id, manifest_digest, *relative_parts)
    runtime_owner_id = sandboxes.runtime_owner_flow_run_id(db, flow_run_id)
    sandboxes.runtime_allocation_for_flow_run(db, runtime_owner_id, manifest_digest=manifest_digest)
    return sandboxes.flow_run_capability_path(runtime_owner_id, manifest_digest, *relative_parts)


def _materialize_conversation_memory(
    db: Session,
    *,
    run: FlowRun,
    snapshot: RunSnapshot,
    attempt_id: str,
    config: FrozenSessionConfig,
) -> bool:
    """Materialize a conversation-scoped frozen Memory bundle.

    The same helper runs on native creation and missing-conversation recovery.
    A successful native fork shares the source conversation's working directory
    and Loader-visible bundle, so it needs no second materialization path.
    """

    workspace = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=run.id, node_attempt_id=attempt_id
    )
    return materialize_frozen_memory(
        db,
        config,
        runtime_scope="CONVERSATION",
        snapshot_id=snapshot.id,
        flow_run_id=run.id,
        manifest_digest=snapshot.runtime_manifest_hash,
        workspace_ref=str(workspace.host_working_directory),
        project_root=workspace.host_mount_root,
        capability_root=_node_capability_root(
            db,
            flow_run_id=run.id,
            attempt_id=attempt_id,
            manifest_digest=snapshot.runtime_manifest_hash,
            relative_parts=(),
        ),
    )


def _is_gate_sidecar(item: AgentConversationBinding) -> bool:
    return item.create_idempotency_key.startswith("gate-sidecar:")


def _binding(
    db: Session,
    binding_id: str,
    *,
    lock: bool = False,
    allow_gate_sidecar: bool = False,
) -> AgentConversationBinding:
    query = select(AgentConversationBinding).where(
        AgentConversationBinding.id == binding_id,
        AgentConversationBinding.host_kind == _FLOW_NODE,
        AgentConversationBinding.owner_user_id == current_user_id(default=FLOWWEAVE_USER_ID),
        ordinary_conversation_clause(),
    )
    if lock:
        query = query.with_for_update()
    item = db.scalar(query)
    if item is None:
        raise not_found("flow_run_conversation_binding", binding_id)
    if _is_gate_sidecar(item) and not allow_gate_sidecar:
        raise not_found("flow_run_conversation_binding", binding_id)
    return item


def _binding_for_run(
    db: Session,
    flow_run_id: str,
    binding_id: str,
    *,
    lock: bool = False,
    allow_gate_sidecar: bool = False,
) -> AgentConversationBinding:
    item = _binding(db, binding_id, lock=lock, allow_gate_sidecar=allow_gate_sidecar)
    if item.flow_run_id != flow_run_id:
        raise not_found("flow_run_conversation_binding", binding_id)
    return item


def _binding_for_attempt(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    lock: bool = False,
    allow_gate_sidecar: bool = False,
) -> AgentConversationBinding:
    """Authorize the node entry, then load the FlowRun-owned session."""

    agent_sessions.resolve_flow_node_session_host(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, require_start_permission=False
    )
    item = _binding_for_run(
        db,
        flow_run_id,
        binding_id,
        lock=lock,
        allow_gate_sidecar=allow_gate_sidecar,
    )
    if item.node_attempt_id != attempt_id and not (
        item.node_attempt_id is None and item.conversation_scope_id == attempt_id
    ):
        raise not_found("flow_run_conversation_binding", binding_id)
    return item


def authorize_node_message_submission(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
) -> None:
    binding = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
    )
    if binding.owner_user_id != current_user_id():
        raise not_found("flow_run_conversation_binding", binding_id)


def node_conversation_binding(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
) -> AgentConversationBinding:
    """Verify and return one shared binding in its node-Attempt scope."""

    return _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
    )


def _binding_dict(item: AgentConversationBinding) -> dict[str, Any]:
    return {
        "id": item.id,
        "flow_run_id": item.flow_run_id,
        "runtime_session_id": item.runtime_session_id,
        "openhands_conversation_id": item.openhands_conversation_id,
        "display_label": item.display_title,
        "created_at": item.created_at.isoformat(),
        "last_connected_at": item.last_connected_at.isoformat() if item.last_connected_at else None,
    }


def _node_session_dict(db: Session, item: AgentConversationBinding) -> dict[str, Any]:
    """Project a FlowRun binding into the shared Workbench DTO.

    The FlowRun compatibility API still exposes its historical locator shape.
    The node-host gateway, however, must never force a second client-side
    session model merely because its host lineage differs.
    """

    from flowweave.modules.agent_sessions.application import child_deletion

    work_directory_id = (
        db.scalar(
            select(AgentWorkDirectoryVersion.work_directory_id).where(
                AgentWorkDirectoryVersion.id == item.work_directory_version_id
            )
        )
        if item.work_directory_version_id
        else None
    )
    return {
        "id": item.id,
        "deletion": child_deletion.projection(db, item.id),
        "child_summary": child_activity.summaries(db, [item])[item.id],
        "display_title": item.display_title,
        "title_state": item.title_state,
        "model_provider_id": item.model_provider_id,
        "model_name": item.model_name,
        "reasoning_effort": item.reasoning_effort,
        "work_directory_version_id": item.work_directory_version_id,
        "work_directory_id": work_directory_id,
        "working_directory": item.working_directory,
        "capabilities": [
            {
                "id": capability.capability_version_id,
                "capability_type": capability.capability_type,
                "capability_key": capability.capability_key,
                "digest": capability.digest,
            }
            for capability in current_capabilities(
                db.scalars(
                    select(AgentConversationCapability)
                    .where(AgentConversationCapability.binding_id == item.id)
                    .order_by(AgentConversationCapability.position)
                )
            )
        ],
        "streaming_callback_ready": item.streaming_callback_ready,
        # This is deliberately per-conversation: a terminal node source is
        # read-only while its detached native Fork is a normal writable
        # conversation.
        "write_available": item.lifecycle == "ACTIVE" and _node_session_write_available(db, item),
        "pinned": item.pinned,
        "unread": item.unread,
        "unread_origin": item.unread_origin,
        "final_reply_preview": final_reply_preview(item),
        "lifecycle": item.lifecycle,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
        "last_connected_at": (
            item.last_connected_at.isoformat() if item.last_connected_at else None
        ),
        "sort_key": str(item.created_at.timestamp()),
    }


def _node_session_write_available(db: Session, item: AgentConversationBinding) -> bool:
    if item.node_attempt_id is None:
        source_attempt_id = item.conversation_scope_id
        attempt = db.get(NodeAttempt, source_attempt_id) if source_attempt_id else None
        run = db.get(FlowRun, item.flow_run_id) if item.flow_run_id else None
        return bool(
            attempt is not None
            and attempt.state != AttemptState.CANCELLED
            and run is not None
            and run.state != "CANCELLED"
        )
    attempt = db.get(NodeAttempt, item.node_attempt_id)
    run = db.get(FlowRun, item.flow_run_id) if item.flow_run_id else None
    return bool(
        attempt is not None
        and attempt.state not in {AttemptState.ACCEPTED, AttemptState.CANCELLED}
        and run is not None
        and run.state not in {"COMPLETED", "CANCELLED"}
    )


def _node_session_page_cursor(item: AgentConversationBinding) -> str:
    payload = json.dumps(
        ["v2", item.created_at.isoformat(), item.id],
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_node_session_page_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        value = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        version, created_at, binding_id = value
        if version != "v2" or not isinstance(created_at, str) or not isinstance(binding_id, str):
            raise ValueError("invalid cursor values")
        return datetime.fromisoformat(created_at), binding_id
    except (TypeError, ValueError, binascii.Error, json.JSONDecodeError) as exc:
        raise DomainError("AGENT_CONVERSATION_CURSOR_INVALID", "会话列表游标无效", 422) from exc


def _node_session_page_dicts(
    db: Session, items: list[AgentConversationBinding]
) -> list[dict[str, Any]]:
    """Build a bounded node-session navigation projection.

    Navigation is a control-plane operation.  It must not synchronously search
    OpenHands for running Conversations while the REST endpoint is executing on
    an ASGI worker: a degraded Runtime would otherwise block unrelated page
    loads.  The selected Conversation obtains its exact readiness from the
    isolated Runtime-read endpoint; other rows remain explicitly unknown.
    """
    from flowweave.modules.agent_sessions.application import child_deletion

    usage_by_binding = usage_projection.for_scope(
        db, field="binding_id", ids=(item.id for item in items)
    )
    version_ids = {
        item.work_directory_version_id
        for item in items
        if item.work_directory_version_id is not None
    }
    work_directory_by_version = (
        {
            version_id: work_directory_id
            for version_id, work_directory_id in db.execute(
                select(
                    AgentWorkDirectoryVersion.id,
                    AgentWorkDirectoryVersion.work_directory_id,
                ).where(AgentWorkDirectoryVersion.id.in_(version_ids))
            )
        }
        if version_ids
        else {}
    )
    capabilities_by_binding: dict[str, list[dict[str, str]]] = {item.id: [] for item in items}
    if items:
        capabilities = db.scalars(
            select(AgentConversationCapability)
            .where(AgentConversationCapability.binding_id.in_(capabilities_by_binding))
            .order_by(
                AgentConversationCapability.binding_id,
                AgentConversationCapability.position,
            )
        )
        for capability in current_capabilities(capabilities):
            capabilities_by_binding[capability.binding_id].append(
                {
                    "id": capability.capability_version_id,
                    "capability_type": capability.capability_type,
                    "capability_key": capability.capability_key,
                    "digest": capability.digest,
                }
            )
    child_summaries = child_activity.summaries(db, items)
    return [
        {
            "id": item.id,
            "deletion": child_deletion.projection(db, item.id),
            "child_summary": child_summaries[item.id],
            "display_title": item.display_title,
            "title_state": item.title_state,
            "model_provider_id": item.model_provider_id,
            "model_name": item.model_name,
            "reasoning_effort": item.reasoning_effort,
            "work_directory_version_id": item.work_directory_version_id,
            "work_directory_id": work_directory_by_version.get(item.work_directory_version_id),
            "working_directory": item.working_directory,
            "capabilities": capabilities_by_binding[item.id],
            "streaming_callback_ready": item.streaming_callback_ready,
            # The sidebar uses this bounded DTO, rather than the selected
            # session detail. Keep the detached Fork's independent write and
            # delete permission visible there as well.
            "write_available": item.lifecycle == "ACTIVE"
            and _node_session_write_available(db, item),
            "execution_status": "unknown",
            "pinned": item.pinned,
            "unread": item.unread,
            "unread_origin": item.unread_origin,
            "lifecycle": item.lifecycle,
            "created_at": item.created_at.isoformat(),
            "updated_at": item.updated_at.isoformat(),
            "last_connected_at": item.last_connected_at.isoformat()
            if item.last_connected_at
            else None,
            "sort_key": str(item.created_at.timestamp()),
            "usage": usage_by_binding.get(item.id, usage_projection.empty()),
        }
        for item in items
    ]


def node_host_details(db: Session, *, flow_run_id: str, attempt_id: str) -> dict[str, Any]:
    """Return the browser-safe identity of one verified node-session host.

    It intentionally contains neither a container identity nor a filesystem
    host path.  The attempt id is the only host id a node Workbench needs.
    """

    host = agent_sessions.resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        require_start_permission=False,
        ensure_startable_runtime=True,
    )
    asset = cast(dict[str, Any], host.node.get("asset") or {})
    node_name = str(
        host.node.get("display_name")
        or host.node.get("name")
        or asset.get("display_name")
        or asset.get("name")
        or host.node.get("instance_key")
        or "节点"
    ).strip()
    return {
        "id": flow_run_id,
        "display_name": node_name or "节点会话",
        # Host resolution has already fenced this specific Attempt to its
        # active generation. Do not project FlowRun-level Runtime status here:
        # a FlowRun may now have several independent Attempt Runtimes.
        "desired_state": "RUNNING",
        "updated_at": now().isoformat(),
    }


def node_runtime_status(db: Session, *, flow_run_id: str, attempt_id: str) -> dict[str, Any]:
    """Project this Attempt Runtime health into the shared host DTO.

    Runtime generation and provider endpoint details remain server-only.
    """

    agent_sessions.resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        require_start_permission=False,
    )
    attempt = _attempt(db, attempt_id)
    run = db.get(FlowRun, flow_run_id)
    writable = attempt.state not in {AttemptState.ACCEPTED, AttemptState.CANCELLED} and (
        run is None or run.state not in {"COMPLETED", "CANCELLED"}
    )
    fork_available = (
        run is not None
        and attempt.state != AttemptState.CANCELLED
        and (run.state == "COMPLETED" or attempt.state == AttemptState.ACCEPTED)
    )
    return {
        "state": "ACTIVE",
        "write_available": writable,
        # The original completed node Conversation remains read-only. This
        # capability lets the shared session UI create a detached Conversation
        # or native Fork without reopening the Attempt, regardless of run mode.
        "fork_available": fork_available,
        # The Runtime and persistent Workspace outlive a terminal FlowRun.
        # This flag is intentionally independent from conversation writes: the
        # browser may still open an interactive terminal for historical work.
        "terminal_available": True,
        "message": (
            "流程已结束；会话历史只读，右侧文件和终端仍可操作。"
            if run is not None and run.state in {"COMPLETED", "CANCELLED"}
            else "节点已完成；原始会话只读，可新建或分叉会话继续。"
            if attempt.state == AttemptState.ACCEPTED
            else (
                "节点执行正在停止；会话和工作区已切换为只读。"
                if attempt.runtime_phase == "CANCELLING"
                else "节点执行已取消；会话和工作区仅可查看。"
            )
        )
        if not writable
        else None,
        "updated_at": now().isoformat(),
    }


def list_node_session_views(
    db: Session, *, flow_run_id: str, attempt_id: str
) -> list[dict[str, Any]]:
    """List all sessions owned by the FlowRun reached through this node."""

    agent_sessions.resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        require_start_permission=False,
    )
    items = db.scalars(
        select(AgentConversationBinding)
        .where(
            AgentConversationBinding.host_kind == _FLOW_NODE,
            AgentConversationBinding.flow_run_id == flow_run_id,
            or_(
                AgentConversationBinding.node_attempt_id == attempt_id,
                and_(
                    AgentConversationBinding.node_attempt_id.is_(None),
                    AgentConversationBinding.conversation_scope_id == attempt_id,
                ),
            ),
            AgentConversationBinding.lifecycle.in_(("ACTIVE", "DELETE_PENDING")),
            ordinary_conversation_clause(),
            ~AgentConversationBinding.create_idempotency_key.like("gate-sidecar:%"),
        )
        .order_by(
            AgentConversationBinding.updated_at.desc(),
            AgentConversationBinding.created_at.desc(),
            AgentConversationBinding.id.desc(),
        )
    )
    return [_node_session_dict(db, item) for item in items]


def node_session_activity(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    active_binding_id: str | None = None,
    active_child_id: str | None = None,
) -> dict[str, Any]:
    """Map one native running snapshot to authorized node-session binding IDs."""

    agent_sessions.resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        require_start_permission=False,
    )
    bindings = list(
        db.scalars(
            select(AgentConversationBinding).where(
                AgentConversationBinding.host_kind == _FLOW_NODE,
                AgentConversationBinding.flow_run_id == flow_run_id,
                or_(
                    AgentConversationBinding.node_attempt_id == attempt_id,
                    and_(
                        AgentConversationBinding.node_attempt_id.is_(None),
                        AgentConversationBinding.conversation_scope_id == attempt_id,
                    ),
                ),
                AgentConversationBinding.lifecycle.in_(("ACTIVE", "DELETE_PENDING")),
                ordinary_conversation_clause(),
                ~AgentConversationBinding.create_idempotency_key.like("gate-sidecar:%"),
            )
        )
    )
    deleting = [item for item in bindings if item.lifecycle == "DELETE_PENDING"]
    bindings = [item for item in bindings if item.lifecycle == "ACTIVE"]
    if not bindings:
        return {
            "conversations": [_node_session_dict(db, item) for item in deleting],
            "deleting_binding_ids": [item.id for item in deleting],
            "child_activity_parent_binding_ids": [],
            "child_activity": [],
            "running_binding_ids": [],
            "condensing_binding_ids": [],
            "condensation_failed_binding_ids": [],
            "possibly_stuck_binding_ids": [],
            "failed_binding_ids": [],
        }
    binding_ids = {item.id for item in bindings}
    runtime = get_runtime()
    handle = _node_handle(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=bindings[0].id,
    )
    native_activity = runtime.conversation_activity_snapshot(handle)
    condensation_tasks = list(
        db.execute(
            select(
                BackgroundTask.aggregate_id,
                BackgroundTask.id,
                BackgroundTask.state,
                BackgroundTask.last_error,
            )
            .where(
                BackgroundTask.task_type == "CONDENSE_AGENT_CONVERSATION",
                BackgroundTask.aggregate_id.in_(binding_ids),
            )
            .order_by(BackgroundTask.created_at.desc())
        )
    )
    latest_condensation_task: dict[str, tuple[str, str, str | None]] = {}
    for binding_id, task_id, state, last_error in condensation_tasks:
        latest_condensation_task.setdefault(
            binding_id,
            (task_id, state, condensation_task_failure_reason(last_error)),
        )
    running_bindings = [
        item
        for item in bindings
        if native_activity.get(item.openhands_conversation_id, None) is not None
        and native_activity[item.openhands_conversation_id].execution_status
        in _UNREADY_EXECUTION_STATUSES
    ]
    failed_native_ids = {
        conversation_id
        for conversation_id, activity in native_activity.items()
        if activity.execution_status in {"error", "stuck"}
    }
    possibly_stuck_binding_ids = [
        item.id
        for item in running_bindings
        if activity_timestamp_is_stale(native_activity[item.openhands_conversation_id].updated_at)
    ]
    running_binding_ids = {item.id for item in running_bindings}
    attention_binding_ids = (
        set(possibly_stuck_binding_ids)
        | {item.id for item in bindings if item.openhands_conversation_id in failed_native_ids}
    ) - ({active_binding_id} if active_binding_id else set())
    for item in bindings:
        activity = native_activity.get(item.openhands_conversation_id)
        is_running = item.id in running_binding_ids
        is_background = item.id != active_binding_id
        if is_running:
            item.terminal_reconciliation_pending = False
        elif item.activity_was_running:
            if is_background:
                item.terminal_reconciliation_pending = True
            else:
                item.activity_was_running = False
        if item.terminal_reconciliation_pending and is_background and not is_running:
            result = read_activity_completion(runtime, _handle(db, item))
            if (
                result is not None
                and result.status == "COMPLETED"
                and result.completion_event_kind == "ASSISTANT_MESSAGE"
                and result.completion_event_id is not None
                and result.final_message
            ):
                item.terminal_reconciliation_pending = False
                item.activity_was_running = False
                if item.last_notified_completion_event_id != result.completion_event_id:
                    item.unread = True
                    item.unread_origin = "MANUAL"
                    item.last_notified_completion_event_id = result.completion_event_id
                    item.final_reply_preview_event_id = result.completion_event_id
                    item.final_reply_preview_content = result.final_message
            elif result is not None and result.status in {"COMPLETED", "FAILED", "PAUSED"}:
                item.terminal_reconciliation_pending = False
                item.activity_was_running = False
            elif activity is not None and activity.execution_status in {"paused", "error", "stuck"}:
                item.terminal_reconciliation_pending = False
                item.activity_was_running = False
        if item.id in attention_binding_ids:
            # Preserve MANUAL unread and an explicit SYSTEM acknowledgement
            # (SYSTEM + unread=False). Otherwise an active native abnormality
            # is a server-owned SYSTEM unread fact.
            if not item.unread and item.unread_origin != "SYSTEM":
                item.unread = True
                item.unread_origin = "SYSTEM"
        elif not item.unread and item.unread_origin == "SYSTEM":
            item.unread_origin = None
        if activity is not None and item.activity_was_running != is_running:
            item.activity_was_running = is_running
    db.flush()
    condensing_binding_ids = [
        item.id
        for item in bindings
        if latest_condensation_task.get(item.id, (None, None, None))[1]
        in {TaskState.PENDING, TaskState.RUNNING}
    ]
    condensation_failed_binding_ids = [
        item.id
        for item in bindings
        if latest_condensation_task.get(item.id, (None, None, None))[1] == TaskState.DEAD
    ]
    child_summaries, child_states = child_activity.reconcile(
        db,
        bindings,
        native_activity,
        active_binding_id=active_binding_id,
        active_child_id=active_child_id,
    )
    child_activity_parent_ids = {
        binding_id
        for binding_id, summary in child_summaries.items()
        if summary["running"] or summary["unread"] or summary["condensing"] or summary["pending"]
    }
    activity_binding_ids = (
        running_binding_ids | set(condensing_binding_ids) | child_activity_parent_ids
    )
    activity_bindings = [
        item for item in bindings if item.id in activity_binding_ids or item.unread
    ] + deleting
    child_summaries.update(child_activity.summaries(db, deleting))
    return {
        "conversations": [
            {**_node_session_dict(db, item), "child_summary": child_summaries[item.id]}
            for item in activity_bindings
        ],
        "deleting_binding_ids": [item.id for item in deleting],
        "child_activity_parent_binding_ids": sorted(child_activity_parent_ids),
        "child_activity": child_states,
        "running_binding_ids": [item.id for item in running_bindings],
        "condensing_binding_ids": condensing_binding_ids,
        "condensation_failed_binding_ids": condensation_failed_binding_ids,
        "condensation_tasks": [
            {
                "binding_id": item.id,
                "task_id": task_id,
                "state": state,
                "failure_reason": failure_reason,
            }
            for item in bindings
            if (task := latest_condensation_task.get(item.id)) is not None
            for task_id, state, failure_reason in [task]
        ],
        "possibly_stuck_binding_ids": possibly_stuck_binding_ids,
        "failed_binding_ids": [
            item.id for item in bindings if item.openhands_conversation_id in failed_native_ids
        ],
    }


def list_node_session_page(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    cursor: str | None = None,
    limit: int = 5,
    work_directory_id: str | None = None,
) -> dict[str, Any]:
    """Read one bounded page for the current node-Attempt session host."""

    agent_sessions.resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        require_start_permission=False,
    )
    query = select(AgentConversationBinding).where(
        AgentConversationBinding.host_kind == _FLOW_NODE,
        AgentConversationBinding.flow_run_id == flow_run_id,
        or_(
            AgentConversationBinding.node_attempt_id == attempt_id,
            and_(
                AgentConversationBinding.node_attempt_id.is_(None),
                AgentConversationBinding.conversation_scope_id == attempt_id,
            ),
        ),
        AgentConversationBinding.lifecycle.in_(("ACTIVE", "DELETE_PENDING")),
        ordinary_conversation_clause(),
        ~AgentConversationBinding.create_idempotency_key.like("gate-sidecar:%"),
    )
    if work_directory_id is None:
        query = query.where(AgentConversationBinding.work_directory_version_id.is_(None))
    else:
        query = query.where(
            AgentConversationBinding.work_directory_version_id.in_(
                select(AgentWorkDirectoryVersion.id)
                .join(
                    agent_workspace_host.AgentWorkDirectory,
                    agent_workspace_host.AgentWorkDirectory.id
                    == AgentWorkDirectoryVersion.work_directory_id,
                )
                .where(
                    AgentWorkDirectoryVersion.work_directory_id == work_directory_id,
                    agent_workspace_host.AgentWorkDirectory.flow_run_id == flow_run_id,
                    agent_workspace_host.AgentWorkDirectory.node_attempt_id == attempt_id,
                )
            )
        )
    if cursor:
        created_at, binding_id = _decode_node_session_page_cursor(cursor)
        query = query.where(
            or_(
                AgentConversationBinding.created_at < created_at,
                and_(
                    AgentConversationBinding.created_at == created_at,
                    AgentConversationBinding.id < binding_id,
                ),
            )
        )
    items = list(
        db.scalars(
            query.order_by(
                AgentConversationBinding.created_at.desc(),
                AgentConversationBinding.id.desc(),
            ).limit(limit + 1)
        )
    )
    has_more = len(items) > limit
    page_items = items[:limit]
    return {
        "items": _node_session_page_dicts(db, page_items),
        "next_cursor": _node_session_page_cursor(page_items[-1])
        if has_more and page_items
        else None,
    }


def get_node_session_view(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, Any]:
    agent_sessions.resolve_flow_node_session_host(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, require_start_permission=False
    )
    guard_main_route(
        db,
        host_kind=_FLOW_NODE,
        host_id=flow_run_id,
        binding_id=binding_id,
        conversation_scope_id=attempt_id,
    )
    item = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    _capture_binding_usage(db, item)
    return _node_session_dict(db, item)


def set_node_session_pinned(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    pinned: bool,
) -> dict[str, Any]:
    item = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        lock=True,
    )
    item.pinned = pinned
    db.flush()
    return _node_session_dict(db, item)


def set_node_session_unread(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    unread: bool,
    unread_origin: str | None = None,
) -> dict[str, Any]:
    item = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        lock=True,
    )
    origin = unread_origin
    if origin not in {None, "MANUAL", "SYSTEM"}:
        raise DomainError("NODE_SESSION_UNREAD_ORIGIN_INVALID", "未读来源无效")
    if unread and origin is None:
        origin = "MANUAL"
    db.execute(
        update(AgentConversationBinding)
        .where(AgentConversationBinding.id == item.id)
        .values(
            unread=unread,
            unread_origin=origin,
            final_reply_preview_event_id=None,
            final_reply_preview_content=None,
            updated_at=item.updated_at,
        )
    )
    db.refresh(item)
    return _node_session_dict(db, item)


def list_conversations(db: Session, attempt_id: str) -> list[dict[str, Any]]:
    """List the FlowRun's locators; an Attempt is context, never the owner."""

    attempt = _attempt(db, attempt_id)
    _, run, _ = _attempt_context(db, attempt)
    items = db.scalars(
        select(AgentConversationBinding)
        .where(
            AgentConversationBinding.host_kind == _FLOW_NODE,
            AgentConversationBinding.flow_run_id == run.id,
            AgentConversationBinding.lifecycle.in_(("ACTIVE", "DELETE_PENDING")),
            ordinary_conversation_clause(),
            ~AgentConversationBinding.create_idempotency_key.like("gate-sidecar:%"),
        )
        .order_by(
            AgentConversationBinding.updated_at.desc(),
            AgentConversationBinding.created_at.desc(),
            AgentConversationBinding.id.desc(),
        )
    )
    return [_binding_dict(item) for item in items]


def list_node_conversations(
    db: Session, *, flow_run_id: str, attempt_id: str
) -> list[dict[str, Any]]:
    """List FlowRun-owned sessions through one verified node entry."""

    agent_sessions.resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        require_start_permission=False,
    )
    items = db.scalars(
        select(AgentConversationBinding)
        .where(
            AgentConversationBinding.host_kind == _FLOW_NODE,
            AgentConversationBinding.flow_run_id == flow_run_id,
            AgentConversationBinding.lifecycle.in_(("ACTIVE", "DELETE_PENDING")),
            ordinary_conversation_clause(),
            ~AgentConversationBinding.create_idempotency_key.like("gate-sidecar:%"),
        )
        .order_by(
            AgentConversationBinding.updated_at.desc(),
            AgentConversationBinding.created_at.desc(),
            AgentConversationBinding.id.desc(),
        )
    )
    return [_binding_dict(item) for item in items]


def get_node_conversation(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, Any]:
    item = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
    )
    return _binding_dict(item)


def patch_node_conversation(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str, title: str
) -> dict[str, Any]:
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    item = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        lock=True,
    )
    item.display_title = title.strip() or None
    item.last_connected_at = now()
    finish(db)
    return _binding_dict(item)


def list_flow_run_conversations(db: Session, flow_run_id: str) -> list[dict[str, Any]]:
    if db.get(FlowRun, flow_run_id) is None:
        raise not_found("flow_run", flow_run_id)
    items = db.scalars(
        select(AgentConversationBinding)
        .where(
            AgentConversationBinding.host_kind == _FLOW_NODE,
            AgentConversationBinding.flow_run_id == flow_run_id,
            AgentConversationBinding.lifecycle.in_(("ACTIVE", "DELETE_PENDING")),
            ordinary_conversation_clause(),
            ~AgentConversationBinding.create_idempotency_key.like("gate-sidecar:%"),
        )
        .order_by(
            AgentConversationBinding.updated_at.desc(),
            AgentConversationBinding.created_at.desc(),
            AgentConversationBinding.id.desc(),
        )
    )
    return [_binding_dict(item) for item in items]


def get_conversation(db: Session, binding_id: str) -> dict[str, Any]:
    item = _binding(db, binding_id)
    item.last_connected_at = now()
    db.flush()
    _capture_binding_usage(db, item)
    return _binding_dict(item)


def get_flow_run_conversation(db: Session, flow_run_id: str, binding_id: str) -> dict[str, Any]:
    item = _binding_for_run(db, flow_run_id, binding_id)
    item.last_connected_at = now()
    db.flush()
    _capture_binding_usage(db, item)
    return _binding_dict(item)


def patch_conversation(db: Session, binding_id: str, title: str) -> dict[str, Any]:
    item = _binding(db, binding_id)
    item.display_title = title.strip() or None
    item.last_connected_at = now()
    finish(db)
    return _binding_dict(item)


def patch_flow_run_conversation(
    db: Session, flow_run_id: str, binding_id: str, title: str
) -> dict[str, Any]:
    _binding_for_run(db, flow_run_id, binding_id)
    return patch_conversation(db, binding_id, title)


def _create_native_conversation(
    db: Session,
    *,
    run: FlowRun,
    snapshot: RunSnapshot,
    title: str | None,
    idempotency_key: str,
    binding_id: str,
    node_run_id: str | None = None,
    attempt_id: str | None = None,
    work_directory_version_id: str | None = None,
    runtime_working_directory: str | None = None,
    session_config: FrozenSessionConfig | None = None,
    session_binding_id: str | None = None,
    detached_from_attempt: bool = False,
) -> dict[str, Any]:
    ensure_credential_sync_schema(db)
    if run.state == "CANCELLED" or (run.state == "COMPLETED" and not detached_from_attempt):
        raise DomainError(
            "FLOW_RUN_TERMINAL",
            "A completed or cancelled FlowRun cannot create Conversations",
            409,
            {"flow_run_id": run.id, "state": run.state},
        )
    count = db.scalar(
        select(func.count(AgentConversationBinding.id)).where(
            AgentConversationBinding.host_kind == _FLOW_NODE,
            AgentConversationBinding.flow_run_id == run.id,
        )
    )
    if int(count or 0) >= get_settings().conversation_limit_per_flow_run:
        raise DomainError("CONVERSATION_LIMIT_REACHED", "FlowRun conversation limit reached", 422)
    if (
        not run.environment_version_id
        or not snapshot.environment_version_id
        or snapshot.environment_version_id != run.environment_version_id
    ):
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED",
            "The FlowRun and Snapshot must share one frozen Environment Version",
            409,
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
    if not attempt_id:
        raise DomainError(
            "NODE_CONVERSATION_CONTEXT_REQUIRED",
            "A FlowRun Conversation must belong to a Node Attempt",
            409,
        )
    connection = sandboxes.active_node_runtime_connection(
        db, flow_run_id=run.id, node_attempt_id=attempt_id
    )
    record_working_directory = str(
        sandboxes.node_attempt_workspace_context(
            db, flow_run_id=run.id, node_attempt_id=attempt_id
        ).runtime_working_directory
    )
    host_root = _node_capability_root(
        db,
        flow_run_id=run.id,
        attempt_id=attempt_id,
        manifest_digest=snapshot.runtime_manifest_hash,
        relative_parts=("conversations", session_binding_id or binding_id),
    )
    working_directory = runtime_working_directory or record_working_directory
    item = reserve_flow_node_binding(
        db,
        runtime_session_id=connection.runtime_session_id,
        flow_run_id=run.id,
        node_run_id=None if detached_from_attempt else node_run_id,
        node_attempt_id=None if detached_from_attempt else attempt_id,
        working_directory=working_directory,
        create_idempotency_key=idempotency_key,
        display_title=title,
        work_directory_version_id=work_directory_version_id,
        conversation_scope_id=attempt_id if detached_from_attempt else None,
        config=session_config,
        binding_id=session_binding_id,
    )
    config = config_from_binding(db, item)
    provider = provider_for_config(db, config)
    memory_enabled = _materialize_conversation_memory(
        db,
        run=run,
        snapshot=snapshot,
        attempt_id=attempt_id,
        config=config,
    )
    if host_root.name != item.id:
        host_root = _node_capability_root(
            db,
            flow_run_id=run.id,
            attempt_id=attempt_id,
            manifest_digest=snapshot.runtime_manifest_hash,
            relative_parts=("conversations", item.id),
        )
    runtime_root = Path(
        sandboxes.openhands_flow_run_capability_path(
            snapshot.runtime_manifest_hash, "conversations", item.id
        )
    )
    agent_spec = build_agent_spec(
        config,
        provider=provider,
        binding_id=item.id,
        working_directory=working_directory,
        host_root=host_root,
        runtime_root=runtime_root,
        runtime_server_identity=server_identity,
        protocol_profile=environment.runtime_protocol_profile,
        llm_timeout_policy=llm_timeout_policy_for_flow_run_protocol_profile(
            environment.runtime_protocol_profile
        ),
        system_message_suffix_append="\n\n".join(
            part
            for part in (
                _node_context_suffix(db, snapshot=snapshot, attempt_id=attempt_id),
                credentials_for_agent(db)[1],
            )
            if part
        ),
        load_memory=memory_enabled,
    )
    from flowweave.modules.agent_sessions.application.child_parent import attach_parent_capability

    if environment.runtime_protocol_profile in {"OH_FW_V3", "OH_FW_V4", "OH_FW_V5"}:
        agent_spec = attach_parent_capability(
            db,
            item,
            agent_spec,
            profile=environment.runtime_protocol_profile,
            identity=server_identity,
            generation=connection.generation,
            runtime_image_digest=environment.image_digest,
            runtime_manifest=snapshot.runtime_manifest_json or {},
            expected_manifest_digest=snapshot.runtime_manifest_hash,
        )
    request = build_runtime_request(
        db,
        flow_run_id=run.id,
        runtime_manifest_hash=snapshot.runtime_manifest_hash,
        attempt_id=binding_id,
        execution_key=f"flow-run:{run.id}:conversation:create",
        node={},
        bindings=[],
        workspace_ref=working_directory,
        interaction_mode="COLLABORATION",
        environment_image=environment.image_digest,
        environment_id=environment.environment_id,
        environment_version_id=environment.id,
        environment_version_no=environment.version_no,
        agent_spec=agent_spec,
        conversation_id=item.openhands_conversation_id,
        node_attempt_id=attempt_id,
    )
    conversation_secrets, _credential_context = credentials_for_agent(db)
    request = replace(
        request,
        workspace_ref=working_directory,
        runtime_sandbox_id=connection.managed_runtime_id,
        runtime_resource_name=connection.resource_name,
        runtime_base_url=f"http://{connection.resource_name}:8000",
        conversation_secrets={**request.conversation_secrets, **conversation_secrets},
    )
    if environment.runtime_protocol_profile in {"OH_FW_V4", "OH_FW_V5"}:
        db.commit()
    handle = get_runtime().create_conversation(request)
    if handle.conversation_id != item.openhands_conversation_id:
        raise DomainError("AGENT_CONVERSATION_IDENTITY_DRIFT", "会话身份校验失败", 409)
    get_runtime().reload_conversation(handle)
    if detached_from_attempt:
        item.lifecycle = "ACTIVE"
        item.last_connected_at = now()
    else:
        item = bind_openhands_conversation(
            db,
            flow_run_id=run.id,
            openhands_conversation_id=handle.conversation_id,
            display_label=title,
            binding_id=binding_id,
            node_run_id=node_run_id,
            node_attempt_id=attempt_id,
            working_directory=working_directory,
            work_directory_version_id=work_directory_version_id,
        )
    record_initial_credential_sync(db, item)
    db.add(
        HumanAction(
            flow_run_id=run.id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            action_type="CREATE_FLOW_RUN_CONVERSATION",
            idempotency_key=idempotency_key,
            payload_json={"binding_id": item.id},
        )
    )
    finish(db)
    return _binding_dict(item)


def create_conversation(
    db: Session,
    attempt_id: str,
    payload: ConversationCreateWrite,
    idempotency_key: str,
    *,
    host: agent_sessions.FlowNodeSessionHost | None = None,
    session_config: FrozenSessionConfig | None = None,
    detached_from_attempt: bool = False,
) -> dict[str, Any]:
    """Create one OpenHands-native Conversation in the FlowRun Runtime.

    No platform Conversation row is created before or after the Runtime call.
    The only durable content-plane fact is the returned OpenHands identity.
    """

    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        binding_id = str((existing.payload_json or {}).get("binding_id") or "")
        if binding_id:
            return get_conversation(db, binding_id)
        raise conflict("conversation creation outcome is unavailable")

    attempt = _attempt(db, attempt_id)
    node_run, run, snapshot = _attempt_context(db, attempt)
    current_run = db.get(FlowRun, run.id)
    if current_run is None:
        raise not_found("flow_run", run.id)
    run = current_run
    if attempt.state_version != payload.expected_attempt_state_version:
        raise conflict(
            "attempt was modified",
            expected=payload.expected_attempt_state_version,
            actual=attempt.state_version,
        )
    if host is not None:
        if host.attempt_id != attempt.id or host.flow_run_id != run.id:
            raise DomainError(
                "NODE_CONVERSATION_CONTEXT_MISMATCH",
                "The selected node Attempt does not belong to this FlowRun",
                409,
                {"flow_run_id": run.id, "node_attempt_id": attempt.id},
            )
    # The FlowRun project root stays shared, while optional logical work
    # directories are owned by this Attempt and cannot be selected by another
    # node entry.
    work_directory_version_id, runtime_working_directory = (
        agent_workspace_host.flow_run_conversation_work_directory_context(
            db, run.id, attempt.id, payload.work_directory_id
        )
    )
    request_owner_id = str(uuid4())
    return _create_native_conversation(
        db,
        run=run,
        snapshot=snapshot,
        title=payload.title,
        idempotency_key=idempotency_key,
        binding_id=request_owner_id,
        node_run_id=node_run.id,
        attempt_id=attempt.id,
        work_directory_version_id=work_directory_version_id,
        runtime_working_directory=runtime_working_directory,
        session_config=session_config,
        detached_from_attempt=detached_from_attempt,
    )


def create_flow_run_conversation(
    db: Session,
    flow_run_id: str,
    payload: FlowRunConversationCreateWrite,
    idempotency_key: str,
    *,
    session_config: FrozenSessionConfig | None = None,
) -> dict[str, Any]:
    """Create a Conversation only from an explicitly selected node Attempt."""

    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        binding_id = str((existing.payload_json or {}).get("binding_id") or "")
        if binding_id:
            return get_conversation(db, binding_id)
        raise conflict("conversation creation outcome is unavailable")
    requested_attempt = _attempt(db, payload.node_attempt_id)
    detached_from_attempt = requested_attempt.state == AttemptState.ACCEPTED
    host = agent_sessions.resolve_flow_node_session_host(
        db,
        flow_run_id=flow_run_id,
        attempt_id=payload.node_attempt_id,
        require_start_permission=not detached_from_attempt,
        ensure_startable_runtime=detached_from_attempt,
    )
    attempt = _attempt(db, host.attempt_id)
    create_kwargs: dict[str, Any] = {"host": host}
    if session_config is not None:
        create_kwargs["session_config"] = session_config
    return create_conversation(
        db,
        attempt.id,
        ConversationCreateWrite(
            title=payload.title,
            expected_attempt_state_version=attempt.state_version,
            work_directory_id=payload.work_directory_id,
        ),
        idempotency_key,
        **create_kwargs,
        detached_from_attempt=detached_from_attempt,
    )


def create_node_conversation(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    title: str | None,
    work_directory_id: str | None,
    idempotency_key: str,
    session_config: FrozenSessionConfig | None = None,
) -> dict[str, Any]:
    """Create through the node-host route contract."""

    return create_flow_run_conversation(
        db,
        flow_run_id,
        FlowRunConversationCreateWrite(
            node_attempt_id=attempt_id,
            title=title,
            work_directory_id=work_directory_id,
        ),
        idempotency_key,
        session_config=session_config,
    )


def _node_bootstrap_command(
    db: Session, *, flow_run_id: str, attempt_id: str, idempotency_key: str
) -> tuple[AgentConversationBinding | None, AgentConversationCommand | None]:
    binding = db.scalar(
        select(AgentConversationBinding)
        .where(AgentConversationBinding.create_idempotency_key == idempotency_key)
        .with_for_update()
    )
    if binding is None:
        return None, None
    require_ordinary_binding(db, binding)
    if (
        binding.host_kind != _FLOW_NODE
        or binding.flow_run_id != flow_run_id
        or binding.node_attempt_id != attempt_id
    ):
        raise DomainError("AGENT_CONVERSATION_COMMAND_CONFLICT", "会话创建请求冲突", 409)
    command = db.scalar(
        select(AgentConversationCommand)
        .where(
            AgentConversationCommand.binding_id == binding.id,
            AgentConversationCommand.command_type == "CREATE",
        )
        .with_for_update()
    )
    if command is None:
        raise DomainError("AGENT_CONVERSATION_BOOTSTRAP_INVALID", "会话创建命令数据不完整", 409)
    return binding, command


def _delete_node_bootstrap_reservation(
    db: Session, binding: AgentConversationBinding, command: AgentConversationCommand
) -> None:
    """Remove a definitively failed node bootstrap before it becomes visible."""

    db.execute(
        delete(AgentConversationMessageAttachment).where(
            AgentConversationMessageAttachment.binding_id == binding.id
        )
    )
    db.execute(
        delete(AgentConversationCapability).where(
            AgentConversationCapability.binding_id == binding.id
        )
    )
    db.delete(command)
    db.flush()
    db.delete(binding)
    db.commit()


def _activate_node_bootstrap(
    db: Session,
    *,
    binding: AgentConversationBinding,
    command: AgentConversationCommand,
    initial_event_id: str | None,
    content: str,
    attachments: tuple[dict[str, str | int], ...],
) -> dict[str, Any]:
    binding.initial_user_event_id = initial_event_id
    binding.display_title = normalized_first_sentence(content)
    binding.title_state = "PENDING"
    binding.lifecycle = "ACTIVE"
    activated_at = now()
    binding.last_message_at = activated_at
    binding.last_connected_at = activated_at
    binding.updated_at = activated_at
    command.state = "SUCCEEDED"
    command.updated_at = binding.updated_at
    if initial_event_id is not None:
        record_message_attachments(db, binding, initial_event_id, content, attachments)
    enqueue_title_task(db, binding, content)
    db.add(
        HumanAction(
            flow_run_id=binding.flow_run_id,
            node_run_id=binding.node_run_id,
            attempt_id=binding.node_attempt_id,
            action_type="CREATE_FLOW_RUN_CONVERSATION",
            idempotency_key=binding.create_idempotency_key,
            payload_json={"binding_id": binding.id},
        )
    )
    db.commit()
    return {
        "conversation": _node_session_dict(db, binding),
        "accepted": True,
        "cursor": initial_event_id,
        "event_id": initial_event_id,
    }


def _create_or_reload_node_bootstrap(
    db: Session,
    *,
    binding: AgentConversationBinding,
    run: FlowRun,
    snapshot: RunSnapshot,
    allow_existing: bool,
) -> tuple[RuntimeHandle, str | None]:
    """Create one reserved native Conversation, or recover its fixed UUID."""

    ensure_credential_sync_schema(db)
    if (
        not run.environment_version_id
        or not snapshot.environment_version_id
        or snapshot.environment_version_id != run.environment_version_id
    ):
        raise DomainError(
            "RUN_ENVIRONMENT_REQUIRED",
            "The FlowRun and Snapshot must share one frozen Environment Version",
            409,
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
    if not binding.node_attempt_id:
        raise DomainError(
            "RUNTIME_CONVERSATION_SESSION_DRIFT",
            "The Conversation reservation has no Node Attempt Runtime owner",
            409,
        )
    connection = sandboxes.active_node_runtime_connection(
        db, flow_run_id=run.id, node_attempt_id=binding.node_attempt_id
    )
    host_root = _node_capability_root(
        db,
        flow_run_id=run.id,
        attempt_id=binding.node_attempt_id,
        manifest_digest=snapshot.runtime_manifest_hash,
        relative_parts=("conversations", binding.id),
    )
    if connection.runtime_session_id != binding.runtime_session_id:
        raise DomainError(
            "RUNTIME_CONVERSATION_SESSION_DRIFT",
            "The Conversation reservation no longer matches the FlowRun Runtime Session",
            409,
        )
    handle = RuntimeHandle(
        job_id=f"env-chat:{connection.resource_name}",
        conversation_id=binding.openhands_conversation_id,
        runtime_resource_id=connection.managed_runtime_id,
        runtime_resource_name=connection.resource_name,
        workspace_root=str(
            sandboxes.node_attempt_workspace_context(
                db, flow_run_id=run.id, node_attempt_id=binding.node_attempt_id
            ).runtime_working_directory
        ),
        protocol_profile=connection.protocol_profile.value,
    )
    runtime = get_runtime()
    if allow_existing:
        try:
            identity = runtime.reload_conversation(handle)
        except DomainError as exc:
            if exc.code != "RUNTIME_CONVERSATION_MISSING":
                raise
        else:
            return handle, identity.event_id

    working_directory = binding.working_directory or str(_RUNTIME_PROJECT)
    config = config_from_binding(db, binding)
    provider = provider_for_config(db, config)
    memory_enabled = _materialize_conversation_memory(
        db,
        run=run,
        snapshot=snapshot,
        attempt_id=binding.node_attempt_id,
        config=config,
    )
    runtime_root = Path(
        sandboxes.openhands_flow_run_capability_path(
            snapshot.runtime_manifest_hash, "conversations", binding.id
        )
    )
    agent_spec = build_agent_spec(
        config,
        provider=provider,
        binding_id=binding.id,
        working_directory=working_directory,
        host_root=host_root,
        runtime_root=runtime_root,
        runtime_server_identity=server_identity,
        protocol_profile=environment.runtime_protocol_profile,
        llm_timeout_policy=llm_timeout_policy_for_flow_run_protocol_profile(
            environment.runtime_protocol_profile
        ),
        system_message_suffix_append="\n\n".join(
            part
            for part in (
                _node_context_suffix(db, snapshot=snapshot, attempt_id=binding.node_attempt_id),
                credentials_for_agent(db)[1],
            )
            if part
        ),
        load_memory=memory_enabled,
    )
    from flowweave.modules.agent_sessions.application.child_parent import attach_parent_capability

    if environment.runtime_protocol_profile in {"OH_FW_V3", "OH_FW_V4", "OH_FW_V5"}:
        agent_spec = attach_parent_capability(
            db,
            binding,
            agent_spec,
            profile=environment.runtime_protocol_profile,
            identity=server_identity,
            generation=connection.generation,
            runtime_image_digest=environment.image_digest,
            runtime_manifest=snapshot.runtime_manifest_json or {},
            expected_manifest_digest=snapshot.runtime_manifest_hash,
        )
    request = build_runtime_request(
        db,
        flow_run_id=run.id,
        runtime_manifest_hash=snapshot.runtime_manifest_hash,
        attempt_id=binding.id,
        execution_key=f"flow-run:{run.id}:conversation:create",
        node={},
        bindings=[],
        workspace_ref=working_directory,
        interaction_mode="COLLABORATION",
        environment_image=environment.image_digest,
        environment_id=environment.environment_id,
        environment_version_id=environment.id,
        environment_version_no=environment.version_no,
        agent_spec=agent_spec,
        conversation_id=binding.openhands_conversation_id,
        node_attempt_id=binding.node_attempt_id,
    )
    conversation_secrets, _credential_context = credentials_for_agent(db)
    request = replace(
        request,
        workspace_ref=working_directory,
        runtime_sandbox_id=connection.managed_runtime_id,
        runtime_resource_name=connection.resource_name,
        runtime_base_url=f"http://{connection.resource_name}:8000",
        conversation_secrets={**request.conversation_secrets, **conversation_secrets},
    )
    if environment.runtime_protocol_profile in {"OH_FW_V4", "OH_FW_V5"}:
        db.commit()
    created = runtime.create_conversation(request)
    if created.conversation_id != binding.openhands_conversation_id:
        raise DomainError("AGENT_CONVERSATION_IDENTITY_DRIFT", "会话身份校验失败", 409)
    identity = runtime.reload_conversation(handle)
    record_initial_credential_sync(db, binding)
    return handle, identity.event_id


def bootstrap_node_conversation(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    content: str,
    attachments: tuple[dict[str, str | int], ...],
    references: tuple[dict[str, str], ...] = (),
    workspace_references: tuple[dict[str, str], ...] = (),
    annotations: tuple[dict[str, Any], ...] = (),
    goal_objective: str | None = None,
    legacy_image_urls: tuple[str, ...] = (),
    conversation_id: str | None,
    work_directory_id: str | None,
    idempotency_key: str,
    session_config: FrozenSessionConfig | None = None,
) -> dict[str, Any]:
    """Lazily create a node Conversation and durably reconcile its first event."""

    text = content.strip()
    normalized_goal_objective = goal_objective.strip() if goal_objective else None
    if normalized_goal_objective and (
        attachments or references or workspace_references or annotations or legacy_image_urls
    ):
        raise DomainError(
            "AGENT_GOAL_CONTEXT_UNSUPPORTED",
            "目标模式暂不支持附件、引用或批注；请先移除这些内容后启动",
            422,
        )
    if normalized_goal_objective and text != normalized_goal_objective:
        raise DomainError("AGENT_GOAL_OBJECTIVE_MISMATCH", "目标内容必须与首条消息一致", 422)
    if references:
        raise DomainError(
            "AGENT_CONVERSATION_REFERENCE_UNAVAILABLE",
            "新会话首条消息不能引用尚未存在的会话内容",
            422,
        )
    if (
        not text
        and not attachments
        and not references
        and not workspace_references
        and not annotations
        and not legacy_image_urls
    ):
        raise DomainError("AGENT_MESSAGE_EMPTY", "消息不能为空", 422)
    try:
        binding_id = str(UUID(conversation_id)) if conversation_id else str(uuid4())
    except ValueError as exc:
        raise DomainError("AGENT_CONVERSATION_ID_INVALID", "会话标识无效", 422) from exc
    validate_attachment_owners(binding_id, attachments)
    if legacy_image_urls:
        for value in legacy_image_urls:
            if not value.startswith("data:image/"):
                raise DomainError("AGENT_ATTACHMENT_INVALID", "图片附件无效", 422)
            base64.b64decode(value.partition(",")[2], validate=True)
    workspace_references = agent_workspace_host.validate_flow_run_workspace_references(
        db,
        flow_run_id,
        attempt_id,
        validated_workspace_references(workspace_references),
        work_directory_id=work_directory_id,
    )
    prompt, image_urls = message_payload(text, attachments, (), workspace_references, annotations)
    if legacy_image_urls:
        image_urls = legacy_image_urls
    agent_sessions.resolve_flow_node_session_host(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, require_start_permission=True
    )
    attempt = _attempt(db, attempt_id)
    node_run, run, snapshot = _attempt_context(db, attempt)
    binding, command = _node_bootstrap_command(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        idempotency_key=idempotency_key,
    )
    if binding is not None and command is not None:
        if binding.lifecycle == "ACTIVE" and (
            binding.initial_user_event_id is not None or normalized_goal_objective is not None
        ):
            return {
                "conversation": _node_session_dict(db, binding),
                "accepted": True,
                "cursor": binding.initial_user_event_id,
                "event_id": binding.initial_user_event_id,
            }
        if command.state == "AMBIGUOUS":
            try:
                reconciled = initial_user_event_id(
                    _handle(db, binding.id), binding.bootstrap_parent_event_id
                )
            except DomainError:
                reconciled = None
            if reconciled is not None:
                return _activate_node_bootstrap(
                    db,
                    binding=binding,
                    command=command,
                    initial_event_id=reconciled,
                    content=text,
                    attachments=attachments,
                )
            raise DomainError(
                "AGENT_BOOTSTRAP_DELIVERY_AMBIGUOUS",
                "首条消息正在安全对账，请稍后重试；系统不会重复发送",
                504,
                {"binding_id": binding.id},
            )
        if binding.lifecycle != "PROVISIONING" or command.state != "PENDING":
            raise DomainError("AGENT_CONVERSATION_PROVISIONING", "会话创建仍在处理中", 409)
        command.attempt_count += 1
        db.commit()
        allow_existing = True
    else:
        count = db.scalar(
            select(func.count(AgentConversationBinding.id)).where(
                AgentConversationBinding.host_kind == _FLOW_NODE,
                AgentConversationBinding.flow_run_id == run.id,
            )
        )
        if int(count or 0) >= get_settings().conversation_limit_per_flow_run:
            raise DomainError(
                "CONVERSATION_LIMIT_REACHED", "FlowRun conversation limit reached", 422
            )
        work_directory_version_id, working_directory = (
            agent_workspace_host.flow_run_conversation_work_directory_context(
                db, run.id, attempt.id, work_directory_id
            )
        )
        connection = sandboxes.active_node_runtime_connection(
            db, flow_run_id=run.id, node_attempt_id=attempt.id
        )
        binding = reserve_flow_node_binding(
            db,
            runtime_session_id=connection.runtime_session_id,
            flow_run_id=run.id,
            node_run_id=node_run.id,
            node_attempt_id=attempt.id,
            working_directory=working_directory,
            create_idempotency_key=idempotency_key,
            work_directory_version_id=work_directory_version_id,
            config=session_config,
            binding_id=binding_id,
        )
        command = AgentConversationCommand(
            workspace_id=None,
            host_kind=_FLOW_NODE,
            host_id=run.id,
            binding_id=binding.id,
            command_type="CREATE",
            idempotency_key=idempotency_key,
            attempt_count=1,
        )
        db.add(command)
        db.commit()
        allow_existing = False

    try:
        handle, previous_event_id = _create_or_reload_node_bootstrap(
            db,
            binding=binding,
            run=run,
            snapshot=snapshot,
            allow_existing=allow_existing,
        )
        binding.bootstrap_parent_event_id = previous_event_id
        db.commit()
    except DomainError as exc:
        if exc.details.get("outcome_unknown") is True:
            command.last_error_code = exc.code
            command.failure_summary = "Conversation creation requires retry with the original UUID"
            db.commit()
            raise DomainError(
                "AGENT_BOOTSTRAP_CREATION_AMBIGUOUS",
                "会话创建结果不确定，请使用同一请求标识重试",
                504,
            ) from exc
        try:
            context = sandboxes.node_attempt_workspace_context(
                db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
            )
            delete_owned_attachment_files(
                context.host_working_directory,
                str(context.runtime_working_directory),
                binding.id,
            )
        except DomainError:
            pass
        _delete_node_bootstrap_reservation(db, binding, command)
        raise

    runtime = get_runtime()
    if normalized_goal_objective:
        try:
            runtime.start_goal(handle, normalized_goal_objective, 3)
        except DomainError:
            try:
                context = sandboxes.node_attempt_workspace_context(
                    db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
                )
                delete_owned_attachment_files(
                    context.host_working_directory,
                    str(context.runtime_working_directory),
                    binding.id,
                )
            except DomainError:
                pass
            try:
                runtime.delete_conversation(handle)
            except DomainError:
                pass
            _delete_node_bootstrap_reservation(db, binding, command)
            raise
        return _activate_node_bootstrap(
            db,
            binding=binding,
            command=command,
            initial_event_id=None,
            content=normalized_goal_objective,
            attachments=(),
        )
    try:
        delivered = runtime.send_message(handle, prompt, image_urls)
    except DomainError as exc:
        if exc.details.get("outcome_unknown") is True:
            # Delivery may have succeeded before the transport failed; retain
            # the native observation before identity reconciliation.
            _observe_task_watchdogs_after_send(db, binding, handle)
            try:
                reconciled = initial_user_event_id(handle, previous_event_id)
            except DomainError:
                reconciled = None
            if reconciled is not None:
                return _activate_node_bootstrap(
                    db,
                    binding=binding,
                    command=command,
                    initial_event_id=reconciled,
                    content=text,
                    attachments=attachments,
                )
            command.state = "AMBIGUOUS"
            command.last_error_code = exc.code
            command.failure_summary = (
                "First user event delivery requires native identity reconciliation"
            )
            db.commit()
            raise DomainError(
                "AGENT_BOOTSTRAP_DELIVERY_AMBIGUOUS",
                "首条消息正在安全对账，请稍后重试；系统不会重复发送",
                504,
                {"binding_id": binding.id},
            ) from exc
        try:
            context = sandboxes.node_attempt_workspace_context(
                db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
            )
            delete_owned_attachment_files(
                context.host_working_directory,
                str(context.runtime_working_directory),
                binding.id,
            )
        except DomainError:
            pass
        try:
            runtime.delete_conversation(handle)
        except DomainError:
            pass
        _delete_node_bootstrap_reservation(db, binding, command)
        raise
    _observe_task_watchdogs_after_send(db, binding, handle)
    try:
        initial_event_id = delivered.cursor or initial_user_event_id(handle, previous_event_id)
    except DomainError:
        initial_event_id = None
    if initial_event_id is None:
        command.state = "AMBIGUOUS"
        command.failure_summary = "First user event ID was unavailable after accepted delivery"
        db.commit()
        raise DomainError(
            "AGENT_BOOTSTRAP_DELIVERY_AMBIGUOUS",
            "首条消息正在安全对账，请稍后重试；系统不会重复发送",
            504,
            {"binding_id": binding.id},
        )
    return _activate_node_bootstrap(
        db,
        binding=binding,
        command=command,
        initial_event_id=initial_event_id,
        content=text,
        attachments=attachments,
    )


def record_attempt_input_attachments(
    db: Session,
    *,
    attempt_id: str,
    event_id: str,
    attachments: tuple[dict[str, Any], ...],
    workspace_root: str,
) -> None:
    """Project automatic-start FILE inputs onto the formal initial user event.

    A frozen Artifact input belongs to the Attempt, not to whichever native
    Conversation happens to be using that Attempt's record workspace.  This
    is deliberately different from an interactive user attachment, which
    remains private to its Conversation binding.  In particular, a gate
    sidecar has its own binding while sharing the same record root.
    """

    binding = agent_sessions.flow_node_binding_for_attempt(
        db, attempt_id, require_provisioning=False
    )
    normalized = validate_attempt_input_attachments(
        attempt_id, attachments, workspace_root=workspace_root
    )
    record_message_attachments(db, binding, event_id, "", normalized)


def validate_attempt_input_attachments(
    attempt_id: str,
    attachments: tuple[dict[str, Any], ...],
    *,
    workspace_root: str,
) -> tuple[dict[str, str | int], ...]:
    """Validate FILE Artifact inputs materialized for one record Attempt.

    The owner prefix is an opaque capability only for files FlowWeave writes
    while starting this exact Attempt.  It must never make a private upload
    from another Conversation reusable merely because both Conversations share
    a FlowRun Runtime.
    """

    normalized: list[dict[str, str | int]] = []
    for item in attachments:
        path = str(item.get("path") or "")
        matched = ATTACHMENT_PATH.fullmatch(path)
        if (
            matched is None
            or matched.group("owner") != attempt_id
            or matched.group("workspace_root") != workspace_root
        ):
            raise DomainError(
                "RUNTIME_ARTIFACT_ATTACHMENT_INVALID",
                "流程文件输入不属于当前执行记录",
                409,
            )
        normalized.append(
            {
                "path": path,
                "filename": str(item.get("filename") or "attachment"),
                "mime_type": str(item.get("mime_type") or "application/octet-stream"),
                "byte_size": int(item.get("byte_size") or 0),
            }
        )
    return tuple(normalized)


def _handle(
    db: Session,
    binding_id: str,
    *,
    cursor: str | None = None,
    history_cursor: str | None = None,
) -> RuntimeHandle:
    locator = binding_locator(db, binding_id)
    return active_runtime_handle(
        db,
        flow_run_id=locator.flow_run_id,
        openhands_conversation_id=locator.openhands_conversation_id,
        cursor=cursor,
        history_cursor=history_cursor,
        route_kind="COLLABORATION",
    )


def usage_reconciliation_handle(db: Session, binding: AgentConversationBinding) -> RuntimeHandle:
    """Resolve a node-session handle for Worker-only usage reconciliation."""

    return _handle(db, binding.id)


def _flow_run_handle(
    db: Session,
    flow_run_id: str,
    binding_id: str,
    *,
    cursor: str | None = None,
    history_cursor: str | None = None,
) -> RuntimeHandle:
    _binding_for_run(db, flow_run_id, binding_id)
    return _handle(db, binding_id, cursor=cursor, history_cursor=history_cursor)


def _capture_binding_usage(db: Session, binding: AgentConversationBinding) -> None:
    """Best-effort snapshot for the selected node-session locator."""

    try:
        batch = get_runtime().read_active_events(_handle(db, binding.id))
        usage_projection.capture(
            db, binding, batch.usage, stored_event_count=batch.stored_event_count
        )
    except Exception:
        # Runtime replacement or a transient transport failure must not make
        # a read-only locator unavailable. The next event read retries it.
        pass


def runtime_stream_details(db: Session, binding_id: str) -> tuple[str | None, RuntimeHandle]:
    return get_settings().runtime_adapter, _handle(db, binding_id)


def flow_run_runtime_stream_details(
    db: Session, flow_run_id: str, binding_id: str
) -> tuple[str | None, RuntimeHandle]:
    return get_settings().runtime_adapter, _flow_run_handle(db, flow_run_id, binding_id)


def terminal_resource_details(db: Session, binding_id: str) -> tuple[str, str]:
    handle = _handle(db, binding_id)
    if not handle.runtime_resource_id or not handle.runtime_resource_name:
        raise DomainError(
            "AGENT_TERMINAL_UNAVAILABLE",
            "This FlowRun Conversation has no active managed Runtime",
            409,
        )
    # This is an Agent Runtime, not an Environment setup container. Supplying
    # its Environment id switches the terminal controller to the setup
    # contract and rejects the required Runtime working directory.
    return handle.runtime_resource_name, handle.runtime_resource_id


def flow_run_terminal_resource_details(
    db: Session, flow_run_id: str, binding_id: str
) -> tuple[str, str]:
    _binding_for_run(db, flow_run_id, binding_id)
    return terminal_resource_details(db, binding_id)


def flow_run_terminal_details(
    db: Session, flow_run_id: str, binding_id: str
) -> tuple[str, str, str]:
    """Return the owned terminal and its Attempt-scoped working directory."""

    binding = _binding_for_run(db, flow_run_id, binding_id)
    resource_name, resource_id = terminal_resource_details(db, binding_id)
    if not binding.node_attempt_id:
        raise DomainError(
            "RUNTIME_WORKSPACE_INVALID",
            "The FlowRun Conversation has no Node Attempt workspace",
            409,
        )
    working_directory = str(
        sandboxes.node_attempt_workspace_context(
            db, flow_run_id=flow_run_id, node_attempt_id=binding.node_attempt_id
        ).runtime_working_directory
    )
    return resource_name, resource_id, working_directory


def read_conversation_events(
    db: Session,
    binding_id: str,
    *,
    cursor: str | None = None,
    history_cursor: str | None = None,
) -> dict[str, Any]:
    """Read a node Conversation and project its product-owned attachments."""

    binding = _binding(db, binding_id)
    batch = get_runtime().read_active_events(
        _handle(db, binding_id, cursor=cursor, history_cursor=history_cursor)
    )
    return _event_batch_dict(db, binding, batch)


def read_flow_run_conversation_events(
    db: Session,
    flow_run_id: str,
    binding_id: str,
    *,
    cursor: str | None = None,
    history_cursor: str | None = None,
    diagnostic_trigger: str | None = None,
) -> dict[str, Any]:
    binding = _binding_for_run(db, flow_run_id, binding_id)
    try:
        batch = get_runtime().read_active_events(
            _flow_run_handle(
                db, flow_run_id, binding_id, cursor=cursor, history_cursor=history_cursor
            )
        )
    except Exception as exc:
        log_conversation_diagnostic(
            operation="events",
            host_kind="flow_node",
            binding_id=binding_id,
            flow_run_id=flow_run_id,
            attempt_id=binding.node_attempt_id,
            request_cursor=cursor,
            history_cursor=history_cursor,
            trigger=diagnostic_trigger,
            outcome="error",
            error_kind=type(exc).__name__,
            force=True,
        )
        raise
    log_conversation_diagnostic(
        operation="events",
        host_kind="flow_node",
        binding_id=binding_id,
        flow_run_id=flow_run_id,
        attempt_id=binding.node_attempt_id,
        batch=batch,
        request_cursor=cursor,
        history_cursor=history_cursor,
        trigger=diagnostic_trigger,
    )
    return _event_batch_dict(db, binding, batch)


def read_node_conversation_events(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    cursor: str | None = None,
    history_cursor: str | None = None,
    diagnostic_trigger: str | None = None,
) -> dict[str, Any]:
    _binding_for_attempt(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    return read_flow_run_conversation_events(
        db,
        flow_run_id,
        binding_id,
        cursor=cursor,
        history_cursor=history_cursor,
        diagnostic_trigger=diagnostic_trigger,
    )


@dataclass(frozen=True, slots=True)
class PreparedFlowRunConversationEvents:
    flow_run_id: str
    attempt_id: str | None
    binding_id: str
    key: ConversationCacheKey
    handle: RuntimeHandle
    diagnostic_trigger: str | None


def prepare_flow_run_conversation_events(
    db: Session,
    flow_run_id: str,
    binding_id: str,
    *,
    cursor: str | None = None,
    history_cursor: str | None = None,
    diagnostic_trigger: str | None = None,
    attempt_id: str | None = None,
) -> PreparedFlowRunConversationEvents:
    binding = (
        _binding_for_attempt(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        )
        if attempt_id is not None
        else _binding_for_run(db, flow_run_id, binding_id)
    )
    handle = _flow_run_handle(
        db, flow_run_id, binding_id, cursor=cursor, history_cursor=history_cursor
    )
    principal = current_principal()
    return PreparedFlowRunConversationEvents(
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding.id,
        key=ConversationCacheKey(
            user_id=principal.user_id if principal is not None else binding.owner_user_id,
            host_kind=binding.host_kind,
            host_id=attempt_id if attempt_id is not None else flow_run_id,
            binding_id=binding.id,
            runtime_session_id=binding.runtime_session_id,
            runtime_generation=handle.runtime_resource_id,
            conversation_id=binding.openhands_conversation_id,
        ),
        handle=handle,
        diagnostic_trigger=diagnostic_trigger,
    )


def read_prepared_flow_run_conversation_events(
    prepared: PreparedFlowRunConversationEvents,
) -> RuntimeEventBatch:
    try:
        batch = get_runtime().read_active_events(prepared.handle)
    except Exception as exc:
        log_conversation_diagnostic(
            operation="events",
            host_kind="flow_node",
            binding_id=prepared.binding_id,
            flow_run_id=prepared.flow_run_id,
            attempt_id=prepared.attempt_id,
            request_cursor=prepared.handle.cursor,
            history_cursor=prepared.handle.history_cursor,
            trigger=prepared.diagnostic_trigger,
            outcome="error",
            error_kind=type(exc).__name__,
            force=True,
        )
        raise
    log_conversation_diagnostic(
        operation="events",
        host_kind="flow_node",
        binding_id=prepared.binding_id,
        flow_run_id=prepared.flow_run_id,
        attempt_id=prepared.attempt_id,
        batch=batch,
        request_cursor=prepared.handle.cursor,
        history_cursor=prepared.handle.history_cursor,
        trigger=prepared.diagnostic_trigger,
    )
    return batch


def project_prepared_flow_run_conversation_events(
    db: Session, prepared: PreparedFlowRunConversationEvents, batch: RuntimeEventBatch
) -> dict[str, Any]:
    binding = assert_prepared_flow_run_conversation_events_current(db, prepared)
    return _event_batch_dict(db, binding, batch)


def assert_prepared_flow_run_conversation_events_current(
    db: Session, prepared: PreparedFlowRunConversationEvents
) -> AgentConversationBinding:
    # Repeat the exact route authorization after I/O, before any attachments,
    # task controls or other product-owned projections are exposed.
    binding = (
        _binding_for_attempt(
            db,
            flow_run_id=prepared.flow_run_id,
            attempt_id=prepared.attempt_id,
            binding_id=prepared.binding_id,
        )
        if prepared.attempt_id is not None
        else _binding_for_run(db, prepared.flow_run_id, prepared.binding_id)
    )
    current = _flow_run_handle(db, prepared.flow_run_id, prepared.binding_id)
    if (
        binding.runtime_session_id != prepared.key.runtime_session_id
        or binding.openhands_conversation_id != prepared.key.conversation_id
        or binding.host_kind != prepared.key.host_kind
        or current.conversation_id != prepared.handle.conversation_id
        or current.runtime_resource_id != prepared.handle.runtime_resource_id
        or current.runtime_resource_name != prepared.handle.runtime_resource_name
        or current.workspace_root != prepared.handle.workspace_root
    ):
        raise DomainError(
            "AGENT_RUNTIME_REPLACEMENT_FENCED",
            "Agent Runtime generation 已变化，请重新读取会话",
            409,
        )
    return binding


@dataclass(frozen=True, slots=True)
class PreparedNodeConversationHydration:
    """A node-session hydration locator that survives a DB-free Runtime read."""

    flow_run_id: str
    attempt_id: str
    binding_id: str
    key: ConversationCacheKey
    handle: RuntimeHandle


def prepare_node_conversation_hydration(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
) -> PreparedNodeConversationHydration:
    """Authorize and locate a node session in a short DB transaction."""

    _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
    )
    binding = _binding_for_run(db, flow_run_id, binding_id)
    handle = _flow_run_handle(db, flow_run_id, binding_id)
    principal = current_principal()
    key = ConversationCacheKey(
        user_id=principal.user_id if principal is not None else binding.owner_user_id,
        host_kind=binding.host_kind,
        host_id=attempt_id,
        binding_id=binding.id,
        runtime_session_id=binding.runtime_session_id,
        runtime_generation=handle.runtime_resource_id,
        conversation_id=binding.openhands_conversation_id,
    )
    return PreparedNodeConversationHydration(
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding.id,
        key=key,
        handle=handle,
    )


def _assert_prepared_node_conversation_hydration_current(
    db: Session, prepared: PreparedNodeConversationHydration
) -> AgentConversationBinding:
    """Fence a node Runtime result against binding or generation drift."""

    binding = _binding_for_attempt(
        db,
        flow_run_id=prepared.flow_run_id,
        attempt_id=prepared.attempt_id,
        binding_id=prepared.binding_id,
    )
    current = _flow_run_handle(db, prepared.flow_run_id, prepared.binding_id)
    if (
        binding.runtime_session_id != prepared.key.runtime_session_id
        or binding.openhands_conversation_id != prepared.key.conversation_id
        or current.conversation_id != prepared.handle.conversation_id
        or current.runtime_resource_id != prepared.handle.runtime_resource_id
        or current.runtime_resource_name != prepared.handle.runtime_resource_name
    ):
        raise DomainError(
            "AGENT_RUNTIME_REPLACEMENT_FENCED",
            "Agent Runtime generation 已变化，请重新读取会话",
            409,
        )
    return binding


def read_prepared_node_conversation_hydration(
    prepared: PreparedNodeConversationHydration,
    cursor: str | None = None,
) -> tuple[RuntimeEventBatch, dict[str, int | float | str | bool | None], dict[str, bool | str]]:
    """Read the node OpenHands event window without holding a DB session."""

    runtime = get_runtime()
    try:
        batch = (
            runtime.read_active_events(replace(prepared.handle, cursor=cursor))
            if cursor
            else complete_latest_user_turn(runtime.read_active_events, prepared.handle)
        )
        context = hydration_context_snapshot(batch.context)
        readiness = (
            batch.readiness.as_dict()
            if batch.readiness is not None
            else runtime.input_readiness(prepared.handle).as_dict()
        )
        return batch, context, readiness
    except Exception as exc:
        log_conversation_diagnostic(
            operation="hydration",
            host_kind="flow_node",
            binding_id=prepared.binding_id,
            flow_run_id=prepared.flow_run_id,
            attempt_id=prepared.attempt_id,
            outcome="error",
            error_kind=type(exc).__name__,
            force=True,
        )
        raise


def project_prepared_node_conversation_hydration(
    db: Session,
    prepared: PreparedNodeConversationHydration,
    snapshot: tuple[
        RuntimeEventBatch,
        dict[str, int | float | str | bool | None],
        dict[str, bool | str],
    ],
) -> dict[str, Any]:
    """Fence and project a node batch after the DB-free Runtime read."""

    binding = _assert_prepared_node_conversation_hydration_current(db, prepared)
    batch, context, readiness = snapshot
    log_conversation_diagnostic(
        operation="hydration",
        host_kind="flow_node",
        binding_id=prepared.binding_id,
        flow_run_id=prepared.flow_run_id,
        attempt_id=prepared.attempt_id,
        batch=batch,
        readiness=readiness,
    )
    return {
        "events": _event_batch_dict(db, binding, batch),
        "context": context,
        "readiness": readiness,
    }


def node_conversation_cache_key(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> ConversationCacheKey:
    return prepare_node_conversation_hydration(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
    ).key


def hydrate_node_conversation(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
) -> dict[str, Any]:
    """Legacy direct helper; HTTP hydration uses the explicit three phases."""

    prepared = prepare_node_conversation_hydration(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
    )
    return project_prepared_node_conversation_hydration(
        db,
        prepared,
        read_prepared_node_conversation_hydration(prepared),
    )


def node_conversation_head(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, str | None]:
    """Return the native active-branch leaf without serializing its event window.

    This is a cache validator only.  Commands still re-resolve their requested
    event by formal OpenHands identity and never trust a browser cache.
    """

    handle = _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    return {"cursor": get_runtime().read_active_events(handle).cursor}


def read_gate_sidecar_events(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    cursor: str | None = None,
    history_cursor: str | None = None,
) -> dict[str, Any]:
    """Read a Gate Agent transcript without exposing a writable locator."""

    binding = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        allow_gate_sidecar=True,
    )
    if not _is_gate_sidecar(binding):
        raise not_found("gate_evaluation_conversation", binding_id)
    batch = get_runtime().read_events(
        active_runtime_handle(
            db,
            flow_run_id=flow_run_id,
            openhands_conversation_id=binding.openhands_conversation_id,
            cursor=cursor,
            history_cursor=history_cursor,
            route_kind="COLLABORATION",
        )
    )
    return _event_batch_dict(db, binding, batch)


def _event_batch_dict(
    db: Session, binding: AgentConversationBinding, batch: RuntimeEventBatch
) -> dict[str, Any]:
    """Add FlowWeave attachment metadata to immutable OpenHands events.

    Automatic node starts upload frozen FILE inputs before OpenHands creates
    the initial user event.  OpenHands owns that event, while FlowWeave owns
    the attachment metadata, so the projection must happen when events are
    read just as it does for ordinary Agent Workspace conversations.
    """

    from flowweave.modules.agent_workspaces.application.task_watchdog import (
        task_control_projection,
    )
    from flowweave.shared.domain.event_monitoring import build_activity_summary

    event_ids = [event.cursor for event in batch.events if event.event_type == "MESSAGE"]
    stored = (
        list(
            db.scalars(
                select(AgentConversationMessageAttachment).where(
                    AgentConversationMessageAttachment.binding_id == binding.id,
                    AgentConversationMessageAttachment.event_id.in_(event_ids),
                )
            ).all()
        )
        if event_ids
        else []
    )
    attachments_by_event: dict[str, list[AgentConversationMessageAttachment]] = {}
    for attachment in stored:
        attachments_by_event.setdefault(attachment.event_id, []).append(attachment)

    # A native Fork deliberately clears node ownership so it cannot mutate
    # its completed source Attempt.  It retains the source Attempt only as a
    # display scope, which is sufficient for projecting legacy node-workspace
    # image links while native routing remains bound to that source Runtime.
    display_attempt_id = binding.node_attempt_id or binding.conversation_scope_id
    if not display_attempt_id:
        raise DomainError(
            "RUNTIME_CONVERSATION_SESSION_DRIFT",
            "The Conversation has no source Attempt display scope",
            409,
        )
    attempt = _attempt(db, display_attempt_id)
    node_run = db.get(NodeRun, attempt.node_run_id)
    if node_run is None or node_run.flow_run_id != binding.flow_run_id:
        raise DomainError("NODE_RUN_NOT_FOUND", "节点执行记录不可用", 409)
    terminal_assistant_ids = terminal_assistant_message_ids(batch)

    def project(event: Any) -> dict[str, Any]:
        payload = dict(event.payload)
        if event.event_type == "MESSAGE" and str(payload.get("source") or "").lower() in {
            "agent",
            "assistant",
        }:
            payload["final_reply"] = event.cursor in terminal_assistant_ids
        content = payload.get("content")
        if isinstance(content, str):
            payload["content"] = project_sandbox_images(
                content,
                flow_run_id=node_run.flow_run_id,
                attempt_id=attempt.id,
                binding_id=binding.id,
                working_directory=binding.working_directory or "",
            )
        display_content, references, workspace_references, annotations = (
            project_conversation_references(str(payload.get("content") or ""))
        )
        if references:
            payload["conversation_references"] = list(references)
        if workspace_references:
            payload["workspace_references"] = list(workspace_references)
        if annotations:
            payload["collaboration_annotations"] = list(annotations)
        attachments = attachments_by_event.get(event.cursor, [])
        if attachments:
            # Automatic starts record an empty display override: retain the
            # native startup prompt and merely attach the input files.
            display_content = next((item.content for item in attachments if item.content), None)
            if display_content is not None:
                payload["display_content"] = display_content
            payload["attachments"] = [
                {
                    "filename": item.filename,
                    "mime_type": item.mime_type,
                    "byte_size": item.byte_size,
                    "path": item.path,
                }
                for item in attachments
            ]
        elif event.event_type == "MESSAGE" and str(payload.get("source") or "").lower() in {
            "user",
            "human",
        }:
            payload["display_content"] = display_content
        return {"id": event.cursor, "event_type": event.event_type, "payload": payload}

    execution_status = str(
        getattr(batch.readiness, "execution_status", "") if batch.readiness is not None else ""
    ).lower()
    terminal_event_missing = execution_status == "finished" and batch.result is None

    return {
        "events": [project(event) for event in batch.events],
        "next_cursor": batch.cursor,
        "history_cursor": batch.history_cursor,
        "result": batch.result.as_dict() if batch.result is not None else None,
        "task_usage": [
            {
                "task_id": usage.task_id,
                "source_cursor": usage.source_cursor,
                "digest": usage.digest,
                "model_name": usage.model_name,
                "accumulated_cost": usage.accumulated_cost,
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "cache_read_tokens": usage.cache_read_tokens,
                "cache_write_tokens": usage.cache_write_tokens,
                "reasoning_tokens": usage.reasoning_tokens,
                "context_window": usage.context_window,
                "per_turn_tokens": usage.per_turn_tokens,
            }
            for usage in batch.task_usage
        ],
        "task_control": task_control_projection(db, binding.id),
        "monitoring": build_activity_summary(
            batch.events,
            conversation_completed=bool(batch.result and batch.result.status == "COMPLETED"),
            terminal_event_missing=terminal_event_missing,
            execution_status=execution_status,
        ),
    }


def send_question(
    db: Session,
    binding_id: str,
    payload: ConversationQuestionWrite,
    idempotency_key: str,
    actor: str | None,
) -> dict[str, Any]:
    """Send a formal OpenHands user message and store audit metadata only."""

    existing = db.scalar(select(HumanAction).where(HumanAction.idempotency_key == idempotency_key))
    if existing is not None:
        return {"accepted": True, "idempotent": True}
    item = _binding(db, binding_id, lock=True)
    text = "\n".join(part.text for part in payload.content if part.type == "text")
    if len(text) > get_settings().conversation_message_max_chars:
        raise DomainError("MESSAGE_TOO_LARGE", "Question is too large", 422)
    image_urls = tuple(
        f"data:{part.mime_type};base64,{part.content_base64}"
        for part in payload.content
        if part.type == "attachment" and part.mime_type.startswith("image/")
    )
    unsupported = [
        part.filename
        for part in payload.content
        if part.type == "attachment" and not part.mime_type.startswith("image/")
    ]
    if unsupported:
        raise DomainError(
            "ATTACHMENT_TYPE_UNSUPPORTED",
            "Non-image attachments require the FlowRun workspace upload API",
            422,
            {"filenames": unsupported},
        )
    # Decode once at the trust boundary so malformed input never reaches the Runtime.
    for value in image_urls:
        base64.b64decode(value.partition(",")[2], validate=True)
    handle = _handle(db, binding_id)
    runtime = get_runtime()
    readiness = runtime.input_readiness(handle)
    queued_during_turn = not readiness.ready
    if queued_during_turn:
        # OpenHands consumes a formal user event appended while a standard
        # Agent is running after its current async LLM/tool step.  Do not
        # rebind the model while that turn owns the native Event Service.
        if not _accepts_queued_user_message(readiness.execution_status):
            raise DomainError(
                "AGENT_CONVERSATION_BUSY",
                "Agent 正在处理停止或确认请求，请稍候",
                409,
            )
    else:
        provider = provider_for_config(db, config_from_binding(db, item))
        if provider is not None:
            runtime.switch_model(handle, provider)
    result = runtime.send_message(handle, text, image_urls)
    _observe_task_watchdogs_after_send(db, item, handle)
    db.add(
        HumanAction(
            flow_run_id=item.flow_run_id,
            action_type="ASK_FLOW_RUN_CONVERSATION",
            idempotency_key=idempotency_key,
            payload_json={
                "binding_id": item.id,
                "actor": actor,
                "content_digest": hashlib.sha256(text.encode()).hexdigest(),
                "content_length": len(text),
                "image_count": len(image_urls),
                "client_question_id": payload.client_question_id,
            },
        )
    )
    activity_at = now()
    # New messages do not change the default creation-time or manual ordering.
    item.last_message_at = activity_at
    item.last_connected_at = activity_at
    item.updated_at = activity_at
    finish(db)
    return {
        "accepted": True,
        "cursor": result.cursor,
        "runtime": _result_dict(result),
        "queued_during_turn": queued_during_turn,
    }


def send_flow_run_question(
    db: Session,
    flow_run_id: str,
    binding_id: str,
    payload: ConversationQuestionWrite,
    idempotency_key: str,
    actor: str | None,
) -> dict[str, Any]:
    binding = _binding_for_run(db, flow_run_id, binding_id)
    run = db.get(FlowRun, flow_run_id)
    if run is None:
        raise not_found("flow_run", flow_run_id)
    if run.state == "CANCELLED" or (
        binding.node_attempt_id is not None and run.state == "COMPLETED"
    ):
        raise DomainError(
            "FLOW_RUN_TERMINAL",
            "A completed or cancelled FlowRun cannot accept new questions",
            409,
            {"flow_run_id": flow_run_id, "state": run.state},
        )
    return send_question(db, binding_id, payload, idempotency_key, actor)


def send_node_question(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: ConversationQuestionWrite,
    idempotency_key: str,
    actor: str | None,
) -> dict[str, Any]:
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    _binding_for_attempt(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    return send_flow_run_question(db, flow_run_id, binding_id, payload, idempotency_key, actor)


def prepare_child_result_references(
    db: Session,
    binding: AgentConversationBinding,
    references: tuple[dict[str, str], ...],
) -> tuple[tuple[dict[str, str], ...], tuple[tuple[child_sessions.ChildLocator, str], ...]]:
    local: list[dict[str, str]] = []
    child: list[tuple[child_sessions.ChildLocator, str]] = []
    for reference in references:
        source_id = reference.get("source_binding_id")
        if source_id and source_id != binding.id:
            locator = child_sessions.parent_reference_locator(db, binding, source_id)
            child.append((locator, reference["event_id"]))
        else:
            local.append(reference)
    return tuple(local), tuple(child)


def read_child_result_references(
    references: tuple[tuple[child_sessions.ChildLocator, str], ...],
) -> tuple[dict[str, str], ...]:
    return tuple(
        {
            "event_id": event_id,
            "source_binding_id": locator.binding_id,
            "content": child_sessions.result_reference(locator, event_id)["content"],
        }
        for locator, event_id in references
    )


def prepare_running_node_message(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    content: str,
    attachments: tuple[dict[str, str | int], ...] = (),
    references: tuple[dict[str, str], ...] = (),
    workspace_references: tuple[dict[str, str], ...] = (),
    annotations: tuple[dict[str, Any], ...] = (),
) -> PreparedRunningNodeMessage:
    """Commit FlowNode authorization before a potentially long native append."""

    if (
        not content.strip()
        and not attachments
        and not references
        and not workspace_references
        and not annotations
    ):
        raise DomainError("AGENT_MESSAGE_EMPTY", "消息不能为空", 422)
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    validate_attachment_owners(binding.id, attachments)
    resolved_workspace_references = agent_workspace_host.validate_flow_run_workspace_references(
        db,
        flow_run_id,
        attempt_id,
        validated_workspace_references(workspace_references),
        binding_id=binding.id,
    )
    handle = _node_handle(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
    )
    provider: RuntimeProvider | None = None
    provider_error: DomainError | None = None
    try:
        provider = provider_for_config(db, config_from_binding(db, binding))
    except DomainError as exc:
        # A running standard Agent can natively consume its next user event
        # without a model rebind. Preserve the historical running-turn
        # behavior, but replay this validation error if the runtime proves
        # idle and the rebind is actually required.
        provider_error = exc
    local_references, child_references = prepare_child_result_references(db, binding, references)
    return PreparedRunningNodeMessage(
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding.id,
        openhands_conversation_id=binding.openhands_conversation_id,
        handle=handle,
        provider=provider,
        provider_error=provider_error,
        content=content,
        attachments=attachments,
        references=local_references,
        child_references=child_references,
        workspace_references=resolved_workspace_references,
        annotations=annotations,
    )


def dispatch_running_node_message(
    prepared: PreparedRunningNodeMessage,
) -> tuple[RuntimeResult, bool, bool]:
    """Rebind if idle, then append one native event without database I/O."""

    runtime = get_runtime()
    readiness = runtime.input_readiness(prepared.handle)
    queued_during_turn = not readiness.ready
    if queued_during_turn and not _accepts_queued_user_message(readiness.execution_status):
        raise DomainError("AGENT_CONVERSATION_BUSY", "Agent 正在处理停止或确认请求，请稍候", 409)
    compacted = False
    if not queued_during_turn:
        if prepared.provider_error is not None:
            raise prepared.provider_error
        if prepared.provider is not None:
            runtime.switch_model(prepared.handle, prepared.provider)
        compacted = _condense_before_node_message(runtime, prepared.handle)
    references = resolve_conversation_references(
        runtime, prepared.handle, prepared.references
    ) + read_child_result_references(prepared.child_references)
    prompt, image_urls = message_payload(
        prepared.content,
        prepared.attachments,
        references,
        prepared.workspace_references,
        prepared.annotations,
    )
    diagnostic = getattr(runtime, "log_delivery_diagnostic", None)
    if callable(diagnostic):
        diagnostic(
            prepared.handle,
            operation=("node_running_dispatch" if queued_during_turn else "node_idle_dispatch"),
            readiness=readiness,
            model_rebind=not queued_during_turn and prepared.provider is not None,
            compaction=compacted,
        )
    try:
        return (
            message_submissions.dispatch(runtime, prepared.handle, prompt, image_urls),
            queued_during_turn,
            compacted,
        )
    except DomainError as exc:
        if exc.status >= 500 and not message_submissions.failed_before_native_append(exc):
            raise DomainError(
                "AGENT_MESSAGE_DELIVERY_AMBIGUOUS",
                "消息发送结果不确定，请先刷新会话",
                504,
            ) from exc
        raise


def finalize_running_node_message(
    db: Session,
    prepared: PreparedRunningNodeMessage,
    result: RuntimeResult,
    *,
    queued_during_turn: bool,
    compacted: bool,
) -> dict[str, Any]:
    """Project a confirmed native append in a short fenced transaction."""

    _assert_node_session_writable(
        db,
        flow_run_id=prepared.flow_run_id,
        attempt_id=prepared.attempt_id,
        binding_id=prepared.binding_id,
    )
    binding = _binding_for_attempt(
        db,
        flow_run_id=prepared.flow_run_id,
        attempt_id=prepared.attempt_id,
        binding_id=prepared.binding_id,
        lock=True,
    )
    if binding.openhands_conversation_id != prepared.openhands_conversation_id:
        raise DomainError(
            "AGENT_MESSAGE_DELIVERY_AMBIGUOUS", "消息已原生送达，但会话定位已变化，请刷新会话", 409
        )
    _observe_task_watchdogs_after_send(db, binding, prepared.handle)
    _ensure_blocked_attempt_wakeup(
        db,
        attempt_id=prepared.attempt_id,
        binding=binding,
    )
    for locator, _ in prepared.child_references:
        try:
            child_sessions.revalidate(db, locator)
        except DomainError:
            raise DomainError(
                "AGENT_MESSAGE_DELIVERY_AMBIGUOUS",
                "消息已原生送达，但结果引用权限已变化，请刷新",
                504,
                {"outcome_unknown": True},
            ) from None
    if result.cursor:
        record_message_attachments(
            db, binding, result.cursor, prepared.content.strip(), prepared.attachments
        )
    activity_at = now()
    # New messages do not change the default creation-time or manual ordering.
    binding.last_message_at = activity_at
    binding.last_connected_at = activity_at
    binding.updated_at = activity_at
    finish(db)
    return {
        "accepted": True,
        "cursor": result.cursor,
        "event_id": result.cursor,
        "compacted": compacted,
        "queued_during_turn": queued_during_turn,
    }


def send_node_message(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    content: str,
    attachments: tuple[dict[str, str | int], ...] = (),
    references: tuple[dict[str, str], ...] = (),
    workspace_references: tuple[dict[str, str], ...] = (),
    annotations: tuple[dict[str, Any], ...] = (),
) -> dict[str, Any]:
    """Send the same attachment-aware native message as the outer workbench."""

    if (
        not content.strip()
        and not attachments
        and not references
        and not workspace_references
        and not annotations
    ):
        raise DomainError("AGENT_MESSAGE_EMPTY", "消息不能为空", 422)
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    # OpenHands owns event serialization. Its native send can wait for an
    # active Agent step, so this FlowWeave locator must not retain a
    # ``FOR UPDATE`` lock over the Runtime request.
    binding = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    validate_attachment_owners(binding.id, attachments)
    workspace_references = agent_workspace_host.validate_flow_run_workspace_references(
        db,
        flow_run_id,
        attempt_id,
        validated_workspace_references(workspace_references),
        binding_id=binding.id,
    )
    handle = _node_handle(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
    )
    runtime = get_runtime()
    references, child_references = prepare_child_result_references(db, binding, references)
    references = resolve_conversation_references(
        runtime, handle, references
    ) + read_child_result_references(child_references)
    prompt, image_urls = message_payload(
        content, attachments, references, workspace_references, annotations
    )
    readiness = runtime.input_readiness(handle)
    queued_during_turn = not readiness.ready
    if queued_during_turn:
        # A running standard OpenHands Agent natively appends this user event
        # and consumes it after the current LLM/tool step. Do not interrupt the
        # current turn or mutate model/fork/compaction state concurrently.
        if not _accepts_queued_user_message(readiness.execution_status):
            raise DomainError(
                "AGENT_CONVERSATION_BUSY", "Agent 正在处理停止或确认请求，请稍候", 409
            )
    else:
        provider = provider_for_config(db, config_from_binding(db, binding))
        if provider is not None:
            runtime.switch_model(handle, provider)
        compacted = _condense_before_node_message(runtime, handle)
    if queued_during_turn:
        compacted = False
    result = runtime.send_message(handle, prompt, image_urls)
    _observe_task_watchdogs_after_send(db, binding, handle)
    _ensure_blocked_attempt_wakeup(
        db,
        attempt_id=attempt_id,
        binding=binding,
    )
    if result.cursor:
        binding.activity_was_running = True
        record_message_attachments(db, binding, result.cursor, content.strip(), attachments)
    activity_at = now()
    # New messages do not change the default creation-time or manual ordering.
    binding.last_message_at = activity_at
    binding.last_connected_at = activity_at
    binding.updated_at = activity_at
    finish(db)
    return {
        "accepted": True,
        "cursor": result.cursor,
        "event_id": result.cursor,
        "compacted": compacted,
        "queued_during_turn": queued_during_turn,
    }


def _ensure_blocked_attempt_wakeup(
    db: Session,
    *,
    attempt_id: str,
    binding: AgentConversationBinding,
) -> None:
    """Ensure the native event driver outlives an END_BLOCKED projection.

    Sending a message is not a FlowWeave node-state transition.  It merely
    gives the primary OpenHands Conversation another native event to emit.
    The Worker will read that event and, only when OpenHands reports execution
    again, update the Attempt projection.
    """

    current = _attempt(db, attempt_id)
    if not (
        current.state == AttemptState.END_BLOCKED
        and current.conversation_id == binding.openhands_conversation_id
    ):
        return
    task = enqueue(
        db,
        task_type="WAIT_RUNTIME_WAKEUP",
        aggregate_type="ATTEMPT",
        aggregate_id=current.id,
        idempotency_key=f"wait-runtime-wakeup:{current.id}:v{current.state_version}:1",
        payload={"wakeup_no": 1},
    )
    task.max_attempts = max(task.max_attempts, 100)


def delete_node_draft_attachments(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    owner_id: str,
) -> int:
    _assert_node_session_writable(db, flow_run_id=flow_run_id, attempt_id=attempt_id)
    agent_sessions.resolve_flow_node_session_host(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, require_start_permission=False
    )
    owner = assert_attachment_owner_unbound(
        db,
        owner_id,
        host_kind=_FLOW_NODE,
        host_id=flow_run_id,
        host_scope_id=attempt_id,
    )
    context = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
    )
    deleted = delete_owned_attachment_files(
        context.host_working_directory,
        str(context.runtime_working_directory),
        owner,
    )
    resumable_attachments.delete_attachment_uploads(
        db,
        attachment_owner_id=owner,
        host_kind=_FLOW_NODE,
        host_id=flow_run_id,
        host_scope_id=attempt_id,
    )
    delete_draft_attachment_cleanup_tasks(db, owner)
    return deleted


def delete_node_draft_attachment(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    owner_id: str,
    path: str,
) -> bool:
    _assert_node_session_writable(db, flow_run_id=flow_run_id, attempt_id=attempt_id)
    agent_sessions.resolve_flow_node_session_host(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, require_start_permission=False
    )
    owner = assert_attachment_owner_unbound(
        db,
        owner_id,
        host_kind=_FLOW_NODE,
        host_id=flow_run_id,
        host_scope_id=attempt_id,
    )
    context = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
    )
    return bool(
        delete_owned_attachment_files(
            context.host_working_directory,
            str(context.runtime_working_directory),
            owner,
            path=path,
        )
    )


def delete_pending_node_attachment(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    path: str,
) -> bool:
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    context = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
    )
    return delete_pending_attachment_file(
        db,
        context.host_working_directory,
        str(context.runtime_working_directory),
        binding.id,
        path,
    )


def upload_node_attachment(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    filename: str,
    content_type: str,
    content: bytes,
    binding_id: str | None = None,
    attachment_owner_id: str | None = None,
) -> dict[str, str | int | None]:
    """Upload a node draft/bound attachment into its existing FlowRun Runtime."""

    if not filename or len(filename) > 240 or "\x00" in filename:
        raise DomainError("AGENT_ATTACHMENT_INVALID", "附件文件名无效", 422)
    if not content or len(content) > 25 * 1024 * 1024:
        raise DomainError("AGENT_ATTACHMENT_TOO_LARGE", "单个附件不能超过 25 MiB", 422)
    mime_type = content_type.lower().strip() or "application/octet-stream"
    if len(mime_type) > 200:
        raise DomainError("AGENT_ATTACHMENT_INVALID", "附件类型无效", 422)
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    agent_sessions.resolve_flow_node_session_host(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, require_start_permission=False
    )
    bound: AgentConversationBinding | None = None
    if binding_id:
        bound = _binding_for_attempt(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        )
        owner_id = bound.id
        handle = _node_handle(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        )
    else:
        try:
            owner_id = str(UUID(attachment_owner_id or ""))
        except ValueError as exc:
            raise DomainError("AGENT_CONVERSATION_ID_INVALID", "附件必须关联有效会话", 422) from exc
        connection = sandboxes.active_node_runtime_connection(
            db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
        )
        handle = RuntimeHandle(
            job_id=f"flow-run:{flow_run_id}",
            conversation_id="",
            runtime_resource_id=connection.managed_runtime_id,
            runtime_resource_name=connection.resource_name,
            workspace_root=str(
                sandboxes.node_attempt_workspace_context(
                    db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
                ).runtime_working_directory
            ),
            protocol_profile=connection.protocol_profile.value,
        )
    path = get_runtime().upload_workspace_file(
        handle,
        filename=filename,
        content_type=mime_type,
        content=content,
        attachment_owner_id=owner_id,
    )
    if (matched := ATTACHMENT_PATH.fullmatch(path)) is None or matched.group("owner") != owner_id:
        raise DomainError("RUNTIME_PROTOCOL_ERROR", "OpenHands 返回了无效附件路径", 502)
    if bound is None:
        enqueue_draft_attachment_cleanup(
            db,
            host_kind=_FLOW_NODE,
            host_id=flow_run_id,
            host_scope_id=attempt_id,
            owner_id=owner_id,
            path=path,
        )
    if bound is not None:
        db.add(
            AgentConversationMessageAttachment(
                binding_id=bound.id,
                event_id=f"pending:{uuid4()}",
                content="",
                filename=filename,
                mime_type=mime_type,
                byte_size=len(content),
                path=path,
            )
        )
        db.flush()
    image_data_url = (
        f"data:{mime_type};base64,{base64.b64encode(content).decode('ascii')}"
        if mime_type.startswith("image/")
        else None
    )
    return {
        "filename": filename,
        "mime_type": mime_type,
        "byte_size": len(content),
        "path": path,
        "image_data_url": image_data_url,
    }


def create_resumable_node_attachment_upload(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None,
    filename: str,
    content_type: str,
    total_size: int,
    attachment_owner_id: str | None = None,
) -> dict[str, object]:
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    if binding_id is None:
        owner_id = attachment_owner_id or ""
    else:
        owner_id = _binding_for_attempt(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        ).id
    upload = resumable_attachments.create_upload(
        db,
        host_kind=_FLOW_NODE,
        host_id=flow_run_id,
        host_scope_id=attempt_id,
        binding_id=binding_id,
        work_directory_id=None,
        attachment_owner_id=owner_id,
        filename=filename,
        mime_type=content_type,
        total_size=total_size,
    )
    return resumable_attachments.upload_status(upload, [])


def _resumable_node_attachment_upload(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str | None, upload_id: str
):
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    if binding_id is not None:
        _binding_for_attempt(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        )
    return resumable_attachments.upload_for_host(
        db,
        upload_id,
        host_kind=_FLOW_NODE,
        host_id=flow_run_id,
        host_scope_id=attempt_id,
        binding_id=binding_id,
    )


def resumable_node_attachment_upload_status(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str | None, upload_id: str
) -> dict[str, object]:
    upload = _resumable_node_attachment_upload(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        upload_id=upload_id,
    )
    return resumable_attachments.upload_status(upload, resumable_attachments.list_parts(db, upload))


def upload_resumable_node_attachment_part(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str | None,
    upload_id: str,
    part_number: int,
    content: bytes,
) -> dict[str, object]:
    upload = _resumable_node_attachment_upload(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        upload_id=upload_id,
    )
    resumable_attachments.put_part(db, upload, part_number=part_number, content=content)
    db.flush()
    return resumable_attachments.upload_status(upload, resumable_attachments.list_parts(db, upload))


def complete_resumable_node_attachment_upload(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str | None, upload_id: str
) -> dict[str, str | int | None]:
    upload = _resumable_node_attachment_upload(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        upload_id=upload_id,
    )
    attachment = upload_node_attachment(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        attachment_owner_id=upload.attachment_owner_id,
        filename=upload.filename,
        content_type=upload.mime_type,
        content=resumable_attachments.assemble(db, upload),
    )
    resumable_attachments.close_upload(db, upload, status="COMPLETED")
    return attachment


def cancel_resumable_node_attachment_upload(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str | None, upload_id: str
) -> None:
    upload = _resumable_node_attachment_upload(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        upload_id=upload_id,
    )
    resumable_attachments.close_upload(db, upload, status="CANCELLED")


def node_capability_marketplace_paths(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
) -> tuple[Path, Path, str]:
    attempt = _attempt(db, attempt_id)
    _, _, snapshot = _attempt_context(db, attempt)
    host_root = _node_capability_root(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        manifest_digest=snapshot.runtime_manifest_hash,
        relative_parts=("conversations", binding_id),
    )
    runtime_root = Path(
        sandboxes.openhands_flow_run_capability_path(
            snapshot.runtime_manifest_hash, "conversations", binding_id
        )
    )
    marketplace_name = agent_workspace_capability_marketplace_name(binding_id)
    return host_root, runtime_root, marketplace_name


def register_node_conversation_capabilities(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    capability_version_ids: tuple[str, ...],
) -> dict[str, Any]:
    """Register node-session capabilities in one ordered native lifecycle operation."""

    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id, lock=True
    )
    if binding.lifecycle != "ACTIVE" or not binding.working_directory:
        raise DomainError("AGENT_CONVERSATION_NOT_READY", "会话当前无法加载能力", 409)

    seen_versions: set[str] = set()
    seen_names: set[tuple[str, str]] = set()
    selected: list[tuple[Any, str]] = []
    for version_id in capability_version_ids:
        if version_id in seen_versions:
            raise DomainError("AGENT_CONVERSATION_CAPABILITY_DUPLICATE", "能力不能重复选择", 422)
        published = resolve_version(db, version_id)
        require_user_configurable_capability(published)
        capability_type = published.package.capability_type
        if capability_type not in {"SKILL", "MCP", "PLUGIN"}:
            raise DomainError("AGENT_CAPABILITY_INVALID", "该能力不能加载到 Agent 会话", 422)
        identity = (capability_type, published.package.capability_key)
        if identity in seen_names:
            raise DomainError(
                "AGENT_CONVERSATION_CAPABILITY_CONFLICT", "同类型同名称能力只能选择一个版本", 422
            )
        seen_versions.add(version_id)
        seen_names.add(identity)
        selected.append((published, capability_type))

    existing = tuple(
        db.scalars(
            select(AgentConversationCapability).where(
                AgentConversationCapability.binding_id == binding.id
            )
        )
    )
    existing_versions = {
        reference.capability_version_id for reference in current_capabilities(existing)
    }
    existing_by_name = {
        (reference.capability_type, reference.capability_key): reference
        for reference in current_capabilities(existing)
    }
    pending: list[tuple[Any, str]] = []
    already_loaded: list[str] = []
    for published, capability_type in selected:
        version_id = published.version.id
        if version_id in existing_versions:
            already_loaded.append(version_id)
            continue
        previous = existing_by_name.get((capability_type, published.package.capability_key))
        if previous is not None:
            validate_skill_upgrade(db, previous, published)
        pending.append((published, capability_type))

    if not pending:
        return {
            "conversation": _node_session_dict(db, binding),
            "completed": True,
            "loaded_capability_version_ids": [],
            "already_loaded_capability_version_ids": already_loaded,
            "failure": None,
        }

    handle = _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    runtime = get_runtime()
    if not runtime.can_accept_input(handle):
        raise DomainError("AGENT_CONVERSATION_RUNNING", "会话运行中，完成当前回复后再加载能力", 409)
    host_root, runtime_root, marketplace_name = registered_marketplace_paths(
        handle,
        *node_capability_marketplace_paths(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
        ),
    )
    position = max((reference.position for reference in existing), default=-1)
    loaded: list[str] = []
    failure: dict[str, str] | None = None
    for published, capability_type in pending:
        version_id = published.version.id
        try:
            frozen_fields = published_snapshot_fields(binding.id, published)
            material, auth_secrets = mcp_authentication.prepare_material(
                db,
                frozen_runtime_capability(db, published, capability_type),
                f"conversation:{binding.id}",
            )
            if auth_secrets:
                runtime.update_conversation_secrets(handle, auth_secrets)
            plugin_name = materialize_agent_workspace_capability_marketplace(
                material,
                host_root=host_root,
                runtime_root=runtime_root,
                marketplace_name=marketplace_name,
            )
            if plugin_name is None:
                raise DomainError("RUNTIME_CAPABILITY_UNAVAILABLE", "能力插件物化失败", 409)
            runtime.load_plugin(handle, f"{plugin_name}@{marketplace_name}")
        except DomainError as exc:
            failure = {
                "capability_version_id": version_id,
                "code": exc.code,
                "message": exc.message,
            }
            break
        position += 1
        db.add(
            AgentConversationCapability(
                binding_id=binding.id,
                capability_version_id=version_id,
                capability_type=capability_type,
                capability_key=published.package.capability_key,
                digest=published.version.digest,
                position=position,
                **frozen_fields,
            )
        )
        loaded.append(version_id)

    if loaded:
        binding.updated_at = now()
    db.flush()
    return {
        "conversation": _node_session_dict(db, binding),
        "completed": failure is None,
        "loaded_capability_version_ids": loaded,
        "already_loaded_capability_version_ids": already_loaded,
        "failure": failure,
    }


def add_node_conversation_capability(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    capability_version_id: str,
) -> dict[str, Any]:
    """Compatibility wrapper for the original single-capability endpoint."""

    return register_node_conversation_capabilities(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        capability_version_ids=(capability_version_id,),
    )["conversation"]


def node_pending_confirmation(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, Any]:
    pending = get_runtime().get_pending_confirmation(
        _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    )
    if pending is None:
        return {"pending": False}
    return {
        "pending": True,
        "pending_actions_digest": pending.pending_actions_digest,
        "cursor": pending.cursor,
        "actions": [
            {
                "action_id": item.action_id,
                "tool_call_id": item.tool_call_id,
                "tool_name": item.tool_name,
                "arguments": item.arguments,
                "security_risk": item.security_risk,
                "summary": item.summary,
                "digest": item.digest,
            }
            for item in pending.actions
        ],
    }


def decide_node_confirmation(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    expected_pending_digest: str,
    accept: bool,
    reason: str,
) -> dict[str, Any]:
    if not reason.strip():
        raise DomainError("AGENT_CONFIRMATION_REASON_REQUIRED", "请填写确认理由", 422)
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    result = get_runtime().respond_to_confirmation(
        _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id),
        expected_pending_digest,
        accept,
        reason.strip(),
    )
    return {"accepted": True, "cursor": result.cursor}


def delete_node_conversation(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, Any] | None:
    binding = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id, lock=True
    )
    from flowweave.modules.agent_sessions.application import child_deletion

    child_deletion.family(db, binding)
    if binding.lifecycle == "DELETE_PENDING":
        return child_deletion.request(db, binding)
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    handle = _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    readiness = get_runtime().input_readiness(handle)
    if readiness.execution_status.strip().lower() in {
        "starting",
        "running",
        "executing",
        "stopping",
        "waiting_for_confirmation",
        "pausing",
        "resuming",
    }:
        raise DomainError(
            "AGENT_CONVERSATION_RUNNING",
            "会话正在运行，请先停止当前回复后再删除",
            409,
        )
    deletion = child_deletion.request(db, binding)
    if deletion is not None:
        return deletion
    require_unlinked_deletion(db, binding.id)
    get_runtime().delete_conversation(handle)
    context = sandboxes.node_attempt_workspace_context(
        db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
    )
    delete_owned_attachment_files(
        context.host_working_directory,
        str(context.runtime_working_directory),
        binding.id,
    )
    delete_binding_records(db, binding.id)
    finish(db)


def delete_flow_node_conversation_for_record_cleanup(
    db: Session,
    *,
    flow_run_id: str,
    binding_id: str,
    expected_node_run_id: str | None = None,
    allow_inactive_runtime: bool = False,
) -> None:
    """Delete one native node Conversation during durable record cleanup.

    Record deletion runs only after the Attempt state machine has made the
    session read-only, so the normal user-write fence is intentionally not
    applicable.  The immutable binding still has to belong to the exact
    FlowRun and, when supplied, NodeRun selected for deletion.
    """

    binding = _binding_for_run(
        db,
        flow_run_id,
        binding_id,
        lock=True,
        allow_gate_sidecar=True,
    )
    if expected_node_run_id is not None and binding.node_run_id != expected_node_run_id:
        raise not_found("flow_run_conversation_binding", binding_id)
    from flowweave.modules.agent_sessions.application import child_deletion

    if child_deletion.cleanup_record_family(
        db, binding, allow_inactive_runtime=allow_inactive_runtime
    ):
        return
    require_unlinked_deletion(db, binding.id)
    try:
        get_runtime().delete_conversation(_handle(db, binding.id))
    except DomainError as exc:
        # A historical Attempt may retain its locator after the Runtime
        # generation has already disappeared.  Terminal FlowRun deletion also
        # removes the owned Runtime and workspace, so there is no reachable
        # native Conversation left for this cleanup step to delete.  A single
        # NodeRun deletion does not remove that Runtime, so it remains
        # fail-closed when the session is merely unavailable.
        tolerated = {"RUNTIME_CONVERSATION_MISSING"}
        if allow_inactive_runtime:
            tolerated.add("RUNTIME_SESSION_NOT_ACTIVE")
        if exc.code not in tolerated:
            raise
    delete_binding_records(db, binding.id)


def rerun_node_message(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    event_id: str,
    content: str,
    attachments: tuple[dict[str, str | int], ...] = (),
    references: tuple[dict[str, str], ...] = (),
    workspace_references: tuple[dict[str, str], ...] = (),
    annotations: tuple[dict[str, Any], ...] = (),
) -> dict[str, Any]:
    if not content.strip():
        raise DomainError("AGENT_MESSAGE_EMPTY", "消息不能为空", 422)
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        lock=True,
    )
    handle = _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    runtime = get_runtime()
    if not runtime.can_accept_input(handle):
        raise DomainError("AGENT_CONVERSATION_BUSY", "请先暂停当前回复", 409)
    target = validated_user_message_event(runtime, handle, event_id)
    parent_id = target.payload.get("parent_id")
    if parent_id is not None and not isinstance(parent_id, str):
        raise DomainError("RUNTIME_EVENT_IDENTITY_INVALID", "消息事件身份无效", 409)
    validate_attachment_owners(binding.id, attachments)
    references, child_references = prepare_child_result_references(db, binding, references)
    resolved_references = resolve_conversation_references(
        runtime, handle, references
    ) + read_child_result_references(child_references)
    resolved_workspace_references = agent_workspace_host.validate_flow_run_workspace_references(
        db,
        flow_run_id,
        attempt_id,
        validated_workspace_references(workspace_references),
        binding_id=binding.id,
    )
    runtime.navigate(handle, parent_id)
    prompt, image_urls = message_payload(
        content.strip(),
        attachments,
        resolved_references,
        resolved_workspace_references,
        annotations,
    )
    result = runtime.send_message(handle, prompt, image_urls)
    _observe_task_watchdogs_after_send(db, binding, handle)
    if result.cursor:
        record_message_attachments(db, binding, result.cursor, content.strip(), attachments)
    activity_at = now()
    # New messages do not change the default creation-time or manual ordering.
    binding.last_message_at = activity_at
    binding.last_connected_at = activity_at
    binding.updated_at = activity_at
    finish(db)
    return {
        "accepted": True,
        "cursor": result.cursor,
        "event_id": result.cursor,
    }


def fork_node_conversation(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    event_id: str,
    title: str | None,
    idempotency_key: str,
) -> dict[str, Any]:
    """Use OpenHands' native fork while preserving the Attempt-only directory."""

    from flowweave.modules.agent_sessions.application.child_parent import (
        acquire_conversation_fork_lock,
        fork_target_id,
        freeze_fork_child_authority,
    )

    _assert_node_session_forkable(db, flow_run_id=flow_run_id, attempt_id=attempt_id)
    acquire_conversation_fork_lock(db, binding_id)
    source = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id, lock=True
    )
    target_id = fork_target_id(source, key=idempotency_key, request=(event_id, title))
    existing = db.scalar(
        select(AgentConversationBinding).where(
            AgentConversationBinding.create_idempotency_key == idempotency_key
        )
    )
    if existing is not None:
        if (
            existing.host_kind != _FLOW_NODE
            or existing.flow_run_id != flow_run_id
            or existing.node_attempt_id is not None
            or existing.conversation_scope_id != attempt_id
            or existing.lifecycle != "ACTIVE"
            or (existing.id == existing.openhands_conversation_id and existing.id != target_id)
        ):
            raise DomainError("AGENT_CONVERSATION_COMMAND_CONFLICT", "会话分叉请求冲突", 409)
        return _node_session_dict(db, existing)
    source_handle = _node_handle(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    runtime = get_runtime()
    source_identity = runtime.reload_conversation(source_handle)
    if not source_identity.event_id:
        raise DomainError("RUNTIME_EVENT_IDENTITY_INVALID", "当前会话缺少可分叉的事件身份", 409)
    fork_event_id = runtime.resolve_fork_boundary(source_handle, event_id)
    source_identity = runtime.reload_conversation(source_handle)
    config = config_from_binding(db, source)
    target = reserve_flow_node_binding(
        db,
        runtime_session_id=source.runtime_session_id,
        flow_run_id=flow_run_id,
        node_run_id=None,
        node_attempt_id=None,
        working_directory=source.working_directory
        or str(
            sandboxes.node_attempt_workspace_context(
                db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
            ).runtime_working_directory
        ),
        create_idempotency_key=idempotency_key,
        display_title=(title or "").strip()[:240] or f"Fork · {source.display_title or '会话'}",
        work_directory_version_id=source.work_directory_version_id,
        conversation_scope_id=attempt_id,
        config=config,
        binding_id=target_id,
        openhands_conversation_id=target_id,
    )
    if source_identity.event_id is None:
        raise DomainError("AGENT_CONVERSATION_EVENT_NOT_FOUND", "分叉来源事件不存在", 404)
    authority = None
    if source.child_parent_manifest_json is not None:
        connection = sandboxes.active_node_runtime_connection(
            db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
        )
        resource = db.get(ManagedSandbox, connection.managed_runtime_id)
        if (
            resource is None
            or connection.managed_runtime_id != source_handle.runtime_resource_id
            or connection.runtime_session_id != source.runtime_session_id
        ):
            raise DomainError("AGENT_RUNTIME_RECOVERING", "节点运行环境正在恢复", 503)
        authority = freeze_fork_child_authority(
            db,
            source,
            target,
            generation=connection.generation,
            runtime_image_digest=resource.image_reference,
        )
    provider = provider_for_config(db, config)
    result = runtime.fork_conversation(
        source_handle,
        target_conversation_id=target.openhands_conversation_id,
        title=(target.display_title or "未命名会话")[:200],
        from_event_id=fork_event_id,
        expected_source_leaf_event_id=source_identity.event_id,
        reset_metrics=True,
        child_authority=authority,
    )
    if (
        result.handle.conversation_id != target.openhands_conversation_id
        or result.source_conversation_id != source.openhands_conversation_id
        or result.source_event_id != fork_event_id
        or result.leaf_event_id != fork_event_id
    ):
        raise DomainError("RUNTIME_FORK_IDENTITY_DRIFT", "会话分叉身份校验失败", 409)
    if provider is not None:
        runtime.switch_model(result.handle, provider)
    if authority is not None:
        active = sandboxes.active_node_runtime_connection(
            db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
        )
        if (
            active.managed_runtime_id != source_handle.runtime_resource_id
            or active.runtime_session_id != target.runtime_session_id
            or active.generation != authority.policy.generation
            or not runtime.can_accept_input(result.handle)
        ):
            raise DomainError("RUNTIME_FORK_NOT_WRITABLE", "分叉会话暂不可接续", 503)
    target.lifecycle = "ACTIVE"
    finish(db)
    return _node_session_dict(db, target)


def _result_dict(result: RuntimeResult) -> dict[str, Any]:
    value = result.as_dict()
    # A Runtime cursor is returned as transient transport data, never persisted.
    return value


def stop_conversation(db: Session, binding_id: str) -> dict[str, Any]:
    get_runtime().cancel(_handle(db, binding_id))
    return {"accepted": True}


def node_credential_sync_state(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, Any]:
    ensure_credential_sync_schema(db)
    binding = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    return list_credential_sync_state(db, binding)


def synchronize_node_credentials(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    credential_ids: tuple[str, ...],
) -> dict[str, Any]:
    ensure_credential_sync_schema(db)
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        lock=True,
    )
    if binding.lifecycle != "ACTIVE":
        raise DomainError("AGENT_CONVERSATION_NOT_READY", "会话当前无法同步认证", 409)
    return synchronize_credentials(
        db, binding, _handle(db, binding.id), get_runtime(), credential_ids
    )


def stop_flow_run_conversation(db: Session, flow_run_id: str, binding_id: str) -> dict[str, Any]:
    get_runtime().cancel(_flow_run_handle(db, flow_run_id, binding_id))
    return {"accepted": True}


def stop_node_conversation(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, Any]:
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    _binding_for_attempt(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    return stop_flow_run_conversation(db, flow_run_id, binding_id)


def node_runtime_stream_details(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> tuple[str | None, RuntimeHandle]:
    _binding_for_attempt(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    return flow_run_runtime_stream_details(db, flow_run_id, binding_id)


def node_terminal_resource_details(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> tuple[str, str]:
    _binding_for_attempt(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    return flow_run_terminal_resource_details(db, flow_run_id, binding_id)


def node_draft_terminal_resource_details(
    db: Session, *, flow_run_id: str, attempt_id: str
) -> tuple[str, str, str]:
    """Open a terminal before first message in the Attempt's fixed directory."""

    host = agent_sessions.resolve_flow_node_session_host(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, require_start_permission=False
    )
    connection = sandboxes.active_node_runtime_connection(
        db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
    )
    return (
        connection.resource_name,
        connection.managed_runtime_id,
        host.session.working_directory,
    )


def _node_handle(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> RuntimeHandle:
    """Resolve one active Runtime handle only after lineage authorization."""

    _binding_for_attempt(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    return _flow_run_handle(db, flow_run_id, binding_id)


def node_input_readiness(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, bool | str]:
    readiness = get_runtime().input_readiness(
        _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    )
    log_conversation_diagnostic(
        operation="input_readiness",
        host_kind="flow_node",
        binding_id=binding_id,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        readiness=readiness,
    )
    return readiness.as_dict()


def node_conversation_context(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, Any]:
    """Return only native Runtime context for the authorized node session."""

    return dict(
        get_runtime().conversation_context(
            _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
        )
    )


def switch_node_conversation_model(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    model_provider_id: str,
    model_name: str,
    reasoning_effort: str | None,
) -> dict[str, str | None]:
    """Apply and freeze a selected model for one scoped FlowRun session."""

    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        lock=True,
    )
    if not has_connected_default_model(db, model_provider_id):
        raise DomainError(
            "AGENT_MODEL_CONFIGURATION_REQUIRED",
            "请选择已测试成功且存在启用默认模型的模型供应商",
            409,
        )
    handle = _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    runtime = get_runtime()
    if not runtime.can_accept_input(handle):
        raise DomainError("AGENT_CONVERSATION_BUSY", "请在当前回复完成或暂停后切换模型", 409)
    provider = runtime_provider(
        db,
        {"asset": {"executor": {"model_provider_id": model_provider_id}}},
        model_name=model_name,
        reasoning_effort=reasoning_effort,
    )
    runtime.switch_model(handle, provider)
    binding.model_provider_id = provider.provider_id
    binding.model_name = provider.model
    binding.reasoning_effort = provider.reasoning_effort
    binding.updated_at = now()
    finish(db)
    return {
        "model_provider_id": provider.provider_id,
        "model_name": provider.model,
        "reasoning_effort": provider.reasoning_effort,
    }


def condense_node_conversation(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Accept one durable native condensation request without appending a message."""

    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        lock=True,
    )
    task = enqueue_manual_condensation(db, binding_id=binding.id, idempotency_key=idempotency_key)
    return {"accepted": True, "task_id": task.id}


def interrupt_node_conversation(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, bool]:
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    log_conversation_diagnostic(
        operation="interrupt_requested",
        host_kind="flow_node",
        binding_id=binding_id,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        force=True,
    )
    try:
        get_runtime().interrupt(
            _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
        )
    except Exception as exc:
        log_conversation_diagnostic(
            operation="interrupt_completed",
            host_kind="flow_node",
            binding_id=binding_id,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            outcome="error",
            error_kind=type(exc).__name__,
            force=True,
        )
        raise
    log_conversation_diagnostic(
        operation="interrupt_completed",
        host_kind="flow_node",
        binding_id=binding_id,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        force=True,
    )
    if binding.node_attempt_id is None:
        return {"accepted": True}
    attempt = _attempt(db, attempt_id)
    expected_version = attempt.state_version
    should_pause = attempt.state == AttemptState.EXECUTING and attempt.runtime_phase == "RUNNING"
    if should_pause:
        claimed_id = db.scalar(
            update(NodeAttempt)
            .where(
                NodeAttempt.id == attempt_id,
                NodeAttempt.state == AttemptState.EXECUTING,
                NodeAttempt.runtime_phase == "RUNNING",
                NodeAttempt.state_version == expected_version,
            )
            .values(
                state=AttemptState.PAUSED,
                runtime_phase="PAUSED",
                state_version=NodeAttempt.state_version + 1,
            )
            .returning(NodeAttempt.id)
            .execution_options(synchronize_session=False)
        )
        if claimed_id is None:
            db.expire_all()
            return {"accepted": True}
        db.expire_all()
        paused = _attempt(db, attempt_id)
        node_run, run, _ = _attempt_context(db, paused)
        run.state = FlowRunState.WAITING_HUMAN
        db.add(
            RunEvent(
                flow_run_id=run.id,
                node_run_id=node_run.id,
                attempt_id=paused.id,
                event_type="ATTEMPT_PAUSED",
                payload_json={"conversation_id": binding.openhands_conversation_id},
            )
        )
        finish(db)
    return {"accepted": True}


def _record_native_pause(
    db: Session,
    *,
    attempt_id: str,
    binding: AgentConversationBinding,
    expected_version: int,
) -> NodeAttempt | None:
    """CAS-project an already-confirmed native pause into the Attempt.

    OpenHands owns Conversation execution state.  FlowWeave keeps only the
    Attempt-level orchestration projection needed to gate a FlowRun.  An
    interrupt can therefore succeed upstream while a concurrent worker wins
    the local state race.  Project only the unambiguous native ``paused``
    state; never infer a pause from a transport error or a merely writable
    Conversation.
    """

    claimed_id = db.scalar(
        update(NodeAttempt)
        .where(
            NodeAttempt.id == attempt_id,
            NodeAttempt.state == AttemptState.EXECUTING,
            NodeAttempt.runtime_phase == "RUNNING",
            NodeAttempt.state_version == expected_version,
        )
        .values(
            state=AttemptState.PAUSED,
            runtime_phase="PAUSED",
            state_version=NodeAttempt.state_version + 1,
        )
        .returning(NodeAttempt.id)
        .execution_options(synchronize_session=False)
    )
    if claimed_id is None:
        db.expire_all()
        return None
    db.expire_all()
    paused = _attempt(db, attempt_id)
    node_run, run, _ = _attempt_context(db, paused)
    run.state = FlowRunState.WAITING_HUMAN
    db.add(
        RunEvent(
            flow_run_id=run.id,
            node_run_id=node_run.id,
            attempt_id=paused.id,
            event_type="ATTEMPT_PAUSED",
            payload_json={"conversation_id": binding.openhands_conversation_id},
        )
    )
    return paused


def resume_node_conversation(
    db: Session, *, flow_run_id: str, attempt_id: str, binding_id: str
) -> dict[str, Any]:
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    binding = _binding_for_attempt(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    attempt = _attempt(db, attempt_id)
    runtime = get_runtime()
    log_conversation_diagnostic(
        operation="resume_requested",
        host_kind="flow_node",
        binding_id=binding_id,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        force=True,
    )

    def resume_runtime() -> RuntimeResult:
        try:
            handle = _node_handle(
                db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
            )
            provider = provider_for_config(db, config_from_binding(db, binding))
            if provider is not None:
                # OpenHands switch_llm is live-runtime state. Re-apply the
                # persisted Conversation binding before resuming so a Runtime
                # restart or native error cannot restore the creation-time model.
                runtime.switch_model(handle, provider)
            result = runtime.run(handle)
        except Exception as exc:
            log_conversation_diagnostic(
                operation="resume_completed",
                host_kind="flow_node",
                binding_id=binding_id,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                outcome="error",
                error_kind=type(exc).__name__,
                force=True,
            )
            raise
        log_conversation_diagnostic(
            operation="resume_completed",
            host_kind="flow_node",
            binding_id=binding_id,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            result=result,
            force=True,
        )
        return result

    if binding.node_attempt_id is None:
        result = resume_runtime()
        finish(db)
        return {"accepted": True, "cursor": result.cursor}

    execution_conversation = attempt.conversation_id == binding.openhands_conversation_id
    if not execution_conversation:
        # An Attempt may have additional collaborative Conversations. They are
        # independently owned by OpenHands and may still be resumed, but they
        # are not the Attempt's output-producing Conversation and must never
        # mutate the node orchestration projection.
        result = resume_runtime()
        finish(db)
        return {"accepted": True, "cursor": result.cursor}
    recover_blocked_attempt = attempt.state == AttemptState.END_BLOCKED
    if attempt.state != AttemptState.PAUSED or attempt.runtime_phase != "PAUSED":
        # Recover only the precise split-brain state caused when the native
        # interrupt succeeded but its local Attempt projection lost a race.
        # A ready Conversation is not enough: OpenHands must explicitly say it
        # is paused, otherwise this remains a normal optimistic-lock conflict.
        handle = _node_handle(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        )
        readiness = runtime.input_readiness(handle)
        if readiness.execution_status.lower() != "paused":
            raise conflict(
                "node attempt is not paused",
                attempt_id=attempt.id,
                state=attempt.state,
            )
        if not recover_blocked_attempt:
            if (
                attempt.state != AttemptState.EXECUTING
                or attempt.runtime_phase != "RUNNING"
                or _record_native_pause(
                    db,
                    attempt_id=attempt_id,
                    binding=binding,
                    expected_version=attempt.state_version,
                )
                is None
            ):
                raise conflict(
                    "node attempt is not paused",
                    attempt_id=attempt.id,
                    state=attempt.state,
                )
            attempt = _attempt(db, attempt_id)
    expected_version = attempt.state_version
    resume_conditions = [
        NodeAttempt.id == attempt_id,
        NodeAttempt.state_version == expected_version,
    ]
    if recover_blocked_attempt:
        resume_conditions.extend((NodeAttempt.state == AttemptState.END_BLOCKED,))
    else:
        resume_conditions.extend(
            (
                NodeAttempt.state == AttemptState.PAUSED,
                NodeAttempt.runtime_phase == "PAUSED",
            )
        )
    resume_values: dict[str, Any] = {
        "state": AttemptState.EXECUTING,
        "runtime_phase": "RESUMING",
        "state_version": NodeAttempt.state_version + 1,
    }
    if recover_blocked_attempt:
        resume_values.update(error_code=None, error_detail=None)
    claimed_id = db.scalar(
        update(NodeAttempt)
        .where(*resume_conditions)
        .values(**resume_values)
        .returning(NodeAttempt.id)
        .execution_options(synchronize_session=False)
    )
    if claimed_id is None:
        db.expire_all()
        raise conflict("node attempt changed while resuming", attempt_id=attempt_id)
    db.expire_all()
    resuming = _attempt(db, attempt_id)
    result = resume_runtime()
    running_id = db.scalar(
        update(NodeAttempt)
        .where(
            NodeAttempt.id == attempt_id,
            NodeAttempt.state == AttemptState.EXECUTING,
            NodeAttempt.runtime_phase == "RESUMING",
            NodeAttempt.state_version == resuming.state_version,
        )
        .values(
            runtime_phase="RUNNING",
            state_version=NodeAttempt.state_version + 1,
        )
        .returning(NodeAttempt.id)
        .execution_options(synchronize_session=False)
    )
    if running_id is None:
        db.expire_all()
        return {"accepted": True, "cursor": result.cursor}
    db.expire_all()
    running = _attempt(db, attempt_id)
    node_run, run, _ = _attempt_context(db, running)
    run.state = FlowRunState.ACTIVE
    db.add(
        RunEvent(
            flow_run_id=run.id,
            node_run_id=node_run.id,
            attempt_id=running.id,
            event_type="ATTEMPT_RESUMED",
            payload_json={
                "conversation_id": binding.openhands_conversation_id,
                **(
                    {"reason": "NATIVE_PAUSE_AFTER_BLOCKED_PROJECTION"}
                    if recover_blocked_attempt
                    else {}
                ),
            },
        )
    )
    task = enqueue(
        db,
        task_type="WAIT_RUNTIME_WAKEUP",
        aggregate_type="ATTEMPT",
        aggregate_id=running.id,
        idempotency_key=f"wait-runtime-wakeup:{running.id}:v{running.state_version}:1",
        payload={"wakeup_no": 1},
    )
    task.max_attempts = max(task.max_attempts, 100)
    finish(db)
    return {"accepted": True, "cursor": result.cursor}


def control_goal(
    db: Session,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    action: str,
    objective: str | None,
    max_iterations: int,
) -> dict[str, bool]:
    _assert_node_session_writable(
        db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
    )
    _binding_for_attempt(
        db,
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        lock=True,
    )
    runtime = get_runtime()
    handle = _node_handle(db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id)
    if action == "START":
        runtime.start_goal(handle, objective or "", max_iterations)
    elif action == "STOP":
        runtime.stop_goal(handle)
    elif action == "RESUME":
        runtime.resume_goal(handle)
    else:
        raise DomainError("GOAL_ACTION_INVALID", "Unsupported Goal action", 422)
    return {"accepted": True}


def ask_agent(
    db: Session, binding_id: str, *, question: str, timeout_seconds: int
) -> dict[str, Any]:
    result = get_runtime().ask_agent(
        _handle(db, binding_id), question, timeout_seconds=float(timeout_seconds)
    )
    return {
        "response": result.response,
        "before_usage": asdict(result.before_usage) if result.before_usage else None,
        "after_usage": asdict(result.after_usage) if result.after_usage else None,
    }


__all__ = (
    "ask_agent",
    "condense_node_conversation",
    "control_goal",
    "create_conversation",
    "create_flow_run_conversation",
    "project_answered_question",
    "create_node_conversation",
    "bootstrap_node_conversation",
    "flow_run_runtime_stream_details",
    "flow_run_terminal_resource_details",
    "flow_run_terminal_details",
    "get_conversation",
    "get_flow_run_conversation",
    "get_node_conversation",
    "list_conversations",
    "list_flow_run_conversations",
    "list_node_conversations",
    "patch_conversation",
    "patch_flow_run_conversation",
    "patch_node_conversation",
    "read_conversation_events",
    "read_flow_run_conversation_events",
    "read_node_conversation_events",
    "runtime_stream_details",
    "send_question",
    "send_flow_run_question",
    "send_node_question",
    "stop_conversation",
    "stop_flow_run_conversation",
    "stop_node_conversation",
    "node_runtime_stream_details",
    "node_conversation_binding",
    "node_conversation_context",
    "node_input_readiness",
    "node_credential_sync_state",
    "node_terminal_resource_details",
    "interrupt_node_conversation",
    "resume_node_conversation",
    "switch_node_conversation_model",
    "synchronize_node_credentials",
    "terminal_resource_details",
)

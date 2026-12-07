"""FlowRun-node gateway for shared Agent-session operations.

These routes are scoped by immutable FlowRun and node-attempt lineage.  They
are deliberately narrow while host-neutral workspace/file APIs are extracted:
no Agent Workspace ownership or browser-visible Runtime identity leaks here.
"""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any, Literal, cast
from urllib.parse import quote
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Query,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from flowweave.bootstrap.container import Container
from flowweave.modules.agent_sessions import public as agent_sessions
from flowweave.modules.agent_sessions.application import history as conversation_history
from flowweave.modules.agent_sessions.application import message_submissions
from flowweave.modules.agent_sessions.application.runtime_config import resolve_session_config
from flowweave.modules.agent_workspaces import public as agent_workspace_host
from flowweave.modules.environments import public as environments
from flowweave.modules.users.application.security import current_principal
from flowweave.runtime.dependencies import runtime_context
from flowweave.runtime.read_budget import hydration_response_budget
from flowweave.runtime.routing import runtime_for
from flowweave.shared.errors import DomainError
from flowweave.shared.http import (
    Db,
    IdempotencyKey,
    acquire_terminal_slot,
    command_key,
    get_container,
    observe_hydration_phase,
    release_terminal_slot,
    run_blocking,
    run_blocking_auxiliary,
    run_blocking_control,
    run_blocking_history,
    run_blocking_hydration,
    run_blocking_lifecycle,
    run_blocking_message,
    run_blocking_mutation,
    run_formal_events,
    run_hydration_runtime,
    run_sync,
    run_terminal_control,
    run_terminal_stream,
)
from flowweave.shared.runtime_stream import forward_runtime_stream
from flowweave.shared.schemas import (
    ConversationGoalWrite,
    ConversationPatchWrite,
    WorkspaceGitSwitchWrite,
)
from flowweave.shared.settings import bind_settings, reset_settings

router = APIRouter()
ContainerDep = Annotated[Container, Depends(get_container)]


class _Write(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NodeSessionCreateWrite(_Write):
    title: str | None = Field(default=None, max_length=160)
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)
    work_directory_id: str | None = Field(default=None, min_length=1, max_length=36)


class NodeSessionUnreadWrite(_Write):
    unread: bool
    unread_origin: Literal["MANUAL", "SYSTEM"] | None = None


class NodeSessionPinnedWrite(_Write):
    pinned: bool


class NodeAttachmentReference(_Write):
    path: str = Field(min_length=1, max_length=300)
    image_data_url: str | None = Field(default=None, max_length=35_000_000)
    filename: str | None = Field(default=None, max_length=240)
    mime_type: str | None = Field(default=None, max_length=200)
    byte_size: int | None = Field(default=None, ge=0, le=25 * 1024 * 1024)


class NodeConversationReference(_Write):
    event_id: str = Field(min_length=1, max_length=200)
    source_binding_id: str | None = Field(default=None, min_length=36, max_length=36)


class NodeWorkspaceReference(_Write):
    path: str = Field(min_length=1, max_length=500)
    kind: Literal["file", "directory"]
    display_name: str = Field(min_length=1, max_length=240)
    selection: dict[str, int] | None = None


class NodeSessionBootstrapFullWrite(_Write):
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)
    client_question_id: str | None = Field(default=None, min_length=1, max_length=100)
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)
    work_directory_id: str | None = Field(default=None, min_length=1, max_length=36)
    content: str | list[dict[str, Any]] = Field(max_length=200_000)
    attachments: list[NodeAttachmentReference] = cast(
        list[NodeAttachmentReference], Field(default_factory=list, max_length=10)
    )
    references: list[NodeConversationReference] = cast(
        list[NodeConversationReference], Field(default_factory=list, max_length=10)
    )
    workspace_references: list[NodeWorkspaceReference] = cast(
        list[NodeWorkspaceReference], Field(default_factory=list, max_length=20)
    )
    annotations: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    goal_objective: str | None = Field(default=None, min_length=1, max_length=20_000)


class NodeSessionMessageWrite(_Write):
    content: str = Field(max_length=200_000)
    attachments: list[NodeAttachmentReference] = cast(
        list[NodeAttachmentReference], Field(default_factory=list, max_length=10)
    )
    references: list[NodeConversationReference] = cast(
        list[NodeConversationReference], Field(default_factory=list, max_length=10)
    )
    workspace_references: list[NodeWorkspaceReference] = cast(
        list[NodeWorkspaceReference], Field(default_factory=list, max_length=20)
    )
    annotations: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


class NodeConfirmationDecisionWrite(_Write):
    expected_pending_digest: str = Field(min_length=1, max_length=128)
    accept: bool
    reason: str = Field(min_length=1, max_length=2_000)


class NodeForkWrite(_Write):
    event_id: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=240)


class NodeCapabilityAddWrite(_Write):
    capability_version_id: str = Field(min_length=1, max_length=36)


class NodeCapabilityBatchWrite(_Write):
    capability_version_ids: list[str] = Field(min_length=1, max_length=100)


class NodeCredentialSyncWrite(_Write):
    credential_ids: list[str] = Field(default_factory=list, max_length=100)


class NodeSessionModelWrite(_Write):
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)


class FlowRunWorkDirectoryCreateWrite(_Write):
    display_name: str = Field(min_length=1, max_length=160)
    selected_paths: list[str] = Field(min_length=1, max_length=20)


class WorkspaceEntriesDeleteWrite(_Write):
    paths: list[str] = Field(min_length=1, max_length=100)


class WorkspaceEntryCreateWrite(_Write):
    parent_path: str = Field(min_length=1, max_length=500)
    name: str = Field(min_length=1, max_length=240)
    kind: Literal["FILE", "DIRECTORY"]


def _key(value: str | None, action: str, identifier: str) -> str:
    return command_key(value, fallback=f"{action}:{identifier}:{uuid4()}")


def _project_stream_event(
    event: dict[str, Any],
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    working_directory: str,
) -> dict[str, Any]:
    if event.get("type") != "event" or not isinstance(event.get("event"), dict):
        return event
    native_event = event["event"]
    payload = native_event.get("payload")
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        return event
    content = agent_sessions.flow_node_conversations.project_sandbox_images(
        payload["content"],
        flow_run_id=flow_run_id,
        attempt_id=attempt_id,
        binding_id=binding_id,
        working_directory=working_directory,
    )
    display_content, references, workspace_references, annotations = (
        agent_sessions.flow_node_conversations.project_conversation_references(content)
    )
    projected_payload = {**payload, "content": content}
    if str(payload.get("source") or "").lower() in {"user", "human"}:
        projected_payload["display_content"] = display_content
    answered = agent_sessions.flow_node_conversations.project_answered_question(content)
    if answered and str(payload.get("source") or "").lower() in {"user", "human"}:
        projected_payload["answered_question"] = answered
    if references:
        projected_payload["conversation_references"] = list(references)
    if workspace_references:
        projected_payload["workspace_references"] = list(workspace_references)
    if annotations:
        projected_payload["collaboration_annotations"] = list(annotations)
    return {**event, "event": {**native_event, "payload": projected_payload}}


async def _forward_runtime_events(
    websocket: WebSocket,
    runtime: Any,
    handle: Any,
    *,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    after_seq: int | None = None,
) -> None:
    async def project(event: dict[str, Any]) -> dict[str, Any]:
        return _project_stream_event(
            event,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            working_directory=handle.workspace_root,
        )

    await forward_runtime_stream(
        websocket, runtime.stream_events(handle, after_seq=after_seq), project
    )


_BASE = "/flow-runs/{flow_run_id}/node-attempts/{attempt_id}/agent-sessions"


@router.get(f"{_BASE}/host")
async def node_session_host(
    flow_run_id: str, attempt_id: str, container: ContainerDep
) -> dict[str, Any]:
    # Resolving a node host may provision its Attempt Runtime.
    return await run_blocking_lifecycle(
        container,
        lambda session: agent_sessions.flow_node_conversations.node_host_details(
            session, flow_run_id=flow_run_id, attempt_id=attempt_id
        ),
    )


@router.get(f"{_BASE}/runtime")
async def node_session_runtime(
    flow_run_id: str, attempt_id: str, container: ContainerDep
) -> dict[str, Any]:
    # Existing sessions may also provision on a status lookup after recovery.
    return await run_blocking_mutation(
        container,
        lambda session: agent_sessions.flow_node_conversations.node_runtime_status(
            session, flow_run_id=flow_run_id, attempt_id=attempt_id
        ),
    )


@router.post(f"{_BASE}/capabilities/{{capability_version_id}}/mcp-readiness")
async def node_session_mcp_readiness(
    flow_run_id: str, attempt_id: str, capability_version_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking(
        container,
        lambda session: (
            agent_sessions.resolve_flow_node_session_host(
                session,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                require_start_permission=False,
            ),
            agent_sessions.conversations.probe_workspace_mcp_readiness(
                session,
                str(agent_sessions.conversations.default_workspace(session)["id"]),
                capability_version_id,
            ),
        )[1],
    )


@router.post(f"{_BASE}/{{binding_id}}/capabilities", status_code=201)
async def add_node_session_capability(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeCapabilityAddWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: agent_sessions.flow_node_conversations.add_node_conversation_capability(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            capability_version_id=payload.capability_version_id,
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/capabilities/batch")
async def register_node_session_capabilities(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeCapabilityBatchWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: (
            agent_sessions.flow_node_conversations.register_node_conversation_capabilities(
                session,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=binding_id,
                capability_version_ids=tuple(payload.capability_version_ids),
            )
        ),
    )


@router.get(f"{_BASE}/{{binding_id}}/credential-sync")
async def get_node_session_credential_sync(
    flow_run_id: str, attempt_id: str, binding_id: str, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.node_credential_sync_state(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/credential-sync")
async def synchronize_node_session_credentials(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeCredentialSyncWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: agent_sessions.flow_node_conversations.synchronize_node_credentials(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            credential_ids=tuple(payload.credential_ids),
        ),
    )


@router.get(_BASE)
async def list_node_sessions(
    flow_run_id: str,
    attempt_id: str,
    db: Db,
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=3, ge=1, le=5),
    work_directory_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.list_node_session_page(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            cursor=cursor,
            limit=limit,
            work_directory_id=work_directory_id,
        ),
    )


@router.get(f"{_BASE}/activity")
async def node_session_activity(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    active_binding_id: str | None = Query(default=None, min_length=1, max_length=36),
    active_child_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, Any]:
    # The shared activity projection contains both binding-id lists and
    # structured condensation task records.
    return await run_blocking_history(
        container,
        lambda session: agent_sessions.flow_node_conversations.node_session_activity(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            active_binding_id=active_binding_id,
            active_child_id=active_child_id,
        ),
    )


@router.post(_BASE, status_code=201)
async def create_node_session(
    flow_run_id: str,
    attempt_id: str,
    payload: NodeSessionCreateWrite,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    def create(session: Any) -> dict[str, Any]:
        created = agent_sessions.flow_node_conversations.create_node_conversation(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            title=payload.title,
            work_directory_id=payload.work_directory_id,
            idempotency_key=_key(idempotency_key, "create-node-agent-session", attempt_id),
            session_config=resolve_session_config(
                session,
                model_provider_id=payload.model_provider_id,
                model_name=payload.model_name,
                reasoning_effort=payload.reasoning_effort,
            ),
        )
        return agent_sessions.flow_node_conversations.get_node_session_view(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=str(created["id"]),
        )

    return await run_blocking_lifecycle(container, create)


@router.post(f"{_BASE}/bootstrap", status_code=201)
async def bootstrap_node_session(
    flow_run_id: str,
    attempt_id: str,
    payload: NodeSessionBootstrapFullWrite,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    legacy_image_urls: list[str] = []
    if isinstance(payload.content, str):
        content = payload.content
    else:
        content = "\n".join(
            str(item.get("text") or "") for item in payload.content if item.get("type") == "text"
        )
        for item in payload.content:
            if item.get("type") != "attachment":
                continue
            mime_type = str(item.get("mime_type") or "application/octet-stream")
            encoded = str(item.get("content_base64") or "")
            if not mime_type.startswith("image/") or not encoded:
                raise DomainError(
                    "ATTACHMENT_TYPE_UNSUPPORTED",
                    "请先通过附件上传接口添加非图片文件",
                    422,
                )
            legacy_image_urls.append(f"data:{mime_type};base64,{encoded}")
    return await run_blocking_message(
        container,
        lambda session: agent_sessions.flow_node_conversations.bootstrap_node_conversation(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            content=content,
            attachments=tuple(
                cast(dict[str, str | int], item.model_dump(exclude_none=True))
                for item in payload.attachments
            ),
            references=tuple(item.model_dump(exclude_none=True) for item in payload.references),
            workspace_references=tuple(item.model_dump() for item in payload.workspace_references),
            annotations=tuple(payload.annotations),
            goal_objective=payload.goal_objective,
            legacy_image_urls=tuple(legacy_image_urls),
            conversation_id=payload.conversation_id,
            work_directory_id=payload.work_directory_id,
            session_config=resolve_session_config(
                session,
                model_provider_id=payload.model_provider_id,
                model_name=payload.model_name,
                reasoning_effort=payload.reasoning_effort,
            ),
            idempotency_key=_key(idempotency_key, "bootstrap-node-agent-session", attempt_id),
        ),
    )


@router.get(f"{_BASE}/workspace")
async def node_session_workspace(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
    full_index: bool = Query(default=False),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.details(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
            full_index=full_index,
        ),
    )


@router.get(f"{_BASE}/workspace/directory")
async def node_session_workspace_directory(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    parent_path: str | None = Query(default=None, max_length=500),
    cursor: str | None = Query(default=None, max_length=500),
    limit: int = Query(default=100, ge=1, le=250),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
    include_hidden: bool = Query(default=False),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.list_directory(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
            parent_path=parent_path,
            cursor=cursor,
            limit=limit,
            include_hidden=include_hidden,
        ),
    )


@router.get(f"{_BASE}/workspace/git/repositories")
async def node_session_workspace_git_repositories(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: {
            "repositories": agent_sessions.flow_node_workspace.git_repositories(
                session,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=binding_id,
                work_directory_id=work_directory_id,
            )
        },
    )


@router.get(f"{_BASE}/workspace/file")
async def node_session_workspace_file(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
    draft_attachment_owner_id: str | None = Query(default=None, min_length=36, max_length=36),
    download: bool = Query(default=False),
    preview: bool = Query(default=False),
    offset: int = Query(default=0, ge=0),
    include_hidden: bool = Query(default=False),
) -> Response:
    content, content_type, filename, total_size, next_offset = await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.read_file(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
            path=path,
            draft_attachment_owner_id=draft_attachment_owner_id,
            preview=preview and not download,
            offset=offset,
            include_hidden=include_hidden,
        ),
    )
    disposition = "attachment" if download else "inline"
    headers = {"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename)}"}
    if preview:
        headers["X-Preview-Total-Bytes"] = str(total_size or 0)
        if next_offset is not None:
            headers["X-Preview-Next-Offset"] = str(next_offset)
    return Response(
        content=content,
        media_type=content_type,
        headers=headers,
    )


@router.get(f"{_BASE}/workspace/git/branches")
async def workspace_git_branches(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.list_git_branches(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            repository_path=repository_path,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.post(f"{_BASE}/workspace/git/switch")
async def switch_workspace_git_branch(
    flow_run_id: str,
    attempt_id: str,
    body: WorkspaceGitSwitchWrite,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_mutation(
        container,
        lambda session: agent_sessions.flow_node_workspace.switch_git_branch(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            repository_path=repository_path,
            ref=body.ref,
            expected_head=body.expected_head,
            expected_ref=body.expected_ref,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.get(f"{_BASE}/workspace/git/log")
async def node_session_workspace_git_log(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.git_history(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            repository_path=repository_path,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.post(f"{_BASE}/workspace/git/sync")
async def sync_node_session_workspace_git_repository(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.sync_git_repository(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            repository_path=repository_path,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.get(f"{_BASE}/workspace/git/changes")
async def node_session_workspace_git_changes(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.git_changes(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            repository_path=repository_path,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.get(f"{_BASE}/workspace/git/working-diff")
async def node_session_workspace_git_working_diff(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    kind: str = Query(...),
    path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.git_change_file_diff(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            repository_path=repository_path,
            kind=kind,
            path=path,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.get(f"{_BASE}/workspace/git/commit")
async def node_session_workspace_git_commit(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    commit: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.git_commit_details(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            repository_path=repository_path,
            commit=commit,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.get(f"{_BASE}/workspace/git/diff")
async def node_session_workspace_git_diff(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    commit: str = Query(...),
    path: str = Query(...),
    cursor: str | None = Query(default=None, max_length=4096),
    page_size: int = Query(default=256 * 1024, ge=16 * 1024, le=512 * 1024),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.git_commit_file_diff(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            repository_path=repository_path,
            commit=commit,
            path=path,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
            cursor=cursor,
            page_size=page_size,
        ),
    )


@router.delete(f"{_BASE}/workspace/entries")
async def delete_node_session_workspace_entries(
    flow_run_id: str,
    attempt_id: str,
    payload: WorkspaceEntriesDeleteWrite,
    container: ContainerDep,
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, list[str]]:
    deleted = await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.delete_entries(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
            paths=tuple(payload.paths),
        ),
    )
    return {"deleted_paths": deleted}


@router.post(f"{_BASE}/workspace/entries", status_code=201)
async def create_node_session_workspace_entry(
    flow_run_id: str,
    attempt_id: str,
    payload: WorkspaceEntryCreateWrite,
    container: ContainerDep,
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> Response:
    await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.create_entry(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
            parent_path=payload.parent_path,
            name=payload.name,
            kind=payload.kind,
        ),
    )
    return Response(status_code=201)


@router.get(f"{_BASE}/candidate-output/file")
async def node_session_candidate_output_file(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    field_key: str = Query(...),
    path: str = Query(...),
) -> Response:
    content, content_type, filename = await run_blocking_auxiliary(
        container,
        lambda session: agent_sessions.flow_node_workspace.read_candidate_output_file(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            field_key=field_key,
            path=path,
        ),
    )
    # The candidate is Agent-controlled content.  Keep it inline for preview,
    # but sandbox it so a generated HTML/SVG file cannot execute in the
    # FlowWeave origin before the platform has accepted it as an Artifact.
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(f"{_BASE}/work-directories")
async def list_flow_run_work_directories(
    flow_run_id: str, attempt_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: (
            agent_sessions.resolve_flow_node_session_host(
                session,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                require_start_permission=False,
            ),
            agent_workspace_host.list_flow_run_work_directories(session, flow_run_id, attempt_id),
        )[1],
    )


@router.post(f"{_BASE}/work-directories", status_code=201)
async def create_flow_run_work_directory(
    flow_run_id: str,
    attempt_id: str,
    payload: FlowRunWorkDirectoryCreateWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    def create(session: Any) -> dict[str, Any]:
        agent_sessions.resolve_flow_node_session_host(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            require_start_permission=False,
        )
        return agent_workspace_host.create_flow_run_work_directory(
            session,
            flow_run_id,
            attempt_id,
            payload.display_name,
            tuple(payload.selected_paths),
        )

    return await run_blocking_auxiliary(container, create)


@router.delete(f"{_BASE}/work-directories/{{work_directory_id}}", status_code=204)
async def delete_flow_run_work_directory(
    flow_run_id: str, attempt_id: str, work_directory_id: str, container: ContainerDep
) -> Response:
    await run_blocking_auxiliary(
        container,
        lambda session: (
            agent_sessions.resolve_flow_node_session_host(
                session,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                require_start_permission=False,
            ),
            agent_workspace_host.delete_flow_run_work_directory(
                session, flow_run_id, attempt_id, work_directory_id
            ),
        ),
    )
    return Response(status_code=204)


@router.get(f"{_BASE}/{{binding_id}}")
async def get_node_session(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking(
        container,
        lambda session: agent_sessions.flow_node_conversations.get_node_session_view(
            session, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        ),
    )


@router.patch(f"{_BASE}/{{binding_id}}")
async def patch_node_session(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: ConversationPatchWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    def patch(session: Any) -> dict[str, Any]:
        agent_sessions.flow_node_conversations.patch_node_conversation(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            title=payload.title,
        )
        return agent_sessions.flow_node_conversations.get_node_session_view(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        )

    return await run_blocking_mutation(container, patch)


@router.put(f"{_BASE}/{{binding_id}}/pinned")
async def set_node_session_pinned(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeSessionPinnedWrite,
    db: Db,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.set_node_session_pinned(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            pinned=payload.pinned,
        ),
    )


@router.put(f"{_BASE}/{{binding_id}}/unread")
async def set_node_session_unread(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeSessionUnreadWrite,
    db: Db,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.set_node_session_unread(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            unread=payload.unread,
            unread_origin=payload.unread_origin,
        ),
    )


@router.delete(f"{_BASE}/{{binding_id}}", status_code=204)
async def delete_node_session(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> Response:
    deletion = await run_blocking_lifecycle(
        container,
        lambda session: agent_sessions.flow_node_conversations.delete_node_conversation(
            session, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        ),
    )
    return JSONResponse(deletion, status_code=202) if deletion else Response(status_code=204)


@router.get(f"{_BASE}/{{binding_id}}/message-index")
async def node_session_message_index(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    container: ContainerDep,
    history_cursor: Annotated[str, Query(min_length=1, max_length=200)],
) -> dict[str, Any]:
    node_conversations = agent_sessions.flow_node_conversations

    def project(session: Any, prepared: Any, index: dict[str, Any]) -> dict[str, Any]:
        node_conversations.assert_prepared_flow_run_conversation_events_current(session, prepared)
        return index

    return await run_formal_events(
        container,
        lambda session: node_conversations.prepare_flow_run_conversation_events(
            session, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        ),
        lambda prepared: conversation_history.user_message_index(prepared.handle, history_cursor),
        project,
        history=True,
    )


@router.get(f"{_BASE}/{{binding_id}}/events")
async def node_session_events(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    container: ContainerDep,
    cursor: str | None = Query(default=None, max_length=200),
    history_cursor: str | None = Query(default=None, max_length=200),
    diagnostic_trigger: str | None = Query(default=None, max_length=40),
) -> dict[str, Any]:
    try:
        node_conversations = agent_sessions.flow_node_conversations
        # The latest-window route is interactive. Older pages are browser prefetch
        # and must not occupy its Runtime/DB lane while a live turn is recovering.
        return await run_formal_events(
            container,
            lambda session: node_conversations.prepare_flow_run_conversation_events(
                session,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=binding_id,
                cursor=cursor,
                history_cursor=history_cursor,
                diagnostic_trigger=diagnostic_trigger,
            ),
            node_conversations.read_prepared_flow_run_conversation_events,
            node_conversations.project_prepared_flow_run_conversation_events,
            history=bool(history_cursor and not cursor),
        )
    except DomainError as exc:
        if exc.code not in {
            "EXECUTOR_UNAVAILABLE",
            "RUNTIME_READ_SATURATED",
            "RUNTIME_READ_PER_RUNTIME_SATURATED",
            "RUNTIME_BUSINESS_READ_TIMEOUT",
        }:
            raise
        raise DomainError(
            "AGENT_RUNTIME_UNAVAILABLE",
            "Agent 运行环境暂时不可读取，请稍后重试；FlowWeave 未自动修改会话或运行环境",
            503,
        ) from exc


@router.get(f"{_BASE}/{{binding_id}}/hydration")
async def node_session_hydration(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    container: ContainerDep,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, Any]:
    principal = current_principal()
    if principal is None:
        raise DomainError("AUTHENTICATION_REQUIRED", "请先登录", 401)
    try:
        node_conversations = agent_sessions.flow_node_conversations
        read_hydration = node_conversations.read_prepared_node_conversation_hydration
        async with hydration_response_budget(container.settings.hydration_read_timeout_seconds):
            prepared = await observe_hydration_phase(
                container,
                "prepare_db",
                run_blocking_hydration(
                    container,
                    lambda session: node_conversations.prepare_node_conversation_hydration(
                        session,
                        flow_run_id=flow_run_id,
                        attempt_id=attempt_id,
                        binding_id=binding_id,
                    ),
                ),
            )

            async def load() -> dict[str, Any]:
                snapshot = await observe_hydration_phase(
                    container,
                    "runtime_read",
                    run_hydration_runtime(
                        container,
                        lambda: read_hydration(prepared, cursor)
                        if cursor
                        else read_hydration(prepared),
                    ),
                )
                return await observe_hydration_phase(
                    container,
                    "project_db",
                    run_blocking_hydration(
                        container,
                        lambda session: node_conversations.project_prepared_node_conversation_hydration(
                            session, prepared, snapshot
                        ),
                    ),
                )

            if cursor:
                result = await container.conversation_hydration_cache.read_incremental(
                    prepared.key, cursor, load
                )
                return {**result, "incremental_from": cursor}
            return await container.conversation_hydration_cache.refresh(prepared.key, load)
    except DomainError as exc:
        if exc.code not in {
            "EXECUTOR_UNAVAILABLE",
            "RUNTIME_READ_SATURATED",
            "RUNTIME_READ_PER_RUNTIME_SATURATED",
            "RUNTIME_BUSINESS_READ_TIMEOUT",
        }:
            raise
        raise DomainError(
            "AGENT_RUNTIME_UNAVAILABLE",
            "Agent 运行环境暂时不可读取，请稍后重试；FlowWeave 未自动修改会话或运行环境",
            503,
        ) from exc


@router.get(f"{_BASE}/{{binding_id}}/head")
async def node_session_head(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> dict[str, str | None]:
    return await run_blocking(
        container,
        lambda session: agent_sessions.flow_node_conversations.node_conversation_head(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        ),
    )


@router.get(f"{_BASE}/{{binding_id}}/input-readiness")
async def node_session_input_readiness(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> dict[str, bool | str]:
    return await run_blocking(
        container,
        lambda session: agent_sessions.flow_node_conversations.node_input_readiness(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        ),
    )


@router.get(f"{_BASE}/{{binding_id}}/context")
async def node_session_context(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking(
        container,
        lambda session: agent_sessions.flow_node_conversations.node_conversation_context(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        ),
    )


@router.get(f"{_BASE}/{{binding_id}}/pending-confirmation")
async def node_pending_confirmation(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking(
        container,
        lambda session: agent_sessions.flow_node_conversations.node_pending_confirmation(
            session, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/pending-confirmation/decision", status_code=202)
async def decide_node_confirmation(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeConfirmationDecisionWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_mutation(
        container,
        lambda session: agent_sessions.flow_node_conversations.decide_node_confirmation(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            expected_pending_digest=payload.expected_pending_digest,
            accept=payload.accept,
            reason=payload.reason,
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/model")
async def switch_node_session_model(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeSessionModelWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: agent_sessions.flow_node_conversations.switch_node_conversation_model(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            model_provider_id=payload.model_provider_id,
            model_name=payload.model_name,
            reasoning_effort=payload.reasoning_effort,
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/condense", status_code=202)
async def condense_node_session(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    db: Db,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.condense_node_conversation(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            idempotency_key=_key(idempotency_key, "condense-node-session", binding_id),
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/messages", status_code=202)
async def node_session_message(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeSessionMessageWrite,
    db: Db,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    node_messages = agent_sessions.flow_node_conversations
    if idempotency_key:
        await run_sync(
            db,
            lambda session: (
                node_messages.authorize_node_message_submission(
                    session,
                    flow_run_id=flow_run_id,
                    attempt_id=attempt_id,
                    binding_id=binding_id,
                ),
                message_submissions.begin(session, binding_id, idempotency_key),
            ),
        )
    fence = (
        message_submissions.DispatchFence(
            container.database.control_sessions, binding_id, idempotency_key
        )
        if idempotency_key
        else None
    )
    arguments = {
        "attachments": tuple(
            cast(dict[str, str | int], item.model_dump(exclude_none=True))
            for item in payload.attachments
        ),
        "references": tuple(item.model_dump(exclude_none=True) for item in payload.references),
        "workspace_references": tuple(item.model_dump() for item in payload.workspace_references),
        "annotations": tuple(payload.annotations),
    }
    try:
        with message_submissions.fenced(fence):
            prepared = await run_sync(
                db,
                lambda session: node_messages.prepare_running_node_message(
                    session,
                    flow_run_id=flow_run_id,
                    attempt_id=attempt_id,
                    binding_id=binding_id,
                    content=payload.content,
                    **arguments,
                ),
            )
            result, queued_during_turn, compacted = await run_blocking_message(
                container,
                lambda _session: node_messages.dispatch_running_node_message(prepared),
            )
            return await run_sync(
                db,
                lambda session: node_messages.finalize_running_node_message(
                    session,
                    prepared,
                    result,
                    queued_during_turn=queued_during_turn,
                    compacted=compacted,
                ),
            )

    except DomainError:
        if idempotency_key:
            await run_sync(
                db,
                lambda session: message_submissions.discard_preparation(
                    session, binding_id, idempotency_key
                ),
            )
        raise


@router.get(f"{_BASE}/{{binding_id}}/messages/{{submission_id}}")
async def node_message_submission_status(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    submission_id: str,
    db: Db,
) -> dict[str, str | None]:
    """Read the durable delivery outcome; never touches the Runtime."""

    node_messages = agent_sessions.flow_node_conversations
    return await run_sync(
        db,
        lambda session: (
            node_messages.authorize_node_message_submission(
                session,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=binding_id,
            ),
            message_submissions.status(session, binding_id, submission_id),
        )[1],
    )


@router.post(f"{_BASE}/{{binding_id}}/messages/{{submission_id}}/cancel")
async def cancel_node_message_submission(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    submission_id: str,
    db: Db,
) -> dict[str, bool]:
    node_messages = agent_sessions.flow_node_conversations
    return await run_sync(
        db,
        lambda session: (
            node_messages.authorize_node_message_submission(
                session,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=binding_id,
            ),
            message_submissions.cancel(session, binding_id, submission_id),
        )[1],
    )


@router.post(f"{_BASE}/{{binding_id}}/messages/{{event_id}}/rerun", status_code=202)
async def rerun_node_message(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    event_id: str,
    payload: NodeSessionMessageWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_message(
        container,
        lambda session: agent_sessions.flow_node_conversations.rerun_node_message(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            event_id=event_id,
            content=payload.content,
            attachments=tuple(
                cast(dict[str, str | int], item.model_dump(exclude_none=True))
                for item in payload.attachments
            ),
            references=tuple(item.model_dump(exclude_none=True) for item in payload.references),
            workspace_references=tuple(item.model_dump() for item in payload.workspace_references),
            annotations=tuple(payload.annotations),
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/fork", status_code=201)
async def fork_node_session(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeForkWrite,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: agent_sessions.flow_node_conversations.fork_node_conversation(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            event_id=payload.event_id,
            title=payload.title,
            idempotency_key=_key(idempotency_key, "fork-node-agent-session", binding_id),
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/streaming-migration", status_code=201)
async def migrate_node_session(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: NodeSessionModelWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    # New node conversations already have the shared streaming callback.  The
    # route is retained for parity and returns the same scoped conversation.
    del payload
    return await run_blocking(
        container,
        lambda session: agent_sessions.flow_node_conversations.get_node_session_view(
            session, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        ),
    )


class ResumableNodeAttachmentWrite(_Write):
    filename: str = Field(min_length=1, max_length=240)
    mime_type: str = Field(default="application/octet-stream", max_length=200)
    total_size: int = Field(gt=0, le=25 * 1024 * 1024)
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)


async def _resumable_node_attachment_part(file: UploadFile) -> bytes:
    content = await file.read(256 * 1024 + 1)
    if len(content) > 256 * 1024:
        raise DomainError("AGENT_ATTACHMENT_PART_INVALID", "附件分片不能超过 256 KiB", 422)
    return content


@router.post(f"{_BASE}/attachments/uploads", status_code=201)
async def create_resumable_node_draft_attachment_upload(
    flow_run_id: str, attempt_id: str, payload: ResumableNodeAttachmentWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.create_resumable_node_attachment_upload(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=None,
            filename=payload.filename,
            content_type=payload.mime_type,
            total_size=payload.total_size,
            attachment_owner_id=payload.conversation_id,
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/attachments/uploads", status_code=201)
async def create_resumable_node_attachment_upload(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: ResumableNodeAttachmentWrite,
    db: Db,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.create_resumable_node_attachment_upload(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            filename=payload.filename,
            content_type=payload.mime_type,
            total_size=payload.total_size,
        ),
    )


@router.get(f"{_BASE}/attachments/uploads/{{upload_id}}")
async def resumable_node_attachment_upload_status(
    flow_run_id: str,
    attempt_id: str,
    upload_id: str,
    db: Db,
    binding_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.resumable_node_attachment_upload_status(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            upload_id=upload_id,
        ),
    )


@router.put(f"{_BASE}/attachments/uploads/{{upload_id}}/parts/{{part_number}}")
async def upload_resumable_node_attachment_part(
    flow_run_id: str,
    attempt_id: str,
    upload_id: str,
    part_number: int,
    db: Db,
    file: Annotated[UploadFile, File()],
    binding_id: str | None = Query(default=None),
) -> dict[str, Any]:
    content = await _resumable_node_attachment_part(file)
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.upload_resumable_node_attachment_part(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            upload_id=upload_id,
            part_number=part_number,
            content=content,
        ),
    )


@router.post(f"{_BASE}/attachments/uploads/{{upload_id}}/complete", status_code=201)
async def complete_resumable_node_attachment_upload(
    flow_run_id: str,
    attempt_id: str,
    upload_id: str,
    db: Db,
    binding_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.complete_resumable_node_attachment_upload(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            upload_id=upload_id,
        ),
    )


@router.delete(f"{_BASE}/attachments/uploads/{{upload_id}}", status_code=204)
async def cancel_resumable_node_attachment_upload(
    flow_run_id: str,
    attempt_id: str,
    upload_id: str,
    db: Db,
    binding_id: str | None = Query(default=None),
) -> Response:
    await run_sync(
        db,
        lambda session: agent_sessions.flow_node_conversations.cancel_resumable_node_attachment_upload(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            upload_id=upload_id,
        ),
    )
    return Response(status_code=204)


@router.post(f"{_BASE}/{{binding_id}}/attachments", status_code=201)
async def upload_node_attachment(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    container: ContainerDep,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    content = await file.read(25 * 1024 * 1024 + 1)
    return await run_blocking_mutation(
        container,
        lambda session: agent_sessions.flow_node_conversations.upload_node_attachment(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            filename=file.filename or "attachment",
            content_type=file.content_type or "application/octet-stream",
            content=content,
        ),
    )


@router.delete(f"{_BASE}/{{binding_id}}/attachments", status_code=204)
async def delete_pending_node_attachment(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    container: ContainerDep,
    path: str = Query(min_length=1, max_length=300),
) -> Response:
    await run_blocking_mutation(
        container,
        lambda session: agent_sessions.flow_node_conversations.delete_pending_node_attachment(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            path=path,
        ),
    )
    return Response(status_code=204)


@router.post(f"{_BASE}/attachments", status_code=201)
async def upload_node_draft_attachment(
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    file: Annotated[UploadFile, File()],
    conversation_id: str | None = Query(default=None, min_length=36, max_length=36),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    del work_directory_id
    content = await file.read(25 * 1024 * 1024 + 1)
    return await run_blocking_mutation(
        container,
        lambda session: agent_sessions.flow_node_conversations.upload_node_attachment(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            attachment_owner_id=conversation_id,
            filename=file.filename or "attachment",
            content_type=file.content_type or "application/octet-stream",
            content=content,
        ),
    )


@router.delete(f"{_BASE}/draft-attachments/{{conversation_id}}", status_code=204)
async def delete_node_draft_attachments(
    flow_run_id: str,
    attempt_id: str,
    conversation_id: str,
    container: ContainerDep,
    path: str | None = Query(default=None),
) -> Response:
    await run_blocking_mutation(
        container,
        lambda session: agent_sessions.flow_node_conversations.delete_node_draft_attachment(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            owner_id=conversation_id,
            path=path,
        )
        if path
        else agent_sessions.flow_node_conversations.delete_node_draft_attachments(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            owner_id=conversation_id,
        ),
    )
    return Response(status_code=204)


@router.post(f"{_BASE}/{{binding_id}}/interrupt", status_code=202)
async def interrupt_node_session(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> dict[str, bool]:
    return await run_blocking_control(
        container,
        lambda session: agent_sessions.flow_node_conversations.interrupt_node_conversation(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/goal", status_code=202)
async def control_node_session_goal(
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    payload: ConversationGoalWrite,
    container: ContainerDep,
) -> dict[str, bool]:
    return await run_blocking_control(
        container,
        lambda session: agent_sessions.flow_node_conversations.control_goal(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
            action=payload.action,
            objective=payload.objective,
            max_iterations=payload.max_iterations,
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/resume", status_code=202)
async def resume_node_session(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_control(
        container,
        lambda session: agent_sessions.flow_node_conversations.resume_node_conversation(
            session,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding_id,
        ),
    )


@router.post(f"{_BASE}/{{binding_id}}/stop", status_code=202)
async def stop_node_session(
    flow_run_id: str, attempt_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_control(
        container,
        lambda session: agent_sessions.flow_node_conversations.stop_node_conversation(
            session, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding_id
        ),
    )


@router.websocket(f"{_BASE}/{{binding_id}}/stream")
async def node_session_stream(
    websocket: WebSocket,
    flow_run_id: str,
    attempt_id: str,
    binding_id: str,
    container: ContainerDep,
    after_seq: int | None = Query(default=None, ge=-1, le=9_007_199_254_740_991),
) -> None:
    token = bind_settings(container.settings)
    try:
        async with container.database.session() as db:
            try:
                adapter, handle = await db.run_sync(
                    lambda session: (
                        agent_sessions.flow_node_conversations.node_runtime_stream_details(
                            session,
                            flow_run_id=flow_run_id,
                            attempt_id=attempt_id,
                            binding_id=binding_id,
                        )
                    )
                )
            except DomainError as exc:
                await websocket.close(code=4409, reason=exc.message)
                return
        with runtime_context(container.runtime):
            runtime = runtime_for(adapter, handle)
        await websocket.accept()
        try:
            await _forward_runtime_events(
                websocket,
                runtime,
                handle,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=binding_id,
                after_seq=after_seq,
            )
        except WebSocketDisconnect:
            pass
        except Exception:
            await websocket.close(code=1011, reason="Runtime stream unavailable")
    finally:
        reset_settings(token)


@router.websocket(f"{_BASE}/terminal")
@router.websocket(f"{_BASE}/{{binding_id}}/terminal")
async def node_session_terminal(
    websocket: WebSocket,
    flow_run_id: str,
    attempt_id: str,
    container: ContainerDep,
    binding_id: str | None = None,
) -> None:
    token = bind_settings(container.settings)
    terminal: environments.ManagedTerminal | None = None
    terminal_slot_acquired = False
    try:
        try:
            rows = max(2, min(int(websocket.query_params.get("rows", "24")), 200))
            columns = max(20, min(int(websocket.query_params.get("columns", "80")), 400))
        except ValueError:
            rows, columns = 24, 80
        async with container.database.session() as db:
            try:

                def terminal_details(session: Any) -> tuple[str, str, str]:
                    if binding_id:
                        return (
                            *agent_sessions.flow_node_conversations.node_terminal_resource_details(
                                session,
                                flow_run_id=flow_run_id,
                                attempt_id=attempt_id,
                                binding_id=binding_id,
                            ),
                            agent_sessions.flow_node_workspace.conversation_working_directory(
                                session,
                                flow_run_id=flow_run_id,
                                attempt_id=attempt_id,
                                binding_id=binding_id,
                            ),
                        )
                    return (
                        agent_sessions.flow_node_conversations.node_draft_terminal_resource_details(
                            session,
                            flow_run_id=flow_run_id,
                            attempt_id=attempt_id,
                        )
                    )

                resource_name, runtime_id, working_directory = await db.run_sync(terminal_details)
            except DomainError as exc:
                await websocket.close(code=4409, reason=exc.message)
                return
        await acquire_terminal_slot(container)
        terminal_slot_acquired = True
        terminal = await run_terminal_control(
            container,
            lambda: environments.open_managed_terminal(
                resource_name,
                resource_id=runtime_id,
                session_name=f"flowweave-node-{binding_id or 'draft'}",
                working_dir=working_directory,
                rows=rows,
                columns=columns,
            ),
        )
        await websocket.accept()

        async def forward_output() -> None:
            assert terminal is not None
            while True:
                chunk, eof = await run_terminal_stream(container, terminal.read)
                if chunk:
                    await websocket.send_bytes(chunk)
                if eof:
                    return

        output = asyncio.create_task(forward_output())
        try:
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    return
                text = message.get("text")
                if not isinstance(text, str):
                    continue
                try:
                    value = json.loads(text)
                except json.JSONDecodeError:
                    value = {"type": "input", "data": text}
                if value.get("type") == "resize":
                    terminal_rows = max(2, min(int(value.get("rows", 24)), 200))
                    terminal_columns = max(20, min(int(value.get("columns", 80)), 400))
                    await run_terminal_control(
                        container,
                        lambda rows=terminal_rows, columns=terminal_columns: terminal.resize(
                            rows, columns
                        ),
                    )
                elif value.get("type") == "input":
                    terminal_input = str(value.get("data", "")).encode()
                    await run_terminal_control(
                        container, lambda data=terminal_input: terminal.write(data)
                    )
        except WebSocketDisconnect:
            pass
        finally:
            output.cancel()
            await asyncio.gather(output, return_exceptions=True)
    finally:
        try:
            if terminal is not None:
                await run_terminal_control(container, terminal.close)
        finally:
            if terminal_slot_acquired:
                release_terminal_slot(container)
            reset_settings(token)

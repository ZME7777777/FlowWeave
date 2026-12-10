from __future__ import annotations

import asyncio
import base64
import json
import logging
from time import time
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, quote, urlencode
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from flowweave.bootstrap.container import Container
from flowweave.modules.agent_sessions.application import history as conversation_history
from flowweave.modules.agent_sessions.application import (
    history_access,
    history_sessions,
    management_deletion,
    message_submissions,
    schedule_history,
    sidebar_conversations,
)
from flowweave.modules.agent_sessions.application import schedules as conversation_schedules
from flowweave.modules.agent_sessions.application import search as conversation_search
from flowweave.modules.agent_sessions.public import conversations
from flowweave.modules.agent_workspaces.application import git_settings, work_directories, workspace
from flowweave.modules.agent_workspaces.presentation.browser_content import BrowserContent
from flowweave.modules.environments import public as environments
from flowweave.modules.users.application.security import current_principal, digest_session_token
from flowweave.modules.users.application.service import SESSION_COOKIE
from flowweave.runtime.dependencies import runtime_context
from flowweave.runtime.read_budget import hydration_response_budget
from flowweave.runtime.routing import runtime_for
from flowweave.shared.browser_preview import (
    PREVIEW_RESPONSE_HEADERS,
    PREVIEW_TTL_SECONDS,
    BrowserPreview,
    deployment_path,
)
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
from flowweave.shared.infrastructure.docker_controller import (
    DockerControllerClient,
    DockerControllerError,
)
from flowweave.shared.runtime_stream import forward_runtime_stream
from flowweave.shared.schemas import (
    ConversationGoalWrite,
    MCPWorkspaceProbeWrite,
    WorkspaceGitSwitchWrite,
)
from flowweave.shared.settings import bind_settings, reset_settings

router = APIRouter()
_logger = logging.getLogger(__name__)
ContainerDep = Annotated[Container, Depends(get_container)]


def _browser_target_unavailable_response() -> Response:
    return Response(
        content="""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>内置浏览器说明</title></head>
<body>
  <main>
    <h1>内置浏览器说明</h1>
    <p>仅支持访问当前服务内部的文件和网站。</p>
  </main>
</body>
</html>""",
        status_code=502,
        media_type="text/html",
        headers=PREVIEW_RESPONSE_HEADERS,
    )


class _Write(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentWorkspaceCapabilitiesWrite(_Write):
    capability_version_ids: list[str] = Field(default_factory=list)


class AgentWorkspaceSessionConfigurationWrite(_Write):
    capability_version_ids: list[str] = Field(default_factory=list, max_length=100)
    credential_ids: list[str] = Field(default_factory=list, max_length=100)


class AgentWorkspaceGitCredentialBindingWrite(_Write):
    repository_url: str = Field(min_length=9, max_length=2048)
    token: SecretStr = Field(default=SecretStr(""), max_length=4096)


class AgentWorkspaceGitCredentialBindingsWrite(_Write):
    bindings: list[AgentWorkspaceGitCredentialBindingWrite] = Field(
        default_factory=list, max_length=100
    )


@router.get("/agent-workspaces/{workspace_id}/settings/git")
async def get_agent_git_identity(
    workspace_id: str, container: ContainerDep
) -> dict[str, str | bool]:
    return await run_blocking_auxiliary(
        container, lambda db: git_settings.git_identity(db, workspace_id)
    )


@router.post("/agent-workspaces/{workspace_id}/settings/git/synchronize")
async def synchronize_agent_git_identity(
    workspace_id: str, container: ContainerDep
) -> dict[str, str | bool]:
    return await run_blocking_mutation(
        container, lambda db: git_settings.synchronize_profile_identity(db, workspace_id)
    )


@router.get("/agent-workspaces/{workspace_id}/settings/git/credentials")
async def get_agent_git_credentials(
    workspace_id: str, container: ContainerDep
) -> list[dict[str, str | bool]]:
    return await run_blocking_auxiliary(
        container, lambda db: git_settings.list_git_credentials(db, workspace_id)
    )


@router.put("/agent-workspaces/{workspace_id}/settings/git/credentials")
async def replace_agent_git_credentials(
    workspace_id: str, payload: AgentWorkspaceGitCredentialBindingsWrite, container: ContainerDep
) -> list[dict[str, str | bool]]:
    return await run_blocking_mutation(
        container,
        lambda db: git_settings.replace_git_credentials(
            db,
            workspace_id,
            [
                git_settings.GitCredentialBindingWrite(
                    item.repository_url, item.token.get_secret_value()
                )
                for item in payload.bindings
            ],
        ),
    )


AgentWorkDirectoryPathWrite = Annotated[str, Field(min_length=1, max_length=500)]


class AgentWorkDirectoryCreateWrite(_Write):
    display_name: str = Field(min_length=1, max_length=160)
    selected_paths: list[AgentWorkDirectoryPathWrite] = Field(min_length=1, max_length=20)


class AgentWorkDirectoryPatchWrite(_Write):
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    selected_paths: list[AgentWorkDirectoryPathWrite] | None = Field(
        default=None, min_length=1, max_length=20
    )


class AgentWorkspaceEntriesDeleteWrite(_Write):
    paths: list[str] = Field(min_length=1, max_length=100)


class AgentConversationPatchWrite(_Write):
    title: str = Field(min_length=1, max_length=200)


class AgentConversationUnreadWrite(_Write):
    unread: bool
    unread_origin: Literal["MANUAL", "SYSTEM"] | None = None


class AgentConversationPinnedWrite(_Write):
    pinned: bool


class AgentConversationSearchWrite(_Write):
    query: str = Field(min_length=1, max_length=500)
    work_directory_ids: list[str] | None = Field(default=None, max_length=100)
    include_root: bool = True


class AgentConversationOrderWrite(_Write):
    ordered_binding_ids: list[str] = Field(min_length=1, max_length=500)


class AgentConversationManagementDeleteWrite(_Write):
    binding_ids: list[str] = Field(min_length=1, max_length=100)


class AgentConversationManagementArchiveWrite(_Write):
    binding_ids: list[str] = Field(min_length=1, max_length=20)


class AgentConversationDeletionJobWrite(_Write):
    binding_ids: list[str] = Field(min_length=1, max_length=500)


class AgentConversationScheduleWrite(_Write):
    name: str = Field(min_length=1, max_length=220)
    prompt: str = Field(min_length=1, max_length=200_000)
    cron_expression: str = Field(min_length=9, max_length=120)
    workspace_mode: Literal["AUTOMATION", "EXISTING"] = "AUTOMATION"
    work_directory_id: str | None = Field(default=None, min_length=1, max_length=36)
    conversation_mode: Literal["NEW", "CONTINUE"] = "NEW"
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)
    capability_version_ids: list[str] = Field(default_factory=list, max_length=100)
    credential_ids: list[str] = Field(default_factory=list, max_length=100)


class AgentConversationScheduleStateWrite(_Write):
    expected_row_version: int = Field(ge=1)
    status: Literal["ACTIVE", "PAUSED"]


class AgentConversationSchedulePatchWrite(_Write):
    expected_row_version: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=220)
    prompt: str = Field(min_length=1, max_length=200_000)
    cron_expression: str = Field(min_length=9, max_length=120)
    conversation_mode: Literal["NEW", "CONTINUE"]
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)
    capability_version_ids: list[str] = Field(default_factory=list, max_length=100)
    credential_ids: list[str] = Field(default_factory=list, max_length=100)


class AgentConversationCapabilityAddWrite(_Write):
    capability_version_id: str = Field(min_length=1, max_length=36)


class AgentConversationCapabilityBatchWrite(_Write):
    capability_version_ids: list[str] = Field(min_length=1, max_length=100)


class AgentConversationCredentialSyncWrite(_Write):
    credential_ids: list[str] = Field(default_factory=list, max_length=100)


class AgentWorkspaceEntryCreateWrite(_Write):
    parent_path: str = Field(min_length=1, max_length=500)
    name: str = Field(min_length=1, max_length=240)
    kind: Literal["FILE", "DIRECTORY"]


class AgentAttachmentReference(_Write):
    path: str = Field(min_length=1, max_length=300)
    image_data_url: str | None = Field(default=None, max_length=35_000_000)
    filename: str | None = Field(default=None, max_length=240)
    mime_type: str | None = Field(default=None, max_length=200)
    byte_size: int | None = Field(default=None, ge=0, le=25 * 1024 * 1024)


class AgentConversationReference(_Write):
    source_binding_id: str = Field(min_length=1, max_length=36)
    source_event_id: str | None = Field(default=None, min_length=1, max_length=200)
    selection: dict[str, int] | None = None


class AgentWorkspaceReference(_Write):
    path: str = Field(min_length=1, max_length=500)
    kind: Literal["file", "directory"]
    display_name: str = Field(min_length=1, max_length=240)
    selection: dict[str, int] | None = None


def _empty_attachment_references() -> list[AgentAttachmentReference]:
    return []


def _empty_conversation_references() -> list[AgentConversationReference]:
    return []


class AgentConversationBootstrapWrite(_Write):
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)
    work_directory_id: str | None = Field(default=None, min_length=1, max_length=36)
    content: str = Field(max_length=200_000)
    attachments: list[AgentAttachmentReference] = Field(
        default_factory=_empty_attachment_references, max_length=10
    )
    references: list[AgentConversationReference] = Field(
        default_factory=_empty_conversation_references, max_length=10
    )
    workspace_references: list[AgentWorkspaceReference] = Field(default_factory=list, max_length=20)
    annotations: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    goal_objective: str | None = Field(default=None, min_length=1, max_length=20_000)
    capability_version_ids: list[str] | None = Field(default=None, max_length=100)
    credential_ids: list[str] | None = Field(default=None, max_length=100)


class AgentMessageWrite(_Write):
    content: str = Field(max_length=200_000)
    attachments: list[AgentAttachmentReference] = Field(
        default_factory=_empty_attachment_references, max_length=10
    )
    references: list[AgentConversationReference] = Field(
        default_factory=_empty_conversation_references, max_length=10
    )
    workspace_references: list[AgentWorkspaceReference] = Field(default_factory=list, max_length=20)
    annotations: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    # The ask_user question this message answers; carried in the message envelope.
    answered_question: str | None = Field(default=None, max_length=2000)


class AgentConversationModelWrite(_Write):
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)


class AgentConversationForkWrite(_Write):
    event_id: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=240)


class AgentSidebarConversationWrite(_Write):
    conversation_id: str = Field(min_length=36, max_length=36)
    content: str = Field(max_length=200_000)
    attachments: list[AgentAttachmentReference] = Field(
        default_factory=_empty_attachment_references, max_length=10
    )
    references: list[AgentConversationReference] = Field(
        default_factory=_empty_conversation_references, max_length=10
    )
    annotations: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


class AgentStreamingMigrationWrite(_Write):
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str | None = Field(default=None, min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)


class AgentConfirmationDecisionWrite(_Write):
    expected_pending_digest: str = Field(min_length=1, max_length=128)
    accept: bool
    reason: str = Field(min_length=1, max_length=2_000)


def _terminal_instance_id(value: str | None) -> str:
    try:
        return str(UUID(value or ""))
    except ValueError as exc:
        raise DomainError("AGENT_TERMINAL_ID_INVALID", "终端实例标识无效", 422) from exc


def _key(value: str | None, action: str, identifier: str) -> str:
    return command_key(value, fallback=f"{action}:{identifier}:{uuid4()}")


def _project_stream_event(
    event: dict[str, Any], *, workspace_id: str, binding_id: str, working_directory: str
) -> dict[str, Any]:
    if event.get("type") != "event" or not isinstance(event.get("event"), dict):
        return event
    native_event = event["event"]
    payload = native_event.get("payload")
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        return event
    content = conversations.project_sandbox_images(
        payload["content"],
        workspace_id=workspace_id,
        binding_id=binding_id,
        working_directory=working_directory,
    )
    display_content, references, workspace_references, annotations = (
        conversations.project_conversation_references(content)
    )
    projected_payload = {**payload, "content": content}
    if str(payload.get("source") or "").lower() in {"user", "human"}:
        projected_payload["display_content"] = display_content
    answered = conversations.project_answered_question(content)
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
    workspace_id: str,
    binding_id: str,
    working_directory: str,
    after_seq: int | None = None,
) -> None:
    """Forward one transient Runtime stream while actively observing disconnects.

    An idle Runtime event stream has no writes through which ``send_json`` can
    notice a browser refresh.  Keep a receive pending as well, so closing the
    WebSocket also closes the upstream async generator and its Provider relay.
    """

    async def project(event: dict[str, Any]) -> dict[str, Any]:
        return _project_stream_event(
            event,
            workspace_id=workspace_id,
            binding_id=binding_id,
            working_directory=working_directory,
        )

    await forward_runtime_stream(
        websocket, runtime.stream_events(handle, after_seq=after_seq), project
    )


@router.get("/agent-workspaces/default")
async def get_default_agent_workspace(db: Db) -> dict[str, Any]:
    return await run_sync(db, conversations.default_workspace)


@router.get("/agent-workspaces/{workspace_id}")
async def get_agent_workspace(workspace_id: str, db: Db) -> dict[str, Any]:
    return await run_sync(db, lambda session: conversations.get_workspace(session, workspace_id))


@router.get("/agent-workspaces/{workspace_id}/capabilities")
async def get_agent_workspace_capabilities(workspace_id: str, db: Db) -> list[dict[str, str]]:
    return await run_sync(
        db, lambda session: conversations.workspace_capabilities(session, workspace_id)
    )


@router.put("/agent-workspaces/{workspace_id}/capabilities")
async def put_agent_workspace_capabilities(
    workspace_id: str, payload: AgentWorkspaceCapabilitiesWrite, db: Db
) -> list[dict[str, str]]:
    return await run_sync(
        db,
        lambda session: conversations.replace_workspace_capabilities(
            session, workspace_id, tuple(payload.capability_version_ids)
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/session-configuration")
async def get_agent_workspace_session_configuration(
    workspace_id: str,
    db: Db,
    work_directory_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, list[str]]:
    return await run_sync(
        db,
        lambda session: conversations.workspace_session_configuration(
            session, workspace_id, work_directory_id
        ),
    )


@router.put("/agent-workspaces/{workspace_id}/session-configuration")
async def put_agent_workspace_session_configuration(
    workspace_id: str,
    payload: AgentWorkspaceSessionConfigurationWrite,
    db: Db,
    work_directory_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, list[str]]:
    return await run_sync(
        db,
        lambda session: conversations.replace_workspace_session_configuration(
            session,
            workspace_id,
            tuple(payload.capability_version_ids),
            tuple(payload.credential_ids),
            work_directory_id,
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/capabilities/{capability_version_id}/mcp-readiness")
async def probe_agent_workspace_mcp_readiness(
    workspace_id: str,
    capability_version_id: str,
    container: ContainerDep,
    payload: MCPWorkspaceProbeWrite | None = None,
) -> dict[str, Any]:
    return await run_blocking(
        container,
        lambda session: conversations.probe_workspace_mcp_readiness(
            session,
            workspace_id,
            capability_version_id,
            read_only_tool_call=payload.read_only_tool_call if payload else None,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/runtime")
async def get_agent_workspace_runtime(workspace_id: str, db: Db) -> dict[str, Any]:
    return await run_sync(db, lambda session: conversations.runtime_status(session, workspace_id))


@router.post("/agent-workspaces/{workspace_id}/runtime/replacements", status_code=202)
async def replace_agent_workspace_runtime(
    workspace_id: str, db: Db, idempotency_key: IdempotencyKey = None
) -> dict[str, Any]:
    del idempotency_key
    return await run_sync(
        db,
        lambda session: conversations.request_runtime_replacement(session, workspace_id),
    )


@router.get("/agent-workspaces/{workspace_id}/work-directories")
async def list_agent_work_directories(
    workspace_id: str,
    db: Db,
    include_archived: bool = Query(default=False),
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: work_directories.list_work_directories(
            session, workspace_id, include_archived=include_archived
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/workspace")
async def get_agent_workspace_details(
    workspace_id: str,
    container: ContainerDep,
    work_directory_id: str | None = Query(default=None),
    binding_id: str | None = Query(default=None),
    full_index: bool = Query(default=False),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: workspace.details(
            session,
            workspace_id,
            work_directory_id=work_directory_id,
            binding_id=binding_id,
            full_index=full_index,
        ),
    )


@router.get(
    "/agent-workspaces/{workspace_id}/browser/{scheme}/{port}/_preview/{preview_token}/{path:path}"
)
@router.options(
    "/agent-workspaces/{workspace_id}/browser/{scheme}/{port}/_preview/{preview_token}/{path:path}",
    include_in_schema=False,
)
async def proxy_agent_workspace_preview(
    workspace_id: str,
    scheme: Literal["http", "https"],
    port: int,
    preview_token: str,
    path: str,
    request: Request,
    container: ContainerDep,
) -> Response:
    preview = getattr(request.state, "browser_preview", None)
    if not isinstance(preview, BrowserPreview):
        raise DomainError("AUTHENTICATION_REQUIRED", "请先登录", 401)
    return await _proxy_agent_workspace_browser(
        workspace_id,
        scheme,
        port,
        path,
        request,
        container,
        binding_id=preview.binding_id,
        work_directory_id=preview.work_directory_id,
        deployment_base_path=preview.deployment_base_path,
        preview_token=preview_token,
    )


@router.get("/agent-workspaces/{workspace_id}/browser/{scheme}/{port}/{path:path}")
async def proxy_agent_workspace_browser(
    workspace_id: str,
    scheme: Literal["http", "https"],
    port: int,
    path: str,
    request: Request,
    container: ContainerDep,
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
    deployment_base_path: str = Query(default=""),
) -> Response:
    return await _proxy_agent_workspace_browser(
        workspace_id,
        scheme,
        port,
        path,
        request,
        container,
        binding_id=binding_id,
        work_directory_id=work_directory_id,
        deployment_base_path=deployment_base_path,
    )


async def _proxy_agent_workspace_browser(
    workspace_id: str,
    scheme: Literal["http", "https"],
    port: int,
    path: str,
    request: Request,
    container: ContainerDep,
    *,
    binding_id: str | None,
    work_directory_id: str | None,
    deployment_base_path: str,
    preview_token: str | None = None,
) -> Response:
    """Serve one user-authorized Agent Runtime loopback page through the platform."""

    normalized_path = f"/{path.lstrip('/')}"
    if preview_token is not None and not isinstance(
        getattr(request.state, "browser_preview", None), BrowserPreview
    ):
        raise DomainError("AUTHENTICATION_REQUIRED", "请先登录", 401)
    deployment_base_path = deployment_path(deployment_base_path)
    if (
        not 1 <= port <= 65535
        or "//" in normalized_path
        or "\\" in normalized_path
        or any(part in {".", ".."} for part in normalized_path.split("/"))
    ):
        raise DomainError("AGENT_BROWSER_PATH_INVALID", "浏览器路径无效", 422)
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(request.url.query, keep_blank_values=True)
            if key
            not in {"binding_id", "work_directory_id", "deployment_base_path", "preview_token"}
        ],
        doseq=True,
    )
    resource_name, resource_id = await run_blocking_auxiliary(
        container,
        lambda session: workspace.browser_resource_details(
            session,
            workspace_id,
            work_directory_id=work_directory_id,
            binding_id=binding_id,
        ),
    )
    if request.method == "OPTIONS":
        return Response(
            status_code=204,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, X-Requested-With",
                "Cache-Control": "no-store",
            },
        )
    try:
        result: dict[str, Any] = await run_terminal_control(
            container,
            lambda: DockerControllerClient(container.settings).browser_fetch(
                resource_name=resource_name,
                resource_id=resource_id,
                scheme=scheme,
                port=port,
                path=normalized_path,
                query=query,
            ),
        )
    except DomainError as exc:
        if exc.code == "AGENT_BROWSER_TARGET_UNAVAILABLE":
            return _browser_target_unavailable_response()
        raise
    except DockerControllerError as exc:
        raise DomainError(
            "AGENT_BROWSER_BACKEND_UNAVAILABLE",
            "内置浏览器代理暂不可用",
            503,
        ) from exc
    try:
        content = base64.b64decode(str(result.get("content_base64") or ""), validate=True)
    except ValueError as exc:
        raise DomainError("AGENT_BROWSER_RESPONSE_INVALID", "浏览器代理响应无效", 502) from exc
    response_headers = result.get("headers")
    headers = (
        {str(key).lower(): str(value) for key, value in response_headers.items()}
        if isinstance(response_headers, dict)
        else {}
    )
    content_type = headers.get("content-type", "application/octet-stream")
    status = int(result.get("status") or 502)
    if preview_token is None:
        principal = current_principal()
        session_token = request.cookies.get(SESSION_COOKIE)
        if principal is None or session_token is None:
            raise DomainError("AUTHENTICATION_REQUIRED", "请先登录", 401)
        preview_token = BrowserPreview(
            user_id=principal.user_id,
            session_digest=digest_session_token(session_token),
            workspace_id=workspace_id,
            scheme=scheme,
            port=port,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
            deployment_base_path=deployment_base_path,
            expires_at=int(time()) + PREVIEW_TTL_SECONDS,
        ).encode()
    prefix = (
        f"{deployment_base_path}/api/v1/agent-workspaces/{workspace_id}"
        f"/browser/{scheme}/{port}/_preview/{preview_token}/"
    )
    renderer = BrowserContent(prefix, scheme, port, normalized_path)
    content = renderer.rewrite(content, content_type)
    safe_headers = dict(PREVIEW_RESPONSE_HEADERS)
    location = headers.get("location")
    if 300 <= status < 400 and isinstance(location, str):
        safe_headers["Location"] = renderer.url(location)
    return Response(
        content=content,
        status_code=status,
        media_type=content_type,
        headers=safe_headers,
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/directory")
async def list_agent_workspace_directory(
    workspace_id: str,
    container: ContainerDep,
    parent_path: str | None = Query(default=None, max_length=500),
    cursor: str | None = Query(default=None, max_length=500),
    limit: int = Query(default=100, ge=1, le=250),
    work_directory_id: str | None = Query(default=None),
    binding_id: str | None = Query(default=None),
    include_hidden: bool = Query(default=False),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: workspace.list_directory(
            session,
            workspace_id,
            parent_path=parent_path,
            cursor=cursor,
            limit=limit,
            work_directory_id=work_directory_id,
            binding_id=binding_id,
            include_hidden=include_hidden,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/git/repositories")
async def list_agent_workspace_git_repositories(
    workspace_id: str,
    container: ContainerDep,
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: {
            "repositories": workspace.git_repositories(
                session, workspace_id, binding_id, work_directory_id
            )
        },
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/file")
async def download_agent_workspace_file(
    workspace_id: str,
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
    item = await run_blocking_auxiliary(
        container,
        lambda session: workspace.download(
            session,
            workspace_id,
            path,
            binding_id,
            work_directory_id,
            draft_attachment_owner_id,
            preview=preview and not download,
            offset=offset,
            include_hidden=include_hidden,
        ),
    )
    disposition = "attachment" if download else "inline"
    headers = {"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(item.filename)}"}
    if item.content_type.split(";", 1)[0].lower() == "text/html":
        headers.update(
            {
                "Content-Security-Policy": "sandbox; default-src 'none'",
                "X-Content-Type-Options": "nosniff",
            }
        )
    if preview:
        headers["X-Preview-Total-Bytes"] = str(item.total_size or 0)
        if item.next_offset is not None:
            headers["X-Preview-Next-Offset"] = str(item.next_offset)
    return Response(
        content=item.content,
        media_type=item.content_type,
        headers=headers,
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/git/branches")
async def workspace_git_branches(
    workspace_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: workspace.list_git_branches(
            session,
            workspace_id=workspace_id,
            repository_path=repository_path,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/workspace/git/switch")
async def switch_workspace_git_branch(
    workspace_id: str,
    body: WorkspaceGitSwitchWrite,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_mutation(
        container,
        lambda session: workspace.switch_git_branch(
            session,
            workspace_id=workspace_id,
            repository_path=repository_path,
            ref=body.ref,
            expected_head=body.expected_head,
            expected_ref=body.expected_ref,
            binding_id=binding_id,
            work_directory_id=work_directory_id,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/git/log")
async def agent_workspace_git_log(
    workspace_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: workspace.git_history(
            session, workspace_id, repository_path, binding_id, work_directory_id
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/workspace/git/sync")
async def sync_agent_workspace_git_repository(
    workspace_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: workspace.sync_git_repository(
            session, workspace_id, repository_path, binding_id, work_directory_id
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/git/changes")
async def agent_workspace_git_changes(
    workspace_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: workspace.git_changes(
            session, workspace_id, repository_path, binding_id, work_directory_id
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/git/working-diff")
async def agent_workspace_git_working_diff(
    workspace_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    kind: str = Query(...),
    path: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: workspace.git_change_file_diff(
            session, workspace_id, repository_path, kind, path, binding_id, work_directory_id
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/git/commit")
async def agent_workspace_git_commit(
    workspace_id: str,
    container: ContainerDep,
    repository_path: str = Query(...),
    commit: str = Query(...),
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: workspace.git_commit_details(
            session, workspace_id, repository_path, commit, binding_id, work_directory_id
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/git/diff")
async def agent_workspace_git_diff(
    workspace_id: str,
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
        lambda session: workspace.git_commit_file_diff(
            session, workspace_id, repository_path, commit, path, binding_id, work_directory_id,
            cursor, page_size,
        ),
    )


@router.delete("/agent-workspaces/{workspace_id}/workspace/entries")
async def delete_agent_workspace_entries(
    workspace_id: str,
    payload: AgentWorkspaceEntriesDeleteWrite,
    container: ContainerDep,
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> dict[str, list[str]]:
    deleted = await run_blocking_auxiliary(
        container,
        lambda session: workspace.delete_entries(
            session, workspace_id, tuple(payload.paths), binding_id, work_directory_id
        ),
    )
    return {"deleted_paths": deleted}


@router.post("/agent-workspaces/{workspace_id}/workspace/entries", status_code=201)
async def create_agent_workspace_entry(
    workspace_id: str,
    payload: AgentWorkspaceEntryCreateWrite,
    container: ContainerDep,
    binding_id: str | None = Query(default=None),
    work_directory_id: str | None = Query(default=None),
) -> Response:
    await run_blocking_auxiliary(
        container,
        lambda session: workspace.create_entry(
            session,
            workspace_id,
            payload.parent_path,
            payload.name,
            payload.kind,
            binding_id,
            work_directory_id,
        ),
    )
    return Response(status_code=201)


@router.post("/agent-workspaces/{workspace_id}/work-directories", status_code=201)
async def create_agent_work_directory(
    workspace_id: str, payload: AgentWorkDirectoryCreateWrite, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: work_directories.create_work_directory(
            session,
            workspace_id,
            payload.display_name,
            tuple(payload.selected_paths),
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}")
async def get_agent_work_directory(
    workspace_id: str, work_directory_id: str, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: work_directories.get_work_directory(
            session, workspace_id, work_directory_id
        ),
    )


@router.patch("/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}")
async def patch_agent_work_directory(
    workspace_id: str,
    work_directory_id: str,
    payload: AgentWorkDirectoryPatchWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    if payload.display_name is None and payload.selected_paths is None:
        raise DomainError("AGENT_WORK_DIRECTORY_PATCH_EMPTY", "工作目录修改内容不能为空", 422)
    return await run_blocking_auxiliary(
        container,
        lambda session: work_directories.update_work_directory(
            session,
            workspace_id,
            work_directory_id,
            display_name=payload.display_name,
            selected_paths=(
                tuple(payload.selected_paths) if payload.selected_paths is not None else None
            ),
        ),
    )


@router.delete(
    "/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}",
    status_code=204,
    response_class=Response,
)
async def delete_agent_work_directory(
    workspace_id: str,
    work_directory_id: str,
    container: ContainerDep,
    delete_files: bool = True,
) -> Response:
    """Delete a work directory; ``delete_files=false`` only removes it from FlowWeave."""

    await run_blocking_auxiliary(
        container,
        lambda session: work_directories.delete_work_directory(
            session, workspace_id, work_directory_id, delete_files=delete_files
        ),
    )
    return Response(status_code=204)


@router.post("/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}/archive")
async def archive_agent_work_directory(
    workspace_id: str, work_directory_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: work_directories.archive_work_directory(
            session, workspace_id, work_directory_id
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/work-directories/{work_directory_id}/restore")
async def restore_agent_work_directory(
    workspace_id: str, work_directory_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_auxiliary(
        container,
        lambda session: work_directories.restore_work_directory(
            session, workspace_id, work_directory_id
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversation-management/workspaces")
async def list_agent_management_workspaces(
    workspace_id: str,
    db: Db,
    include_archived: bool = Query(default=True),
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: work_directories.list_management_workspaces(
            session, workspace_id, include_archived=include_archived
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversation-management")
async def list_agent_management_conversations(
    workspace_id: str,
    container: ContainerDep,
    work_directory_id: str | None = Query(default=None, min_length=1, max_length=36),
    archived: bool | None = Query(default=None),
) -> dict[str, Any]:
    return await run_blocking(
        container,
        lambda session: conversations.list_management_conversations(
            session,
            workspace_id,
            work_directory_id=work_directory_id,
            archived=archived,
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversation-management/archive")
async def archive_agent_management_conversations(
    workspace_id: str,
    payload: AgentConversationManagementArchiveWrite,
    container: ContainerDep,
    work_directory_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.archive_management_conversations(
            session,
            workspace_id,
            tuple(payload.binding_ids),
            work_directory_id=work_directory_id,
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversation-management/delete")
async def delete_agent_management_conversations(
    workspace_id: str,
    payload: AgentConversationManagementDeleteWrite,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
    work_directory_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.delete_management_conversations(
            session,
            workspace_id,
            tuple(payload.binding_ids),
            _key(idempotency_key, "delete-agent-conversations", workspace_id),
            work_directory_id=work_directory_id,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversation-management/deletion-jobs")
async def list_agent_conversation_deletion_jobs(workspace_id: str, db: Db) -> dict[str, Any]:
    return await run_sync(db, lambda session: management_deletion.listing(session, workspace_id))


@router.post(
    "/agent-workspaces/{workspace_id}/conversation-management/deletion-jobs", status_code=202
)
async def start_agent_conversation_deletion_job(
    workspace_id: str,
    payload: AgentConversationDeletionJobWrite,
    db: Db,
    idempotency_key: IdempotencyKey = None,
    work_directory_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: management_deletion.start(
            session,
            workspace_id,
            tuple(payload.binding_ids),
            _key(idempotency_key, "delete-agent-conversation-job", workspace_id),
            work_directory_id=work_directory_id,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversation-schedules")
async def list_agent_conversation_schedules(workspace_id: str, db: Db) -> list[dict[str, Any]]:
    return await run_sync(
        db, lambda session: conversation_schedules.list_schedules(session, workspace_id)
    )


@router.post("/agent-workspaces/{workspace_id}/conversation-schedules", status_code=201)
async def create_agent_conversation_schedule(
    workspace_id: str, payload: AgentConversationScheduleWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversation_schedules.create_schedule(
            session,
            workspace_id,
            name=payload.name.strip(),
            prompt=payload.prompt.strip(),
            cron_expression=" ".join(payload.cron_expression.split()),
            workspace_mode=payload.workspace_mode,
            work_directory_id=payload.work_directory_id,
            conversation_mode=payload.conversation_mode,
            model_provider_id=payload.model_provider_id,
            model_name=payload.model_name,
            reasoning_effort=payload.reasoning_effort,
            capability_version_ids=tuple(payload.capability_version_ids),
            credential_ids=tuple(payload.credential_ids),
        ),
    )


@router.put("/agent-workspaces/{workspace_id}/conversation-schedules/{schedule_id}/state")
async def set_agent_conversation_schedule_state(
    workspace_id: str, schedule_id: str, payload: AgentConversationScheduleStateWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversation_schedules.set_schedule_state(
            session,
            workspace_id,
            schedule_id,
            expected_row_version=payload.expected_row_version,
            status=payload.status,
        ),
    )


@router.put("/agent-workspaces/{workspace_id}/conversation-schedules/{schedule_id}")
async def update_agent_conversation_schedule(
    workspace_id: str, schedule_id: str, payload: AgentConversationSchedulePatchWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversation_schedules.update_schedule(
            session,
            workspace_id,
            schedule_id,
            expected_row_version=payload.expected_row_version,
            name=payload.name.strip(),
            prompt=payload.prompt.strip(),
            cron_expression=" ".join(payload.cron_expression.split()),
            conversation_mode=payload.conversation_mode,
            model_provider_id=payload.model_provider_id,
            model_name=payload.model_name,
            reasoning_effort=payload.reasoning_effort,
            capability_version_ids=tuple(payload.capability_version_ids),
            credential_ids=tuple(payload.credential_ids),
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversation-schedules/{schedule_id}/trigger", status_code=202
)
async def trigger_agent_conversation_schedule(
    workspace_id: str, schedule_id: str, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversation_schedules.trigger_schedule(session, workspace_id, schedule_id),
    )


@router.delete(
    "/agent-workspaces/{workspace_id}/conversation-schedules/{schedule_id}", status_code=204
)
async def delete_agent_conversation_schedule(
    workspace_id: str, schedule_id: str, db: Db
) -> Response:
    await run_sync(
        db,
        lambda session: conversation_schedules.delete_schedule(session, workspace_id, schedule_id),
    )
    return Response(status_code=204)


@router.delete(
    "/agent-workspaces/{workspace_id}/conversation-schedules/{schedule_id}/occurrences/{occurrence_id}",
    status_code=204,
)
async def delete_failed_agent_conversation_schedule_occurrence(
    workspace_id: str, schedule_id: str, occurrence_id: str, db: Db
) -> Response:
    await run_sync(
        db,
        lambda session: conversation_schedules.delete_failed_occurrence(
            session, workspace_id, schedule_id, occurrence_id
        ),
    )
    return Response(status_code=204)


@router.get("/agent-workspaces/{workspace_id}/conversation-schedules/{schedule_id}/occurrences")
async def list_agent_conversation_schedule_occurrences(
    workspace_id: str, schedule_id: str, db: Db
) -> list[dict[str, Any]]:
    return await run_sync(
        db,
        lambda session: conversation_schedules.list_occurrences(session, workspace_id, schedule_id),
    )


@router.get(
    "/agent-workspaces/{workspace_id}/conversation-schedules/{schedule_id}/run-conversations"
)
async def list_schedule_run_conversations(
    workspace_id: str,
    schedule_id: str,
    db: Db,
    cursor: str | None = Query(default=None, max_length=1024),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: schedule_history.list_run_conversations(
            session,
            workspace_id,
            schedule_id,
            cursor=cursor,
            limit=limit,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversations")
async def list_agent_conversations(
    workspace_id: str,
    container: ContainerDep,
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=3, ge=1, le=5),
    work_directory_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, Any]:
    # Each work-directory owns a short, user-driven cursor chain. The first
    # page paints that group; later pages only run after its "展开显示" action.
    # Keep cursor pages in the isolated low-priority SQL lane so they cannot
    # occupy the interactive first-screen pool.
    execute = run_blocking_history if cursor is not None else run_blocking
    return await execute(
        container,
        lambda session: conversations.list_conversation_page(
            session,
            workspace_id,
            cursor=cursor,
            limit=limit,
            work_directory_id=work_directory_id,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/pinned-conversations")
async def list_agent_pinned_conversations(
    workspace_id: str, container: ContainerDep
) -> list[dict[str, Any]]:
    return await run_blocking(
        container,
        lambda session: conversations.list_pinned_conversations(session, workspace_id),
    )


@router.get("/agent-workspaces/{workspace_id}/conversation-activity")
async def agent_conversation_activity(
    workspace_id: str,
    container: ContainerDep,
    active_binding_id: str | None = Query(default=None, min_length=1, max_length=36),
    active_child_id: str | None = Query(default=None, min_length=1, max_length=36),
) -> dict[str, Any]:
    # The activity projection includes `condensation_tasks`, a list of
    # structured task records. Keep its response contract open to that
    # documented mixed projection instead of coercing every value to str[].
    # This is a foreground projection used to render the conversation list
    # and current session state, not an optional older-history prefetch. Keep
    # it off the deliberately lossy history lane so one slow native page
    # cannot make the whole workspace appear unavailable.
    return await run_blocking(
        container,
        lambda session: conversations.conversation_activity(
            session,
            workspace_id,
            active_binding_id=active_binding_id,
            active_child_id=active_child_id,
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversations", status_code=201)
async def create_agent_conversation(
    workspace_id: str,
    payload: AgentConversationBootstrapWrite,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    if idempotency_key is None:
        raise DomainError(
            "AGENT_BOOTSTRAP_IDEMPOTENCY_KEY_REQUIRED",
            "首条消息必须携带幂等请求标识",
            422,
        )
    return await run_blocking_message(
        container,
        lambda session: conversations.bootstrap_conversation(
            session,
            workspace_id,
            work_directory_id=payload.work_directory_id,
            conversation_id=payload.conversation_id,
            model_provider_id=payload.model_provider_id,
            model_name=payload.model_name,
            reasoning_effort=payload.reasoning_effort,
            content=payload.content,
            attachments=tuple(item.model_dump(exclude_none=True) for item in payload.attachments),
            references=tuple(item.model_dump(exclude_none=True) for item in payload.references),
            workspace_references=tuple(item.model_dump() for item in payload.workspace_references),
            annotations=tuple(payload.annotations),
            goal_objective=payload.goal_objective,
            capability_version_ids=(
                tuple(payload.capability_version_ids)
                if payload.capability_version_ids is not None
                else None
            ),
            credential_ids=(
                tuple(payload.credential_ids) if payload.credential_ids is not None else None
            ),
            idempotency_key=idempotency_key,
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{source_binding_id}/sidebar", status_code=201
)
async def create_agent_sidebar_conversation(
    workspace_id: str,
    source_binding_id: str,
    payload: AgentSidebarConversationWrite,
    db: Db,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    if idempotency_key is None:
        raise DomainError(
            "AGENT_SIDEBAR_IDEMPOTENCY_KEY_REQUIRED",
            "侧边聊天首条消息必须携带幂等请求标识",
            422,
        )
    return await run_sync(
        db,
        lambda session: sidebar_conversations.create_sidebar_conversation(
            session,
            workspace_id,
            source_binding_id=source_binding_id,
            conversation_id=payload.conversation_id,
            content=payload.content,
            attachments=tuple(item.model_dump(exclude_none=True) for item in payload.attachments),
            references=tuple(item.model_dump(exclude_none=True) for item in payload.references),
            annotations=tuple(payload.annotations),
            idempotency_key=idempotency_key,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversations/{source_binding_id}/sidebar")
async def get_agent_sidebar_conversation_for_source(
    workspace_id: str, source_binding_id: str, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: sidebar_conversations.sidebar_conversation_for_source(
            session, workspace_id, source_binding_id
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversation-bootstraps/{submission_id}/cancel")
async def cancel_agent_conversation_bootstrap(
    workspace_id: str, submission_id: str, db: Db
) -> dict[str, bool]:
    return await run_sync(
        db,
        lambda session: conversations.cancel_bootstrap(session, workspace_id, submission_id),
    )


@router.get("/agent-workspaces/{workspace_id}/sidebars/{binding_id}")
async def get_agent_sidebar_conversation(
    workspace_id: str, binding_id: str, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: sidebar_conversations.sidebar_conversation(
            session, workspace_id, binding_id
        ),
    )


@router.delete(
    "/agent-workspaces/{workspace_id}/sidebars/{binding_id}",
    status_code=204,
    response_class=Response,
)
async def close_agent_sidebar_conversation(workspace_id: str, binding_id: str, db: Db) -> Response:
    await run_sync(
        db,
        lambda session: sidebar_conversations.close_sidebar_conversation(
            session, workspace_id, binding_id
        ),
    )
    return Response(status_code=204)


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}")
async def get_agent_conversation(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking(
        container, lambda session: conversations.get_conversation(session, workspace_id, binding_id)
    )


@router.patch("/agent-workspaces/{workspace_id}/conversations/{binding_id}")
async def patch_agent_conversation(
    workspace_id: str,
    binding_id: str,
    payload: AgentConversationPatchWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.patch_conversation(
            session, workspace_id, binding_id, payload.title
        ),
    )


@router.put("/agent-workspaces/{workspace_id}/conversations/{binding_id}/pinned")
async def set_agent_conversation_pinned(
    workspace_id: str,
    binding_id: str,
    payload: AgentConversationPinnedWrite,
    db: Db,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.set_conversation_pinned(
            session, workspace_id, binding_id, pinned=payload.pinned
        ),
    )


@router.put("/agent-workspaces/{workspace_id}/conversations/{binding_id}/unread")
async def set_agent_conversation_unread(
    workspace_id: str,
    binding_id: str,
    payload: AgentConversationUnreadWrite,
    db: Db,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.set_conversation_unread(
            session,
            workspace_id,
            binding_id,
            unread=payload.unread,
            unread_origin=payload.unread_origin,
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/order")
async def reorder_agent_conversation(
    workspace_id: str, binding_id: str, payload: AgentConversationOrderWrite, db: Db
) -> dict[str, Any]:
    try:
        return await run_sync(
            db,
            lambda session: conversations.reorder_conversation(
                session,
                workspace_id,
                binding_id,
                ordered_binding_ids=tuple(payload.ordered_binding_ids),
            ),
        )
    except DomainError:
        raise
    except Exception as exc:
        _logger.exception("agent_conversation_order_request_failed binding_id=%s", binding_id)
        raise DomainError(
            "AGENT_CONVERSATION_ORDER_INVALID",
            "会话排序暂不可保存，请刷新后重试",
            409,
        ) from exc


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/capabilities")
async def add_agent_conversation_capability(
    workspace_id: str,
    binding_id: str,
    payload: AgentConversationCapabilityAddWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.add_conversation_capability(
            session, workspace_id, binding_id, payload.capability_version_id
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/capabilities/batch")
async def register_agent_conversation_capabilities(
    workspace_id: str,
    binding_id: str,
    payload: AgentConversationCapabilityBatchWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.register_conversation_capabilities(
            session,
            workspace_id,
            binding_id,
            tuple(payload.capability_version_ids),
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/credential-sync")
async def get_agent_conversation_credential_sync(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_formal_events(
        container,
        lambda session: conversations.prepare_conversation_credential_sync_state(
            session, workspace_id, binding_id
        ),
        conversations.read_conversation_credential_names,
        lambda session, prepared, names: conversations.project_conversation_credential_sync_state(
            session, workspace_id, binding_id, prepared, names
        ),
        history=False,
    )


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/credential-sync")
async def synchronize_agent_conversation_credentials(
    workspace_id: str,
    binding_id: str,
    payload: AgentConversationCredentialSyncWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.synchronize_conversation_credentials(
            session, workspace_id, binding_id, tuple(payload.credential_ids)
        ),
    )


@router.delete(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}",
    status_code=204,
    response_class=Response,
)
async def delete_agent_conversation(
    workspace_id: str,
    binding_id: str,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> Response:
    deletion = await run_blocking_lifecycle(
        container,
        lambda session: conversations.delete_conversation(
            session,
            workspace_id,
            binding_id,
            _key(idempotency_key, "delete-agent-conversation", binding_id),
        ),
    )
    return JSONResponse(deletion, status_code=202) if deletion else Response(status_code=204)


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/archive")
async def archive_agent_conversation(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.archive_conversation(session, workspace_id, binding_id),
    )


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/restore")
async def restore_agent_conversation(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.restore_conversation(session, workspace_id, binding_id),
    )


class HistoryGrantWrite(_Write):
    source_binding_id: str = Field(min_length=36, max_length=36)
    ttl_seconds: int = Field(default=900, ge=60, le=3600)


class HistorySessionWrite(_Write):
    source_binding_ids: list[Annotated[str, Field(min_length=36, max_length=36)]] = Field(
        min_length=1, max_length=10
    )
    ttl_seconds: int = Field(default=900, ge=60, le=3600, strict=True)


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/history-session")
async def renew_history_session(
    workspace_id: str, binding_id: str, payload: HistorySessionWrite, db: Db
) -> JSONResponse:
    def renew(session: Any) -> dict[str, Any]:
        lease, token = history_sessions.renew(
            session,
            workspace_id,
            binding_id,
            tuple(payload.source_binding_ids),
            payload.ttl_seconds,
        )
        return {
            "session_id": lease.id,
            "access_token": token,
            "token_type": "Bearer",
            "expires_at": lease.expires_at.isoformat(),
            "source_binding_ids": payload.source_binding_ids,
        }

    return JSONResponse(await run_sync(db, renew), headers={"Cache-Control": "no-store"})


@router.delete("/agent-workspaces/{workspace_id}/conversations/{binding_id}/history-session")
async def revoke_history_session(workspace_id: str, binding_id: str, db: Db) -> Response:
    await run_sync(db, lambda session: history_sessions.revoke(session, workspace_id, binding_id))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.delete(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/history-session/sources/{source_binding_id}"
)
async def revoke_history_source(
    workspace_id: str, binding_id: str, source_binding_id: str, db: Db
) -> Response:
    await run_sync(
        db,
        lambda session: history_sessions.revoke(
            session, workspace_id, binding_id, source_binding_id
        ),
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/history-grants")
async def create_history_grant(
    workspace_id: str, binding_id: str, payload: HistoryGrantWrite, db: Db
) -> JSONResponse:
    def create(session: Any) -> dict[str, Any]:
        grant, token = history_access.issue(
            session, workspace_id, binding_id, payload.source_binding_id, payload.ttl_seconds
        )
        return {
            "grant_id": grant.id,
            "access_token": token,
            "token_type": "Bearer",
            "expires_at": grant.expires_at.isoformat(),
            "source_binding_id": grant.source_binding_id,
        }

    return JSONResponse(
        await run_sync(db, create), status_code=201, headers={"Cache-Control": "no-store"}
    )


@router.delete(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/history-grants/{grant_id}"
)
async def revoke_history_grant(
    workspace_id: str, binding_id: str, grant_id: str, db: Db
) -> Response:
    await run_sync(
        db, lambda session: history_access.revoke(session, workspace_id, binding_id, grant_id)
    )
    return Response(status_code=204)


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/history")
async def agent_conversation_history(
    workspace_id: str,
    binding_id: str,
    container: ContainerDep,
    history_cursor: str | None = Query(default=None, max_length=200),
    query: str | None = Query(default=None, min_length=1, max_length=200),
    max_content_chars: int = Query(default=2_000, ge=1, le=10_000),
) -> dict[str, Any]:
    """Read a single authorized native page without changing unread or task state."""

    def project(session: Any, prepared: Any, batch: Any) -> dict[str, Any]:
        conversations.assert_prepared_conversation_events_current(session, prepared)
        return {
            "workspace_id": workspace_id,
            "binding_id": binding_id,
            **conversation_history.message_page(
                batch, query=query, max_content_chars=max_content_chars
            ),
        }

    return await run_formal_events(
        container,
        lambda session: conversations.prepare_conversation_events(
            session, workspace_id, binding_id, None, history_cursor
        ),
        conversations.read_prepared_conversation_events,
        project,
        history=True,
    )


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/message-index")
async def agent_conversation_message_index(
    workspace_id: str,
    binding_id: str,
    container: ContainerDep,
    history_cursor: Annotated[str, Query(min_length=1, max_length=200)],
) -> dict[str, Any]:
    def project(session: Any, prepared: Any, index: dict[str, Any]) -> dict[str, Any]:
        conversations.assert_prepared_conversation_events_current(session, prepared)
        return index

    return await run_formal_events(
        container,
        lambda session: conversations.prepare_conversation_events(
            session, workspace_id, binding_id, None
        ),
        lambda prepared: conversation_history.user_message_index(
            prepared.locator.handle, history_cursor, reload=True
        ),
        project,
        history=True,
    )


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/events")
async def agent_events(
    workspace_id: str,
    binding_id: str,
    container: ContainerDep,
    cursor: str | None = Query(default=None, max_length=200),
    history_cursor: str | None = Query(default=None, max_length=200),
    diagnostic_trigger: str | None = Query(default=None, max_length=40),
) -> dict[str, Any]:
    try:
        # ``history_cursor`` is a best-effort older-page prefetch. Reserve the
        # normal Runtime-read lane for current events and execution status.
        return await run_formal_events(
            container,
            lambda session: conversations.prepare_conversation_events(
                session,
                workspace_id,
                binding_id,
                cursor,
                history_cursor,
                diagnostic_trigger=diagnostic_trigger,
            ),
            conversations.read_prepared_conversation_events,
            conversations.project_prepared_conversation_events,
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


@router.post("/agent-workspaces/{workspace_id}/conversation-searches")
async def start_agent_conversation_search(
    workspace_id: str,
    payload: AgentConversationSearchWrite,
    db: Db,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversation_search.start(
            session,
            workspace_id,
            payload.query,
            work_directory_ids=payload.work_directory_ids,
            include_root=payload.include_root,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversation-searches/{search_id}")
async def agent_conversation_search_status(
    workspace_id: str,
    search_id: str,
    container: ContainerDep,
    cursor: str | None = Query(default=None, max_length=500),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, Any]:
    with runtime_context(container.runtime):
        return await run_blocking_history(
            container,
            lambda session: conversation_search.status(
                session, workspace_id, search_id, cursor=cursor, limit=limit
            ),
        )


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/hydration")
async def agent_conversation_hydration(
    workspace_id: str,
    binding_id: str,
    container: ContainerDep,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, Any]:
    try:
        principal = current_principal()
        if principal is None:
            raise DomainError("AUTHENTICATION_REQUIRED", "请先登录", 401)
        async with hydration_response_budget(container.settings.hydration_read_timeout_seconds):
            prepared = await observe_hydration_phase(
                container,
                "prepare_db",
                run_blocking_hydration(
                    container,
                    lambda session: conversations.prepare_conversation_hydration(
                        session, workspace_id, binding_id
                    ),
                ),
            )

            async def load() -> dict[str, Any]:
                snapshot = await observe_hydration_phase(
                    container,
                    "runtime_read",
                    run_hydration_runtime(
                        container,
                        lambda: (
                            conversations.read_prepared_conversation_hydration(prepared, cursor)
                            if cursor
                            else conversations.read_prepared_conversation_hydration(prepared)
                        ),
                    ),
                )
                return await observe_hydration_phase(
                    container,
                    "project_db",
                    run_blocking_hydration(
                        container,
                        lambda session: conversations.project_prepared_conversation_hydration(
                            session, prepared, snapshot
                        ),
                    ),
                )

            if cursor:
                # A delta is never a complete current-state cache entry.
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


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/head")
async def agent_conversation_head(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, str | None]:
    return await run_blocking(
        container,
        lambda session: conversations.conversation_head(session, workspace_id, binding_id),
    )


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/pending-confirmation")
async def agent_pending_confirmation(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking(
        container,
        lambda session: conversations.pending_confirmation(session, workspace_id, binding_id),
    )


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/pending-question")
async def agent_pending_question(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking(
        container,
        lambda session: conversations.pending_question(session, workspace_id, binding_id),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/pending-confirmation/decision",
    status_code=202,
)
async def agent_confirmation_decision(
    workspace_id: str,
    binding_id: str,
    payload: AgentConfirmationDecisionWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_mutation(
        container,
        lambda session: conversations.decide_confirmation(
            session,
            workspace_id,
            binding_id,
            expected_pending_digest=payload.expected_pending_digest,
            accept=payload.accept,
            reason=payload.reason,
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/messages",
    status_code=202,
)
async def agent_message(
    workspace_id: str,
    binding_id: str,
    payload: AgentMessageWrite,
    db: Db,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    if idempotency_key:
        await run_sync(
            db,
            lambda session: (
                conversations.authorize_message_submission(session, workspace_id, binding_id),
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
        "attachments": tuple(item.model_dump(exclude_none=True) for item in payload.attachments),
        "references": tuple(item.model_dump(exclude_none=True) for item in payload.references),
        "workspace_references": tuple(item.model_dump() for item in payload.workspace_references),
        "annotations": tuple(payload.annotations),
        "answered_question": payload.answered_question,
    }
    try:
        with message_submissions.fenced(fence):
            prepared = await run_sync(
                db,
                lambda session: (
                    sidebar_conversations.assert_sidebar_writable(
                        session, workspace_id, binding_id
                    ),
                    conversations.prepare_running_message(
                        session, workspace_id, binding_id, payload.content, **arguments
                    ),
                )[1],
            )
            running_result = await run_blocking_message(
                container,
                lambda _session: conversations.dispatch_running_message(prepared),
            )
            if running_result is not None:
                return await run_sync(
                    db,
                    lambda session: conversations.finalize_running_message(
                        session, prepared, running_result
                    ),
                )
            return await run_blocking_message(
                container,
                lambda session: conversations.message(
                    session,
                    workspace_id,
                    binding_id,
                    payload.content,
                    **arguments,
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


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/messages/{submission_id}")
async def agent_message_submission_status(
    workspace_id: str,
    binding_id: str,
    submission_id: str,
    db: Db,
) -> dict[str, str | None]:
    """Read the durable delivery outcome; never touches the Runtime."""

    return await run_sync(
        db,
        lambda session: (
            conversations.authorize_message_submission(session, workspace_id, binding_id),
            message_submissions.status(session, binding_id, submission_id),
        )[1],
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/messages/{submission_id}/cancel"
)
async def cancel_agent_message_submission(
    workspace_id: str,
    binding_id: str,
    submission_id: str,
    db: Db,
) -> dict[str, bool]:
    return await run_sync(
        db,
        lambda session: (
            conversations.authorize_message_submission(session, workspace_id, binding_id),
            message_submissions.cancel(session, binding_id, submission_id),
        )[1],
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/attachments", status_code=201
)
async def agent_attachment(
    workspace_id: str, binding_id: str, container: ContainerDep, file: Annotated[UploadFile, File()]
) -> dict[str, Any]:
    content = await file.read(25 * 1024 * 1024 + 1)
    return await run_blocking_mutation(
        container,
        lambda session: conversations.upload_attachment(
            session,
            workspace_id,
            binding_id,
            filename=file.filename or "attachment",
            content_type=file.content_type or "application/octet-stream",
            content=content,
        ),
    )


@router.delete(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/attachments", status_code=204
)
async def delete_agent_pending_attachment(
    workspace_id: str,
    binding_id: str,
    container: ContainerDep,
    path: str = Query(min_length=1, max_length=300),
) -> Response:
    await run_blocking_mutation(
        container,
        lambda session: conversations.delete_pending_attachment(
            session, workspace_id, binding_id, path
        ),
    )
    return Response(status_code=204)


class ResumableAttachmentUploadWrite(_Write):
    filename: str = Field(min_length=1, max_length=240)
    mime_type: str = Field(default="application/octet-stream", max_length=200)
    total_size: int = Field(gt=0, le=25 * 1024 * 1024)
    work_directory_id: str | None = None
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)


class ResumableWorkspaceFileUploadWrite(_Write):
    filename: str = Field(min_length=1, max_length=240)
    mime_type: str = Field(default="application/octet-stream", max_length=200)
    total_size: int = Field(gt=0, le=100 * 1024 * 1024)
    parent_path: str | None = Field(default=None, max_length=500)
    work_directory_id: str | None = None
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)


async def _resumable_attachment_part(file: UploadFile) -> bytes:
    content = await file.read(256 * 1024 + 1)
    if len(content) > 256 * 1024:
        raise HTTPException(status_code=422, detail="附件分片不能超过 256 KiB")
    return content


@router.post("/agent-workspaces/{workspace_id}/workspace/uploads", status_code=201)
async def create_resumable_agent_workspace_file_upload(
    workspace_id: str,
    payload: ResumableWorkspaceFileUploadWrite,
    db: Db,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.create_resumable_workspace_file_upload(
            session,
            workspace_id,
            binding_id=payload.conversation_id,
            work_directory_id=payload.work_directory_id,
            parent_path=payload.parent_path,
            filename=payload.filename,
            content_type=payload.mime_type,
            total_size=payload.total_size,
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/attachments/uploads", status_code=201)
async def create_resumable_agent_workspace_attachment_upload(
    workspace_id: str, payload: ResumableAttachmentUploadWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.create_resumable_attachment_upload(
            session,
            workspace_id,
            None,
            filename=payload.filename,
            content_type=payload.mime_type,
            total_size=payload.total_size,
            work_directory_id=payload.work_directory_id,
            attachment_owner_id=payload.conversation_id,
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/attachments/uploads",
    status_code=201,
)
async def create_resumable_agent_attachment_upload(
    workspace_id: str, binding_id: str, payload: ResumableAttachmentUploadWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.create_resumable_attachment_upload(
            session,
            workspace_id,
            binding_id,
            filename=payload.filename,
            content_type=payload.mime_type,
            total_size=payload.total_size,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/workspace/uploads/{upload_id}")
@router.get("/agent-workspaces/{workspace_id}/attachments/uploads/{upload_id}")
async def resumable_agent_workspace_attachment_upload_status(
    workspace_id: str, upload_id: str, db: Db, binding_id: str | None = Query(default=None)
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.resumable_attachment_upload_status(
            session, workspace_id, binding_id, upload_id
        ),
    )


@router.get(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/attachments/uploads/{upload_id}"
)
async def resumable_agent_attachment_upload_status(
    workspace_id: str, binding_id: str, upload_id: str, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.resumable_attachment_upload_status(
            session, workspace_id, binding_id, upload_id
        ),
    )


@router.put("/agent-workspaces/{workspace_id}/workspace/uploads/{upload_id}/parts/{part_number}")
@router.put("/agent-workspaces/{workspace_id}/attachments/uploads/{upload_id}/parts/{part_number}")
async def upload_resumable_agent_workspace_attachment_part(
    workspace_id: str,
    upload_id: str,
    part_number: int,
    db: Db,
    file: Annotated[UploadFile, File()],
    binding_id: str | None = Query(default=None),
) -> dict[str, Any]:
    content = await _resumable_attachment_part(file)
    return await run_sync(
        db,
        lambda session: conversations.upload_resumable_attachment_part(
            session, workspace_id, binding_id, upload_id, part_number, content
        ),
    )


@router.put(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/attachments/uploads/{upload_id}/parts/{part_number}"
)
async def upload_resumable_agent_attachment_part(
    workspace_id: str,
    binding_id: str,
    upload_id: str,
    part_number: int,
    db: Db,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    content = await _resumable_attachment_part(file)
    return await run_sync(
        db,
        lambda session: conversations.upload_resumable_attachment_part(
            session, workspace_id, binding_id, upload_id, part_number, content
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/workspace/uploads/{upload_id}/complete", status_code=201
)
@router.post(
    "/agent-workspaces/{workspace_id}/attachments/uploads/{upload_id}/complete", status_code=201
)
async def complete_resumable_agent_workspace_attachment_upload(
    workspace_id: str, upload_id: str, db: Db, binding_id: str | None = Query(default=None)
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.complete_resumable_attachment_upload(
            session, workspace_id, binding_id, upload_id
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/attachments/uploads/{upload_id}/complete",
    status_code=201,
)
async def complete_resumable_agent_attachment_upload(
    workspace_id: str, binding_id: str, upload_id: str, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.complete_resumable_attachment_upload(
            session, workspace_id, binding_id, upload_id
        ),
    )


@router.delete("/agent-workspaces/{workspace_id}/workspace/uploads/{upload_id}", status_code=204)
@router.delete("/agent-workspaces/{workspace_id}/attachments/uploads/{upload_id}", status_code=204)
async def cancel_resumable_agent_workspace_attachment_upload(
    workspace_id: str, upload_id: str, db: Db, binding_id: str | None = Query(default=None)
) -> Response:
    await run_sync(
        db,
        lambda session: conversations.cancel_resumable_attachment_upload(
            session, workspace_id, binding_id, upload_id
        ),
    )
    return Response(status_code=204)


@router.delete(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/attachments/uploads/{upload_id}",
    status_code=204,
)
async def cancel_resumable_agent_attachment_upload(
    workspace_id: str, binding_id: str, upload_id: str, db: Db
) -> Response:
    await run_sync(
        db,
        lambda session: conversations.cancel_resumable_attachment_upload(
            session, workspace_id, binding_id, upload_id
        ),
    )
    return Response(status_code=204)


@router.post("/agent-workspaces/{workspace_id}/attachments", status_code=201)
async def agent_workspace_attachment(
    workspace_id: str,
    container: ContainerDep,
    file: Annotated[UploadFile, File()],
    work_directory_id: str | None = Query(default=None),
    conversation_id: str | None = Query(default=None, min_length=36, max_length=36),
) -> dict[str, Any]:
    content = await file.read(25 * 1024 * 1024 + 1)
    return await run_blocking_mutation(
        container,
        lambda session: conversations.upload_attachment(
            session,
            workspace_id,
            None,
            filename=file.filename or "attachment",
            content_type=file.content_type or "application/octet-stream",
            content=content,
            work_directory_id=work_directory_id,
            attachment_owner_id=conversation_id,
        ),
    )


@router.delete(
    "/agent-workspaces/{workspace_id}/draft-attachments/{conversation_id}", status_code=204
)
async def delete_agent_workspace_draft_attachments(
    workspace_id: str,
    conversation_id: str,
    container: ContainerDep,
    path: str | None = Query(default=None),
) -> Response:
    await run_blocking_mutation(
        container,
        lambda session: conversations.delete_draft_attachment(
            session, workspace_id, conversation_id, path
        )
        if path
        else conversations.delete_draft_attachments(session, workspace_id, conversation_id),
    )
    return Response(status_code=204)


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/context")
async def agent_context(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, int | float | str | bool | None]:
    return await run_blocking(
        container,
        lambda session: conversations.conversation_context(session, workspace_id, binding_id),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/condenser-credentials/restore"
)
async def agent_restore_condenser_credentials(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, bool]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.restore_condenser_credentials(
            session, workspace_id, binding_id
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/model")
async def agent_conversation_model(
    workspace_id: str,
    binding_id: str,
    payload: AgentConversationModelWrite,
    container: ContainerDep,
) -> dict[str, str | None]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.switch_conversation_model(
            session,
            workspace_id,
            binding_id,
            payload.model_provider_id,
            payload.model_name,
            payload.reasoning_effort,
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/streaming-migration",
    status_code=201,
)
async def agent_streaming_migration(
    workspace_id: str,
    binding_id: str,
    payload: AgentStreamingMigrationWrite,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.migrate_streaming_conversation(
            session,
            workspace_id,
            binding_id,
            payload.model_provider_id,
            payload.model_name,
            payload.reasoning_effort,
            _key(idempotency_key, "migrate-agent-streaming", binding_id),
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/fork", status_code=201)
async def agent_fork_conversation(
    workspace_id: str,
    binding_id: str,
    payload: AgentConversationForkWrite,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    return await run_blocking_lifecycle(
        container,
        lambda session: conversations.fork_conversation(
            session,
            workspace_id,
            binding_id,
            payload.event_id,
            payload.title,
            _key(idempotency_key, "fork-agent-conversation", binding_id),
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/condense", status_code=202
)
async def agent_condense_conversation(
    workspace_id: str,
    binding_id: str,
    db: Db,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: conversations.condense_conversation(
            session,
            workspace_id,
            binding_id,
            _key(idempotency_key, "condense-agent-conversation", binding_id),
        ),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/interrupt", status_code=202
)
async def agent_interrupt(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, bool]:
    await run_blocking_control(
        container,
        lambda session: conversations.interrupt(session, workspace_id, binding_id),
    )
    return {"accepted": True}


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/goal", status_code=202)
async def agent_conversation_goal(
    workspace_id: str,
    binding_id: str,
    payload: ConversationGoalWrite,
    container: ContainerDep,
) -> dict[str, bool]:
    return await run_blocking_control(
        container,
        lambda session: conversations.control_goal(
            session,
            workspace_id,
            binding_id,
            action=payload.action,
            objective=payload.objective,
            max_iterations=payload.max_iterations,
        ),
    )


@router.get("/agent-workspaces/{workspace_id}/conversations/{binding_id}/input-readiness")
async def agent_input_readiness(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, bool | str]:
    return await run_blocking(
        container,
        lambda session: conversations.input_readiness(session, workspace_id, binding_id),
    )


@router.post(
    "/agent-workspaces/{workspace_id}/conversations/{binding_id}/messages/{event_id}/rerun",
    status_code=202,
)
async def agent_rerun_edited_message(
    workspace_id: str,
    binding_id: str,
    event_id: str,
    payload: AgentMessageWrite,
    container: ContainerDep,
) -> dict[str, Any]:
    return await run_blocking_message(
        container,
        lambda session: conversations.rewrite_message(
            session,
            workspace_id,
            binding_id,
            event_id,
            payload.content,
            attachments=tuple(item.model_dump(exclude_none=True) for item in payload.attachments),
            references=tuple(item.model_dump(exclude_none=True) for item in payload.references),
            workspace_references=tuple(item.model_dump() for item in payload.workspace_references),
            annotations=tuple(payload.annotations),
        ),
    )


@router.post("/agent-workspaces/{workspace_id}/conversations/{binding_id}/resume", status_code=202)
async def agent_resume(
    workspace_id: str, binding_id: str, container: ContainerDep
) -> dict[str, Any]:
    return await run_blocking_control(
        container, lambda session: conversations.resume(session, workspace_id, binding_id)
    )


@router.websocket("/agent-workspaces/{workspace_id}/conversations/{binding_id}/stream")
async def agent_conversation_stream(
    websocket: WebSocket,
    workspace_id: str,
    binding_id: str,
    container: ContainerDep,
    after_seq: int | None = Query(default=None, ge=-1, le=9_007_199_254_740_991),
) -> None:
    settings_token = bind_settings(container.settings)
    try:
        async with container.database.session() as db:
            try:
                adapter, handle, conversation = await db.run_sync(
                    lambda session: (
                        *conversations.runtime_stream_details(session, workspace_id, binding_id),
                        conversations.get_conversation(session, workspace_id, binding_id),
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
                workspace_id=workspace_id,
                binding_id=binding_id,
                working_directory=str(
                    conversation.get("working_directory") or handle.workspace_root
                ),
                after_seq=after_seq,
            )
        except WebSocketDisconnect:
            pass
        except Exception:
            await websocket.close(code=1011, reason="Agent stream unavailable")
    finally:
        reset_settings(settings_token)


@router.websocket("/agent-workspaces/{workspace_id}/terminal")
async def agent_workspace_terminal(
    websocket: WebSocket, workspace_id: str, container: ContainerDep
) -> None:
    settings_token = bind_settings(container.settings)
    terminal: environments.ManagedTerminal | None = None
    terminal_slot_acquired = False
    try:
        try:
            rows = max(2, min(int(websocket.query_params.get("rows", "24")), 200))
            columns = max(20, min(int(websocket.query_params.get("columns", "80")), 400))
        except ValueError:
            rows, columns = 24, 80
        try:
            terminal_instance_id = _terminal_instance_id(
                websocket.query_params.get("terminal_instance_id")
            )
        except DomainError as exc:
            await websocket.close(code=4409, reason=exc.message)
            return
        async with container.database.session() as db:
            try:
                resource_name, runtime_id, working_directory, container_id = await db.run_sync(
                    lambda session: workspace.terminal_details(
                        session,
                        workspace_id,
                        work_directory_id=websocket.query_params.get("work_directory_id") or None,
                        binding_id=websocket.query_params.get("binding_id") or None,
                    )
                )
            except DomainError as exc:
                await websocket.close(code=4409, reason=exc.message)
                return
        session_name = workspace.terminal_session_name(
            workspace_id, container_id, terminal_instance_id
        )
        try:
            await acquire_terminal_slot(container)
            terminal_slot_acquired = True
            terminal = await run_terminal_control(
                container,
                lambda: environments.open_managed_terminal(
                    resource_name,
                    resource_id=runtime_id,
                    session_name=session_name,
                    working_dir=working_directory,
                    rows=rows,
                    columns=columns,
                ),
            )
        except DomainError as exc:
            await websocket.close(code=4409, reason=exc.message)
            return
        await websocket.accept()

        async def forward_output() -> None:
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
                    break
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
                elif value.get("type") == "close-pane":
                    await run_terminal_control(
                        container,
                        lambda: environments.kill_managed_terminal_pane(
                            resource_name,
                            resource_id=runtime_id,
                            session_name=session_name,
                        ),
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
            reset_settings(settings_token)


@router.delete("/agent-workspaces/{workspace_id}/terminals/{terminal_instance_id}", status_code=204)
async def close_agent_workspace_terminal(
    workspace_id: str,
    terminal_instance_id: str,
    container: ContainerDep,
    work_directory_id: str | None = Query(default=None),
    binding_id: str | None = Query(default=None),
) -> Response:
    instance_id = _terminal_instance_id(terminal_instance_id)
    settings_token = bind_settings(container.settings)
    try:
        async with container.database.session() as db:
            resource_name, runtime_id, _, container_id = await db.run_sync(
                lambda session: workspace.terminal_details(
                    session,
                    workspace_id,
                    work_directory_id=work_directory_id,
                    binding_id=binding_id,
                )
            )
        session_name = workspace.terminal_session_name(workspace_id, container_id, instance_id)
        await run_terminal_control(
            container,
            lambda: environments.destroy_managed_terminal_session(
                resource_name,
                resource_id=runtime_id,
                session_name=session_name,
            ),
        )
        return Response(status_code=204)
    finally:
        reset_settings(settings_token)

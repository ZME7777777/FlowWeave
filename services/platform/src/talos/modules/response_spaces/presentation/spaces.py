"""Response-space management routes."""

from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select

from talos.modules.agent_sessions.application import conversations
from talos.modules.agent_workspaces.infrastructure.models import AgentWorkspace
from talos.modules.response_spaces.application import configuration, spaces
from talos.shared.errors import DomainError
from talos.shared.http import Db, run_sync

router = APIRouter()


@router.get("/response-spaces/list-page")
async def response_list_page(
    db: Db,
    resource: Literal[
        "spaces", "triggers", "issues", "events", "triage", "evidence", "linked-events"
    ],
    space_id: str | None = None,
    issue_id: str | None = None,
    query: str = Query(default="", max_length=200),
    status: str = Query(default="", max_length=30),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    from talos.modules.response_spaces.application.list_pages import list_page

    return await run_sync(
        db,
        lambda session: list_page(
            session,
            resource,
            space_id=space_id,
            issue_id=issue_id,
            query=query,
            status=status,
            offset=offset,
            limit=limit,
        ),
    )


@router.get("/response-spaces/agent-workspace")
async def response_agent_workspace(db: Db) -> dict[str, object]:
    def read(session):
        workspace = session.scalar(
            select(AgentWorkspace).where(AgentWorkspace.scope_key == "response-spaces")
        )
        if workspace is None:
            raise DomainError("RESPONSE_RUNTIME_NOT_READY", "响应运行环境尚未初始化", 503)
        return conversations.get_workspace(session, workspace.id)

    return await run_sync(db, read)


class ListenerBotWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_id: str = Field(min_length=1, max_length=120)
    app_secret: SecretStr | None = Field(default=None, max_length=500)
    enabled: bool = True
    expected_row_version: int = Field(ge=0)


@router.get("/response-spaces/listener-bot")
async def get_listener_bot(db: Db) -> dict:
    from talos.modules.response_spaces.application import listener_bot

    return await run_sync(db, listener_bot.read)


@router.put("/response-spaces/listener-bot")
async def save_listener_bot(payload: ListenerBotWrite, db: Db) -> dict:
    from talos.modules.response_spaces.application import listener_bot

    return await run_sync(
        db,
        lambda session: listener_bot.save(
            session,
            app_id=payload.app_id,
            app_secret=payload.app_secret.get_secret_value() if payload.app_secret else None,
            enabled=payload.enabled,
            expected_row_version=payload.expected_row_version,
        ),
    )


class SpaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)


@router.get("/response-spaces")
async def list_spaces(db: Db) -> list[dict[str, object]]:
    return await run_sync(db, spaces.list_spaces)


@router.post("/response-spaces", status_code=201)
async def create_space(payload: SpaceCreate, db: Db) -> dict[str, object]:
    return await run_sync(db, lambda session: spaces.create_space(session, payload.name))


class SpaceUpdate(SpaceCreate):
    expected_row_version: int = Field(ge=1)
    status: Literal["ACTIVE", "PAUSED", "ARCHIVED"]


@router.get("/response-spaces/{space_id}")
async def get_space(space_id: str, db: Db) -> dict[str, object]:
    return await run_sync(db, lambda session: spaces.project(spaces.read_space(session, space_id)))


@router.put("/response-spaces/{space_id}")
async def update_space(space_id: str, payload: SpaceUpdate, db: Db) -> dict[str, object]:
    return await run_sync(
        db,
        lambda session: spaces.update_space(
            session,
            space_id,
            expected_row_version=payload.expected_row_version,
            name=payload.name,
            status=payload.status,
        ),
    )


class AgentConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)
    instructions: str = Field(default="", max_length=200_000)
    capability_version_ids: list[str] = Field(default_factory=list, max_length=100)
    credential_ids: list[str] = Field(default_factory=list, max_length=100)


class AgentConfigurationWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_row_version: int = Field(ge=1)
    configuration: AgentConfiguration


@router.get("/response-spaces/{space_id}/configuration/{role}")
async def get_agent_configuration(
    space_id: str, role: Literal["triage", "handler"], db: Db
) -> dict[str, object]:
    return await run_sync(
        db, lambda session: configuration.get_configuration(session, space_id, role)
    )


@router.put("/response-spaces/{space_id}/configuration/{role}")
async def save_agent_configuration(
    space_id: str, role: Literal["triage", "handler"], payload: AgentConfigurationWrite, db: Db
) -> dict[str, object]:
    return await run_sync(
        db,
        lambda session: configuration.save_configuration(
            session,
            space_id,
            role,
            payload.configuration.model_dump(),
            payload.expected_row_version,
        ),
    )


@router.get("/response-spaces/{space_id}/sessions/{binding_id}")
async def response_session(space_id: str, binding_id: str, db: Db) -> dict:
    from talos.modules.response_spaces.application.session_locator import locate

    return await run_sync(db, lambda session: locate(session, space_id, binding_id))

from __future__ import annotations

from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from flowweave.bootstrap.container import Container
from flowweave.modules.personal_assistant.application import service
from flowweave.shared.errors import DomainError
from flowweave.shared.http import (
    Db,
    IdempotencyKey,
    command_key,
    get_container,
    run_blocking_lifecycle,
    run_sync,
)

router = APIRouter()
ContainerDep = Annotated[Container, Depends(get_container)]


class _Write(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonalAssistantProfileWrite(_Write):
    default_model_provider_id: str | None = Field(default=None, min_length=1, max_length=36)
    default_model_name: str | None = Field(default=None, max_length=240)
    default_reasoning_effort: str | None = Field(default=None, max_length=30)
    instructions: str | None = Field(default=None, max_length=20_000)
    capability_version_ids: list[str] | None = Field(default=None, max_length=100)
    credential_ids: list[str] | None = Field(default=None, max_length=100)
    proactive_mode: Literal["OFF", "SUGGEST_ONLY", "IMPORTANT_ONLY", "AUTOMATIC"] | None = None
    quiet_hours: dict[str, object] | None = None
    daily_message_limit: int | None = Field(default=None, ge=0, le=20)
    minimum_interval_minutes: int | None = Field(default=None, ge=0, le=1440)


class PersonalAssistantConversationCreateWrite(_Write):
    title: str | None = Field(default=None, max_length=160)
    model_provider_id: str | None = Field(default=None, min_length=1, max_length=36)


@router.get("/personal-assistant/memories")
async def get_personal_assistant_memories(
    container: ContainerDep,
    db: Db,
    query: str | None = Query(default=None, max_length=4_000),
    state: Literal["valid", "invalidated"] | None = None,
    fact_type: Literal["world", "experience", "observation"] | None = None,
    semantic: bool = False,
) -> dict[str, object]:
    return await run_sync(
        db,
        lambda session: service.list_memories(
            session,
            container.settings,
            query=query,
            state=state,
            fact_type=fact_type,
            semantic=semantic,
        ),
    )


@router.get("/personal-assistant/profile")
async def get_personal_assistant_profile(db: Db) -> dict[str, object]:
    return await run_sync(db, service.get_profile)


@router.put("/personal-assistant/profile")
async def put_personal_assistant_profile(
    payload: PersonalAssistantProfileWrite, db: Db
) -> dict[str, object]:
    return await run_sync(db, lambda session: service.update_profile(session, payload.model_dump()))


@router.get("/personal-assistant/conversations")
async def get_personal_assistant_conversations(db: Db) -> dict[str, object]:
    return await run_sync(db, service.list_conversations)


@router.get("/personal-assistant/session-conversations")
async def get_personal_assistant_session_conversations(db: Db) -> dict[str, object]:
    return await run_sync(db, service.session_conversation_page)


@router.post("/personal-assistant/conversations", status_code=201)
async def create_personal_assistant_conversation(
    payload: PersonalAssistantConversationCreateWrite,
    container: ContainerDep,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, object]:
    if idempotency_key is None:
        raise DomainError("IDEMPOTENCY_KEY_REQUIRED", "新建个人助手会话必须携带幂等标识", 422)
    key = command_key(idempotency_key, fallback=f"personal-assistant-create:{uuid4()}")
    return await run_blocking_lifecycle(
        container,
        lambda session: service.create_conversation(
            session,
            title=payload.title,
            model_provider_id=payload.model_provider_id,
            idempotency_key=key,
        ),
    )


@router.post("/personal-assistant/conversations/{binding_id}/attach")
async def attach_personal_assistant_conversation(
    binding_id: str, container: ContainerDep
) -> dict[str, object]:
    return await run_blocking_lifecycle(
        container, lambda session: service.attach_conversation(session, binding_id)
    )

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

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
    # An empty string is the browser's "no provider selected" value.  It is
    # accepted here and normalized to NULL so clearing the default provider is
    # an explicit, valid command instead of an opaque 422 validation failure.
    default_model_provider_id: str | None = Field(default=None, max_length=36)
    default_model_name: str | None = Field(default=None, max_length=240)
    default_reasoning_effort: str | None = Field(default=None, max_length=30)
    capability_version_ids: list[str] | None = Field(default=None, max_length=100)
    credential_ids: list[str] | None = Field(default=None, max_length=100)

    @field_validator("default_model_provider_id", "default_model_name", "default_reasoning_effort")
    @classmethod
    def _blank_means_unset(cls, value: str | None) -> str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class PersonalAssistantConversationCreateWrite(_Write):
    title: str | None = Field(default=None, max_length=160)
    model_provider_id: str | None = Field(default=None, min_length=1, max_length=36)


class PersonalAssistantEventActionWrite(_Write):
    action: Literal["RESOLVE", "DISMISS", "SNOOZE", "REOPEN"]
    snooze_until: datetime | None = None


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


@router.get("/personal-assistant/workspace")
async def get_personal_assistant_workspace(
    container: ContainerDep,
) -> dict[str, object]:
    return await run_blocking_lifecycle(container, service.get_workspace)


@router.put("/personal-assistant/profile")
async def put_personal_assistant_profile(
    payload: PersonalAssistantProfileWrite, db: Db
) -> dict[str, object]:
    return await run_sync(db, lambda session: service.update_profile(session, payload.model_dump()))


@router.get("/personal-assistant/conversations")
async def get_personal_assistant_conversations(db: Db) -> dict[str, object]:
    return await run_sync(db, service.list_conversations)


@router.get("/personal-assistant/events")
async def get_personal_assistant_events(
    db: Db,
    state: Literal["OPEN", "SNOOZED", "RESOLVED", "EXPIRED", "DISMISSED"] | None = None,
) -> dict[str, object]:
    return await run_sync(db, lambda session: service.list_events(session, state=state))


@router.get("/personal-assistant/events/{event_id}/evidence")
async def get_personal_assistant_event_evidence(event_id: str, db: Db) -> dict[str, object]:
    return await run_sync(db, lambda session: service.event_evidence(session, event_id))


@router.post("/personal-assistant/events/{event_id}/actions")
async def post_personal_assistant_event_action(
    event_id: str, payload: PersonalAssistantEventActionWrite, db: Db
) -> dict[str, object]:
    return await run_sync(
        db,
        lambda session: service.apply_event_action(
            session,
            event_id=event_id,
            action=payload.action,
            snooze_until=payload.snooze_until,
        ),
    )


@router.post("/personal-assistant/events/historical-backfill")
async def post_personal_assistant_historical_event_backfill(db: Db) -> dict[str, int]:
    return await run_sync(db, service.queue_historical_event_backfill)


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

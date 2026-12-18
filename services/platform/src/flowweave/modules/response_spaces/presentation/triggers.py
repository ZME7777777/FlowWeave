"""HTTP API for response-space triggers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from flowweave.modules.response_spaces.application import triggers as service
from flowweave.shared.http import Db, run_sync

router = APIRouter()


class _Write(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResponseTriggerWrite(_Write):
    name: str = Field(min_length=1, max_length=160)
    feishu_chat_id: str = Field(min_length=1, max_length=200)
    bot_webhook_secret_ref: str | None = Field(default=None, max_length=240)
    message_pattern: str = Field(default="", max_length=1_000)


class ResponseTriggerEnabledWrite(_Write):
    enabled: bool


class ResponseTriggerPatternTestWrite(_Write):
    pattern: str = Field(default="", max_length=1_000)
    sample: str = Field(max_length=10_000)


@router.get("/response-spaces/{space_id}/triggers")
async def list_response_triggers(space_id: str, db: Db) -> list[dict[str, Any]]:
    return await run_sync(db, lambda session: service.list_triggers(session, space_id))


@router.post("/response-spaces/{space_id}/triggers", status_code=201)
async def create_response_trigger(
    space_id: str, payload: ResponseTriggerWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: service.create_trigger(
            session,
            space_id=space_id,
            name=payload.name,
            feishu_chat_id=payload.feishu_chat_id,
            bot_webhook_secret_ref=payload.bot_webhook_secret_ref,
            message_pattern=payload.message_pattern,
        ),
    )


@router.put("/response-spaces/{space_id}/triggers/{trigger_id}")
async def update_response_trigger(
    space_id: str, trigger_id: str, payload: ResponseTriggerWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: service.update_trigger(
            session,
            space_id=space_id,
            trigger_id=trigger_id,
            name=payload.name,
            feishu_chat_id=payload.feishu_chat_id,
            bot_webhook_secret_ref=payload.bot_webhook_secret_ref,
            message_pattern=payload.message_pattern,
        ),
    )


@router.patch("/response-spaces/{space_id}/triggers/{trigger_id}/enabled")
async def set_response_trigger_enabled(
    space_id: str, trigger_id: str, payload: ResponseTriggerEnabledWrite, db: Db
) -> dict[str, Any]:
    return await run_sync(
        db,
        lambda session: service.set_trigger_enabled(
            session, space_id=space_id, trigger_id=trigger_id, enabled=payload.enabled
        ),
    )


@router.delete("/response-spaces/{space_id}/triggers/{trigger_id}", status_code=204)
async def delete_response_trigger(space_id: str, trigger_id: str, db: Db) -> None:
    await run_sync(
        db,
        lambda session: service.delete_trigger(session, space_id=space_id, trigger_id=trigger_id),
    )


@router.post("/response-spaces/{space_id}/triggers/test-pattern")
async def test_response_trigger_pattern(
    space_id: str, payload: ResponseTriggerPatternTestWrite, db: Db
) -> dict[str, bool]:
    return await run_sync(
        db,
        lambda session: service.test_pattern_for_space(
            session,
            space_id=space_id,
            pattern=payload.pattern,
            sample=payload.sample,
        ),
    )

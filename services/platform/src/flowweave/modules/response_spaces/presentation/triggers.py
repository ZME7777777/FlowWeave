"""HTTP API for response-space triggers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from flowweave.modules.response_spaces.application import triggers as service
from flowweave.modules.response_spaces.application import webhook_secrets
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


@router.delete(
    "/response-spaces/{space_id}/triggers/{trigger_id}",
    status_code=204,
    response_class=Response,
    response_model=None,
)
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


class WebhookWrite(_Write):
    value: SecretStr = Field(min_length=1, max_length=500)


class WebhookRotate(WebhookWrite):
    expected_row_version: int = Field(ge=1)


@router.post("/response-spaces/{space_id}/webhook-secrets", status_code=201)
async def create_webhook(space_id: str, payload: WebhookWrite, db: Db) -> dict[str, object]:
    return await run_sync(
        db,
        lambda session: webhook_secrets.save_secret(
            session, space_id, payload.value.get_secret_value()
        ),
    )


@router.put("/response-spaces/{space_id}/webhook-secrets/{secret_id}")
async def rotate_webhook(
    space_id: str, secret_id: str, payload: WebhookRotate, db: Db
) -> dict[str, object]:
    return await run_sync(
        db,
        lambda session: webhook_secrets.save_secret(
            session,
            space_id,
            payload.value.get_secret_value(),
            secret_id,
            payload.expected_row_version,
        ),
    )


@router.delete(
    "/response-spaces/{space_id}/webhook-secrets/{secret_id}",
    status_code=204,
    response_class=Response,
    response_model=None,
)
async def remove_webhook(space_id: str, secret_id: str, expected_row_version: int, db: Db) -> None:
    await run_sync(
        db,
        lambda session: webhook_secrets.delete_secret(
            session, space_id, secret_id, expected_row_version
        ),
    )

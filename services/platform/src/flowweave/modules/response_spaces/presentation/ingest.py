"""Authenticated internal Feishu intake adapter.

Public Feishu verification/challenge endpoints are intentionally added only
with the dedicated app verification-secret integration slice.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from flowweave.modules.response_spaces.application import cli_intake, events, ingest
from flowweave.shared.http import Db, run_sync

router = APIRouter()


class ResponseMessageIngestWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feishu_chat_id: str = Field(min_length=1, max_length=200)
    message_id: str = Field(min_length=1, max_length=240)
    revision: str | None = Field(default=None, max_length=120)
    occurred_at: datetime | None = None
    content: str = Field(max_length=256_000)
    original_payload: dict[str, Any]


@router.post("/response-spaces/{space_id}/events/intake", status_code=202)
async def ingest_response_message(
    space_id: str, payload: ResponseMessageIngestWrite, db: Db
) -> dict[str, Any]:
    """Internal authenticated intake; not the unauthenticated Feishu callback."""

    return await run_sync(
        db,
        lambda session: ingest.ingest_feishu_message(
            session,
            space_id=space_id,
            feishu_chat_id=payload.feishu_chat_id,
            source_message_id=payload.message_id,
            source_revision=payload.revision,
            occurred_at=payload.occurred_at,
            payload=payload.original_payload,
            normalized_content=payload.content,
        ),
    )


@router.get("/response-spaces/{space_id}/events")
async def list_response_events(
    space_id: str,
    db: Db,
    cursor: str | None = Query(default=None, max_length=36),
    limit: int = Query(default=50, ge=1, le=100),
    trigger_id: str | None = Query(default=None, max_length=36),
    state: Literal["PENDING", "CLAIMED", "DECIDED", "RETRY", "REVIEW"] | None = None,
) -> dict:
    return await run_sync(
        db,
        lambda session: events.list_events(
            session, space_id, cursor=cursor, limit=limit, trigger_id=trigger_id, state=state
        ),
    )


class ResponseCliEventWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: dict[str, Any]


@router.post("/response-spaces/{space_id}/events/cli-intake", status_code=202)
async def ingest_cli_event(space_id: str, payload: ResponseCliEventWrite, db: Db) -> dict[str, Any]:
    """Authenticated ingress; the response is emitted after run_sync commits."""
    return await run_sync(
        db, lambda session: cli_intake.deliver_cli_event(session, space_id, payload.event)
    )

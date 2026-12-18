"""Authenticated internal Feishu intake adapter.

Public Feishu verification/challenge endpoints are intentionally added only
with the dedicated app verification-secret integration slice.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from flowweave.modules.response_spaces.application import ingest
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

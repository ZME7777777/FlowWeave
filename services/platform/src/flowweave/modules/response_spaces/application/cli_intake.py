"""Deliver a CLI event only to explicitly authorized response spaces.

The listener owner supplies trusted space IDs from its stored binding, never
from the incoming Feishu event. Each caller commits its own delivery UoW.
"""

from typing import Any

from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.ingest import ingest_feishu_message
from flowweave.modules.response_spaces.infrastructure.cli_events import parse_cli_message
from flowweave.modules.response_spaces.infrastructure.feishu_events import InvalidFeishuEvent
from flowweave.shared.errors import DomainError


def deliver_cli_event(db: Session, space_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        message = parse_cli_message(payload)
    except InvalidFeishuEvent:
        raise DomainError("RESPONSE_CLI_EVENT_INVALID", "飞书CLI事件格式无效", 422) from None
    if message is None:
        return {"accepted": False, "reason": "UNSUPPORTED_EVENT"}
    revision = payload.get("update_time")
    if revision is not None and (not isinstance(revision, str) or not revision.isdecimal()):
        raise DomainError("RESPONSE_CLI_REVISION_INVALID", "飞书消息修订时间无效", 422)
    return ingest_feishu_message(
        db,
        space_id=space_id,
        feishu_chat_id=message.chat_id,
        source_message_id=message.message_id,
        source_revision=revision,
        occurred_at=message.occurred_at,
        payload=payload,
        normalized_content=message.content,
    )

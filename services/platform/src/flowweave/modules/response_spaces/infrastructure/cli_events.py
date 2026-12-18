"""Normalize the documented lark-cli NDJSON event stream without credentials."""

from datetime import UTC, datetime
from typing import Any

from flowweave.modules.response_spaces.infrastructure.feishu_events import (
    FeishuMessage,
    InvalidFeishuEvent,
)


def parse_cli_message(event: dict[str, Any]) -> FeishuMessage | None:
    # CLI content is already rendered text. Never JSON-decode it again.
    if event.get("type") != "im.message.receive_v1" or event.get("chat_type") != "group":
        return None
    if event.get("message_type") != "text":
        return None
    chat_id, message_id = event.get("chat_id"), event.get("message_id")
    content, sender_type = event.get("content"), event.get("sender_type")
    if (
        not isinstance(chat_id, str)
        or not chat_id.startswith("oc_")
        or len(chat_id) > 200
        or not isinstance(message_id, str)
        or not message_id
        or len(message_id) > 240
        or not isinstance(content, str)
        or len(content.encode()) > 256_000
        or sender_type not in {"user", "bot"}
    ):
        raise InvalidFeishuEvent("Invalid CLI message fields")
    try:
        occurred = datetime.fromtimestamp(int(event["create_time"]) / 1000, UTC)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        raise InvalidFeishuEvent("Invalid CLI message timestamp") from None
    return FeishuMessage(chat_id, message_id, content, occurred, sender_type)

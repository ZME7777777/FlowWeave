"""Authenticated internal intake for response-space source events."""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import re
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.triggers import _space
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseEvent,
    ResponseSpace,
    ResponseTrigger,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.application.transactions import register_rollback_action
from flowweave.shared.artifact_store import get_artifact_store
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

MAX_RAW_EVENT_BYTES = 256_000
MAX_REGEX_MATCH_CHARS = 10_000


def ingest_feishu_message(
    db: Session,
    *,
    space_id: str,
    feishu_chat_id: str,
    source_message_id: str,
    source_revision: str | None,
    occurred_at: datetime | None,
    payload: dict[str, Any],
    normalized_content: str,
) -> dict[str, Any]:
    """Store one already-authenticated Feishu message with source idempotency."""

    owner_user_id = current_user_id()
    space = _space(db, space_id, owner_user_id)
    db.execute(
        select(ResponseSpace.id)
        .where(ResponseSpace.owner_user_id == owner_user_id, ResponseSpace.id == space_id)
        .with_for_update()
    )
    db.refresh(space)
    if space.status == "ARCHIVED":
        raise DomainError("RESPONSE_SPACE_NOT_ACCEPTING_EVENTS", "响应空间当前未接收事件", 409)
    if len(normalized_content) > MAX_RAW_EVENT_BYTES:
        raise DomainError("RESPONSE_EVENT_TOO_LARGE", "事件正文超过 256 KiB", 413)

    revision_key = source_revision or "original"
    source_key = (
        "feishu:"
        + hashlib.sha256(
            json.dumps([feishu_chat_id, source_message_id, revision_key]).encode()
        ).hexdigest()
    )
    existing = db.scalar(
        select(ResponseEvent).where(
            ResponseEvent.owner_user_id == owner_user_id,
            ResponseEvent.space_id == space_id,
            ResponseEvent.source_key == source_key,
        )
    )
    if existing is not None:
        return _project(existing, duplicate=True)

    triggers = db.scalars(
        select(ResponseTrigger)
        .where(
            ResponseTrigger.owner_user_id == owner_user_id,
            ResponseTrigger.space_id == space_id,
            ResponseTrigger.feishu_chat_id == feishu_chat_id,
            ResponseTrigger.enabled.is_(True),
        )
        .order_by(ResponseTrigger.created_at, ResponseTrigger.id)
        .with_for_update()
    ).all()
    if not triggers:
        return {"accepted": False, "reason": "NO_ENABLED_TRIGGER"}
    message_bytes = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    if len(message_bytes) > MAX_RAW_EVENT_BYTES:
        raise DomainError("RESPONSE_EVENT_TOO_LARGE", "原始事件载荷超过 256 KiB", 413)
    trigger = triggers[0]
    matched = False
    for candidate in triggers:
        if candidate.message_pattern and len(normalized_content) > MAX_REGEX_MATCH_CHARS:
            raise DomainError(
                "RESPONSE_EVENT_MATCH_INPUT_TOO_LONG", "正则匹配正文超过 10000 字符", 413
            )
        if _matches(candidate.message_pattern, normalized_content):
            trigger, matched = candidate, True
            break
    digest = hashlib.sha256(message_bytes).hexdigest()

    event_id = str(uuid4())
    storage_key = f"response-spaces/{owner_user_id}/{space_id}/events/{event_id}/{digest}.json"
    get_artifact_store().put(storage_key, message_bytes)
    register_rollback_action(db, lambda key=storage_key: get_artifact_store().delete(key))
    event = ResponseEvent(
        id=event_id,
        owner_user_id=owner_user_id,
        space_id=space_id,
        trigger_id=trigger.id,
        source_key=source_key,
        source_message_id=source_message_id,
        source_revision=source_revision,
        occurred_at=_normalize_timestamp(occurred_at),
        received_at=now(),
        original_payload_ref=storage_key,
        payload_sha256=digest,
        normalized_content=normalized_content,
        trigger_rule_version=trigger.rule_version,
        rule_matched=matched,
        triage_state="PENDING" if matched else "DECIDED",
        triage_decision_json=None
        if matched
        else {"action": "FILTERED", "rule_version": trigger.rule_version},
    )
    db.add(event)
    db.flush()
    return _project(event, duplicate=False)


def _regex_worker(pattern: str, content: str, connection: Any) -> None:
    try:
        connection.send(re.search(pattern, content) is not None)
    except re.error:
        connection.send(None)
    finally:
        connection.close()


def _matches(pattern: str, content: str) -> bool:
    if not pattern:
        return True
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_regex_worker, args=(pattern, content, sender))
    try:
        process.start()
        sender.close()
        if not receiver.poll(2):
            raise DomainError("RESPONSE_TRIGGER_PATTERN_TIMEOUT", "消息规则匹配超时", 422)
        result = receiver.recv()
        if result is None:
            raise DomainError("RESPONSE_TRIGGER_PATTERN_INVALID", "触发器消息规则无效", 409)
        return bool(result)
    finally:
        if process.is_alive():
            process.terminate()
        if process.pid is not None:
            process.join(timeout=1)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
        receiver.close()
        sender.close()


def _normalize_timestamp(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _project(event: ResponseEvent, *, duplicate: bool) -> dict[str, Any]:
    return {
        "accepted": True,
        "duplicate": duplicate,
        "event_id": event.id,
        "space_id": event.space_id,
        "trigger_id": event.trigger_id,
        "matched": event.rule_matched,
        "triage_state": event.triage_state,
        "received_at": event.received_at,
    }

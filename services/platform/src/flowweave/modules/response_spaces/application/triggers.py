"""CRUD for response-space Feishu triggers."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.webhook_secrets import read_secret
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseEvent,
    ResponseSpace,
    ResponseTrigger,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import now, uid
from flowweave.shared.errors import DomainError

MAX_PATTERN_LENGTH = 1_000
MAX_REGEX_TEST_INPUT = 10_000


def _space(db: Session, space_id: str, owner_user_id: str) -> ResponseSpace:
    space = db.scalar(
        select(ResponseSpace).where(
            ResponseSpace.owner_user_id == owner_user_id,
            ResponseSpace.id == space_id,
        )
    )
    if space is None:
        raise DomainError("RESPONSE_SPACE_NOT_FOUND", "响应空间不存在", 404)
    return space


def _validate_text(value: str, label: str, maximum: int) -> str:
    normalized = value.strip()
    if not normalized:
        raise DomainError("RESPONSE_TRIGGER_FIELD_REQUIRED", f"{label}不能为空", 422)
    if len(normalized) > maximum:
        raise DomainError("RESPONSE_TRIGGER_FIELD_TOO_LONG", f"{label}过长", 422)
    return normalized


def _validate_pattern(pattern: str) -> str:
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise DomainError("RESPONSE_TRIGGER_PATTERN_TOO_LONG", "消息规则不能超过 1000 字符", 422)
    if not pattern:
        return pattern
    try:
        re.compile(pattern)
    except re.error as exc:
        raise DomainError(
            "RESPONSE_TRIGGER_PATTERN_INVALID", "消息规则正则表达式无效", 422
        ) from exc
    return pattern


def list_triggers(db: Session, space_id: str) -> list[dict[str, object]]:
    owner_user_id = current_user_id()
    _space(db, space_id, owner_user_id)
    triggers = db.scalars(
        select(ResponseTrigger)
        .where(
            ResponseTrigger.owner_user_id == owner_user_id,
            ResponseTrigger.space_id == space_id,
        )
        .order_by(ResponseTrigger.created_at, ResponseTrigger.id)
    ).all()
    return [_project(trigger) for trigger in triggers]


def create_trigger(
    db: Session,
    *,
    space_id: str,
    name: str,
    feishu_chat_id: str,
    bot_webhook_secret_ref: str | None,
    message_pattern: str,
) -> dict[str, object]:
    owner_user_id = current_user_id()
    _space(db, space_id, owner_user_id)
    if bot_webhook_secret_ref:
        read_secret(db, space_id, bot_webhook_secret_ref)
    trigger = ResponseTrigger(
        id=uid(),
        owner_user_id=owner_user_id,
        space_id=space_id,
        name=_validate_text(name, "触发器名称", 160),
        feishu_chat_id=_validate_text(feishu_chat_id, "飞书群 ID", 200),
        bot_webhook_secret_ref=_normalize_secret_ref(bot_webhook_secret_ref),
        message_pattern=_validate_pattern(message_pattern),
        enabled=True,
        rule_version=1,
    )
    db.add(trigger)
    _flush_trigger(db)
    return _project(trigger)


def update_trigger(
    db: Session,
    *,
    space_id: str,
    trigger_id: str,
    name: str,
    feishu_chat_id: str,
    bot_webhook_secret_ref: str | None,
    message_pattern: str,
) -> dict[str, object]:
    trigger = _read_trigger(db, space_id, trigger_id)
    if bot_webhook_secret_ref:
        read_secret(db, space_id, bot_webhook_secret_ref)
    trigger.name = _validate_text(name, "触发器名称", 160)
    trigger.feishu_chat_id = _validate_text(feishu_chat_id, "飞书群 ID", 200)
    trigger.bot_webhook_secret_ref = _normalize_secret_ref(bot_webhook_secret_ref)
    trigger.message_pattern = _validate_pattern(message_pattern)
    trigger.rule_version += 1
    trigger.updated_at = now()
    _flush_trigger(db)
    return _project(trigger)


def set_trigger_enabled(
    db: Session, *, space_id: str, trigger_id: str, enabled: bool
) -> dict[str, object]:
    trigger = _read_trigger(db, space_id, trigger_id)
    trigger.enabled = enabled
    trigger.updated_at = now()
    _flush_trigger(db)
    return _project(trigger)


def delete_trigger(db: Session, *, space_id: str, trigger_id: str) -> None:
    trigger = _read_trigger(db, space_id, trigger_id)
    has_events = db.scalar(
        select(ResponseEvent.id)
        .where(
            ResponseEvent.owner_user_id == trigger.owner_user_id,
            ResponseEvent.space_id == space_id,
            ResponseEvent.trigger_id == trigger_id,
        )
        .limit(1)
    )
    if has_events is not None:
        raise DomainError(
            "RESPONSE_TRIGGER_HAS_EVENTS",
            "触发器已有接入事件，不能删除；可停用触发器以保留来源记录",
            409,
        )
    db.delete(trigger)
    db.flush()


def test_pattern(pattern: str, sample: str) -> dict[str, object]:
    checked_pattern = _validate_pattern(pattern)
    if len(sample) > MAX_REGEX_TEST_INPUT:
        raise DomainError("RESPONSE_TRIGGER_SAMPLE_TOO_LONG", "测试消息不能超过 10000 字符", 422)
    if not checked_pattern:
        return {"matched": True}
    from flowweave.modules.response_spaces.application.ingest import _matches

    return {"matched": _matches(checked_pattern, sample)}


def test_pattern_for_space(
    db: Session, *, space_id: str, pattern: str, sample: str
) -> dict[str, object]:
    _space(db, space_id, current_user_id())
    return test_pattern(pattern, sample)


def _read_trigger(db: Session, space_id: str, trigger_id: str) -> ResponseTrigger:
    owner_user_id = current_user_id()
    _space(db, space_id, owner_user_id)
    trigger = db.scalar(
        select(ResponseTrigger).where(
            ResponseTrigger.owner_user_id == owner_user_id,
            ResponseTrigger.space_id == space_id,
            ResponseTrigger.id == trigger_id,
        )
    )
    if trigger is None:
        raise DomainError("RESPONSE_TRIGGER_NOT_FOUND", "触发器不存在", 404)
    return trigger


def _normalize_secret_ref(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    return _validate_text(value, "机器人 Webhook Secret 引用", 240)


def _flush_trigger(db: Session) -> None:
    try:
        db.flush()
    except IntegrityError as exc:
        raise DomainError(
            "RESPONSE_TRIGGER_NAME_CONFLICT", "当前空间已存在同名触发器", 409
        ) from exc


def _project(trigger: ResponseTrigger) -> dict[str, object]:
    return {
        "id": trigger.id,
        "space_id": trigger.space_id,
        "name": trigger.name,
        "feishu_chat_id": trigger.feishu_chat_id,
        "bot_webhook_secret_ref": trigger.bot_webhook_secret_ref,
        "message_pattern": trigger.message_pattern,
        "enabled": trigger.enabled,
        "rule_version": trigger.rule_version,
        "created_at": trigger.created_at,
        "updated_at": trigger.updated_at,
    }

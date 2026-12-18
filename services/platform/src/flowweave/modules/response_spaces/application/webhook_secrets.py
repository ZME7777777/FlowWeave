"""Write-only encrypted webhook lifecycle, scoped by user and space."""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseTrigger,
    ResponseWebhookSecret,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.credentials_crypto import encrypt_secret
from flowweave.shared.database import uid
from flowweave.shared.errors import DomainError


def read_secret(db: Session, space_id: str, secret_id: str) -> ResponseWebhookSecret:
    read_space(db, space_id, lock=True)
    secret = db.scalar(
        select(ResponseWebhookSecret)
        .where(
            ResponseWebhookSecret.owner_user_id == current_user_id(),
            ResponseWebhookSecret.space_id == space_id,
            ResponseWebhookSecret.id == secret_id,
        )
        .with_for_update()
    )
    if secret is None:
        raise DomainError("RESPONSE_WEBHOOK_NOT_FOUND", "Webhook 配置不存在", 404)
    return secret


def save_secret(
    db: Session,
    space_id: str,
    value: str,
    secret_id: str | None = None,
    expected_row_version: int | None = None,
) -> dict[str, object]:
    read_space(db, space_id, lock=True)
    if not re.fullmatch(r"https://open\.feishu\.cn/open-apis/bot/v2/hook/[0-9a-fA-F-]{36}", value):
        raise DomainError("RESPONSE_WEBHOOK_INVALID", "机器人 Webhook 地址无效", 422)
    if secret_id:
        item = read_secret(db, space_id, secret_id)
        if item.row_version != expected_row_version:
            raise DomainError("VERSION_CONFLICT", "Webhook 配置已更新", 409)
        item.encrypted_value = encrypt_secret(value)
        item.row_version += 1
    else:
        item = ResponseWebhookSecret(
            id=uid(),
            owner_user_id=current_user_id(),
            space_id=space_id,
            encrypted_value=encrypt_secret(value),
            row_version=1,
        )
        db.add(item)
    db.flush()
    return {"id": item.id, "configured": True, "row_version": item.row_version}


def delete_secret(db: Session, space_id: str, secret_id: str, expected_row_version: int) -> None:
    item = read_secret(db, space_id, secret_id)
    if item.row_version != expected_row_version:
        raise DomainError("VERSION_CONFLICT", "Webhook 配置已更新", 409)
    used = db.scalar(
        select(ResponseTrigger.id)
        .where(
            ResponseTrigger.owner_user_id == current_user_id(),
            ResponseTrigger.space_id == space_id,
            ResponseTrigger.bot_webhook_secret_ref == item.id,
        )
        .limit(1)
    )
    if used:
        raise DomainError("RESPONSE_WEBHOOK_IN_USE", "Webhook 正被触发器使用", 409)
    db.delete(item)
    db.flush()

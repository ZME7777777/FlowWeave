"""Authenticated management of encrypted event subscription connections."""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import ResponseFeishuConnection
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.credentials_crypto import encrypt_secret
from flowweave.shared.database import uid
from flowweave.shared.errors import DomainError
from flowweave.shared.settings import get_settings


def connection(db: Session, space_id: str) -> ResponseFeishuConnection | None:
    read_space(db, space_id, lock=True)
    return db.scalar(
        select(ResponseFeishuConnection)
        .where(
            ResponseFeishuConnection.owner_user_id == current_user_id(),
            ResponseFeishuConnection.space_id == space_id,
        )
        .with_for_update()
    )


def project(item: ResponseFeishuConnection | None) -> dict[str, object]:
    if item is None:
        return {"configured": False}
    return {
        "id": item.id,
        "app_id": item.app_id,
        "enabled": item.enabled,
        "configured": True,
        "row_version": item.row_version,
        "callback_path": f"/api/v1/response-feishu-callbacks/{item.callback_id}",
        "verification_configured": bool(item.encrypted_verification_token),
        "encrypt_key_configured": bool(item.encrypted_encrypt_key),
    }


def save(
    db: Session,
    space_id: str,
    *,
    app_id: str,
    verification_token: str | None,
    encrypt_key: str | None,
    enabled: bool,
    expected_row_version: int,
) -> dict[str, object]:
    item = connection(db, space_id)
    if (item.row_version if item else 0) != expected_row_version:
        raise DomainError("VERSION_CONFLICT", "飞书连接已更新", 409)
    if not re.fullmatch(r"cli_[A-Za-z0-9]{1,116}", app_id):
        raise DomainError("RESPONSE_FEISHU_APP_INVALID", "飞书应用 ID 无效", 422)
    if any(value is not None and not value.strip() for value in (verification_token, encrypt_key)):
        raise DomainError("RESPONSE_FEISHU_SECRET_REQUIRED", "事件订阅凭据不能为空", 422)
    cli_binding = item is None and app_id == get_settings().response_collector_app_id
    if bool(verification_token) != bool(encrypt_key) and item is None:
        raise DomainError("RESPONSE_FEISHU_SECRET_REQUIRED", "回调凭据必须成对配置", 422)
    if item is None and (not verification_token or not encrypt_key) and not cli_binding:
        raise DomainError("RESPONSE_FEISHU_SECRET_REQUIRED", "事件订阅凭据不能为空", 422)
    if item is None:
        item = ResponseFeishuConnection(
            id=uid(),
            owner_user_id=current_user_id(),
            space_id=space_id,
            callback_id=uid(),
            row_version=1,
            encrypted_verification_token=b"",
            encrypted_encrypt_key=b"",
        )
        db.add(item)
    else:
        item.row_version += 1
    item.app_id = app_id
    if verification_token:
        item.encrypted_verification_token = encrypt_secret(verification_token)
    if encrypt_key:
        item.encrypted_encrypt_key = encrypt_secret(encrypt_key)
    item.enabled = enabled
    db.flush()
    return project(item)

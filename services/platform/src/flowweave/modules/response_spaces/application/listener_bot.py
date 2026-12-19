"""Singleton platform listener configuration with write-only encrypted secret."""

import re

from sqlalchemy import text

from flowweave.modules.response_spaces.infrastructure.models import ResponseListenerBot
from flowweave.modules.users.application.security import current_principal, current_user_id
from flowweave.shared.credentials_crypto import encrypt_secret
from flowweave.shared.errors import DomainError


def read(db):
    item = db.get(ResponseListenerBot, "singleton")
    principal = current_principal()
    return {
        "configured": item is not None,
        "app_id": item.app_id if item else "",
        "secret_configured": bool(item and item.encrypted_app_secret),
        "enabled": item.enabled if item else False,
        "row_version": item.row_version if item else 0,
        "can_manage": bool(principal and principal.is_super_admin),
    }


def save(db, *, app_id, app_secret, enabled, expected_row_version):
    principal = current_principal()
    if principal is None or not principal.is_super_admin:
        raise DomainError("FORBIDDEN", "只有管理员可以配置监听机器人", 403)
    if re.fullmatch(r"cli_[A-Za-z0-9]{1,116}", app_id) is None:
        raise DomainError("RESPONSE_LISTENER_APP_INVALID", "App ID 无效", 422)
    # Serialize the absent-row case as well as updates; singleton PK alone
    # cannot provide a useful optimistic conflict for simultaneous first saves.
    db.execute(text("SELECT pg_advisory_xact_lock(7218940231)"))
    item = db.get(ResponseListenerBot, "singleton", populate_existing=True)
    if (item.row_version if item else 0) != expected_row_version:
        raise DomainError("VERSION_CONFLICT", "监听配置已更新，请重新读取", 409)
    if app_secret is not None and not app_secret.strip():
        raise DomainError("RESPONSE_LISTENER_SECRET_REQUIRED", "App Secret 不能为空", 422)
    if (item is None or item.app_id != app_id) and not app_secret:
        raise DomainError("RESPONSE_LISTENER_SECRET_REQUIRED", "更换应用时必须填写 App Secret", 422)
    if item is None:
        item = ResponseListenerBot(id="singleton", row_version=0)
        db.add(item)
    if app_secret:
        item.encrypted_app_secret = encrypt_secret(app_secret)
    item.app_id = app_id
    item.enabled = enabled
    item.row_version += 1
    item.updated_by_user_id = current_user_id()
    db.flush()
    return read(db)


def runtime_configuration(db):
    """Internal ingress-only read. Never expose this result through an API or Agent tool."""
    from flowweave.shared.credentials_crypto import decrypt_secret

    item = db.get(ResponseListenerBot, "singleton", populate_existing=True)
    if item is None or not item.enabled:
        return None
    return item.app_id, decrypt_secret(item.encrypted_app_secret), item.row_version

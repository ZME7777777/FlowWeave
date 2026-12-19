"""Signed public Feishu callback; tenant identity comes only from the connection."""

from time import time
from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import select

from flowweave.modules.response_spaces.application.ingest import ingest_feishu_message
from flowweave.modules.response_spaces.infrastructure.feishu_events import (
    MAX_BODY_BYTES,
    InvalidFeishuEvent,
    parse_message,
    verify_envelope,
)
from flowweave.modules.response_spaces.infrastructure.models import ResponseFeishuConnection
from flowweave.modules.users.application.security import tenant_bypass, tenant_user
from flowweave.shared.credentials_crypto import decrypt_secret
from flowweave.shared.errors import DomainError
from flowweave.shared.http import get_container, run_sync

router = APIRouter()


def callback_path(path: str, method: str) -> bool:
    if method != "POST":
        return False
    prefix = "/api/v1/response-feishu-callbacks/"
    if not path.startswith(prefix):
        return False
    try:
        return str(UUID(path[len(prefix) :])) == path[len(prefix) :]
    except ValueError:
        return False


@router.post("/response-feishu-callbacks/{callback_id}")
async def receive_event(callback_id: UUID, request: Request) -> dict[str, object]:
    container = get_container(request)
    decision = await container.rate_limiter.allow(
        "response-feishu-callback",
        str(callback_id),
        limit=120,
        window_seconds=60,
    )
    if not decision.allowed:
        raise DomainError("RESPONSE_CALLBACK_RATE_LIMIT", "请求过于频繁", 429)
    chunks = bytearray()
    async for chunk in request.stream():
        chunks.extend(chunk)
        if len(chunks) > MAX_BODY_BYTES:
            raise DomainError("RESPONSE_CALLBACK_TOO_LARGE", "事件载荷过大", 413)
    # A separate short transaction is necessary: bypass RLS context must not
    # survive into the owned intake transaction.
    with tenant_bypass():
        async with container.database.session() as db:
            item = await db.run_sync(
                lambda session: session.scalar(
                    select(ResponseFeishuConnection).where(
                        ResponseFeishuConnection.callback_id == str(callback_id),
                        ResponseFeishuConnection.enabled.is_(True),
                    )
                )
            )
            if item is None or not (
                item.encrypted_verification_token and item.encrypted_encrypt_key
            ):
                raise DomainError("RESPONSE_CALLBACK_INVALID", "事件连接无效", 403)
            owner, space_id = item.owner_user_id, item.space_id
            app_id = item.app_id
            token = decrypt_secret(item.encrypted_verification_token)
            key = decrypt_secret(item.encrypted_encrypt_key)
    try:
        envelope = verify_envelope(
            bytes(chunks),
            timestamp=request.headers.get("x-lark-request-timestamp", ""),
            nonce=request.headers.get("x-lark-request-nonce", ""),
            signature=request.headers.get("x-lark-signature", ""),
            encrypt_key=key,
            verification_token=token,
            app_id=app_id,
            now_seconds=time(),
        )
        if envelope.get("type") == "url_verification":
            return {"challenge": envelope["challenge"]}
        message = parse_message(envelope)
    except InvalidFeishuEvent:
        raise DomainError("RESPONSE_CALLBACK_INVALID", "事件验签或格式校验失败", 403) from None
    if message is None:
        return {"code": 0}
    # Only a verified connection can supply the tenant; payloads cannot choose it.
    with tenant_user(owner):
        async with container.database.uow() as uow:
            await run_sync(
                uow.session,
                lambda session: ingest_feishu_message(
                    session,
                    space_id=space_id,
                    feishu_chat_id=message.chat_id,
                    source_message_id=message.message_id,
                    source_revision=None,
                    occurred_at=message.occurred_at,
                    payload=envelope,
                    normalized_content=message.content,
                ),
            )
    return {"code": 0}

"""Feishu signed event envelope verification; no network or database access."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAX_BODY_BYTES = 256_000


class InvalidFeishuEvent(ValueError):
    """Malformed or unauthenticated source event; never includes the payload."""


@dataclass(frozen=True)
class FeishuMessage:
    chat_id: str
    message_id: str
    content: str
    occurred_at: datetime
    sender_type: str


def verify_envelope(
    raw: bytes,
    *,
    timestamp: str,
    nonce: str,
    signature: str,
    encrypt_key: str,
    verification_token: str,
    app_id: str,
    now_seconds: float,
) -> dict[str, Any]:
    if not encrypt_key or not verification_token or not app_id:
        raise InvalidFeishuEvent("Event subscription is not configured")
    if len(raw) > MAX_BODY_BYTES or not nonce or len(nonce) > 256:
        raise InvalidFeishuEvent("Invalid event envelope")
    try:
        if abs(now_seconds - int(timestamp)) > 300:
            raise InvalidFeishuEvent("Expired event signature")
    except (ValueError, OverflowError) as exc:
        raise InvalidFeishuEvent("Invalid event timestamp") from exc
    expected = hashlib.sha256((timestamp + nonce + encrypt_key).encode() + raw).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise InvalidFeishuEvent("Invalid event signature")
    try:
        envelope = json.loads(raw)
        if not isinstance(envelope, dict):
            raise ValueError()
        if "encrypt" in envelope:
            encrypted = base64.b64decode(envelope["encrypt"], validate=True)
            if len(encrypted) < 32 or len(encrypted) % 16:
                raise ValueError()
            key = hashlib.sha256(encrypt_key.encode()).digest()
            decryptor = Cipher(algorithms.AES(key), modes.CBC(encrypted[:16])).decryptor()
            padded = decryptor.update(encrypted[16:]) + decryptor.finalize()
            unpadder = padding.PKCS7(128).unpadder()
            envelope = json.loads(unpadder.update(padded) + unpadder.finalize())
        if not isinstance(envelope, dict):
            raise ValueError()
        challenge = envelope.get("type") == "url_verification"
        header = envelope if challenge else envelope["header"]
        if not isinstance(header, dict):
            raise ValueError()
        token = header.get("token")
        if not isinstance(token, str) or not hmac.compare_digest(token, verification_token):
            raise ValueError()
        # URL verification envelopes do not always carry app_id.
        if (not challenge or "app_id" in header) and header.get("app_id") != app_id:
            raise ValueError()
        if challenge:
            value = envelope.get("challenge")
            if not isinstance(value, str) or not value or len(value) > 1024:
                raise ValueError()
        return envelope
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidFeishuEvent("Invalid authenticated event envelope") from exc


def parse_message(envelope: dict[str, Any]) -> FeishuMessage | None:
    """Explicitly accept text group messages; never stringify unsupported cards."""
    try:
        if envelope["header"]["event_type"] != "im.message.receive_v1":
            return None
        event = envelope["event"]
        message = event["message"]
        if message["chat_type"] != "group" or message["message_type"] != "text":
            return None
        chat_id, message_id = message["chat_id"], message["message_id"]
        content = json.loads(message["content"])["text"]
        sender_type = event["sender"]["sender_type"]
        if not all(
            isinstance(value, str) and value for value in (chat_id, message_id, sender_type)
        ):
            raise ValueError()
        if not chat_id.startswith("oc_") or len(chat_id) > 200 or len(message_id) > 240:
            raise ValueError()
        if not isinstance(content, str) or len(content.encode()) > MAX_BODY_BYTES:
            raise ValueError()
        occurred_at = datetime.fromtimestamp(int(message["create_time"]) / 1000, UTC)
        return FeishuMessage(chat_id, message_id, content, occurred_at, sender_type)
    except (ValueError, TypeError, KeyError, OverflowError, OSError) as exc:
        raise InvalidFeishuEvent("Invalid Feishu message event") from exc

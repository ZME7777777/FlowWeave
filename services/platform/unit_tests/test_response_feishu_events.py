"""Source protocol authentication regressions; no database or credentials."""

import base64
import hashlib
import json

import pytest
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from flowweave.modules.response_spaces.infrastructure.feishu_events import (
    InvalidFeishuEvent,
    parse_message,
    verify_envelope,
)


def verify(raw: bytes, **overrides):
    values = dict(
        timestamp="1000",
        nonce="sample",
        encrypt_key="test-key",
        verification_token="test-token",
        app_id="cli_sample",
        now_seconds=1000,
    )
    values.update(overrides)
    signature = hashlib.sha256(
        (values["timestamp"] + values["nonce"] + values["encrypt_key"]).encode() + raw
    ).hexdigest()
    return verify_envelope(raw, signature=signature, **values)


def payload():
    return {
        "header": {
            "token": "test-token",
            "app_id": "cli_sample",
            "event_type": "im.message.receive_v1",
        },
        "event": {
            "sender": {"sender_type": "user"},
            "message": {
                "chat_id": "oc_sample",
                "message_id": "om_sample",
                "chat_type": "group",
                "message_type": "text",
                "content": json.dumps({"text": "ERROR sample"}),
                "create_time": "1000000",
            },
        },
    }


def test_signed_message_and_encrypted_envelope():
    body = payload()
    assert parse_message(verify(json.dumps(body).encode())).content == "ERROR sample"
    padder = padding.PKCS7(128).padder()
    padded = padder.update(json.dumps(body).encode()) + padder.finalize()
    iv = bytes(range(16))
    cipher = Cipher(algorithms.AES(hashlib.sha256(b"test-key").digest()), modes.CBC(iv)).encryptor()
    encrypted = iv + cipher.update(padded) + cipher.finalize()
    raw = json.dumps({"encrypt": base64.b64encode(encrypted).decode()}).encode()
    assert verify(raw) == body


@pytest.mark.parametrize("change", ["token", "app", "time", "signature"])
def test_rejects_invalid_authentication(change):
    body = payload()
    if change == "token":
        body["header"]["token"] = "wrong"
    if change == "app":
        body["header"]["app_id"] = "cli_wrong"
    raw = json.dumps(body).encode()
    with pytest.raises(InvalidFeishuEvent):
        if change == "signature":
            verify_envelope(
                raw,
                timestamp="1000",
                nonce="sample",
                signature="bad",
                encrypt_key="test-key",
                verification_token="test-token",
                app_id="cli_sample",
                now_seconds=1000,
            )
        else:
            verify(raw, now_seconds=2000 if change == "time" else 1000)


def test_challenge_and_unsupported_message():
    raw = json.dumps(
        {"type": "url_verification", "token": "test-token", "challenge": "sample"}
    ).encode()
    assert verify(raw)["challenge"] == "sample"
    body = payload()
    body["event"]["message"]["message_type"] = "interactive"
    assert parse_message(body) is None

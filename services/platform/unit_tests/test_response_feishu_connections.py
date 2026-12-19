from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.application import feishu_connections

PREFIX = "flowweave.modules.response_spaces.application.feishu_connections."


def test_project_never_returns_secret_material():
    item = SimpleNamespace(
        id="connection",
        app_id="cli_example",
        enabled=True,
        row_version=4,
        callback_id="callback-id",
        encrypted_verification_token=b"ciphertext-token",
        encrypted_encrypt_key=b"ciphertext-key",
    )
    result = feishu_connections.project(item)
    assert result == {
        "id": "connection",
        "app_id": "cli_example",
        "enabled": True,
        "configured": True,
        "row_version": 4,
        "callback_path": "/api/v1/response-feishu-callbacks/callback-id",
        "verification_configured": True,
        "encrypt_key_configured": True,
    }
    assert "cipher" not in repr(result)


def test_update_without_secret_values_preserves_existing_encrypted_values():
    item = SimpleNamespace(
        row_version=3,
        encrypted_verification_token=b"existing-token-cipher",
        encrypted_encrypt_key=b"existing-key-cipher",
        app_id="cli_before",
        enabled=True,
        callback_id="callback-id",
        id="connection",
    )
    db = Mock()
    with (
        patch(PREFIX + "connection", return_value=item),
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "encrypt_secret") as encrypt,
    ):
        result = feishu_connections.save(
            db,
            "space",
            app_id="cli_after",
            verification_token=None,
            encrypt_key=None,
            enabled=True,
            expected_row_version=3,
        )
    assert item.encrypted_verification_token == b"existing-token-cipher"
    assert item.encrypted_encrypt_key == b"existing-key-cipher"
    assert item.app_id == "cli_after"
    assert result["verification_configured"] is True
    assert result["encrypt_key_configured"] is True
    encrypt.assert_not_called()
    db.flush.assert_called_once()


def test_pinned_cli_connection_does_not_require_callback_credentials():
    db = Mock()
    with (
        patch(PREFIX + "connection", return_value=None),
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(
            PREFIX + "get_settings",
            return_value=SimpleNamespace(response_collector_app_id="cli_owned"),
        ),
        patch(PREFIX + "encrypt_secret") as encrypt,
    ):
        result = feishu_connections.save(
            db,
            "space",
            app_id="cli_owned",
            verification_token=None,
            encrypt_key=None,
            enabled=True,
            expected_row_version=0,
        )
    assert result["configured"] is True
    assert result["verification_configured"] is False
    assert result["encrypt_key_configured"] is False
    encrypt.assert_not_called()
    assert db.add.call_args.args[0].encrypted_verification_token == b""


def test_unpinned_application_still_requires_callback_credentials():
    import pytest

    from flowweave.shared.errors import DomainError

    db = Mock()
    with (
        patch(PREFIX + "connection", return_value=None),
        patch(
            PREFIX + "get_settings",
            return_value=SimpleNamespace(response_collector_app_id="cli_owned"),
        ),
    ):
        with pytest.raises(DomainError):
            feishu_connections.save(
                db,
                "space",
                app_id="cli_other",
                verification_token=None,
                encrypt_key=None,
                enabled=True,
                expected_row_version=0,
            )
    db.add.assert_not_called()

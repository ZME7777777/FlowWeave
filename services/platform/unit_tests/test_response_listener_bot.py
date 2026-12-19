from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application import listener_bot
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.listener_bot."


def test_read_never_exposes_ciphertext_or_plaintext():
    db = Mock()
    db.get.return_value = SimpleNamespace(
        app_id="cli_test", encrypted_app_secret=b"private-cipher", enabled=True, row_version=2
    )
    with patch(PREFIX + "current_principal", return_value=SimpleNamespace(is_super_admin=True)):
        value = listener_bot.read(db)
    assert value["secret_configured"] is True
    assert "private" not in repr(value)
    assert "encrypted_app_secret" not in value


def test_non_admin_cannot_write_shared_listener():
    db = Mock()
    with patch(PREFIX + "current_principal", return_value=SimpleNamespace(is_super_admin=False)):
        with pytest.raises(DomainError) as error:
            listener_bot.save(
                db, app_id="cli_test", app_secret="secret", enabled=True, expected_row_version=0
            )
    assert error.value.code == "FORBIDDEN"
    db.execute.assert_not_called()


def test_changing_application_requires_new_secret():
    db = Mock()
    db.get.return_value = SimpleNamespace(app_id="cli_old", row_version=2)
    with patch(PREFIX + "current_principal", return_value=SimpleNamespace(is_super_admin=True)):
        with pytest.raises(DomainError) as error:
            listener_bot.save(
                db, app_id="cli_new", app_secret=None, enabled=True, expected_row_version=2
            )
    assert error.value.code == "RESPONSE_LISTENER_SECRET_REQUIRED"
    db.flush.assert_not_called()


def test_secret_rotation_is_encrypted_and_increments_version():
    db = Mock()
    item = SimpleNamespace(
        app_id="cli_test", encrypted_app_secret=b"old", row_version=2, enabled=True
    )
    db.get.return_value = item
    with (
        patch(PREFIX + "current_principal", return_value=SimpleNamespace(is_super_admin=True)),
        patch(PREFIX + "current_user_id", return_value="admin"),
        patch(PREFIX + "encrypt_secret", return_value=b"new-cipher") as encrypt,
    ):
        result = listener_bot.save(
            db, app_id="cli_test", app_secret="new-secret", enabled=True, expected_row_version=2
        )
    encrypt.assert_called_once_with("new-secret")
    assert item.encrypted_app_secret == b"new-cipher"
    assert result["row_version"] == 3
    assert "new-secret" not in repr(result)


def test_stale_version_cannot_rotate_listener_secret():
    db = Mock()
    db.get.return_value = SimpleNamespace(app_id="cli_test", row_version=3)
    with (
        patch(PREFIX + "current_principal", return_value=SimpleNamespace(is_super_admin=True)),
        patch(PREFIX + "encrypt_secret") as encrypt,
    ):
        with pytest.raises(DomainError) as error:
            listener_bot.save(
                db, app_id="cli_test", app_secret="new-secret", enabled=True, expected_row_version=2
            )
    assert error.value.code == "VERSION_CONFLICT"
    encrypt.assert_not_called()
    db.flush.assert_not_called()

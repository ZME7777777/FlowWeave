from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.session_locator import locate
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.session_locator."


def test_foreign_binding_is_rejected_before_workspace_read():
    db = Mock()
    db.scalar.side_effect = [None, None]
    with patch(PREFIX + "read_space"), patch(PREFIX + "current_user_id", return_value="owner"):
        with pytest.raises(DomainError) as exc:
            locate(db, "space", "foreign-binding")
    assert exc.value.code == "RESPONSE_SESSION_NOT_FOUND"
    db.get.assert_not_called()


@pytest.mark.parametrize("role", ["handler", "triage"])
def test_scoped_binding_resolves_exact_work_directory(role):
    db = Mock()
    binding = SimpleNamespace(workspace_id="workspace", work_directory_version_id="version")
    db.scalar.side_effect = (
        [SimpleNamespace(), binding] if role == "handler" else [None, SimpleNamespace(), binding]
    )
    db.get.side_effect = [
        SimpleNamespace(id="workspace", scope_key="response-spaces"),
        SimpleNamespace(work_directory_id="directory"),
        SimpleNamespace(owner_user_id="owner", workspace_id="workspace"),
    ]
    with patch(PREFIX + "read_space"), patch(PREFIX + "current_user_id", return_value="owner"):
        result = locate(db, "space", "binding")
    assert result == {
        "space_id": "space",
        "binding_id": "binding",
        "workspace_id": "workspace",
        "work_directory_id": "directory",
        "role": role,
    }


def test_wrong_owner_directory_is_rejected():
    db = Mock()
    db.scalar.side_effect = [
        SimpleNamespace(),
        SimpleNamespace(workspace_id="workspace", work_directory_version_id="version"),
    ]
    db.get.side_effect = [
        SimpleNamespace(id="workspace", scope_key="response-spaces"),
        SimpleNamespace(work_directory_id="directory"),
        SimpleNamespace(owner_user_id="other-owner", workspace_id="workspace"),
    ]
    with patch(PREFIX + "read_space"), patch(PREFIX + "current_user_id", return_value="owner"):
        with pytest.raises(DomainError) as exc:
            locate(db, "space", "binding")
    assert exc.value.code == "RESPONSE_SESSION_NOT_FOUND"

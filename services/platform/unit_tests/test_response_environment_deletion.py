"""Selected response environment cannot be deleted before Runtime rebinding."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.environments.application.service import (
    delete_environment,
    delete_environment_version,
)
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.environments.application.service."


def test_selected_version_is_protected_before_cleanup():
    db = Mock()
    db.scalar.side_effect = [SimpleNamespace(id="environment"), SimpleNamespace(id="version")]
    with patch(
        PREFIX + "get_settings",
        return_value=SimpleNamespace(response_workspace_environment_version_id="version"),
    ):
        with pytest.raises(DomainError) as failure:
            delete_environment_version(db, "environment", "version")
    assert failure.value.code == "ENVIRONMENT_VERSION_IN_USE"
    db.delete.assert_not_called()
    db.commit.assert_not_called()


def test_selected_environment_is_protected_before_cleanup():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(id="environment")
    db.scalars.return_value = iter([SimpleNamespace(id="version")])
    with patch(
        PREFIX + "get_settings",
        return_value=SimpleNamespace(response_workspace_environment_version_id="version"),
    ):
        with pytest.raises(DomainError) as failure:
            delete_environment(db, "environment")
    assert failure.value.code == "ENVIRONMENT_IN_USE"
    db.delete.assert_not_called()
    db.commit.assert_not_called()

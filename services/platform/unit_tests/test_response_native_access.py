from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.native_tools import update_native_access
from flowweave.shared.errors import DomainError


@pytest.mark.parametrize(
    "status,ready",
    [("running", False), ("paused", True), ("finished", True), ("idle", False), ("unknown", True)],
)
def test_only_idle_can_update_native_grant(status, ready):
    binding = SimpleNamespace(owner_user_id="owner", lifecycle="ACTIVE")
    runtime = Mock()
    runtime.input_readiness.return_value = SimpleNamespace(execution_status=status, ready=ready)
    with (
        patch(
            "flowweave.modules.response_spaces.application.native_tools.current_user_id",
            return_value="owner",
        ),
        patch(
            "flowweave.modules.agent_sessions.application.conversations.usage_reconciliation_handle",
            return_value="handle",
        ),
        patch("flowweave.runtime.dependencies.get_runtime", return_value=runtime),
        patch("flowweave.modules.response_spaces.application.native_tools.prepare") as prepare,
    ):
        with pytest.raises(DomainError):
            update_native_access(Mock(), "batch", binding)
    prepare.assert_not_called()
    runtime.update_conversation_secrets.assert_not_called()


def test_idle_installs_persisted_grant_without_sending_message():
    binding = SimpleNamespace(owner_user_id="owner", lifecycle="ACTIVE")
    runtime = Mock()
    runtime.input_readiness.return_value = SimpleNamespace(execution_status="idle", ready=True)
    db = Mock()
    with (
        patch(
            "flowweave.modules.response_spaces.application.native_tools.current_user_id",
            return_value="owner",
        ),
        patch(
            "flowweave.modules.agent_sessions.application.conversations.usage_reconciliation_handle",
            return_value="handle",
        ),
        patch("flowweave.runtime.dependencies.get_runtime", return_value=runtime),
        patch(
            "flowweave.modules.response_spaces.application.native_tools.prepare",
            return_value={"FLOWWEAVE_RESPONSE_ACCESS": "test-token"},
        ) as prepare,
    ):
        update_native_access(db, "batch", binding)
    prepare.assert_called_once_with(db, "batch", binding)
    runtime.update_conversation_secrets.assert_called_once_with(
        "handle", {"FLOWWEAVE_RESPONSE_ACCESS": "test-token"}
    )
    runtime.send_message.assert_not_called()

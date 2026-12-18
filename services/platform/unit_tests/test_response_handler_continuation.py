from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_continuation import dispatch_continuation
from flowweave.modules.tasks.application.service import TaskDeferred

PREFIX = "flowweave.modules.response_spaces.application.handler_continuation."


@pytest.mark.parametrize("phase", ["DELIVERED", "AMBIGUOUS", "DISPATCHING"])
def test_retry_uses_ledger_before_mutating_native_grants(phase):
    work = SimpleNamespace(
        id="work",
        state="DISPATCHING",
        space_id="space",
        issue_id="issue",
        binding_id="binding",
    )
    binding = SimpleNamespace(id="binding", workspace_id="workspace")
    db = Mock()
    db.scalar.side_effect = [work, binding]
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "issue",
            return_value=SimpleNamespace(
                status="INVESTIGATING",
                primary_binding_id="binding",
            ),
        ),
        patch(
            PREFIX + "message_submissions.status",
            return_value={
                "phase": phase,
                "event_id": "event",
            },
        ),
        patch(PREFIX + "resolve_handler_configuration") as config,
        patch(PREFIX + "update_native_access") as update,
        patch(PREFIX + "submit_continuation") as send,
    ):
        if phase == "DELIVERED":
            assert dispatch_continuation(db, "work")["already_delivered"]
            assert work.state == "RUNNING"
        else:
            with pytest.raises(TaskDeferred):
                dispatch_continuation(db, "work")
            assert work.state == "DISPATCHING"
    config.assert_not_called()
    update.assert_not_called()
    send.assert_not_called()

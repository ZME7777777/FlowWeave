from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_dispatch import dispatch_initial_work

PREFIX = "flowweave.modules.response_spaces.application.handler_dispatch."


@pytest.mark.parametrize("state", ["RUNNING", "SUCCEEDED"])
def test_task_retry_never_creates_second_handler(state):
    db = Mock()
    db.scalar.return_value = SimpleNamespace(state=state)
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "conversations.bootstrap_conversation") as bootstrap,
    ):
        assert dispatch_initial_work(db, "work")["already_dispatched"]
    bootstrap.assert_not_called()


def test_existing_primary_conversation_routes_new_work_to_continuation():
    db = Mock()
    db.scalar.side_effect = [
        SimpleNamespace(id="work", state="PENDING", space_id="space", issue_id="issue"),
        "first-work",
    ]
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "issue",
            return_value=SimpleNamespace(
                id="issue", status="INVESTIGATING", primary_binding_id="binding"
            ),
        ),
        patch(PREFIX + "conversations.bootstrap_conversation") as bootstrap,
        patch(
            "flowweave.modules.response_spaces.application.handler_continuation.dispatch_continuation",
            return_value={"accepted": True},
        ) as continuation,
    ):
        assert dispatch_initial_work(db, "work")["accepted"]
    continuation.assert_called_once_with(db, "work")
    bootstrap.assert_not_called()

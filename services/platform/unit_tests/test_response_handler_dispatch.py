from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_dispatch import dispatch_initial_work
from flowweave.shared.errors import DomainError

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


def test_existing_primary_conversation_requires_continuation():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(state="PENDING", space_id="space", issue_id="issue")
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "issue",
            return_value=SimpleNamespace(status="INVESTIGATING", primary_binding_id="binding"),
        ),
        patch(PREFIX + "conversations.bootstrap_conversation") as bootstrap,
    ):
        with pytest.raises(DomainError) as error:
            dispatch_initial_work(db, "work")
    assert error.value.code == "RESPONSE_HANDLER_CONTINUATION_REQUIRED"
    bootstrap.assert_not_called()

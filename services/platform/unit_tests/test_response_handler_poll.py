from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_poll import poll_completed_work
from flowweave.modules.tasks.application.service import TaskDeferred

PREFIX = "flowweave.modules.response_spaces.application.handler_poll."


@pytest.mark.parametrize(
    "status,ready,expected",
    [
        ("idle", True, "SUCCEEDED"),
        ("finished", True, "SUCCEEDED"),
        ("error", True, "FAILED"),
        ("running", False, None),
        ("paused", True, None),
    ],
)
def test_native_completion_controls_processing_fence(status, ready, expected):
    work = SimpleNamespace(
        id="work",
        space_id="space",
        binding_id="binding",
        state="RUNNING",
        evaluated_at=datetime.now(UTC),
    )
    grant = SimpleNamespace(revoked_at=datetime.now(UTC), binding_id="binding")
    binding = SimpleNamespace(id="binding", workspace_id="workspace")
    current = SimpleNamespace(
        binding_id="binding", state="RUNNING", evaluated_at=datetime.now(UTC), last_error_code=None
    )
    db = Mock()
    db.scalar.side_effect = [work, grant, binding, current]
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(
            PREFIX + "conversations.input_readiness",
            return_value={"execution_status": status, "ready": ready},
        ),
    ):
        if expected is None:
            with pytest.raises(TaskDeferred):
                poll_completed_work(db, "work")
            assert current.state == "RUNNING"
            db.flush.assert_not_called()
        else:
            poll_completed_work(db, "work")
            assert current.state == expected
            db.flush.assert_called_once()


def test_late_readiness_cannot_release_changed_binding():
    db = Mock()
    db.scalar.side_effect = [
        SimpleNamespace(
            id="work",
            space_id="space",
            binding_id="binding",
            state="RUNNING",
            evaluated_at=datetime.now(UTC),
        ),
        SimpleNamespace(revoked_at=datetime.now(UTC), binding_id="binding"),
        SimpleNamespace(id="binding", workspace_id="workspace"),
        SimpleNamespace(
            binding_id="other-binding", state="RUNNING", evaluated_at=datetime.now(UTC)
        ),
    ]
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(
            PREFIX + "conversations.input_readiness",
            return_value={"execution_status": "idle", "ready": True},
        ),
    ):
        poll_completed_work(db, "work")
    db.flush.assert_not_called()


def test_revoked_access_without_evaluation_cannot_close_work():
    from flowweave.shared.errors import DomainError

    db = Mock()
    db.scalar.side_effect = [
        SimpleNamespace(
            id="work",
            space_id="space",
            binding_id="binding",
            state="RUNNING",
            evaluated_at=None,
        ),
        SimpleNamespace(revoked_at=datetime.now(UTC), binding_id="binding"),
    ]
    with patch(PREFIX + "current_user_id", return_value="owner"):
        with pytest.raises(DomainError) as error:
            poll_completed_work(db, "work")
    assert error.value.code == "RESPONSE_HANDLER_COMPLETION_UNCONFIRMED"
    db.commit.assert_not_called()
    db.flush.assert_not_called()


def test_transient_native_read_failure_keeps_processing_fence():
    from flowweave.shared.errors import DomainError

    work = SimpleNamespace(
        id="work",
        space_id="space",
        binding_id="binding",
        state="RUNNING",
        evaluated_at=datetime.now(UTC),
    )
    db = Mock()
    db.scalar.side_effect = [
        work,
        SimpleNamespace(revoked_at=datetime.now(UTC), binding_id="binding"),
        SimpleNamespace(id="binding", workspace_id="workspace"),
    ]
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(
            PREFIX + "conversations.input_readiness",
            side_effect=DomainError(
                "RUNTIME_UNAVAILABLE",
                "temporarily unavailable",
                503,
            ),
        ),
    ):
        with pytest.raises(TaskDeferred):
            poll_completed_work(db, "work")
    assert work.state == "RUNNING"
    db.flush.assert_not_called()


def test_authorization_read_failure_is_not_retried_as_native_activity():
    from flowweave.shared.errors import DomainError

    db = Mock()
    db.scalar.side_effect = [
        SimpleNamespace(
            id="work",
            space_id="space",
            binding_id="binding",
            state="RUNNING",
            evaluated_at=datetime.now(UTC),
        ),
        SimpleNamespace(revoked_at=datetime.now(UTC), binding_id="binding"),
        SimpleNamespace(id="binding", workspace_id="workspace"),
    ]
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(
            PREFIX + "conversations.input_readiness",
            side_effect=DomainError(
                "ACCESS_DENIED",
                "denied",
                403,
            ),
        ),
    ):
        with pytest.raises(DomainError) as error:
            poll_completed_work(db, "work")
    assert error.value.code == "ACCESS_DENIED"
    db.flush.assert_not_called()

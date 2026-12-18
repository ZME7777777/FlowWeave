from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.triage_poll import poll_completed_batch
from flowweave.modules.tasks.application.service import TaskDeferred


def setup_db():
    db = Mock()
    db.scalar.side_effect = [
        SimpleNamespace(
            id="batch",
            space_id="space",
            triage_session_id="segment",
            state="SUCCEEDED",
            fencing_generation=3,
        ),
        SimpleNamespace(id="segment", binding_id="binding", state="ACTIVE"),
        SimpleNamespace(id="binding", workspace_id="workspace"),
    ]
    return db


def test_running_native_defers_and_preserves_identity():
    db = setup_db()
    prefix = "flowweave.modules.response_spaces.application.triage_poll."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(
            prefix + "conversations.input_readiness", return_value={"execution_status": "running"}
        ) as read,
        patch(prefix + "reconcile_completed_batch", return_value="WAIT") as reconcile,
    ):
        with pytest.raises(TaskDeferred):
            poll_completed_batch(db, "batch")
    read.assert_called_once_with(db, "workspace", "binding")
    assert reconcile.call_args.kwargs["fencing_generation"] == 3
    assert reconcile.call_args.kwargs["batch_id"] == "batch"
    db.commit.assert_called_once()
    db.expire_all.assert_called_once()


def test_incomplete_batch_does_not_poll_native():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(state="RUNNING")
    prefix = "flowweave.modules.response_spaces.application.triage_poll."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(prefix + "conversations.input_readiness") as read,
    ):
        poll_completed_batch(db, "batch")
    read.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_readiness_outage_keeps_fence_and_defers(status):
    from flowweave.shared.errors import DomainError

    db = setup_db()
    prefix = "flowweave.modules.response_spaces.application.triage_poll."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(
            prefix + "conversations.input_readiness",
            side_effect=DomainError("RUNTIME_UNAVAILABLE", "unavailable", status),
        ),
        patch(prefix + "reconcile_completed_batch") as reconcile,
    ):
        with pytest.raises(TaskDeferred) as waiting:
            poll_completed_batch(db, "batch")
    assert waiting.value.delay_seconds == 15
    reconcile.assert_not_called()


def test_authorization_error_is_not_hidden_as_observation_outage():
    from flowweave.shared.errors import DomainError

    db = setup_db()
    prefix = "flowweave.modules.response_spaces.application.triage_poll."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(
            prefix + "conversations.input_readiness",
            side_effect=DomainError("ACCESS_DENIED", "denied", 403),
        ),
        patch(prefix + "reconcile_completed_batch") as reconcile,
    ):
        with pytest.raises(DomainError):
            poll_completed_batch(db, "batch")
    reconcile.assert_not_called()

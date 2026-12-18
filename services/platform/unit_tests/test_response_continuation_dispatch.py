from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.continuation_dispatch import (
    dispatch_continuation,
)
from flowweave.modules.tasks.application.service import TaskDeferred
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.continuation_dispatch."


def records():
    return [
        SimpleNamespace(
            state="PENDING", space_id="space", triage_session_id="segment", configuration_version=1
        ),
        SimpleNamespace(binding_id="binding", state="WAITING", config_version=1),
        SimpleNamespace(
            id="binding",
            workspace_id="workspace",
            model_provider_id="provider",
            model_name="model",
            reasoning_effort=None,
        ),
    ]


@pytest.mark.parametrize("phase", ["PREPARING", "DISPATCHING", "AMBIGUOUS"])
def test_unknown_submission_does_not_rotate_or_send(phase):
    db = Mock()
    db.scalar.side_effect = records()
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "resolve_batch_configuration",
            return_value={"model_provider_id": "provider", "model_name": "model"},
        ),
        patch(PREFIX + "message_submissions.status", return_value={"phase": phase}),
        patch(PREFIX + "update_native_access") as update,
        patch(PREFIX + "submit_continuation") as send,
    ):
        with pytest.raises(TaskDeferred):
            dispatch_continuation(db, "batch", Mock())
    update.assert_not_called()
    send.assert_not_called()
    db.commit.assert_not_called()


def test_changed_configuration_cannot_silently_reuse_session():
    db = Mock()
    rows = records()
    rows[0].configuration_version = 2
    db.scalar.side_effect = rows
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "resolve_batch_configuration",
            return_value={"model_provider_id": "provider", "model_name": "model"},
        ),
        patch(PREFIX + "update_native_access") as update,
        patch(PREFIX + "submit_continuation") as send,
    ):
        with pytest.raises(DomainError) as failure:
            dispatch_continuation(db, "batch", Mock())
    assert failure.value.code == "RESPONSE_TRIAGE_CONFIGURATION_CHANGED"
    update.assert_not_called()
    send.assert_not_called()


def test_changed_reasoning_never_updates_or_sends():
    db = Mock()
    db.scalar.side_effect = records()
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "resolve_batch_configuration",
            return_value={
                "model_provider_id": "provider",
                "model_name": "model",
                "reasoning_effort": "high",
            },
        ),
        patch(PREFIX + "update_native_access") as update,
        patch(PREFIX + "submit_continuation") as send,
    ):
        with pytest.raises(DomainError) as failure:
            dispatch_continuation(db, "batch", Mock())
    assert failure.value.code == "RESPONSE_TRIAGE_REASONING_CHANGED"
    update.assert_not_called()
    send.assert_not_called()
    db.commit.assert_not_called()


def test_committed_event_is_adopted_before_configuration_revalidation():
    db = Mock()
    rows = records()
    rows[0].state = "DISPATCHING"
    db.scalar.side_effect = rows
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "message_submissions.status",
            return_value={"phase": "DELIVERED", "event_id": "native-event"},
        ),
        patch(PREFIX + "resolve_batch_configuration") as validate,
        patch(PREFIX + "update_native_access") as update,
        patch(PREFIX + "submit_continuation") as send,
    ):
        result = dispatch_continuation(db, "batch", Mock())
    assert result["cursor"] == "native-event"
    assert rows[0].state == "RUNNING"
    validate.assert_not_called()
    update.assert_not_called()
    send.assert_not_called()
    db.flush.assert_called_once()


@pytest.mark.parametrize("finished_state", ["DISPATCHING", "SUCCEEDED"])
def test_authorization_send_and_post_send_state_are_connected(finished_state):
    db = Mock()
    rows = records()
    rows[0].fencing_generation = 0
    final = SimpleNamespace(state=finished_state)
    db.scalar.side_effect = [*rows, final]
    sessions = Mock()
    order = []
    missing = DomainError("AGENT_MESSAGE_SUBMISSION_NOT_FOUND", "missing", 404)

    def authorize(session, batch_id, binding):
        assert rows[0].state == "DISPATCHING"
        assert rows[1].state == "ACTIVE"
        assert rows[0].fencing_generation == 1
        session.commit.assert_called_once()
        order.append("authorization")

    def send(factory, **kwargs):
        assert factory is sessions
        assert kwargs["binding_id"] == "binding"
        assert kwargs["workspace_id"] == "workspace"
        assert kwargs["batch_id"] == "batch"
        assert order == ["authorization"]
        order.append("submission")
        return {"accepted": True, "cursor": "native-event"}

    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "resolve_batch_configuration",
            return_value={"model_provider_id": "provider", "model_name": "model"},
        ),
        patch(PREFIX + "message_submissions.status", side_effect=missing),
        patch(PREFIX + "update_native_access", side_effect=authorize),
        patch(PREFIX + "submit_continuation", side_effect=send),
    ):
        result = dispatch_continuation(db, "batch", sessions)
    assert result["cursor"] == "native-event"
    assert order == ["authorization", "submission"]
    assert final.state == ("RUNNING" if finished_state == "DISPATCHING" else "SUCCEEDED")
    db.expire_all.assert_called_once()

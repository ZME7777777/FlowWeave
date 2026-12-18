"""Initial native dispatch must reject invalid state before external work."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.triage_dispatch import dispatch_initial_batch
from flowweave.shared.errors import DomainError


@pytest.mark.parametrize(
    "status,state,segment,expected",
    [
        ("PAUSED", "PENDING", None, "RESPONSE_SPACE_PAUSED"),
        ("ACTIVE", "PENDING", None, "RESPONSE_TRIAGE_SEGMENT_INVALID"),
        (
            "ACTIVE",
            "PENDING",
            SimpleNamespace(state="SEALED", binding_id=None),
            "RESPONSE_TRIAGE_SEGMENT_INVALID",
        ),
        (
            "ACTIVE",
            "PENDING",
            SimpleNamespace(state="WAITING", binding_id="existing"),
            "RESPONSE_TRIAGE_CONTINUATION_REQUIRED",
        ),
    ],
)
def test_invalid_state_never_bootstraps(status, state, segment, expected):
    db = Mock()
    batch = SimpleNamespace(space_id="space", state=state, triage_session_id="segment")
    db.scalar.side_effect = [batch, segment]
    prefix = "flowweave.modules.response_spaces.application.triage_dispatch."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(prefix + "read_space", return_value=SimpleNamespace(status=status)),
        patch(prefix + "ensure_directory") as directory,
        patch(prefix + "conversations.bootstrap_conversation") as bootstrap,
    ):
        with pytest.raises(DomainError) as failure:
            dispatch_initial_batch(db, "batch")
    assert failure.value.code == expected
    directory.assert_not_called()
    bootstrap.assert_not_called()
    db.commit.assert_not_called()


def test_missing_batch_does_not_access_runtime():
    db = Mock()
    db.scalar.return_value = None
    prefix = "flowweave.modules.response_spaces.application.triage_dispatch."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(prefix + "conversations.bootstrap_conversation") as bootstrap,
    ):
        with pytest.raises(DomainError) as failure:
            dispatch_initial_batch(db, "missing")
    assert failure.value.code == "RESPONSE_BATCH_NOT_FOUND"
    bootstrap.assert_not_called()


@pytest.mark.parametrize("state", ["RUNNING", "SUCCEEDED"])
def test_task_redelivery_after_commit_does_not_bootstrap_again(state):
    db = Mock()
    db.scalar.return_value = SimpleNamespace(id="batch", state=state)
    prefix = "flowweave.modules.response_spaces.application.triage_dispatch."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(prefix + "read_space") as read_space,
        patch(prefix + "conversations.bootstrap_conversation") as bootstrap,
    ):
        result = dispatch_initial_batch(db, "batch")
    assert result == {"accepted": True, "batch_id": "batch", "already_dispatched": True}
    read_space.assert_not_called()
    bootstrap.assert_not_called()
    db.commit.assert_not_called()

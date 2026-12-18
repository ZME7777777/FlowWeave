from contextlib import nullcontext
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.continuation_submission import (
    submit_continuation,
)
from flowweave.modules.tasks.application.service import TaskDeferred
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.continuation_submission."


def submit(db):
    return submit_continuation(
        lambda: nullcontext(db),
        workspace_id="workspace",
        binding_id="binding",
        batch_id="batch",
        content="batch task",
    )


def test_delivered_submission_is_adopted_without_send():
    db = Mock()
    with (
        patch(
            PREFIX + "message_submissions.status",
            return_value={"phase": "DELIVERED", "event_id": "native-event"},
        ),
        patch(PREFIX + "conversations.message") as send,
        patch(PREFIX + "message_submissions.begin") as begin,
    ):
        result = submit(db)
    assert result["cursor"] == "native-event"
    assert result["already_delivered"]
    send.assert_not_called()
    begin.assert_not_called()


@pytest.mark.parametrize("phase", ["PREPARING", "DISPATCHING", "AMBIGUOUS"])
def test_unknown_append_never_sends_again(phase):
    with (
        patch(PREFIX + "message_submissions.status", return_value={"phase": phase}),
        patch(PREFIX + "conversations.message") as send,
    ):
        with pytest.raises(TaskDeferred):
            submit(Mock())
    send.assert_not_called()


def test_new_submission_uses_original_identity_and_shared_fence():
    db = Mock()
    missing = DomainError("AGENT_MESSAGE_SUBMISSION_NOT_FOUND", "missing", 404)
    with (
        patch(PREFIX + "message_submissions.status", side_effect=missing),
        patch(PREFIX + "message_submissions.begin") as begin,
        patch(PREFIX + "message_submissions.DispatchFence") as fence,
        patch(
            PREFIX + "conversations.message", return_value={"accepted": True, "cursor": "event"}
        ) as send,
    ):
        result = submit(db)
    begin.assert_called_once_with(db, "binding", "response-triage-continuation:batch")
    assert fence.call_args.args[1:] == ("binding", "response-triage-continuation:batch")
    send.assert_called_once_with(db, "workspace", "binding", "batch task")
    assert result["cursor"] == "event"


def test_pre_dispatch_exception_only_discards_safe_preparation():
    db = Mock()
    with (
        patch(PREFIX + "message_submissions.status", return_value={"phase": "FAILED"}),
        patch(PREFIX + "message_submissions.begin"),
        patch(PREFIX + "message_submissions.DispatchFence"),
        patch(PREFIX + "conversations.message", side_effect=RuntimeError("failure")),
        patch(PREFIX + "message_submissions.discard_preparation") as discard,
    ):
        with pytest.raises(RuntimeError):
            submit(db)
    discard.assert_called_once_with(db, "binding", "response-triage-continuation:batch")


def test_cleanup_failure_preserves_original_ambiguous_outcome():
    db = Mock()
    original = DomainError("AGENT_MESSAGE_DELIVERY_AMBIGUOUS", "unknown outcome", 504)
    with (
        patch(PREFIX + "message_submissions.status", return_value={"phase": "FAILED"}),
        patch(PREFIX + "message_submissions.begin"),
        patch(PREFIX + "message_submissions.DispatchFence"),
        patch(PREFIX + "conversations.message", side_effect=original),
        patch(
            PREFIX + "message_submissions.discard_preparation",
            side_effect=RuntimeError("database unavailable"),
        ),
    ):
        with pytest.raises(DomainError) as failure:
            submit(db)
    assert failure.value is original


def test_handler_submission_has_independent_durable_identity():
    db = Mock()
    with (
        patch(
            PREFIX + "message_submissions.status",
            return_value={
                "phase": "DELIVERED",
                "event_id": "handler-event",
            },
        ) as status,
        patch(PREFIX + "conversations.message") as send,
    ):
        result = submit_continuation(
            lambda: nullcontext(db),
            workspace_id="workspace",
            binding_id="binding",
            batch_id="work",
            content="task id",
            submission_namespace="response-handler-continuation",
        )
    status.assert_called_once_with(db, "binding", "response-handler-continuation:work")
    assert result["cursor"] == "handler-event"
    send.assert_not_called()

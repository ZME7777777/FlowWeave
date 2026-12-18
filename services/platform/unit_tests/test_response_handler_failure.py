from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_failure import record_dispatch_failure

PREFIX = "flowweave.modules.response_spaces.application.handler_failure."


@pytest.mark.parametrize("before,after", [("PENDING", "FAILED"), ("DISPATCHING", "UNKNOWN")])
def test_exhausted_dispatch_preserves_delivery_uncertainty(before, after):
    work = SimpleNamespace(state=before, binding_id="original-binding", last_error_code=None)
    db = Mock()
    db.scalar.side_effect = [work, None]
    with patch(PREFIX + "current_user_id", return_value="owner"):
        record_dispatch_failure(db, "work", "response-handler:work")
    assert work.state == after
    assert work.binding_id == "original-binding"
    assert work.last_error_code is not None
    db.flush.assert_called_once()


@pytest.mark.parametrize("state", ["RUNNING", "SUCCEEDED", "FAILED", "UNKNOWN"])
def test_late_failure_does_not_overwrite_current_outcome(state):
    work = SimpleNamespace(state=state)
    db = Mock()
    db.scalar.return_value = work
    with patch(PREFIX + "current_user_id", return_value="owner"):
        record_dispatch_failure(db, "work", "response-handler:work")
    assert work.state == state
    db.flush.assert_not_called()


def test_other_dispatch_identity_cannot_mutate_work():
    db = Mock()
    record_dispatch_failure(db, "work", "response-handler:other-work")
    db.scalar.assert_not_called()


@pytest.mark.parametrize(
    "event_id,expected", [("native-event", "RUNNING"), (None, "UNKNOWN"), ("", "UNKNOWN")]
)
def test_delivered_continuation_is_adopted_only_with_formal_event_id(event_id, expected):
    work = SimpleNamespace(state="DISPATCHING", binding_id="binding", last_error_code="previous")
    db = Mock()
    db.scalar.side_effect = [work, SimpleNamespace(phase="DELIVERED", event_id=event_id)]
    with patch(PREFIX + "current_user_id", return_value="owner"):
        record_dispatch_failure(db, "work", "response-handler:work")
    assert work.state == expected
    assert work.binding_id == "binding"
    if expected == "RUNNING":
        assert work.last_error_code is None

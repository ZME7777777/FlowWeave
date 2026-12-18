from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_completion import complete_work
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.handler_completion."


def test_newer_evidence_remains_pending_and_native_fence_stays_active():
    db = Mock()
    grant = SimpleNamespace(
        owner_user_id="owner",
        space_id="space",
        work_id="work",
        binding_id="binding",
        revoked_at=None,
    )
    work = SimpleNamespace(
        id="work",
        issue_id="issue",
        state="RUNNING",
        target_evidence_version=3,
        delivered_evidence_version=3,
        target_attention_version=2,
    )
    issue = SimpleNamespace(
        primary_binding_id="binding",
        attention_version=4,
        reviewed_attention_version=0,
        row_version=1,
    )
    db.scalar.side_effect = [work, issue]
    with (
        patch(PREFIX + "handler_authorization.authenticate", return_value=grant),
        patch(PREFIX + "enqueue"),
    ):
        result = complete_work(db, "token")
    assert issue.reviewed_attention_version == 2
    assert result["has_pending_updates"] is True
    assert work.state == "RUNNING"
    assert grant.revoked_at is not None
    assert result["awaiting_native_completion"] is True


@pytest.mark.parametrize("delivered,upper", [(1, 3), (0, None)])
def test_undelivered_evidence_cannot_be_acknowledged(delivered, upper):
    db = Mock()
    grant = SimpleNamespace(owner_user_id="owner", space_id="space", work_id="work")
    work = SimpleNamespace(
        state="RUNNING", target_evidence_version=upper, delivered_evidence_version=delivered
    )
    db.scalar.return_value = work
    with (
        patch(PREFIX + "handler_authorization.authenticate", return_value=grant),
        patch(PREFIX + "enqueue"),
    ):
        with pytest.raises(DomainError) as error:
            complete_work(db, "token")
    assert error.value.code == "RESPONSE_WORK_EVIDENCE_INCOMPLETE"
    db.flush.assert_not_called()

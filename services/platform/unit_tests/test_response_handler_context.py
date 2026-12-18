from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_context import read_context
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.handler_context."


def grant():
    return SimpleNamespace(owner_user_id="owner", space_id="space", work_id="work")


def test_assignment_uses_server_authorized_issue():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(
        id="work",
        issue_id="authorized-issue",
        delivered_evidence_version=0,
        target_evidence_version=4,
    )
    with (
        patch(PREFIX + "handler_authorization.authenticate", return_value=grant()),
        patch(PREFIX + "issue_work.read_work", return_value={"id": "work"}) as read,
    ):
        assert read_context(db, "token", resource="assignment") == {"id": "work"}
    read.assert_called_once_with(db, "space", "authorized-issue", "work")


def test_unrelated_original_event_is_rejected():
    db = Mock()
    db.scalar.side_effect = [SimpleNamespace(id="work", issue_id="authorized-issue"), None]
    with (
        patch(PREFIX + "handler_authorization.authenticate", return_value=grant()),
        patch(PREFIX + "issues.original_event") as original,
    ):
        with pytest.raises(DomainError) as error:
            read_context(db, "token", resource="original_event", event_id="unrelated-event")
    assert error.value.code == "RESPONSE_HANDLER_EVENT_DENIED"
    original.assert_not_called()


def test_evidence_uses_frozen_work_boundary():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(
        id="work",
        issue_id="authorized-issue",
        delivered_evidence_version=0,
        target_evidence_version=4,
    )
    with (
        patch(PREFIX + "handler_authorization.authenticate", return_value=grant()),
        patch(PREFIX + "issue_work.work_evidence", return_value={"items": []}) as read,
    ):
        read_context(db, "token", resource="evidence", after_version=2, limit=10)
    read.assert_called_once_with(db, "space", "authorized-issue", "work", after_version=2, limit=10)


def test_skipped_page_never_advances_delivery_watermark():
    db = Mock()
    work = SimpleNamespace(
        id="work", issue_id="issue", delivered_evidence_version=0, target_evidence_version=4
    )
    db.scalar.return_value = work
    with (
        patch(PREFIX + "handler_authorization.authenticate", return_value=grant()),
        patch(
            PREFIX + "issue_work.work_evidence",
            return_value={"items": [{"version": 3}, {"version": 4}]},
        ),
    ):
        result = read_context(db, "token", resource="evidence", after_version=2)
    assert result["delivered_through_version"] == 0


def test_contiguous_page_advances_delivery_watermark():
    db = Mock()
    work = SimpleNamespace(
        id="work", issue_id="issue", delivered_evidence_version=2, target_evidence_version=4
    )
    db.scalar.return_value = work
    with (
        patch(PREFIX + "handler_authorization.authenticate", return_value=grant()),
        patch(
            PREFIX + "issue_work.work_evidence",
            return_value={"items": [{"version": 3}, {"version": 4}]},
        ),
    ):
        result = read_context(db, "token", resource="evidence", after_version=2)
    assert result["delivered_through_version"] == 4
    db.flush.assert_called_once()

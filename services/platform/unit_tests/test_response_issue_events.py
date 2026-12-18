"""Query-scope regressions for issue-associated source events."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.issues import linked_events


def test_linked_events_preserve_scope_and_paginate():
    timestamp = datetime(2026, 12, 19, tzinfo=UTC)

    def event(identifier):
        return SimpleNamespace(
            id=identifier,
            trigger_id="trigger-a",
            source_message_id="om_" + identifier,
            normalized_content="original " + identifier,
            occurred_at=timestamp,
            received_at=timestamp,
            triage_state="DECIDED",
            triage_decision_json={"issue_id": "issue-a"},
        )

    db = Mock()
    db.scalar.return_value = 126
    db.scalars.return_value.all.return_value = [event("event-a"), event("event-b")]
    with (
        patch("flowweave.modules.response_spaces.application.issues.issue") as authorize,
        patch(
            "flowweave.modules.response_spaces.application.issues.current_user_id",
            return_value="owner-a",
        ),
    ):
        result = linked_events(db, "space-a", "issue-a", offset=0, limit=1)
    authorize.assert_called_once_with(db, "space-a", "issue-a")
    assert len(result["items"]) == 1
    assert result["items"][0]["id"] == "event-a"
    assert result["items"][0]["content"] == "original event-a"
    assert result["next_offset"] == 1
    assert result["total"] == 126
    statement = db.scalars.call_args.args[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    assert {"owner-a", "space-a", "issue-a"} <= set(compiled.params.values())
    sql = str(compiled)
    assert "response_issue_events.is_current IS true" in sql
    assert "response_issue_events.owner_user_id = response_events.owner_user_id" in sql
    assert "response_issue_events.space_id = response_events.space_id" in sql
    assert "ORDER BY response_events.received_at DESC, response_events.id DESC" in sql
    assert "DISTINCT" in sql


def test_last_page_has_no_continuation():
    db = Mock()
    db.scalar.return_value = 0
    db.scalars.return_value.all.return_value = []
    with (
        patch("flowweave.modules.response_spaces.application.issues.issue"),
        patch(
            "flowweave.modules.response_spaces.application.issues.current_user_id",
            return_value="owner-a",
        ),
    ):
        result = linked_events(db, "space-a", "issue-a", offset=50, limit=50)
    assert result == {"items": [], "next_offset": None, "total": 0}

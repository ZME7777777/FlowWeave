"""Repeated observations retain evidence without manufacturing attention changes."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.triage_decisions import decide

PREFIX = "flowweave.modules.response_spaces.application.triage_decisions."


@pytest.mark.parametrize("requires_attention", [True, False])
def test_link_decision_preserves_attention_classification(requires_attention):
    db = Mock()
    batch = SimpleNamespace(id="batch")
    member = SimpleNamespace(decision_state="PENDING")
    event = SimpleNamespace(triage_decision_json=None)
    db.scalar.side_effect = [batch, member, event]
    grant = SimpleNamespace(
        owner_user_id="owner", space_id="space", batch_id="batch", binding_id="binding"
    )
    with (
        patch(PREFIX + "tool_authorization.authenticate", return_value=grant),
        patch(PREFIX + "issues.issue", return_value=SimpleNamespace(row_version=3)),
        patch(PREFIX + "issues.append_evidence") as append,
    ):
        result = decide(
            db,
            "token",
            event_id="event",
            action="LINK_ISSUE",
            reason="Repeated observation",
            issue_id="issue",
            requires_attention=requires_attention,
        )
    assert append.call_args.kwargs["requires_attention"] is requires_attention
    assert result["decision"]["requires_attention"] is requires_attention
    assert member.decision_state == "DECIDED"
    assert event.triage_state == "DECIDED"


def test_new_issue_always_requires_initial_processing():
    db = Mock()
    db.scalar.side_effect = [
        SimpleNamespace(id="batch"),
        SimpleNamespace(decision_state="PENDING"),
        SimpleNamespace(triage_decision_json=None),
    ]
    grant = SimpleNamespace(
        owner_user_id="owner", space_id="space", batch_id="batch", binding_id="binding"
    )
    with (
        patch(PREFIX + "tool_authorization.authenticate", return_value=grant),
        patch(PREFIX + "issues.create_issue", return_value={"id": "issue"}),
        patch(PREFIX + "issues.issue", return_value=SimpleNamespace(row_version=1)),
        patch(PREFIX + "issues.append_evidence") as append,
    ):
        result = decide(
            db,
            "token",
            event_id="event",
            action="CREATE_ISSUE",
            reason="New problem",
            title="Problem",
            requires_attention=False,
        )
    assert append.call_args.kwargs["requires_attention"] is True
    assert result["decision"]["requires_attention"] is True

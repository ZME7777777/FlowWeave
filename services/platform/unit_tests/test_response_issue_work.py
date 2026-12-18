from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.issue_work import prepare_issue_work

PREFIX = "flowweave.modules.response_spaces.application.issue_work."


@pytest.mark.parametrize("existing", [None, SimpleNamespace(id="active-work")])
def test_new_evidence_does_not_duplicate_active_work(existing):
    db = Mock()
    db.scalar.side_effect = [existing, None]
    item = SimpleNamespace(
        status="INVESTIGATING",
        attention_version=4,
        evidence_version=7,
        reviewed_attention_version=1,
        primary_binding_id="binding",
    )
    with (
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(PREFIX + "issue", return_value=item),
        patch(PREFIX + "current_user_id", return_value="owner"),
    ):
        identifier = prepare_issue_work(db, "space", "issue")
    if existing:
        assert identifier == "active-work"
        db.add.assert_not_called()
    else:
        work = db.add.call_args.args[0]
        assert identifier == work.id
        assert work.target_attention_version == 4
        assert work.target_evidence_version == 7
        assert work.binding_id == "binding"
        assert work.space_id == "space"


def test_reviewed_issue_has_no_new_work():
    db = Mock()
    with (
        patch(PREFIX + "read_space", return_value=SimpleNamespace(status="ACTIVE")),
        patch(
            PREFIX + "issue",
            return_value=SimpleNamespace(
                status="OPEN", attention_version=2, reviewed_attention_version=2
            ),
        ),
    ):
        assert prepare_issue_work(db, "space", "issue") is None
    db.scalar.assert_not_called()
    db.add.assert_not_called()

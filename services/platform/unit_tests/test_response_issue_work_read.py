from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.issue_work import read_work
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.issue_work."


def test_assignment_exposes_frozen_target_and_pending_changes():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(
        id="work",
        space_id="space",
        issue_id="issue",
        state="RUNNING",
        binding_id="binding",
        target_attention_version=2,
        last_error_code=None,
        created_at=None,
        updated_at=None,
    )
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(
            PREFIX + "issue",
            return_value=SimpleNamespace(attention_version=4, reviewed_attention_version=1),
        ) as authorize,
    ):
        result = read_work(db, "space", "issue", "work")
    authorize.assert_called_once_with(db, "space", "issue")
    assert result["target_attention_version"] == 2
    assert result["latest_attention_version"] == 4
    assert result["has_newer_evidence"] is True
    compiled = db.scalar.call_args.args[0].compile(dialect=postgresql.dialect())
    assert {"owner", "space", "issue", "work"} <= set(compiled.params.values())


def test_unrelated_assignment_is_not_found():
    db = Mock()
    db.scalar.return_value = None
    with patch(PREFIX + "current_user_id", return_value="owner"), patch(PREFIX + "issue"):
        with pytest.raises(DomainError) as error:
            read_work(db, "space", "issue", "other-work")
    assert error.value.code == "RESPONSE_ISSUE_WORK_NOT_FOUND"

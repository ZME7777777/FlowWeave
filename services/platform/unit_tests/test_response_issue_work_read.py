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


def test_history_is_scoped_and_paginated():
    from flowweave.modules.response_spaces.application.issue_work import list_work

    db = Mock()

    def row(identifier):
        return SimpleNamespace(
            id=identifier,
            state="PENDING",
            binding_id=None,
            target_attention_version=2,
            last_error_code=None,
            created_at=None,
            updated_at=None,
        )

    db.scalars.return_value.all.return_value = [row("a"), row("b")]
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "issue", return_value=SimpleNamespace(attention_version=3)) as authorize,
    ):
        result = list_work(db, "space", "issue", offset=0, limit=1)
    authorize.assert_called_once_with(db, "space", "issue")
    assert len(result["items"]) == 1
    assert result["items"][0]["has_newer_evidence"]
    assert result["next_offset"] == 1
    compiled = db.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert {"owner", "space", "issue"} <= set(compiled.params.values())


@pytest.mark.parametrize("offset,limit", [(-1, 50), (0, 0), (0, 101), (True, 1), (0, True)])
def test_invalid_history_bounds_rejected_before_database_access(offset, limit):
    from flowweave.modules.response_spaces.application.issue_work import list_work

    db = Mock()
    with patch(PREFIX + "issue") as authorize:
        with pytest.raises(DomainError) as failure:
            list_work(db, "space", "issue", offset=offset, limit=limit)
    assert failure.value.code == "RESPONSE_WORK_PAGE_INVALID"
    authorize.assert_not_called()
    db.scalars.assert_not_called()

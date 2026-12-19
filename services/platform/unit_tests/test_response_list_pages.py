from unittest.mock import Mock, patch

import pytest
from sqlalchemy.dialects import postgresql

from talos.modules.response_spaces.application.list_pages import list_page
from talos.shared.errors import DomainError


@pytest.mark.parametrize(
    "resource", ["spaces", "triggers", "issues", "events", "triage", "evidence", "linked-events"]
)
def test_search_is_scoped_and_bounded_before_fetch(resource):
    db = Mock()
    db.scalar.return_value = 42
    db.scalars.return_value.all.return_value = []
    db.execute.return_value.all.return_value = []
    with (
        patch(
            "talos.modules.response_spaces.application.list_pages.current_user_id",
            return_value="owner",
        ),
        patch("talos.modules.response_spaces.application.list_pages.read_space"),
        patch("talos.modules.response_spaces.application.issues.issue"),
    ):
        result = list_page(
            db, resource, space_id="space", issue_id="issue", query="50%_test", offset=20, limit=20
        )
    query = db.scalars.call_args.args[0]
    sql = str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "owner_user_id = 'owner'" in sql
    assert "LIMIT 20 OFFSET 20" in sql
    assert "ILIKE" in sql
    if resource != "spaces":
        assert "space_id = 'space'" in sql
    assert result["total"] == 42
    assert result["next_offset"] == 40


def test_invalid_page_rejected_before_database_access():
    db = Mock()
    with pytest.raises(DomainError):
        list_page(db, "issues", offset=-1)
    db.scalar.assert_not_called()

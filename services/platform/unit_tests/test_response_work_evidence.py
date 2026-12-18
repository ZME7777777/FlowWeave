from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.issue_work import work_evidence
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.issue_work."


def test_evidence_is_bounded_by_assignment_and_scope():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(id="work", target_evidence_version=4)
    db.scalars.return_value.all.return_value = []
    with (
        patch(PREFIX + "current_user_id", return_value="owner"),
        patch(PREFIX + "issue", return_value=SimpleNamespace(evidence_version=6)),
    ):
        result = work_evidence(db, "space", "issue", "work", after_version=1, limit=20)
    assert result["through_version"] == 4
    assert result["latest_evidence_version"] == 6
    assert result["has_newer_evidence"] is True
    compiled = db.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert {"owner", "space", "issue", 1, 4} <= set(compiled.params.values())
    assert "response_issue_evidence.version <=" in str(compiled)
    assert result["next_after_version"] is None


def test_historical_unknown_boundary_cannot_read_current_history():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(target_evidence_version=None)
    with patch(PREFIX + "current_user_id", return_value="owner"), patch(PREFIX + "issue"):
        with pytest.raises(DomainError) as error:
            work_evidence(db, "space", "issue", "work", after_version=0, limit=20)
    assert error.value.code == "RESPONSE_WORK_EVIDENCE_UNKNOWN"
    db.scalars.assert_not_called()

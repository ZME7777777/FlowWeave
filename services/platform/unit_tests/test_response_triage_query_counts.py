from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.application.triage_queries import sessions

PREFIX = "flowweave.modules.response_spaces.application.triage_queries."


def test_session_projection_uses_bounded_aggregate_for_counts():
    row = SimpleNamespace(
        id="triage-session",
        business_date=date(2026, 12, 19),
        segment_no=2,
        binding_id="native-binding",
        state="WAITING",
        config_version=3,
        started_at=None,
        sealed_at=None,
    )
    db = Mock()
    db.scalars.return_value = SimpleNamespace(all=lambda: [row])
    db.execute.return_value.all.return_value = [("triage-session", 2, 3, 2)]
    with patch(PREFIX + "read_space"), patch(PREFIX + "current_user_id", return_value="owner"):
        result = sessions(db, "space", 0, 50)
    assert result["items"] == [
        {
            "id": "triage-session",
            "business_date": date(2026, 12, 19),
            "segment_no": 2,
            "binding_id": "native-binding",
            "state": "WAITING",
            "config_version": 3,
            "started_at": None,
            "sealed_at": None,
            "batch_count": 2,
            "event_count": 3,
            "issue_count": 2,
        }
    ]
    db.execute.assert_called_once()

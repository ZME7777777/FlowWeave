from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.scan import recover_completed_batch_polls
from flowweave.modules.users.application.security import current_user_id


def test_recovery_enqueues_original_owner_and_identity():
    db = Mock()
    db.scalars.return_value.all.return_value = [
        SimpleNamespace(id="batch-a", owner_user_id="owner-a")
    ]
    calls = []

    def capture(session, **kwargs):
        calls.append((current_user_id(), kwargs))

    with patch("flowweave.modules.response_spaces.application.scan.enqueue", capture):
        assert recover_completed_batch_polls(db, limit=10) == 1
    assert calls[0][0] == "owner-a"
    assert calls[0][1]["idempotency_key"] == "response-triage-poll:batch-a"
    assert calls[0][1]["task_type"] == "POLL_RESPONSE_TRIAGE"
    query = db.scalars.call_args.args[0]
    sql = str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "NOT (EXISTS" in sql or "NOT EXISTS" in sql
    assert "background_tasks.owner_user_id = response_triage_batches.owner_user_id" in sql
    assert "FOR UPDATE OF response_triage_batches SKIP LOCKED" in sql
    assert "response_triage_sessions.state = 'ACTIVE'" in sql
    assert "response_triage_batches.state = 'SUCCEEDED'" in sql
    assert "response_events" not in sql


def test_empty_recovery_does_not_create_tasks():
    db = Mock()
    db.scalars.return_value.all.return_value = []
    with patch("flowweave.modules.response_spaces.application.scan.enqueue") as enqueue:
        assert recover_completed_batch_polls(db) == 0
    enqueue.assert_not_called()

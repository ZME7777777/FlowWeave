from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.scan import recover_missing_dispatches
from flowweave.modules.users.application.security import current_user_id


def test_missing_intent_restores_original_owner_and_key():
    db = Mock()
    db.scalars.return_value.all.return_value = [SimpleNamespace(id="batch", owner_user_id="owner")]
    calls = []

    def capture(session, **kwargs):
        calls.append((current_user_id(), kwargs))

    with patch("flowweave.modules.response_spaces.application.scan.enqueue", capture):
        assert recover_missing_dispatches(db) == 1
    assert calls[0][0] == "owner"
    assert calls[0][1]["idempotency_key"] == "response-triage:batch"
    statement = db.scalars.call_args.args[0]
    sql = str(
        statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    assert "SKIP LOCKED" in sql
    assert "background_tasks.owner_user_id = response_triage_batches.owner_user_id" in sql
    assert "response_spaces.status = 'ACTIVE'" in sql
    assert "'PENDING', 'DISPATCHING'" in sql
    assert "background_tasks.state" not in sql


def test_existing_intents_are_not_reset():
    db = Mock()
    db.scalars.return_value.all.return_value = []
    with patch("flowweave.modules.response_spaces.application.scan.enqueue") as enqueue:
        assert recover_missing_dispatches(db) == 0
    enqueue.assert_not_called()


def test_missing_handler_intent_restores_owner_without_resetting_dead_tasks():
    from flowweave.modules.response_spaces.application.scan import (
        recover_missing_handler_dispatches,
    )

    db = Mock()
    db.scalars.return_value.all.return_value = [SimpleNamespace(id="work", owner_user_id="owner")]
    calls = []

    def capture(session, **kwargs):
        calls.append((current_user_id(), kwargs))

    with patch("flowweave.modules.response_spaces.application.scan.enqueue", capture):
        assert recover_missing_handler_dispatches(db) == 1
    assert calls[0][0] == "owner"
    assert calls[0][1]["idempotency_key"] == "response-handler:work"
    sql = str(
        db.scalars.call_args.args[0].compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "SKIP LOCKED" in sql
    assert "background_tasks.owner_user_id = response_issue_work.owner_user_id" in sql
    assert "response_spaces.status = 'ACTIVE'" in sql
    assert "background_tasks.state" not in sql

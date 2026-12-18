from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.scan import prepare_pending_issue_work
from flowweave.modules.users.application.security import current_user_id


def test_scan_restores_owner_and_only_prepares_pending_issues():
    db = Mock()
    db.scalars.return_value.all.return_value = [
        SimpleNamespace(id="issue", space_id="space", owner_user_id="owner")
    ]
    db.begin_nested.return_value = nullcontext()
    calls = []

    def prepare(session, space_id, issue_id):
        calls.append((current_user_id(), space_id, issue_id))
        return "work"

    with patch(
        "flowweave.modules.response_spaces.application.issue_work.prepare_issue_work", prepare
    ):
        with patch("flowweave.modules.response_spaces.application.scan.enqueue") as enqueue:
            assert prepare_pending_issue_work(db) == 1
        assert enqueue.call_args.kwargs["task_type"] == "DISPATCH_RESPONSE_HANDLER"
        assert enqueue.call_args.kwargs["idempotency_key"] == "response-handler:work"
    assert calls == [("owner", "space", "issue")]
    sql = str(
        db.scalars.call_args.args[0].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "response_issues.attention_version > response_issues.reviewed_attention_version" in sql
    assert "response_issue_work.owner_user_id = response_issues.owner_user_id" in sql
    assert "'UNKNOWN'" in sql
    assert "response_issue_work.target_attention_version = response_issues.attention_version" in sql
    assert sql.count("NOT (EXISTS") + sql.count("NOT EXISTS") >= 2


def test_one_issue_failure_does_not_prevent_next_issue():
    db = Mock()
    db.scalars.return_value.all.return_value = [
        SimpleNamespace(id=value, space_id="space", owner_user_id="owner") for value in ["a", "b"]
    ]
    db.begin_nested.side_effect = [nullcontext(), nullcontext()]
    with patch(
        "flowweave.modules.response_spaces.application.issue_work.prepare_issue_work",
        side_effect=[RuntimeError("failure"), "work"],
    ):
        with patch("flowweave.modules.response_spaces.application.scan.enqueue") as enqueue:
            assert prepare_pending_issue_work(db) == 1
        assert enqueue.call_args.kwargs["task_type"] == "DISPATCH_RESPONSE_HANDLER"
        assert enqueue.call_args.kwargs["idempotency_key"] == "response-handler:work"

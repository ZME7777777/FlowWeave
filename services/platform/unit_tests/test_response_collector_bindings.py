from unittest.mock import Mock

from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.collector_bindings import (
    bindings_for_application,
)


def test_bindings_group_duplicate_groups_and_keep_owned_spaces_separate():
    db = Mock()
    db.execute.return_value.all.return_value = [
        ("owner-a", "space-a", "oc_one"),
        ("owner-a", "space-a", "oc_one"),
        ("owner-a", "space-a", "oc_two"),
        ("owner-b", "space-b", "oc_one"),
    ]
    rows = bindings_for_application(db, "cli_selected")
    assert len(rows) == 2
    assert rows[0].chat_ids == frozenset({"oc_one", "oc_two"})
    assert rows[1].owner_user_id == "owner-b"
    sql = str(
        db.execute.call_args.args[0].compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "'cli_selected'" in sql
    assert "response_feishu_connections.enabled IS true" in sql
    assert "response_triggers.enabled IS true" in sql
    assert "'ACTIVE', 'PAUSED'" in sql
    assert "response_triggers.owner_user_id = response_spaces.owner_user_id" in sql


def test_no_registered_destinations_returns_empty_without_default_fallback():
    db = Mock()
    db.execute.return_value.all.return_value = []
    assert bindings_for_application(db, "cli_selected") == ()

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.dispatch_routing import dispatch_batch


@pytest.mark.parametrize("preceding,continuation", [(None, False), ("earlier-batch", True)])
def test_route_is_durable_segment_lineage(preceding, continuation):
    db = Mock()
    from datetime import UTC, datetime

    db.scalar.side_effect = [
        SimpleNamespace(
            id="batch",
            space_id="space",
            triage_session_id="segment",
            created_at=datetime(2026, 12, 19, tzinfo=UTC),
        ),
        preceding,
    ]
    sessions = Mock()
    with (
        patch(
            "flowweave.modules.response_spaces.application.dispatch_routing.current_user_id",
            return_value="owner",
        ),
        patch(
            "flowweave.modules.response_spaces.application.triage_dispatch.dispatch_initial_batch",
            return_value={"kind": "initial"},
        ) as initial,
        patch(
            "flowweave.modules.response_spaces.application.continuation_dispatch.dispatch_continuation",
            return_value={"kind": "continuation"},
        ) as following,
    ):
        result = dispatch_batch(db, "batch", sessions=sessions)
    assert result["kind"] == ("continuation" if continuation else "initial")
    if continuation:
        following.assert_called_once_with(db, "batch", sessions)
        initial.assert_not_called()
    else:
        initial.assert_called_once_with(db, "batch")
        following.assert_not_called()
    sql = str(db.scalar.call_args.args[0].compile(dialect=postgresql.dialect()))
    assert "response_triage_batches.owner_user_id" in sql
    assert "response_triage_batches.space_id" in sql
    assert "response_triage_batches.triage_session_id" in sql
    assert "response_triage_batches.created_at <" in sql

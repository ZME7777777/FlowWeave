from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.application.triage_batches import prepare_batch
from flowweave.modules.response_spaces.infrastructure.models import ResponseTriageSession


def test_configuration_change_creates_new_segment_at_idle_boundary():
    instant = datetime(2026, 12, 19, 8, tzinfo=UTC)
    space = SimpleNamespace(
        status="ACTIVE",
        triage_configuration_version=2,
        triage_configuration_json={"model_name": "new-model"},
    )
    old = SimpleNamespace(config_version=1, state="WAITING", seal_reason=None, sealed_at=None)
    event = SimpleNamespace(
        id="event",
        normalized_content="ERROR test",
        received_at=instant - timedelta(seconds=10),
        triage_state="PENDING",
    )
    db = Mock()
    # Active batch, active segment, today's segment, segment counter.
    db.scalar.side_effect = [None, None, old, 1]
    db.scalars.return_value.all.side_effect = [[event], []]
    with (
        patch(
            "flowweave.modules.response_spaces.application.triage_batches.current_user_id",
            return_value="owner",
        ),
        patch(
            "flowweave.modules.response_spaces.application.triage_batches.read_space",
            return_value=space,
        ),
    ):
        batch_id = prepare_batch(db, "space", at=instant)
    assert batch_id
    assert old.state == "SEALED"
    assert old.seal_reason == "CONFIGURATION_CHANGED"
    segments = [
        call.args[0]
        for call in db.add.call_args_list
        if isinstance(call.args[0], ResponseTriageSession)
    ]
    assert len(segments) == 1
    assert segments[0].segment_no == 2
    assert segments[0].config_version == 2
    assert event.triage_state == "CLAIMED"

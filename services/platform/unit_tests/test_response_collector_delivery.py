from contextlib import nullcontext
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.collector_delivery import (
    CommittedCollectorDelivery,
)
from flowweave.modules.users.application.security import current_user_id

PREFIX = "flowweave.modules.response_spaces.application.collector_delivery."


def test_ack_only_returns_after_owned_intake_and_commit():
    db = Mock()
    order = []
    db.commit.side_effect = lambda: order.append("committed")

    def intake(session, space_id, payload):
        assert session is db
        assert current_user_id() == "trusted-owner"
        assert space_id == "trusted-space"
        assert payload["owner_user_id"] == "untrusted-owner"
        order.append("intake")
        return {"accepted": True, "event_id": "stored-event", "space_id": space_id}

    with (
        patch(PREFIX + "deliver_cli_event", intake),
        patch(PREFIX + "run_commit_actions", side_effect=lambda _: order.append("hooks")),
    ):
        deliver = CommittedCollectorDelivery(
            lambda: nullcontext(db), owner_user_id="trusted-owner", space_id="trusted-space"
        )
        result = deliver({"owner_user_id": "untrusted-owner", "space_id": "other-space"})
    assert result["space_id"] == "trusted-space"
    assert order == ["intake", "committed", "hooks"]
    db.rollback.assert_not_called()


def test_failed_commit_never_acknowledges_and_runs_artifact_cleanup():
    db = Mock()
    db.commit.side_effect = RuntimeError("database commit failed")
    with (
        patch(
            PREFIX + "deliver_cli_event",
            return_value={"accepted": True, "space_id": "space", "event_id": "event"},
        ),
        patch(PREFIX + "run_rollback_actions") as cleanup,
        patch(PREFIX + "run_commit_actions") as completed,
    ):
        deliver = CommittedCollectorDelivery(
            lambda: nullcontext(db), owner_user_id="owner", space_id="space"
        )
        with pytest.raises(RuntimeError, match="commit failed"):
            deliver({})
    db.rollback.assert_called_once()
    cleanup.assert_called_once_with(db)
    completed.assert_not_called()


def test_privileged_scan_context_is_not_inherited_by_owned_delivery():
    from flowweave.modules.users.application.security import tenant_bypass, tenant_filter_bypassed

    db = Mock()

    def intake(session, space_id, payload):
        assert current_user_id() == "destination-owner"
        assert not tenant_filter_bypassed()
        return {"accepted": True, "space_id": "space", "event_id": "event"}

    with tenant_bypass():
        with patch(PREFIX + "deliver_cli_event", intake):
            deliver = CommittedCollectorDelivery(
                lambda: nullcontext(db), owner_user_id="destination-owner", space_id="space"
            )
            deliver({})
        assert tenant_filter_bypassed()


def test_disabled_or_rebound_application_cannot_deliver_from_stale_configuration():
    db = Mock()
    db.scalar.return_value = None
    with (
        patch(PREFIX + "deliver_cli_event") as intake,
        patch(PREFIX + "read_space"),
        patch(PREFIX + "run_rollback_actions"),
    ):
        deliver = CommittedCollectorDelivery(
            lambda: nullcontext(db), owner_user_id="owner", space_id="space", app_id="cli_original"
        )
        with pytest.raises(Exception) as failure:
            deliver({"message_id": "pending"})
    assert failure.value.code == "RESPONSE_COLLECTOR_CONNECTION_CHANGED"
    intake.assert_not_called()
    db.commit.assert_not_called()
    db.rollback.assert_called_once()


def test_application_delivery_locks_space_before_connection_and_commit():
    from sqlalchemy.dialects import postgresql

    db = Mock()
    db.scalar.return_value = "connection"
    order = []
    db.scalar.side_effect = lambda statement: order.append("connection") or "connection"
    db.commit.side_effect = lambda: order.append("commit")
    with (
        patch(PREFIX + "read_space", side_effect=lambda *a, **k: order.append("space")),
        patch(
            PREFIX + "deliver_cli_event",
            side_effect=lambda *a: order.append("intake")
            or {"accepted": True, "space_id": "space", "event_id": "event"},
        ),
    ):
        deliver = CommittedCollectorDelivery(
            lambda: nullcontext(db), owner_user_id="owner", space_id="space", app_id="cli_original"
        )
        assert deliver({})["accepted"]
    assert order == ["space", "connection", "intake", "commit"]
    sql = str(db.scalar.call_args.args[0].compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in sql


@pytest.mark.parametrize(
    "receipt",
    [
        {"accepted": True, "space_id": "other-space", "event_id": "event"},
        {"accepted": True, "space_id": "space", "event_id": ""},
        {"accepted": True, "space_id": "space", "event_id": "   "},
        {"accepted": True, "space_id": "space"},
    ],
)
def test_invalid_committed_identity_rolls_back_instead_of_acknowledging(receipt):
    from flowweave.shared.errors import DomainError

    db = Mock()
    with (
        patch(PREFIX + "deliver_cli_event", return_value=receipt),
        patch(PREFIX + "run_rollback_actions") as cleanup,
    ):
        deliver = CommittedCollectorDelivery(
            lambda: nullcontext(db), owner_user_id="owner", space_id="space"
        )
        with pytest.raises(DomainError) as error:
            deliver({"message_id": "source"})
    assert error.value.code == "RESPONSE_COLLECTOR_ACK_INVALID"
    db.commit.assert_not_called()
    db.rollback.assert_called_once()
    cleanup.assert_called_once_with(db)

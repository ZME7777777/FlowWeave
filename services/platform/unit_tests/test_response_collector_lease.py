from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from flowweave.modules.response_spaces.infrastructure.collector_lease import (
    subscription_lease,
    subscription_lock_id,
)


def test_lease_identity_is_application_scoped_and_stable():
    assert subscription_lock_id("manager", "cli_app") == subscription_lock_id("manager", "cli_app")
    assert subscription_lock_id("manager", "cli_app") != subscription_lock_id(
        "manager", "cli_other"
    )
    assert subscription_lock_id("manager", "cli_app") != subscription_lock_id("other", "cli_app")


@pytest.mark.parametrize("acquired", [True, False])
def test_contended_lease_never_unlocks_another_consumer(acquired):
    connection = Mock()
    connection.scalar.side_effect = [acquired, True]
    engine = Mock()
    engine.connect.return_value = nullcontext(connection)
    with subscription_lease(engine, manager_scope="manager", app_id="cli_app") as owned:
        assert owned is acquired
    assert connection.scalar.call_count == (2 if acquired else 1)
    connection.invalidate.assert_not_called()


def test_failed_unlock_discards_the_pooled_connection():
    connection = Mock()
    connection.scalar.side_effect = [True, RuntimeError("connection lost")]
    engine = Mock()
    engine.connect.return_value = nullcontext(connection)
    with pytest.raises(RuntimeError, match="connection lost"):
        with subscription_lease(engine, manager_scope="manager", app_id="cli_app") as owned:
            assert owned
    connection.invalidate.assert_called_once()


def test_consumer_failure_still_releases_lease():
    connection = Mock()
    connection.scalar.side_effect = [True, True]
    engine = Mock()
    engine.connect.return_value = nullcontext(connection)
    with pytest.raises(RuntimeError, match="consumer failed"):
        with subscription_lease(engine, manager_scope="manager", app_id="cli_app"):
            raise RuntimeError("consumer failed")
    assert connection.scalar.call_count == 2


@pytest.mark.parametrize("failure_at", ["acquire", "commit"])
def test_uncertain_acquisition_discards_connection_before_consumer_runs(failure_at):
    connection = Mock()
    connection.scalar.return_value = True
    if failure_at == "acquire":
        connection.scalar.side_effect = RuntimeError("acquisition uncertain")
    else:
        connection.commit.side_effect = RuntimeError("commit uncertain")
    engine = Mock()
    engine.connect.return_value = nullcontext(connection)
    with pytest.raises(RuntimeError):
        with subscription_lease(engine, manager_scope="manager", app_id="cli_app"):
            pytest.fail("consumer must not start after uncertain acquisition")
    connection.invalidate.assert_called_once()

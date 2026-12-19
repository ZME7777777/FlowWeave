import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.infrastructure.cli_supervisor import supervise

PREFIX = "flowweave.modules.response_spaces.infrastructure.cli_supervisor."


def test_cancelled_supervisor_never_starts_source():
    stop = threading.Event()
    stop.set()
    with patch(PREFIX + "collect_terminal_cycle") as cycle:
        supervise(["authorized-exec"], (Mock(),), stop, report=Mock())
    cycle.assert_not_called()


def test_failed_start_reports_only_safe_metadata_and_backoff():
    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.side_effect = [False, True]
    result = {
        "listener": SimpleNamespace(ready=False, exit_code=2, reason="STARTUP_FAILED", received=0),
        "destinations": {},
    }
    report = Mock()
    with patch(PREFIX + "collect_terminal_cycle", return_value=result) as cycle:
        supervise(["authorized-exec"], (Mock(),), stop, report=report)
    assert cycle.call_count == 2
    assert [call.args[0] for call in stop.wait.call_args_list] == [2, 4]
    assert report.call_args.args[0] == {
        "state": "FAILED",
        "code": "STARTUP_FAILED",
        "received": 0,
        "destinations": {},
    }


def test_subprocess_failure_text_is_not_reported():
    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.return_value = True
    report = Mock()
    with patch(PREFIX + "collect_terminal_cycle", side_effect=RuntimeError("private details")):
        supervise(["authorized-exec"], (Mock(),), stop, report=report)
    assert "private details" not in repr(report.call_args)


@pytest.mark.parametrize("delay,maximum", [(0, 30), (4, 2), (2, 61)])
def test_invalid_backoff_rejected(delay, maximum):
    with pytest.raises(ValueError):
        supervise(
            ["authorized-exec"],
            (Mock(),),
            threading.Event(),
            report=Mock(),
            retry_seconds=delay,
            max_retry_seconds=maximum,
        )


def test_subscription_owner_exits_consumer_before_unlock():
    from contextlib import contextmanager

    from flowweave.modules.response_spaces.infrastructure.cli_supervisor import (
        supervise_owned_subscription,
    )

    order = []

    @contextmanager
    def lease(*args, **kwargs):
        order.append("locked")
        try:
            yield True
        finally:
            order.append("unlocked")

    with (
        patch(
            "flowweave.modules.response_spaces.infrastructure.collector_lease.subscription_lease",
            lease,
        ),
        patch(
            PREFIX + "supervise",
            side_effect=lambda *args, **kwargs: order.append("consumer-stopped"),
        ),
    ):
        assert supervise_owned_subscription(
            Mock(),
            ["authorized-exec"],
            (Mock(),),
            threading.Event(),
            manager_scope="manager",
            app_id="cli_app",
            report=Mock(),
        )
    assert order == ["locked", "consumer-stopped", "unlocked"]


def test_contended_subscription_never_starts_consumer():
    from contextlib import nullcontext

    from flowweave.modules.response_spaces.infrastructure.cli_supervisor import (
        supervise_owned_subscription,
    )

    with (
        patch(
            "flowweave.modules.response_spaces.infrastructure.collector_lease.subscription_lease",
            return_value=nullcontext(False),
        ),
        patch(PREFIX + "supervise") as consumer,
    ):
        assert not supervise_owned_subscription(
            Mock(),
            ["authorized-exec"],
            (Mock(),),
            threading.Event(),
            manager_scope="manager",
            app_id="cli_app",
            report=Mock(),
        )
    consumer.assert_not_called()


def test_unconfirmed_shutdown_is_fatal_and_never_restarts_consumer():
    from flowweave.modules.response_spaces.infrastructure.cli_listener import (
        ConsumerShutdownUnconfirmed,
    )

    stop = Mock()
    stop.is_set.return_value = False
    report = Mock()
    with patch(
        PREFIX + "collect_terminal_cycle", side_effect=ConsumerShutdownUnconfirmed("private")
    ) as cycle:
        with pytest.raises(ConsumerShutdownUnconfirmed):
            supervise(["authorized-exec"], (Mock(),), stop, report=report)
    cycle.assert_called_once()
    stop.wait.assert_not_called()
    assert report.call_args.args[0] == {
        "state": "FAILED",
        "code": "RESPONSE_COLLECTOR_SHUTDOWN_UNCONFIRMED",
    }


def test_changed_configuration_returns_before_opening_another_subscription():
    stop = threading.Event()
    report = Mock()
    with patch(PREFIX + "collect_terminal_cycle") as cycle:
        supervise(
            ["authorized-exec"],
            (Mock(),),
            stop,
            report=report,
            configuration_current=lambda: False,
        )
    cycle.assert_not_called()
    assert report.call_args.args[0]["code"] == "RESPONSE_COLLECTOR_CONFIGURATION_CHANGED"
    assert not stop.is_set()


def test_provider_listener_is_preserved_across_subscription_cycles():
    from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult

    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.side_effect = [False, True]
    provider_listener = Mock()
    result = {
        "listener": ListenerResult(True, 0, 0, "EXITED"),
        "destinations": {},
    }
    with patch(PREFIX + "collect_terminal_cycle", return_value=result) as cycle:
        supervise(
            ["authorized-provider"],
            (Mock(),),
            stop,
            report=Mock(),
            listener=provider_listener,
        )
    assert cycle.call_count == 2
    for call in cycle.call_args_list:
        assert call.kwargs["listener"] is provider_listener

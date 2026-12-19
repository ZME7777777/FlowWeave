"""Database-only listener configuration and connection rotation contracts."""

import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.application.sdk_worker import build_sdk_runner


def test_database_rotation_stops_old_receiver_before_starting_replacement(tmp_path):
    container = SimpleNamespace(
        settings=SimpleNamespace(workspace_root=tmp_path),
        database=SimpleNamespace(blocking_sessions=lambda: nullcontext(Mock())),
        metrics=Mock(),
    )
    stop = threading.Event()
    calls = []
    old = ("cli_test", "old-private", 1)
    new = ("cli_test", "new-private", 2)

    def receive(**kwargs):
        calls.append(kwargs["app_secret"])
        if len(calls) == 1:
            # The tick detects a committed configuration revision change.
            kwargs["tick"]()
        else:
            stop.set()
        return 0

    with (
        patch(
            "flowweave.modules.response_spaces.application.listener_bot.runtime_configuration",
            side_effect=[old, new, new],
        ),
        patch(
            "flowweave.modules.response_spaces.application.sdk_worker.run_sdk_process",
            side_effect=receive,
        ),
    ):
        build_sdk_runner(container)(stop)
    assert calls == ["old-private", "new-private"]


def test_no_database_configuration_never_uses_environment_credentials(tmp_path):
    stop = Mock()
    stop.is_set.side_effect = [False, True]
    container = SimpleNamespace(
        settings=SimpleNamespace(
            workspace_root=tmp_path, response_collector_app_id="cli_environment"
        ),
        database=SimpleNamespace(blocking_sessions=lambda: nullcontext(Mock())),
        metrics=Mock(),
    )
    with (
        patch(
            "flowweave.modules.response_spaces.application.listener_bot.runtime_configuration",
            return_value=None,
        ),
        patch(
            "flowweave.modules.response_spaces.application.sdk_worker.run_sdk_process"
        ) as receive,
    ):
        build_sdk_runner(container)(stop)
    receive.assert_not_called()
    stop.wait.assert_called_once_with(2)

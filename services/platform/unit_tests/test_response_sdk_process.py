import threading
from pathlib import Path
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.infrastructure.sdk_process import run_sdk_process


def test_cancelled_owner_does_not_start_receiver():
    stop = threading.Event()
    stop.set()
    with patch("subprocess.Popen") as launch:
        assert (
            run_sdk_process(
                app_id="cli_test",
                app_secret="private",
                spool_path=Path("/queue/events.sqlite"),
                stop=stop,
            )
            == 0
        )
    launch.assert_not_called()


def test_secret_is_sent_only_through_stdin_and_child_is_reaped():
    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.return_value = True
    child = Mock()
    child.poll.return_value = None
    child.returncode = -15
    child.stdin.closed = False
    with patch("subprocess.Popen", return_value=child) as launch:
        run_sdk_process(
            app_id="cli_test",
            app_secret="private-secret",
            spool_path=Path("/queue/events.sqlite"),
            stop=stop,
        )
    assert "private-secret" not in repr(launch.call_args)
    assert "private-secret" in child.stdin.write.call_args.args[0]
    child.terminate.assert_called_once()
    child.wait.assert_called_once_with(timeout=10)


def test_consumer_tick_runs_while_receiver_pipe_stays_open():
    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.return_value = True
    child = Mock()
    child.poll.return_value = None
    child.returncode = -15
    child.stdin.closed = False

    def consume():
        child.stdin.close.assert_not_called()

    tick = Mock(side_effect=consume)
    with patch("subprocess.Popen", return_value=child):
        run_sdk_process(
            app_id="cli_test",
            app_secret="private",
            spool_path=Path("/queue/source.sqlite"),
            stop=stop,
            tick=tick,
        )
    tick.assert_called_once()
    child.stdin.close.assert_called_once()
    child.terminate.assert_called_once()


def test_consumer_failure_still_reaps_owned_receiver():
    import pytest

    stop = Mock()
    stop.is_set.return_value = False
    child = Mock()
    child.poll.return_value = None
    child.stdin.closed = False
    with patch("subprocess.Popen", return_value=child):
        with pytest.raises(OSError):
            run_sdk_process(
                app_id="cli_test",
                app_secret="private",
                spool_path=Path("/queue/source.sqlite"),
                stop=stop,
                tick=Mock(side_effect=OSError("queue unavailable")),
            )
    child.terminate.assert_called_once()
    child.wait.assert_called_once_with(timeout=10)

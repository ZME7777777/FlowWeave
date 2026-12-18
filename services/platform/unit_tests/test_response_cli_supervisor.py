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

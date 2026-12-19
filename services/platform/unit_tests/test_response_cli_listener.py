"""Real local subprocess checks for the CLI adapter; no Feishu calls."""

import json
import sys
import threading
from pathlib import Path

import pytest

from flowweave.modules.response_spaces.infrastructure.cli_listener import READY, consume


def runner(tmp_path: Path, source: str) -> list[str]:
    path = tmp_path / "listener.py"
    path.write_text(source)
    return [sys.executable, "-u", str(path)]


def message() -> dict:
    return {
        "type": "im.message.receive_v1",
        "chat_type": "group",
        "message_type": "text",
        "chat_id": "oc_test",
        "message_id": "om_test",
        "content": "ERROR sample",
        "sender_type": "bot",
        "create_time": "1000000",
    }


def test_ready_and_event_drained_after_exit(tmp_path):
    argv = runner(
        tmp_path,
        f"import sys\nprint({READY!r}, file=sys.stderr, flush=True)\n"
        f"print({json.dumps(message())!r}, flush=True)\n",
    )
    received = []
    result = consume(argv, received.append, threading.Event(), startup_seconds=2)
    assert result.ready
    assert result.received == 1
    assert result.exit_code == 0
    assert received == [message()]


def test_no_marker_never_delivers(tmp_path):
    argv = runner(tmp_path, f"print({json.dumps(message())!r}, flush=True)\n")
    with pytest.raises(RuntimeError, match="without readiness"):
        consume(
            argv,
            lambda _: pytest.fail("unauthorized premature delivery"),
            threading.Event(),
            startup_seconds=0.2,
        )


def test_delivery_failure_stops_consumer(tmp_path):
    argv = runner(
        tmp_path,
        f"import sys,time\nprint({READY!r}, file=sys.stderr, flush=True)\n"
        f"print({json.dumps(message())!r}, flush=True)\ntime.sleep(20)\n",
    )

    def fail(_):
        raise RuntimeError("storage rejected")

    with pytest.raises(RuntimeError, match="storage rejected"):
        consume(argv, fail, threading.Event(), startup_seconds=2)


def test_nonzero_startup_preserved(tmp_path):
    argv = runner(tmp_path, "import sys\nsys.exit(2)\n")
    result = consume(argv, lambda _: None, threading.Event(), startup_seconds=2)
    assert result.ready is False
    assert result.received == 0
    assert result.exit_code == 2
    assert result.reason == "STARTUP_FAILED"


def test_invalid_utf8_does_not_silently_finish(tmp_path):
    argv = runner(
        tmp_path, "import sys\nsys.stdout.buffer.write(bytes([255, 10]))\nsys.stdout.flush()\n"
    )
    with pytest.raises(RuntimeError, match="decoded or read"):
        consume(
            argv,
            lambda _: pytest.fail("invalid event delivered"),
            threading.Event(),
            startup_seconds=2,
        )


def test_invalid_json_after_ready_is_rejected(tmp_path):
    argv = runner(
        tmp_path,
        f"import sys\nprint({READY!r}, file=sys.stderr, flush=True)\n"
        "print('invalid-json', flush=True)\n",
    )
    with pytest.raises(RuntimeError, match="invalid event JSON"):
        consume(
            argv,
            lambda _: pytest.fail("invalid event delivered"),
            threading.Event(),
            startup_seconds=2,
        )


def test_cancelled_consumer_does_not_deliver(tmp_path):
    stop = threading.Event()
    stop.set()
    argv = runner(tmp_path, "import time\ntime.sleep(20)\n")
    result = consume(argv, lambda _: pytest.fail("delivery after cancellation"), stop)
    assert result.reason == "STOPPED"
    assert result.received == 0


def test_missing_startup_marker_times_out(tmp_path):
    argv = runner(tmp_path, "import time\ntime.sleep(20)\n")
    result = consume(
        argv,
        lambda _: pytest.fail("delivery before readiness"),
        threading.Event(),
        startup_seconds=0.2,
    )
    assert result.reason == "STARTUP_TIMEOUT"
    assert result.ready is False


def test_nonzero_exit_after_ready_is_process_failure(tmp_path):
    argv = runner(
        tmp_path,
        f"import sys\nprint({READY!r}, file=sys.stderr, flush=True)\nsys.exit(4)\n",
    )
    result = consume(argv, lambda _: None, threading.Event(), startup_seconds=2)
    assert result.ready is True
    assert result.exit_code == 4
    assert result.reason == "PROCESS_FAILED"


def test_clean_exit_without_ready_is_not_successful_startup(tmp_path):
    argv = runner(tmp_path, "pass\n")
    result = consume(argv, lambda _: None, threading.Event(), startup_seconds=2)
    assert result.ready is False
    assert result.exit_code == 0
    assert result.reason == "STARTUP_FAILED"


def test_cancelled_owner_does_not_launch_a_new_subscription(monkeypatch):
    stop = threading.Event()
    stop.set()

    def unexpected_launch(*args, **kwargs):
        pytest.fail("cancelled collector launched a subscription")

    monkeypatch.setattr("subprocess.Popen", unexpected_launch)
    result = consume(["authorized-relay"], lambda _: None, stop)
    assert result.reason == "STOPPED"
    assert not result.ready
    assert result.received == 0


def test_stop_cancels_wait_for_readiness_after_early_stdout(tmp_path):
    from time import monotonic

    argv = runner(
        tmp_path,
        f"import time\nprint({json.dumps(message())!r}, flush=True)\ntime.sleep(20)\n",
    )
    stop = threading.Event()
    timer = threading.Timer(0.3, stop.set)
    timer.start()
    started = monotonic()
    try:
        result = consume(
            argv,
            lambda _: pytest.fail("event delivered before readiness"),
            stop,
            startup_seconds=10,
        )
    finally:
        timer.cancel()
        timer.join()
    assert result.reason == "STOPPED"
    assert not result.ready
    assert result.received == 0
    assert monotonic() - started < 3

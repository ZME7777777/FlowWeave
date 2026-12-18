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

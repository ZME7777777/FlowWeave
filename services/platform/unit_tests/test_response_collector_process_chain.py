"""Real subprocess -> per-space durable queues -> outage/replay regression."""

import json
import sys
import threading
from pathlib import Path

from flowweave.modules.response_spaces.infrastructure.cli_fanout import (
    SpaceDestination,
    collect_terminal_cycle,
)
from flowweave.modules.response_spaces.infrastructure.cli_listener import READY
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


def test_real_subprocess_fanout_survives_destination_outage_and_reopen(tmp_path: Path):
    script = tmp_path / "source.py"
    messages = [
        {
            "type": "im.message.receive_v1",
            "chat_type": "group",
            "message_type": "text",
            "chat_id": "oc_audit",
            "message_id": f"om_{index}",
            "content": "ERROR audit",
            "sender_type": "bot",
            "create_time": "1000000",
        }
        for index in range(3)
    ]
    script.write_text(
        "import sys\n"
        + f"print({READY!r}, file=sys.stderr, flush=True)\n"
        + "\n".join(f"print({json.dumps(item)!r}, flush=True)" for item in messages)
    )
    first_path, second_path = tmp_path / "first.sqlite", tmp_path / "second.sqlite"
    first, second = CliSpool(first_path), CliSpool(second_path)
    healthy = []

    def unavailable(_):
        raise TimeoutError("platform temporarily unavailable")

    def accept(payload):
        healthy.append(payload["message_id"])
        return {"accepted": True, "event_id": "stored-" + payload["message_id"]}

    try:
        result = collect_terminal_cycle(
            [sys.executable, "-u", str(script)],
            (
                SpaceDestination("first", frozenset({"oc_audit"}), first, unavailable),
                SpaceDestination("second", frozenset({"oc_audit"}), second, accept),
            ),
            threading.Event(),
        )
        assert result["listener"].ready
        assert result["listener"].received == 3
        assert healthy == ["om_0", "om_1", "om_2"]
        assert len(first.pending()) == 3
        assert second.pending() == []
    finally:
        first.close()
        second.close()
    reopened = CliSpool(first_path)
    script.write_text("import sys\n" + f"print({READY!r}, file=sys.stderr, flush=True)\n")
    try:
        result = collect_terminal_cycle(
            [sys.executable, "-u", str(script)],
            (SpaceDestination("first", frozenset({"oc_audit"}), reopened, accept),),
            threading.Event(),
        )
        assert result["destinations"]["first"].acknowledged == 3
        assert reopened.pending() == []
    finally:
        reopened.close()


def test_provider_listener_uses_same_durable_fanout_without_local_process(tmp_path):
    from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult

    spool = CliSpool(tmp_path / "provider.sqlite")
    received = []

    def provider_listener(prefix, deliver, stop, **kwargs):
        assert prefix == ["provider-resource"]
        assert kwargs["timeout_seconds"] == 60
        deliver({"chat_id": "oc_audit", "message_id": "om_provider"})
        return ListenerResult(True, 1, 0, "EXITED")

    def accept(payload):
        assert len(spool.pending()) == 1
        received.append(payload["message_id"])
        return {"accepted": True, "event_id": "stored-provider"}

    try:
        result = collect_terminal_cycle(
            ["provider-resource"],
            (SpaceDestination("space", frozenset({"oc_audit"}), spool, accept),),
            threading.Event(),
            listener=provider_listener,
        )
        assert result["listener"].ready
        assert received == ["om_provider"]
        assert result["destinations"]["space"].acknowledged == 1
        assert spool.pending() == []
    finally:
        spool.close()

import threading
from unittest.mock import patch

from flowweave.modules.response_spaces.infrastructure.cli_collector import (
    collect_cycle,
    source_identity,
)
from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


def sample():
    return {
        "chat_id": "oc_test",
        "message_id": "om_test",
        "content": "ERROR test",
        "event_id": "delivery-a",
        "timestamp": "100",
    }


def test_transport_retries_have_stable_identity():
    event = sample()
    other = {**event, "event_id": "delivery-b", "timestamp": "200"}
    assert source_identity(event) == source_identity(other)
    assert source_identity(event) != source_identity({**event, "update_time": "300"})


def test_backlog_failure_prevents_new_listener(tmp_path):
    spool = CliSpool(tmp_path / "spool.sqlite")
    spool.append("existing", sample())
    with patch(
        "flowweave.modules.response_spaces.infrastructure.cli_collector.consume"
    ) as listener:
        result = collect_cycle(
            ["authorized-exec"], spool, lambda _: {"status": "unknown"}, threading.Event()
        )
    assert result.deferred and result.listener is None
    listener.assert_not_called()
    assert len(spool.pending()) == 1
    spool.close()


def test_listener_persists_before_delivery_and_replays_retry(tmp_path):
    path = tmp_path / "spool.sqlite"
    spool = CliSpool(path)

    def consume(_, receive, stop, **kwargs):
        receive(sample())
        receive({**sample(), "event_id": "delivery-b", "timestamp": "200"})
        return ListenerResult(True, 2, 0, "EXITED")

    def unavailable(_):
        assert len(spool.pending()) == 1
        raise TimeoutError()

    with patch("flowweave.modules.response_spaces.infrastructure.cli_collector.consume", consume):
        result = collect_cycle(["authorized-exec"], spool, unavailable, threading.Event())
    assert result.deferred
    spool.close()
    spool = CliSpool(path)
    received = []

    def accept(event):
        received.append(event)
        return {"accepted": True, "duplicate": True}

    with patch(
        "flowweave.modules.response_spaces.infrastructure.cli_collector.consume",
        return_value=ListenerResult(True, 0, 0, "EXITED"),
    ):
        collect_cycle(["authorized-exec"], spool, accept, threading.Event())
    assert len(received) == 1
    assert "event_id" not in received[0]
    assert spool.pending() == []
    spool.close()


def test_acknowledged_count_includes_live_events(tmp_path):
    spool = CliSpool(tmp_path / "spool.sqlite")

    def consume(_, receive, stop, **kwargs):
        receive(sample())
        return ListenerResult(True, 1, 0, "EXITED")

    with patch("flowweave.modules.response_spaces.infrastructure.cli_collector.consume", consume):
        result = collect_cycle(
            ["authorized-exec"], spool, lambda _: {"accepted": True}, threading.Event()
        )
    assert result.acknowledged == 1
    assert not result.deferred
    assert spool.pending() == []
    spool.close()

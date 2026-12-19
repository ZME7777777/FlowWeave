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


def test_backlog_failure_does_not_prevent_source_reconnection(tmp_path):
    spool = CliSpool(tmp_path / "spool.sqlite")
    spool.append("existing", sample())
    with patch(
        "flowweave.modules.response_spaces.infrastructure.cli_collector.consume",
        return_value=ListenerResult(True, 0, 0, "EXITED"),
    ) as listener:
        result = collect_cycle(
            ["authorized-exec"], spool, lambda _: {"status": "unknown"}, threading.Event()
        )
    assert result.deferred and result.listener.ready
    listener.assert_called_once()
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
        return {"accepted": True, "duplicate": True, "event_id": "committed-event"}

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
            ["authorized-exec"],
            spool,
            lambda _: {"accepted": True, "event_id": "committed-event"},
            threading.Event(),
        )
    assert result.acknowledged == 1
    assert not result.deferred
    assert spool.pending() == []
    spool.close()


def test_unrelated_group_does_not_block_authorized_group(tmp_path):
    spool = CliSpool(tmp_path / "spool.sqlite")
    delivered = []

    def consume(_, receive, stop, **kwargs):
        receive({**sample(), "chat_id": "oc_other", "message_id": "om_other"})
        receive(sample())
        return ListenerResult(True, 2, 0, "EXITED")

    def deliver(event):
        delivered.append(event)
        return {"accepted": True, "event_id": "committed-event"}

    with patch("flowweave.modules.response_spaces.infrastructure.cli_collector.consume", consume):
        result = collect_cycle(
            ["authorized-exec"],
            spool,
            deliver,
            threading.Event(),
            allowed_chat_ids=frozenset({"oc_test"}),
        )
    assert result.acknowledged == 1
    assert len(delivered) == 1
    assert delivered[0]["chat_id"] == "oc_test"
    assert spool.pending() == []
    spool.close()


def test_empty_allowlist_cannot_enable_unscoped_listener(tmp_path):
    import pytest

    spool = CliSpool(tmp_path / "spool.sqlite")
    with patch(
        "flowweave.modules.response_spaces.infrastructure.cli_collector.consume"
    ) as listener:
        with pytest.raises(ValueError, match="allowlist"):
            collect_cycle(
                ["authorized-exec"],
                spool,
                lambda _: {},
                threading.Event(),
                allowed_chat_ids=frozenset(),
            )
    listener.assert_not_called()
    spool.close()


def test_live_outage_preserves_later_distinct_events_without_disconnect(tmp_path):
    spool = CliSpool(tmp_path / "spool.sqlite")
    attempted = []

    def consume(_, receive, stop, **kwargs):
        receive(sample())
        receive({**sample(), "message_id": "om_second"})
        receive({**sample(), "message_id": "om_third"})
        return ListenerResult(True, 3, 0, "EXITED")

    def unavailable(event):
        attempted.append(event)
        raise TimeoutError()

    with patch("flowweave.modules.response_spaces.infrastructure.cli_collector.consume", consume):
        result = collect_cycle(["authorized-exec"], spool, unavailable, threading.Event())
    assert result.listener.received == 3
    assert result.deferred
    assert len(attempted) == 1
    assert [row["payload"]["message_id"] for row in spool.pending()] == [
        "om_test",
        "om_second",
        "om_third",
    ]
    spool.close()

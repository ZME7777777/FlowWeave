from flowweave.modules.response_spaces.infrastructure.cli_fanout import (
    SpaceDestination,
    TerminalFanout,
)
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


def test_one_subscription_fans_out_without_cross_space_delivery_blocking(tmp_path):
    first = CliSpool(tmp_path / "first.sqlite")
    second = CliSpool(tmp_path / "second.sqlite")
    delivered = []

    def unavailable(_):
        raise TimeoutError()

    def accepted(event):
        delivered.append(event)
        return {"accepted": True, "event_id": "stored", "space_id": "second"}

    try:
        fanout = TerminalFanout(
            (
                SpaceDestination("first", frozenset({"oc_shared"}), first, unavailable),
                SpaceDestination("second", frozenset({"oc_shared"}), second, accepted),
            )
        )
        message = {"chat_id": "oc_shared", "message_id": "om_event", "content": "ERROR"}
        assert fanout.persist(message) == ("first", "second")
        # Both destinations must already be durable before any delivery starts.
        assert len(first.pending()) == len(second.pending()) == 1
        result = fanout.flush()
        assert result["first"].deferred
        assert result["second"].acknowledged == 1
        assert len(first.pending()) == 1
        assert second.pending() == []
        assert delivered == [message]
        assert fanout.persist({**message, "chat_id": "oc_unrelated", "space_id": "second"}) == ()
        assert len(first.pending()) == 1
    finally:
        first.close()
        second.close()


def test_duplicate_source_delivery_remains_idempotent_in_each_space(tmp_path):
    spool = CliSpool(tmp_path / "events.sqlite")
    try:
        fanout = TerminalFanout(
            (SpaceDestination("space", frozenset({"oc_group"}), spool, lambda _: {}),)
        )
        message = {"chat_id": "oc_group", "message_id": "om_event", "content": "ERROR"}
        fanout.persist({**message, "event_id": "transport-a"})
        fanout.persist({**message, "event_id": "transport-b"})
        assert len(spool.pending()) == 1
    finally:
        spool.close()


def test_one_listener_keeps_healthy_destination_live_during_other_outage(tmp_path):
    import threading
    from unittest.mock import patch

    from flowweave.modules.response_spaces.infrastructure.cli_fanout import collect_terminal_cycle
    from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult

    first = CliSpool(tmp_path / "first.sqlite")
    second = CliSpool(tmp_path / "second.sqlite")
    attempted = []
    delivered = []

    def unavailable(event):
        attempted.append(event)
        raise TimeoutError()

    def accepted(event):
        delivered.append(event)
        return {"accepted": True}

    def listen(prefix, receive, stop, **kwargs):
        for index in range(3):
            receive({"chat_id": "oc_group", "message_id": f"om_{index}", "content": "ERROR"})
        return ListenerResult(True, 3, 0, "EXITED")

    try:
        with patch(
            "flowweave.modules.response_spaces.infrastructure.cli_listener.consume",
            side_effect=listen,
        ) as listener:
            result = collect_terminal_cycle(
                ["authorized-exec"],
                (
                    SpaceDestination("first", frozenset({"oc_group"}), first, unavailable),
                    SpaceDestination("second", frozenset({"oc_group"}), second, accepted),
                ),
                threading.Event(),
            )
        listener.assert_called_once()
        assert len(first.pending()) == 3
        assert second.pending() == []
        assert len(attempted) == 1
        assert len(delivered) == 3
        assert result["destinations"]["first"].deferred
        assert result["destinations"]["second"].acknowledged == 3
    finally:
        first.close()
        second.close()

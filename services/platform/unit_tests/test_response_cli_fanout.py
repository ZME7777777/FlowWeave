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

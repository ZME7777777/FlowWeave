from unittest.mock import Mock

import pytest

from flowweave.modules.response_spaces.infrastructure.provider_batch import persist_provider_page


def test_ack_follows_all_durable_destination_writes():
    order = []
    fanout = Mock()
    fanout.persist.side_effect = lambda event: order.append(event["message_id"])
    page = {
        "events": [
            {"sequence": 1, "payload": {"message_id": "first"}},
            {"sequence": 2, "payload": {"message_id": "second"}},
        ]
    }
    assert persist_provider_page(page, fanout, lambda ids: order.append(ids)) == 2
    assert order == ["first", "second", [1, 2]]


def test_failed_destination_write_never_acknowledges_source():
    fanout, ack = Mock(), Mock()
    fanout.persist.side_effect = OSError("storage unavailable")
    with pytest.raises(OSError):
        persist_provider_page({"events": [{"sequence": 1, "payload": {}}]}, fanout, ack)
    ack.assert_not_called()


def test_invalid_later_record_does_not_partially_write_page():
    fanout, ack = Mock(), Mock()
    with pytest.raises(ValueError):
        persist_provider_page(
            {
                "events": [
                    {"sequence": 1, "payload": {}},
                    {"sequence": True, "payload": {}},
                ]
            },
            fanout,
            ack,
        )
    fanout.persist.assert_not_called()
    ack.assert_not_called()

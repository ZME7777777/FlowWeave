from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.cli_intake import deliver_cli_event
from flowweave.shared.errors import DomainError


def event():
    return {
        "type": "im.message.receive_v1",
        "chat_type": "group",
        "message_type": "text",
        "chat_id": "oc_sample",
        "message_id": "om_sample",
        "content": "ERROR example",
        "sender_type": "user",
        "create_time": "1000000",
        "event_id": "delivery-a",
    }


def test_passes_trusted_space_and_source_message_identity():
    payload = event()
    payload["space_id"] = "attacker-selected-space"
    with patch(
        "flowweave.modules.response_spaces.application.cli_intake.ingest_feishu_message",
        return_value={"accepted": True},
    ) as ingest:
        deliver_cli_event(Mock(), "authorized-space", payload)
    assert ingest.call_args.kwargs["space_id"] == "authorized-space"
    assert ingest.call_args.kwargs["source_message_id"] == "om_sample"
    assert ingest.call_args.kwargs["source_revision"] is None
    assert ingest.call_args.kwargs["normalized_content"] == "ERROR example"


def test_preserves_update_revision():
    payload = event()
    payload["update_time"] = "1000100"
    with patch(
        "flowweave.modules.response_spaces.application.cli_intake.ingest_feishu_message",
        return_value={"accepted": True},
    ) as ingest:
        deliver_cli_event(Mock(), "authorized-space", payload)
    assert ingest.call_args.kwargs["source_revision"] == "1000100"


def test_invalid_revision_cannot_reach_storage():
    payload = event()
    payload["update_time"] = {"invalid": True}
    with pytest.raises(DomainError):
        deliver_cli_event(Mock(), "authorized-space", payload)


def test_unsupported_message_not_delivered():
    payload = event()
    payload["chat_type"] = "p2p"
    assert deliver_cli_event(Mock(), "authorized-space", payload)["accepted"] is False

import pytest

from flowweave.modules.response_spaces.infrastructure.cli_events import parse_cli_message
from flowweave.modules.response_spaces.infrastructure.feishu_events import InvalidFeishuEvent


def sample():
    return {
        "type": "im.message.receive_v1",
        "chat_type": "group",
        "message_type": "text",
        "chat_id": "oc_test",
        "message_id": "om_test",
        "event_id": "delivery-test",
        "content": "ERROR {ordinary text}",
        "sender_type": "bot",
        "create_time": "1000000",
    }


def test_cli_content_is_already_text_and_identity_uses_message():
    result = parse_cli_message(sample())
    assert result.message_id == "om_test"
    assert result.content == "ERROR {ordinary text}"
    assert result.sender_type == "bot"


@pytest.mark.parametrize(
    "field,value",
    [("message_id", ""), ("chat_id", "../other"), ("content", {}), ("create_time", "invalid")],
)
def test_invalid_fields(field, value):
    event = sample()
    event[field] = value
    with pytest.raises(InvalidFeishuEvent):
        parse_cli_message(event)


def test_non_text_or_non_group_skipped():
    event = sample()
    event["message_type"] = "interactive"
    assert parse_cli_message(event) is None
    event = sample()
    event["chat_type"] = "p2p"
    assert parse_cli_message(event) is None

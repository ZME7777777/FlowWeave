from unittest.mock import Mock

import pytest

from flowweave.modules.response_spaces.infrastructure.sdk_receiver import persist_sdk_event


def envelope():
    return {
        "header": {"app_id": "cli_test", "event_type": "im.message.receive_v1"},
        "event": {
            "sender": {"sender_type": "user"},
            "message": {
                "chat_type": "group",
                "message_type": "text",
                "chat_id": "oc_test",
                "message_id": "om_test",
                "content": '{"text":"ERROR sample"}',
                "create_time": "1700000000000",
            },
        },
    }


def test_sdk_callback_preserves_original_event_and_normalizes_message():
    spool = Mock()
    original = envelope()
    persist_sdk_event(original, app_id="cli_test", spool=spool)
    payload = spool.append.call_args.args[1]
    assert payload["original_event"] == original
    assert payload["content"] == "ERROR sample"
    assert payload["message_id"] == "om_test"


def test_storage_failure_propagates_to_sdk_negative_acknowledgement():
    spool = Mock()
    spool.append.side_effect = OSError("storage unavailable")
    with pytest.raises(OSError):
        persist_sdk_event(envelope(), app_id="cli_test", spool=spool)


def test_wrong_application_never_enters_queue():
    spool = Mock()
    with pytest.raises(ValueError, match="identity"):
        persist_sdk_event(envelope(), app_id="cli_other", spool=spool)
    spool.append.assert_not_called()


def test_official_sdk_event_serialization_survives_durable_queue_reopen(tmp_path):
    import json

    import lark_oapi as lark
    from lark_oapi.api.im.v1 import P2ImMessageReceiveV1

    from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool

    original = envelope()
    original["schema"] = "2.0"
    original["header"]["event_id"] = "event-test"
    native = P2ImMessageReceiveV1(original)
    serialized = json.loads(lark.JSON.marshal(native))
    path = tmp_path / "source.sqlite3"
    spool = CliSpool(path)
    try:
        persist_sdk_event(serialized, app_id="cli_test", spool=spool)
    finally:
        spool.close()
    reopened = CliSpool(path)
    try:
        records = reopened.pending()
        assert len(records) == 1
        payload = records[0]["payload"]
        assert payload["message_id"] == "om_test"
        assert payload["original_event"]["header"]["event_id"] == "event-test"
        assert payload["original_event"]["header"]["app_id"] == "cli_test"
        assert payload["content"] == "ERROR sample"
        persist_sdk_event(serialized, app_id="cli_test", spool=reopened)
        assert len(reopened.pending()) == 1
    finally:
        reopened.close()


def test_separate_receiver_process_commits_before_worker_ack(tmp_path):
    import json
    import subprocess
    import sys

    from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool

    path = tmp_path / "source.sqlite3"
    consumer = CliSpool(path)
    script = """import json,sys
from pathlib import Path
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool
from flowweave.modules.response_spaces.infrastructure.sdk_receiver import persist_sdk_event
queue=CliSpool(Path(sys.argv[1]))
try:
 persist_sdk_event(json.loads(sys.stdin.read()),app_id='cli_test',spool=queue)
finally:
 queue.close()
"""
    try:
        result = subprocess.run(
            [sys.executable, "-c", script, str(path)],
            input=json.dumps(envelope()),
            text=True,
            capture_output=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        records = consumer.pending()
        assert len(records) == 1
        assert records[0]["payload"]["message_id"] == "om_test"
        consumer.acknowledge([records[0]["sequence"]])
        assert consumer.pending() == []
    finally:
        consumer.close()


def test_callback_authentication_metadata_is_not_agent_evidence():
    original = envelope()
    original["header"].update({"token": "private-token", "app_secret": "private-secret"})
    spool = Mock()
    persist_sdk_event(original, app_id="cli_test", spool=spool)
    saved = spool.append.call_args.args[1]
    assert "private-token" not in repr(saved)
    assert "private-secret" not in repr(saved)
    assert saved["original_event"]["header"]["app_id"] == "cli_test"
    assert original["header"]["token"] == "private-token"


def test_official_dispatcher_keeps_every_distinct_message_in_a_burst(tmp_path):
    import json

    import lark_oapi as lark

    from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool

    spool = CliSpool(tmp_path / "burst.sqlite3")

    def receive(native):
        persist_sdk_event(json.loads(lark.JSON.marshal(native)), app_id="cli_test", spool=spool)

    dispatcher = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(receive)
        .build()
    )
    try:
        for index in range(50):
            event = envelope()
            event["schema"] = "2.0"
            event["header"]["event_id"] = f"event-burst-{index}"
            event["event"]["message"]["message_id"] = f"om_burst_{index}"
            # Same business symptom still represents distinct source messages.
            dispatcher.do_without_validation(json.dumps(event).encode())
        rows = spool.pending(100)
        assert len(rows) == 50
        assert {row["payload"]["message_id"] for row in rows} == {
            f"om_burst_{index}" for index in range(50)
        }
        assert len({row["source_key"] for row in rows}) == 50
    finally:
        spool.close()


def test_diagnostics_count_success_and_failure_without_recording_payload(tmp_path):
    from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool
    from flowweave.modules.response_spaces.infrastructure.sdk_receiver import (
        receive_with_diagnostics,
    )

    spool = CliSpool(tmp_path / "diagnostics.sqlite3")
    try:
        receive_with_diagnostics(envelope(), app_id="cli_test", spool=spool)
        with pytest.raises(ValueError):
            receive_with_diagnostics(envelope(), app_id="cli_wrong", spool=spool)
        rows = dict(
            spool.connection.execute("SELECT category,count FROM receiver_diagnostics").fetchall()
        )
        assert rows == {"callback_entered": 2, "callback_persisted": 1, "callback_failed": 1}
        assert len(spool.pending()) == 1
        assert "ERROR sample" not in repr(rows)
        assert "cli_wrong" not in repr(rows)
    finally:
        spool.close()

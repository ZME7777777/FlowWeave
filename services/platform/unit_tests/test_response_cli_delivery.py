from flowweave.modules.response_spaces.infrastructure.cli_delivery import drain
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


def test_partial_failure_retains_unknown_delivery_on_restart(tmp_path):
    path = tmp_path / "queue.sqlite"
    spool = CliSpool(path)
    spool.append("a", {"message_id": "a"})
    spool.append("b", {"message_id": "b"})

    def deliver(payload):
        if payload["message_id"] == "b":
            raise TimeoutError()
        return {"accepted": True}

    result = drain(spool, deliver)
    assert result.acknowledged == 1 and result.deferred
    spool.close()
    spool = CliSpool(path)
    assert spool.pending()[0]["payload"]["message_id"] == "b"
    result = drain(spool, lambda _: {"accepted": True, "duplicate": True})
    assert result.acknowledged == 1 and not result.deferred
    assert spool.pending() == []
    spool.close()


def test_configuration_gap_is_not_acknowledged(tmp_path):
    spool = CliSpool(tmp_path / "queue.sqlite")
    spool.append("a", {"message_id": "a"})
    result = drain(spool, lambda _: {"accepted": False, "reason": "NO_ENABLED_TRIGGER"})
    assert result.deferred and result.acknowledged == 0
    assert len(spool.pending()) == 1
    spool.close()


def test_unsupported_event_can_be_acknowledged(tmp_path):
    spool = CliSpool(tmp_path / "queue.sqlite")
    spool.append("a", {"message_id": "a"})
    result = drain(spool, lambda _: {"accepted": False, "reason": "UNSUPPORTED_EVENT"})
    assert result.acknowledged == 1
    assert spool.pending() == []
    spool.close()


def test_ambiguous_response_retained(tmp_path):
    spool = CliSpool(tmp_path / "queue.sqlite")
    spool.append("a", {"message_id": "a"})
    result = drain(spool, lambda _: {"status": "ok"})
    assert result.deferred and result.acknowledged == 0
    spool.close()

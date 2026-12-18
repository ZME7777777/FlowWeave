import pytest

from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


def test_unacknowledged_events_survive_reopen(tmp_path):
    path = tmp_path / "collector.sqlite"
    spool = CliSpool(path)
    first = spool.append("source-a", {"message_id": "a"})
    second = spool.append("source-b", {"message_id": "b"})
    assert spool.append("source-a", {"message_id": "a"}) == first
    spool.close()
    spool = CliSpool(path)
    assert [item["sequence"] for item in spool.pending()] == [first, second]
    spool.acknowledge([second])
    spool.close()
    spool = CliSpool(path)
    assert [item["sequence"] for item in spool.pending()] == [first]
    spool.acknowledge([first, second])
    assert spool.pending() == []
    spool.close()


def test_source_collision_retains_original(tmp_path):
    spool = CliSpool(tmp_path / "collector.sqlite")
    spool.append("source-a", {"text": "original"})
    with pytest.raises(ValueError, match="different"):
        spool.append("source-a", {"text": "changed"})
    assert spool.pending()[0]["payload"] == {"text": "original"}
    spool.close()


def test_rejects_symlink_and_public_file(tmp_path):
    target = tmp_path / "target"
    target.touch(mode=0o600)
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(ValueError):
        CliSpool(link)
    target.chmod(0o644)
    with pytest.raises(ValueError):
        CliSpool(target)


def test_retry_with_reordered_fields_retains_original_delivery(tmp_path):
    spool = CliSpool(tmp_path / "reordered.sqlite")
    try:
        first = spool.append("source", {"message_id": "one", "nested": {"b": 2, "a": 1}})
        again = spool.append("source", {"nested": {"a": 1, "b": 2}, "message_id": "one"})
        assert again == first
        assert len(spool.pending()) == 1
    finally:
        spool.close()


def test_legacy_unsorted_queue_accepts_equivalent_retry(tmp_path):
    spool = CliSpool(tmp_path / "legacy.sqlite")
    try:
        spool.connection.execute(
            "INSERT INTO deliveries(source_key,payload) VALUES (?,?)",
            ("legacy", '{"z":2,"a":1}'),
        )
        spool.connection.commit()
        sequence = spool.pending()[0]["sequence"]
        assert spool.append("legacy", {"a": 1, "z": 2}) == sequence
        assert len(spool.pending()) == 1
    finally:
        spool.close()

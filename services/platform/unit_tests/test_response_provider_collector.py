import hashlib
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool
from flowweave.modules.response_spaces.infrastructure.provider_collector import collect_cycle


def test_pending_source_events_are_replayed_without_opening_another_subscription(tmp_path):
    tmp_path.chmod(0o700)
    key = hashlib.sha256(b"manager:cli_test").hexdigest()
    spool = CliSpool(tmp_path / (key + ".sqlite3"))
    spool.append("source", {"message_id": "om_pending"})
    spool.close()
    provider = Mock()
    provider.settings = SimpleNamespace(
        response_collector_app_id="cli_test",
        response_collector_spool_root=str(tmp_path),
        sandbox_manager_scope="manager",
    )
    with patch(
        "flowweave.modules.response_spaces.infrastructure.provider_collector.consume_collector_source"
    ) as consume:
        first = collect_cycle(provider, Mock(), app_id="cli_test")
        second = collect_cycle(provider, Mock(), app_id="cli_test")
    consume.assert_not_called()
    assert first == second
    assert first["listener"] is None
    assert first["events"][0]["payload"]["message_id"] == "om_pending"
    spool = CliSpool(tmp_path / (key + ".sqlite3"))
    try:
        assert len(spool.pending()) == 1
    finally:
        spool.close()


def test_explicit_ack_is_durable_idempotent_and_preserves_unacknowledged_events(tmp_path):
    from flowweave.modules.response_spaces.infrastructure.provider_collector import (
        acknowledge_events,
    )

    tmp_path.chmod(0o700)
    key = hashlib.sha256(b"manager:cli_test").hexdigest()
    path = tmp_path / (key + ".sqlite3")
    spool = CliSpool(path)
    first = spool.append("first", {"message_id": "om_first"})
    spool.append("second", {"message_id": "om_second"})
    spool.close()
    provider = Mock()
    provider.settings = SimpleNamespace(
        response_collector_app_id="cli_test",
        response_collector_spool_root=str(tmp_path),
        sandbox_manager_scope="manager",
    )
    for _ in range(2):
        assert acknowledge_events(provider, app_id="cli_test", sequences=[first]) == {
            "acknowledged": True
        }
    spool = CliSpool(path)
    try:
        assert [item["payload"]["message_id"] for item in spool.pending()] == ["om_second"]
    finally:
        spool.close()


def test_empty_queue_collects_and_persists_before_returning(tmp_path):
    from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult

    tmp_path.chmod(0o700)
    provider = Mock()
    provider.settings = SimpleNamespace(
        response_collector_app_id="cli_test",
        response_collector_spool_root=str(tmp_path),
        sandbox_manager_scope="manager",
        response_workspace_environment_version_id="published-version",
    )
    event = {"chat_id": "oc_test", "message_id": "om_new", "content": "ERROR"}

    def consume(provider_arg, resource, deliver, stop, **options):
        assert provider_arg is provider
        assert options["environment_version_id"] == "published-version"
        deliver(event)
        return ListenerResult(True, 1, 0, "EXITED")

    with (
        patch(
            "flowweave.modules.response_spaces.infrastructure.provider_collector.consume_collector_source",
            side_effect=consume,
        ) as source,
        patch(
            "flowweave.modules.response_spaces.infrastructure.provider_collector.verify_cli_application"
        ),
    ):
        result = collect_cycle(provider, Mock(), app_id="cli_test")
        replay = collect_cycle(provider, Mock(), app_id="cli_test")
    source.assert_called_once()
    assert result["listener"]["received"] == 1
    assert result["events"][0]["payload"] == event
    assert replay["events"] == result["events"]


def test_ambiguous_collection_failure_survives_restart_and_blocks_new_source(tmp_path):
    import pytest

    from flowweave.shared.errors import DomainError

    tmp_path.chmod(0o700)
    provider = Mock()
    provider.settings = SimpleNamespace(
        response_collector_app_id="cli_test",
        response_collector_spool_root=str(tmp_path),
        sandbox_manager_scope="manager",
        response_workspace_environment_version_id="published-version",
    )
    with (
        patch(
            "flowweave.modules.response_spaces.infrastructure.provider_collector.consume_collector_source",
            side_effect=RuntimeError("remote outcome unknown"),
        ) as source,
        patch(
            "flowweave.modules.response_spaces.infrastructure.provider_collector.verify_cli_application"
        ),
    ):
        with pytest.raises(RuntimeError):
            collect_cycle(provider, Mock(), app_id="cli_test")
        with pytest.raises(DomainError) as failure:
            collect_cycle(provider, Mock(), app_id="cli_test")
    source.assert_called_once()
    assert failure.value.code == "RESPONSE_COLLECTOR_FENCE_REQUIRED"
    assert len(list(tmp_path.glob("*.active"))) == 1


def test_invalid_duration_cannot_leave_a_false_active_marker(tmp_path):
    import pytest

    tmp_path.chmod(0o700)
    provider = Mock()
    provider.settings = SimpleNamespace(
        response_collector_app_id="cli_test",
        response_collector_spool_root=str(tmp_path),
        sandbox_manager_scope="manager",
    )
    with patch(
        "flowweave.modules.response_spaces.infrastructure.provider_collector.consume_collector_source"
    ) as source:
        for duration in (0, 61, True, 1.5):
            with pytest.raises(ValueError):
                collect_cycle(provider, Mock(), app_id="cli_test", timeout_seconds=duration)
    source.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_contending_collection_cannot_start_second_source(tmp_path):
    import fcntl

    import pytest

    from flowweave.shared.errors import DomainError

    tmp_path.chmod(0o700)
    key = hashlib.sha256(b"manager:cli_test").hexdigest()
    provider = Mock()
    provider.settings = SimpleNamespace(
        response_collector_app_id="cli_test",
        response_collector_spool_root=str(tmp_path),
        sandbox_manager_scope="manager",
    )
    with (tmp_path / (key + ".lock")).open("a") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with patch(
            "flowweave.modules.response_spaces.infrastructure.provider_collector.consume_collector_source"
        ) as source:
            with pytest.raises(DomainError) as failure:
                collect_cycle(provider, Mock(), app_id="cli_test")
        assert failure.value.code == "RESPONSE_COLLECTOR_BUSY"
        source.assert_not_called()
    assert not list(tmp_path.glob("*.active"))


def test_wrong_app_cannot_read_or_ack_another_source_queue(tmp_path):
    import pytest

    from flowweave.modules.response_spaces.infrastructure.provider_collector import (
        acknowledge_events,
    )
    from flowweave.shared.errors import DomainError

    provider = Mock()
    provider.settings = SimpleNamespace(response_collector_app_id="cli_owned")
    with pytest.raises(DomainError) as failure:
        collect_cycle(provider, Mock(), app_id="cli_other")
    assert failure.value.code == "RESPONSE_COLLECTOR_APP_MISMATCH"
    with pytest.raises(DomainError):
        acknowledge_events(provider, app_id="cli_other", sequences=[1])
    assert list(tmp_path.iterdir()) == []


def test_cli_identity_mismatch_blocks_subscription_without_logging_credentials():
    import subprocess

    import pytest

    from flowweave.modules.response_spaces.infrastructure.provider_collector import (
        verify_cli_application,
    )
    from flowweave.shared.errors import DomainError

    provider = Mock()
    provider.settings.response_workspace_environment_version_id = "version"
    with (
        patch(
            "flowweave.modules.response_spaces.infrastructure.collector_target.collector_execution_prefix",
            return_value=["docker", "exec", "-i", "verified-container"],
        ),
        patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(
                [], 0, '{"apps":[{"app_id":"cli_other"}]}', "private diagnostics"
            ),
        ),
    ):
        with pytest.raises(DomainError) as failure:
            verify_cli_application(provider, Mock(), app_id="cli_expected")
    assert failure.value.code == "RESPONSE_COLLECTOR_APP_IDENTITY_MISMATCH"
    assert "private" not in str(failure.value)


def test_returned_startup_failure_clears_marker_after_supervisor_reaped(tmp_path):
    from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult
    from flowweave.modules.response_spaces.infrastructure.provider_collector import collect_cycle

    tmp_path.chmod(0o700)
    provider = Mock()
    provider.settings = SimpleNamespace(
        response_collector_app_id="cli_test",
        response_collector_spool_root=str(tmp_path),
        sandbox_manager_scope="manager",
        response_workspace_environment_version_id="version",
    )
    result_value = ListenerResult(ready=False, received=0, exit_code=2, reason="STARTUP_FAILED")
    with (
        patch(
            "flowweave.modules.response_spaces.infrastructure.provider_collector.verify_cli_application"
        ),
        patch(
            "flowweave.modules.response_spaces.infrastructure.provider_collector.consume_collector_source",
            return_value=result_value,
        ) as consume,
    ):
        result = collect_cycle(provider, Mock(), app_id="cli_test")
        retried = collect_cycle(provider, Mock(), app_id="cli_test")
    assert result["listener"]["reason"] == "STARTUP_FAILED"
    assert retried["listener"]["reason"] == "STARTUP_FAILED"
    assert consume.call_count == 2
    assert not list(tmp_path.glob("*.active"))

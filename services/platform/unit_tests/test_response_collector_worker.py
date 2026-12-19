import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.bootstrap.settings import Settings
from flowweave.modules.response_spaces.application.collector_worker import build_collector_runner


def test_unconfigured_source_keeps_worker_collector_disabled():
    container = SimpleNamespace(settings=Settings(_env_file=None))
    assert build_collector_runner(container) is None


def test_enabled_source_requires_remote_provider():
    container = SimpleNamespace(
        settings=Settings(
            _env_file=None,
            response_collector_app_id="cli_test",
            response_workspace_environment_version_id="published-version",
            docker_controller_mode="local",
        )
    )
    with pytest.raises(ValueError, match="remote Runtime Provider"):
        build_collector_runner(container)


def test_cancelled_runner_makes_no_database_or_source_requests(tmp_path):
    container = SimpleNamespace(
        settings=Settings(
            _env_file=None,
            response_collector_app_id="cli_test",
            response_workspace_environment_version_id="published-version",
            docker_controller_mode="remote",
            workspace_root=tmp_path,
            docker_controller_worker_api_key="worker-only-key",
        ),
        http_transport=Mock(),
        database=Mock(),
        metrics=Mock(),
    )
    stop = threading.Event()
    stop.set()
    with patch(
        "flowweave.modules.response_spaces.application.collector_worker.DockerControllerClient"
    ) as client:
        build_collector_runner(container)(stop)
    container.database.blocking_sessions.assert_not_called()
    client.return_value.post.assert_not_called()
    assert client.call_args.args[0].docker_controller_api_key == "worker-only-key"


def test_running_collector_persists_source_then_reports_deferred_delivery(tmp_path):
    from contextlib import nullcontext

    from flowweave.modules.response_spaces.infrastructure.cli_delivery import DeliveryResult

    container = SimpleNamespace(
        settings=Settings(
            _env_file=None,
            response_collector_app_id="cli_test",
            response_workspace_environment_version_id="published-version",
            docker_controller_mode="remote",
            workspace_root=tmp_path,
            docker_controller_worker_api_key="worker-only-key",
        ),
        http_transport=Mock(),
        database=Mock(),
        metrics=Mock(),
    )
    stop = threading.Event()
    db = Mock()
    container.database.blocking_sessions.return_value = nullcontext(db)
    binding = SimpleNamespace(
        owner_user_id="00000000-0000-0000-0000-000000000001",
        space_id="00000000-0000-0000-0000-000000000002",
        chat_ids=frozenset({"oc_test"}),
    )
    prefix = "flowweave.modules.response_spaces.application.collector_worker."
    order = []
    fanout = Mock()
    fanout.flush.side_effect = lambda: (
        order.append("flush") or {binding.space_id: DeliveryResult(0, True)}
    )

    def collect(*args):
        order.append("collect")
        stop.set()

    with (
        patch(prefix + "DockerControllerClient"),
        patch(prefix + "tenant_bypass", return_value=nullcontext()),
        patch(prefix + "bindings_for_application", return_value=(binding,)),
        patch(prefix + "collector_resource_payload", return_value={"id": "runtime"}),
        patch(prefix + "TerminalFanout", return_value=fanout),
        patch(prefix + "collect_provider_page", side_effect=collect) as source,
    ):
        build_collector_runner(container)(stop)
    assert order == ["flush", "collect", "flush"]
    source.assert_called_once()
    db.commit.assert_called_once()
    container.metrics.gauge.assert_called_once_with("flowweave_response_collector_failed", 1)


def test_worker_preserves_role_scoped_key_in_generic_client_field(tmp_path):
    container = SimpleNamespace(
        settings=Settings(
            _env_file=None,
            response_collector_app_id="cli_test",
            response_workspace_environment_version_id="published-version",
            docker_controller_mode="remote",
            workspace_root=tmp_path,
            docker_controller_api_key="deployment-worker-principal",
            docker_controller_worker_api_key="",
        ),
        http_transport=Mock(),
        database=Mock(),
        metrics=Mock(),
    )
    stop = threading.Event()
    stop.set()
    with patch(
        "flowweave.modules.response_spaces.application.collector_worker.DockerControllerClient"
    ) as client:
        build_collector_runner(container)(stop)
    assert client.call_args.args[0].docker_controller_api_key == "deployment-worker-principal"
    client.return_value.post.assert_not_called()


def test_collector_failure_uses_capped_cancellable_backoff(tmp_path):
    container = SimpleNamespace(
        settings=Settings(
            _env_file=None,
            response_collector_app_id="cli_test",
            response_workspace_environment_version_id="version",
            docker_controller_mode="remote",
            workspace_root=tmp_path,
        ),
        http_transport=Mock(),
        database=Mock(),
        metrics=Mock(),
    )
    stop = Mock()
    stop.is_set.side_effect = [False, False, False, False, True]
    stop.wait.side_effect = [None, None, None, None]
    prefix = "flowweave.modules.response_spaces.application.collector_worker."
    with (
        patch(prefix + "DockerControllerClient"),
        patch(prefix + "bindings_for_application", side_effect=RuntimeError("private")),
        patch(prefix + "tenant_bypass"),
        patch.object(container.database, "blocking_sessions", create=True) as sessions,
    ):
        sessions.return_value.__enter__.return_value = Mock()
        build_collector_runner(container)(stop)
    assert [call.args[0] for call in stop.wait.call_args_list] == [4, 8, 16, 32]

from types import SimpleNamespace

import pytest

from flowweave.modules.response_spaces.infrastructure.collector_target import (
    validate_collector_resource,
)
from flowweave.shared.errors import DomainError

VERSION = "00000000-0000-0000-0000-000000000001"
ENVIRONMENT = "00000000-0000-0000-0000-000000000002"


def target():
    return SimpleNamespace(
        kind="AGENT_RUNTIME",
        owner_type="AGENT_WORKSPACE",
        spec_json={
            "runtime_allocation_relative": ".agent-workspaces/response-spaces",
            "environment_id": ENVIRONMENT,
            "environment_version_id": VERSION,
        },
    )


def test_response_target_requires_frozen_terminal_identity():
    validate_collector_resource(target(), environment_version_id=VERSION)


@pytest.mark.parametrize(
    "field,value",
    [
        ("runtime_allocation_relative", ".agent-workspaces/platform-default"),
        ("runtime_allocation_relative", ".agent-workspaces/response-spaces/other"),
        ("environment_id", ""),
        ("environment_version_id", ENVIRONMENT),
    ],
)
def test_wrong_allocation_or_terminal_version_rejected(field, value):
    resource = target()
    resource.spec_json[field] = value
    with pytest.raises(DomainError):
        validate_collector_resource(resource, environment_version_id=VERSION)


@pytest.mark.parametrize("field,value", [("kind", "SETUP"), ("owner_type", "FLOW_RUN")])
def test_other_resource_kinds_rejected(field, value):
    resource = target()
    setattr(resource, field, value)
    with pytest.raises(DomainError):
        validate_collector_resource(resource, environment_version_id=VERSION)


def test_resolve_uses_verified_immutable_container_identity():
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        resolve_collector_container,
    )

    resource = target()
    resource.backend_resource_name = "fw-sbx-test"
    observation = SimpleNamespace(state="RUNNING", resource_identifier="immutable-id")
    provider = Mock()
    provider.inspect.return_value = observation
    assert (
        resolve_collector_container(provider, resource, environment_version_id=VERSION)
        == "immutable-id"
    )
    provider.inspect.assert_called_once_with("fw-sbx-test")
    provider._verify_resource_contract.assert_called_once_with(observation, resource)


@pytest.mark.parametrize(
    "observation",
    [
        None,
        SimpleNamespace(state="EXITED", resource_identifier="old-id"),
        SimpleNamespace(state="RUNNING", resource_identifier=""),
    ],
)
def test_missing_stopped_or_unidentified_container_rejected(observation):
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        resolve_collector_container,
    )

    resource = target()
    resource.backend_resource_name = "fw-sbx-test"
    provider = Mock()
    provider.inspect.return_value = observation
    with pytest.raises(DomainError):
        resolve_collector_container(provider, resource, environment_version_id=VERSION)


def test_contract_mismatch_cannot_return_container_identity():
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        resolve_collector_container,
    )

    resource = target()
    resource.backend_resource_name = "fw-sbx-test"
    provider = Mock()
    provider.inspect.return_value = SimpleNamespace(
        state="RUNNING", resource_identifier="other-container"
    )
    provider._verify_resource_contract.side_effect = DomainError(
        "SANDBOX_RESOURCE_CONFLICT", "mismatch", 409
    )
    with pytest.raises(DomainError):
        resolve_collector_container(provider, resource, environment_version_id=VERSION)


def test_lowercase_state_is_not_provider_running_contract():
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        resolve_collector_container,
    )

    resource = target()
    resource.backend_resource_name = "fw-sbx-test"
    provider = Mock()
    provider.inspect.return_value = SimpleNamespace(
        state="running", resource_identifier="container-id"
    )
    with pytest.raises(DomainError):
        resolve_collector_container(provider, resource, environment_version_id=VERSION)
    provider._verify_resource_contract.assert_not_called()


def test_execution_prefix_uses_verified_id_without_shell_or_requested_command():
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        collector_execution_prefix,
    )

    resource = target()
    resource.backend_resource_name = "fw-sbx-test"
    provider = Mock()
    provider.settings = SimpleNamespace(docker_controller_mode="local", docker_binary="docker")
    provider.inspect.return_value = SimpleNamespace(
        state="RUNNING", resource_identifier="immutable-container-id"
    )
    assert collector_execution_prefix(provider, resource, environment_version_id=VERSION) == [
        "docker",
        "exec",
        "-i",
        "immutable-container-id",
    ]


def test_remote_worker_cannot_build_docker_execution_prefix():
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        collector_execution_prefix,
    )

    provider = Mock()
    provider.settings = SimpleNamespace(docker_controller_mode="remote")
    with pytest.raises(DomainError):
        collector_execution_prefix(provider, target(), environment_version_id=VERSION)
    provider.inspect.assert_not_called()


def test_provider_source_executes_only_after_target_resolution():
    import threading
    from unittest.mock import Mock, patch

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        consume_collector_source,
    )

    provider = Mock()
    provider.settings = SimpleNamespace(docker_controller_mode="local", docker_binary="docker")
    provider.inspect.return_value = SimpleNamespace(
        state="RUNNING", resource_identifier="immutable-id"
    )
    resource = target()
    resource.backend_resource_name = "fw-sbx-test"
    deliver, stop = Mock(), threading.Event()
    with patch("flowweave.modules.response_spaces.infrastructure.cli_listener.consume") as consume:
        result = consume_collector_source(
            provider,
            resource,
            deliver,
            stop,
            environment_version_id=VERSION,
            timeout_seconds=30,
        )
    assert result is consume.return_value
    consume.assert_called_once_with(
        ["docker", "exec", "-i", "immutable-id"], deliver, stop, timeout_seconds=30, supervised=True
    )
    provider._verify_resource_contract.assert_called_once()


def test_cancelled_provider_source_never_resolves_or_starts():
    import threading
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        consume_collector_source,
    )

    provider, stop = Mock(), threading.Event()
    stop.set()
    result = consume_collector_source(
        provider, target(), Mock(), stop, environment_version_id=VERSION
    )
    assert result.reason == "STOPPED"
    provider.inspect.assert_not_called()


@pytest.mark.parametrize("duration", [0, 301, True, 1.5])
def test_invalid_duration_rejected_before_provider_access(duration):
    import threading
    from unittest.mock import Mock

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        consume_collector_source,
    )

    provider = Mock()
    with pytest.raises(ValueError):
        consume_collector_source(
            provider,
            target(),
            Mock(),
            threading.Event(),
            environment_version_id=VERSION,
            timeout_seconds=duration,
        )
    provider.inspect.assert_not_called()


@pytest.mark.parametrize("confirmation", [False, None, 1])
def test_source_cycle_cannot_succeed_without_exact_fencing_confirmation(confirmation):
    from unittest.mock import Mock, patch

    from flowweave.modules.response_spaces.infrastructure.cli_listener import (
        ConsumerShutdownUnconfirmed,
    )
    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        consume_fenced_collector_source,
    )

    with patch(
        "flowweave.modules.response_spaces.infrastructure.collector_target.consume_collector_source"
    ):
        with pytest.raises(ConsumerShutdownUnconfirmed):
            consume_fenced_collector_source(
                Mock(),
                target(),
                Mock(),
                Mock(),
                environment_version_id=VERSION,
                confirm_source_stopped=lambda: confirmation,
            )


def test_source_delivery_failure_still_runs_fencing():
    from unittest.mock import Mock, patch

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        consume_fenced_collector_source,
    )

    fence = Mock(return_value=True)
    with patch(
        "flowweave.modules.response_spaces.infrastructure.collector_target.consume_collector_source",
        side_effect=RuntimeError("delivery failed"),
    ):
        with pytest.raises(RuntimeError, match="delivery failed"):
            consume_fenced_collector_source(
                Mock(),
                target(),
                Mock(),
                Mock(),
                environment_version_id=VERSION,
                confirm_source_stopped=fence,
            )
    fence.assert_called_once_with()

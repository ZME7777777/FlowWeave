"""Validate the frozen response Runtime before granting collector execution."""

from uuid import UUID

from flowweave.shared.errors import DomainError


def validate_collector_resource(resource, *, environment_version_id: str) -> None:
    """No shell, caller-selected directory or default Workspace fallback."""
    spec = resource.spec_json or {}
    try:
        version = str(UUID(environment_version_id))
        environment = str(UUID(str(spec.get("environment_id", ""))))
    except (ValueError, TypeError, AttributeError):
        raise DomainError(
            "RESPONSE_COLLECTOR_TARGET_INVALID", "采集目标的环境身份无效", 409
        ) from None
    if (
        resource.kind != "AGENT_RUNTIME"
        or resource.owner_type != "AGENT_WORKSPACE"
        or spec.get("runtime_allocation_relative") != ".agent-workspaces/response-spaces"
        or spec.get("environment_version_id") != version
        or not environment
    ):
        raise DomainError(
            "RESPONSE_COLLECTOR_TARGET_INVALID", "采集目标不是指定的响应空间运行环境", 409
        )


def resolve_collector_container(provider, resource, *, environment_version_id: str) -> str:
    """Resolve only a running, immutable, contract-matching physical container."""
    validate_collector_resource(resource, environment_version_id=environment_version_id)
    observation = provider.inspect(resource.backend_resource_name)
    if observation is None or observation.state != "RUNNING":
        raise DomainError("RESPONSE_COLLECTOR_TARGET_UNAVAILABLE", "响应空间运行环境尚未就绪", 409)
    provider._verify_resource_contract(observation, resource)
    if not observation.resource_identifier:
        raise DomainError("RESPONSE_COLLECTOR_TARGET_UNAVAILABLE", "采集目标缺少容器身份", 409)
    return observation.resource_identifier


def collector_execution_prefix(provider, resource, *, environment_version_id: str) -> list[str]:
    """Provider-only argv; the listener appends its fixed bounded CLI command.

    Do not grant this operation to API clients or return the argv to Worker.
    Docker access remains within the Runtime Provider process.
    """
    if provider.settings.docker_controller_mode != "local":
        raise DomainError(
            "RESPONSE_COLLECTOR_PROVIDER_REQUIRED", "采集命令只能在运行环境提供方执行", 409
        )
    identifier = resolve_collector_container(
        provider, resource, environment_version_id=environment_version_id
    )
    return [provider.settings.docker_binary, "exec", "-i", identifier]


def consume_collector_source(
    provider, resource, deliver, stop, *, environment_version_id: str, timeout_seconds: int = 60
):
    """Execute one bounded source cycle within the owning Provider.

    Remote process fencing remains the calling Provider lifecycle's obligation;
    a completed local relay alone must never release its subscription lease.
    """
    from flowweave.modules.response_spaces.infrastructure.cli_listener import (
        ListenerResult,
        consume,
    )

    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 300:
        raise ValueError("Invalid collector execution duration")
    if stop.is_set():
        return ListenerResult(False, 0, 0, "STOPPED")
    prefix = collector_execution_prefix(
        provider, resource, environment_version_id=environment_version_id
    )
    options = {}
    profile = getattr(provider.settings, "response_collector_cli_profile", "")
    if isinstance(profile, str) and profile:
        options["cli_profile"] = profile
    return consume(
        prefix, deliver, stop, timeout_seconds=timeout_seconds, supervised=True, **options
    )


def consume_fenced_collector_source(
    provider,
    resource,
    deliver,
    stop,
    *,
    environment_version_id: str,
    confirm_source_stopped,
    timeout_seconds: int = 60,
):
    """Never report a successful source cycle before remote termination is proven."""
    from flowweave.modules.response_spaces.infrastructure.cli_listener import (
        ConsumerShutdownUnconfirmed,
    )

    if not callable(confirm_source_stopped):
        raise ValueError("A Provider source fencing operation is required")
    try:
        return consume_collector_source(
            provider,
            resource,
            deliver,
            stop,
            environment_version_id=environment_version_id,
            timeout_seconds=timeout_seconds,
        )
    finally:
        try:
            confirmed = confirm_source_stopped() is True
        except Exception:
            confirmed = False
        if not confirmed:
            raise ConsumerShutdownUnconfirmed("Provider could not confirm source termination")

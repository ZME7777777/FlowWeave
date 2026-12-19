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

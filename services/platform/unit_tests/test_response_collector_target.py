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

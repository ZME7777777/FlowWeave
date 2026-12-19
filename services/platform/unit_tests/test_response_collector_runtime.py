from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

from flowweave.modules.response_spaces.application.collector_runtime import (
    collector_resource_payload,
)

VERSION = "00000000-0000-0000-0000-000000000001"


def test_missing_active_runtime_does_not_invent_a_source():
    db = Mock()
    db.scalar.return_value = None
    assert collector_resource_payload(db, environment_version_id=VERSION) is None
    query = str(db.scalar.call_args.args[0])
    assert "managed_sandboxes.generation = agent_workspace_runtimes.active_generation" in query
    assert "agent_workspaces.scope_key" in query


def test_source_payload_is_frozen_identity_without_startup_secret():
    db = Mock()
    db.scalar.return_value = SimpleNamespace(
        id="resource",
        kind="AGENT_RUNTIME",
        owner_type="AGENT_WORKSPACE",
        owner_id="workspace",
        backend_resource_name="fw-sbx-test",
        image_reference="sha256:" + "a" * 64,
        created_at=datetime.now(UTC),
        spec_json={
            "runtime_allocation_relative": ".agent-workspaces/response-spaces",
            "environment_id": "00000000-0000-0000-0000-000000000002",
            "environment_version_id": VERSION,
        },
    )
    payload = collector_resource_payload(db, environment_version_id=VERSION)
    assert payload["id"] == "resource"
    assert "runtime_secret_key" not in payload
    assert payload["spec"] is not db.scalar.return_value.spec_json

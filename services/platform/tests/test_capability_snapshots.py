from types import SimpleNamespace
from uuid import uuid4

import pytest

from flowweave.modules.agent_sessions.application.capability_snapshots import (
    clone_snapshot,
    read_snapshot,
    snapshot_fields,
)
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationCapability
from flowweave.shared.artifact_store import artifact_store_context
from flowweave.shared.errors import DomainError
from flowweave.shared.infrastructure.artifact_store import LocalArtifactStore


@pytest.fixture(autouse=True)
def database():
    yield


@pytest.mark.parametrize("kind", ["SKILL", "MCP", "PLUGIN", "CONTEXT", "AGENT_DEFINITION", "HOOK"])
def test_snapshot_assets_survive_catalog_deletion_and_detect_tampering(tmp_path, kind):
    store = LocalArtifactStore(tmp_path)
    store.put("catalog/package", b"package")
    store.put("catalog/dependency", b"dependency")
    owner, version = str(uuid4()), str(uuid4())
    material = {
        "capability_type": kind,
        "capability_key": "test",
        "capability_version_id": version,
        "digest": "a" * 64,
        "storage_key": "catalog/package",
        "dependency_storage_key": "catalog/dependency",
    }
    with artifact_store_context(store):
        fields = snapshot_fields(owner, material)
        row = AgentConversationCapability(
            binding_id=owner,
            capability_version_id=version,
            capability_type=kind,
            capability_key="test",
            digest="a" * 64,
            position=0,
            **fields,
        )
        store.delete("catalog/package")
        store.delete("catalog/dependency")
        frozen = read_snapshot(row)
        assert store.read(frozen["storage_key"]) == b"package"
        assert store.read(frozen["dependency_storage_key"]) == b"dependency"
        row.frozen_snapshot_json["material"]["capability_key"] = "changed"
        with pytest.raises(DomainError, match="快照"):
            read_snapshot(row)


def test_clone_uses_snapshot_after_catalog_is_gone(tmp_path):
    store = LocalArtifactStore(tmp_path)
    owner, target, version = str(uuid4()), str(uuid4()), str(uuid4())
    store.put("catalog/package", b"content")
    material = {
        "capability_type": "PLUGIN",
        "capability_key": "test",
        "capability_version_id": version,
        "digest": "b" * 64,
        "storage_key": "catalog/package",
    }
    with artifact_store_context(store):
        row = AgentConversationCapability(
            binding_id=owner,
            capability_version_id=version,
            capability_type="PLUGIN",
            capability_key="test",
            digest="b" * 64,
            position=0,
            **snapshot_fields(owner, material),
        )
        store.delete("catalog/package")
        clone = clone_snapshot(SimpleNamespace(scalar=lambda _: None), row, target)
        frozen = clone["frozen_snapshot_json"]["material"]
        assert frozen["storage_key"].startswith(f"session-capabilities/{target}/")
        assert store.read(frozen["storage_key"]) == b"content"

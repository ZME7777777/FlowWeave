from uuid import uuid4

import pytest

from flowweave.modules.agent_sessions.application.capability_snapshots import (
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


def test_snapshot_assets_survive_catalog_deletion_and_detect_tampering(tmp_path):
    store = LocalArtifactStore(tmp_path)
    store.put("catalog/package", b"package")
    store.put("catalog/dependency", b"dependency")
    owner, version = str(uuid4()), str(uuid4())
    material = {
        "capability_type": "SKILL",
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
            capability_type="SKILL",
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

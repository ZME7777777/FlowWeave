from uuid import uuid4

from sqlalchemy import select

from flowweave.modules.agent_sessions.application.capability_snapshots import (
    published_snapshot_fields,
)
from flowweave.modules.agent_sessions.application.runtime_config import config_from_binding
from flowweave.modules.catalog.public import resolve_version
from flowweave.modules.users.application.security import tenant_user
from flowweave.shared.artifact_store import artifact_store_context
from flowweave.shared.models import (
    AgentConversationBinding,
    AgentConversationCapability,
    AgentWorkDirectory,
    AgentWorkspace,
    AgentWorkspaceCapability,
    CapabilityVersion,
)


def test_live_session_survives_catalog_version_deletion(
    client, db_session_factory, skill_capability, container
):
    version_id = skill_capability["capability_id"]
    # Use the container-bound artifact store that holds the real imported ZIP.

    # The endpoint deletion exercises the real transaction and Blob lifecycle;
    # snapshot data created during registration is read with the same store.
    binding_id = str(uuid4())
    with db_session_factory() as db:
        published = resolve_version(db, version_id)
        workspace_id = str(uuid4())
        db.add(AgentWorkspace(id=workspace_id, scope_key=f"defaults:{workspace_id}"))
        db.add(
            AgentWorkspaceCapability(
                workspace_id=workspace_id,
                capability_version_id=version_id,
                capability_type="SKILL",
                capability_key=published.package.capability_key,
                digest=published.version.digest,
                position=0,
            )
        )
        directory_id = str(uuid4())
        db.add(
            AgentWorkDirectory(
                id=directory_id,
                workspace_id=workspace_id,
                display_name="defaults",
                session_capability_ids_json=[version_id, "keep-other"],
                session_credential_ids_json=["keep-credential"],
            )
        )
        db.add(
            AgentConversationBinding(
                id=binding_id,
                runtime_session_id=str(uuid4()),
                host_kind="AGENT_WORKSPACE",
                host_id=str(uuid4()),
                conversation_scope_id=str(uuid4()),
                openhands_conversation_id=str(uuid4()),
                lifecycle="ACTIVE",
                create_idempotency_key=f"snapshot-test:{binding_id}",
            )
        )
        db.add(
            AgentConversationCapability(
                binding_id=binding_id,
                capability_version_id=version_id,
                capability_type="SKILL",
                capability_key=published.package.capability_key,
                digest=published.version.digest,
                position=0,
            )
        )
        db.commit()
    result = client.delete(f"/api/v1/capabilities/{version_id}")
    assert result.status_code == 204, result.text
    with db_session_factory() as db:
        assert db.get(CapabilityVersion, version_id) is None
        assert (
            db.scalar(
                select(AgentWorkspaceCapability).where(
                    AgentWorkspaceCapability.workspace_id == workspace_id
                )
            )
            is None
        )
        directory = db.get(AgentWorkDirectory, directory_id)
        assert directory.session_capability_ids_json == ["keep-other"]
        assert directory.session_credential_ids_json == ["keep-credential"]
        row = db.scalar(
            select(AgentConversationCapability).where(
                AgentConversationCapability.binding_id == binding_id
            )
        )
        assert row.frozen_snapshot_json["material"]["capability_version_id"] == version_id
        assert row.frozen_snapshot_json["assets"]
        with artifact_store_context(container.artifact_store):
            config = config_from_binding(db, db.get(AgentConversationBinding, binding_id))
        assert config.capabilities[0].version_id == version_id
        assert (
            config.capabilities[0]
            .runtime_config["storage_key"]
            .startswith(f"session-capabilities/{binding_id}/")
        )


def test_other_owner_complete_snapshot_does_not_block_shared_catalog_delete(
    client, db_session_factory, skill_capability, container
):
    version_id = skill_capability["capability_id"]
    owner, binding_id = str(uuid4()), str(uuid4())
    with (
        artifact_store_context(container.artifact_store),
        tenant_user(owner),
        db_session_factory() as db,
    ):
        published = resolve_version(db, version_id)
        db.add(
            AgentConversationBinding(
                id=binding_id,
                runtime_session_id=str(uuid4()),
                host_kind="AGENT_WORKSPACE",
                host_id=str(uuid4()),
                conversation_scope_id=str(uuid4()),
                openhands_conversation_id=str(uuid4()),
                lifecycle="ACTIVE",
                create_idempotency_key=f"other-owner:{binding_id}",
            )
        )
        db.add(
            AgentConversationCapability(
                binding_id=binding_id,
                capability_version_id=version_id,
                capability_type="SKILL",
                capability_key=published.package.capability_key,
                digest=published.version.digest,
                position=0,
                **published_snapshot_fields(binding_id, published),
            )
        )
        db.commit()
    deleted = client.delete(f"/api/v1/capabilities/{version_id}")
    assert deleted.status_code == 204, deleted.text
    with (
        artifact_store_context(container.artifact_store),
        tenant_user(owner),
        db_session_factory() as db,
    ):
        assert config_from_binding(db, db.get(AgentConversationBinding, binding_id)).capabilities

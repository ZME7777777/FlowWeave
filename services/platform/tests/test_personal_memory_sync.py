from __future__ import annotations

from datetime import UTC, datetime, timedelta

from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.personal_assistant.application import hindsight, memory_sync
from flowweave.modules.personal_assistant.infrastructure.models import PersonalMemorySyncState
from flowweave.modules.users.application.security import USER_USER_ID, tenant_bypass, tenant_user
from flowweave.runtime.base import RuntimeEvent


def _binding(*, owner_user_id: str, identity: str) -> AgentConversationBinding:
    return AgentConversationBinding(
        owner_user_id=owner_user_id,
        runtime_session_id=f"runtime-{identity}",
        host_kind="AGENT_WORKSPACE",
        host_id=f"workspace-{identity}",
        conversation_scope_id=f"scope-{identity}",
        openhands_conversation_id=f"native-{identity}",
        create_idempotency_key=f"create-{identity}",
        lifecycle="ACTIVE",
    )


def test_memory_transcript_keeps_messages_and_excludes_product_protocol() -> None:
    lines, occurred_at = memory_sync._message_lines(
        (
            RuntimeEvent(
                cursor="user-1",
                event_type="MESSAGE",
                payload={
                    "source": "user",
                    "content": (
                        "Remember that I prefer Python\n---FLOWWEAVE_MESSAGE_CONTEXT_V6---\n{}"
                    ),
                    "timestamp": "2026-12-13T10:00:00Z",
                },
            ),
            RuntimeEvent(
                cursor="internal-1",
                event_type="MESSAGE",
                payload={"source": "user", "content": "[FLOWWEAVE_INTERNAL]\nhidden"},
            ),
            RuntimeEvent(
                cursor="assistant-1",
                event_type="MESSAGE",
                payload={"source": "assistant", "content": "I will use Python."},
            ),
        )
    )

    assert lines == [
        "User (2026-12-13T10:00:00Z, event_id=user-1): Remember that I prefer Python",
        "Assistant (event_id=assistant-1): I will use Python.",
    ]
    assert occurred_at == "2026-12-13T10:00:00Z"


def test_memory_sync_is_user_scoped_and_idempotent(
    db_session_factory, settings, monkeypatch
) -> None:
    captured: list[hindsight.HindsightDocument] = []
    monkeypatch.setattr(hindsight, "retain", lambda _settings, document: captured.append(document))
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            binding = _binding(owner_user_id=USER_USER_ID, identity="own")
            db.add(binding)
            db.flush()
            state = PersonalMemorySyncState(
                owner_user_id=USER_USER_ID,
                binding_id=binding.id,
                document_id=f"flowweave-conversation-{binding.id}",
            )
            db.add(state)
            db.commit()
        binding_id = binding.id
        claim = memory_sync.MemorySyncClaim(binding_id, USER_USER_ID)
        transcript = memory_sync.MemoryTranscript(
            content="User (event_id=user-1): Please remember this.",
            head_event_id="user-1",
            occurred_at="2026-12-13T10:00:00Z",
        )

        with tenant_bypass():
            assert memory_sync.sync_transcript(db, claim, transcript, settings) is True
        db.commit()
        with tenant_bypass():
            assert memory_sync.sync_transcript(db, claim, transcript, settings) is False

    assert len(captured) == 1
    document = captured[0]
    assert document.bank_id == f"flowweave-user-{USER_USER_ID}"
    assert document.document_id == f"flowweave-conversation-{binding_id}"
    assert document.metadata["flowweave_user_id"] == USER_USER_ID


def test_memory_claims_archived_and_provisioning_bindings(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            archived = _binding(owner_user_id=USER_USER_ID, identity="archived")
            archived.archived_at = datetime(2026, 12, 13, tzinfo=UTC)
            provisioning = _binding(owner_user_id=USER_USER_ID, identity="provisioning")
            provisioning.lifecycle = "PROVISIONING"
            db.add_all((archived, provisioning))
            db.commit()

        with tenant_bypass():
            claims = memory_sync.claim_due_bindings(db, interval_seconds=60, limit=10)
        db.commit()

    assert {(claim.binding_id, claim.owner_user_id) for claim in claims} == {
        (archived.id, USER_USER_ID),
        (provisioning.id, USER_USER_ID),
    }


def test_memory_claims_never_synced_bindings_before_due_checkpoints(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            due = _binding(owner_user_id=USER_USER_ID, identity="due")
            pending_initial = _binding(owner_user_id=USER_USER_ID, identity="initial")
            db.add_all((due, pending_initial))
            db.flush()
            db.add(
                PersonalMemorySyncState(
                    owner_user_id=USER_USER_ID,
                    binding_id=due.id,
                    document_id=f"flowweave-conversation-{due.id}",
                    sync_after=datetime.now(UTC) - timedelta(seconds=1),
                )
            )
            db.commit()

        with tenant_bypass():
            claims = memory_sync.claim_due_bindings(db, interval_seconds=60, limit=1)
        db.commit()

    assert claims == (memory_sync.MemorySyncClaim(pending_initial.id, USER_USER_ID),)

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.personal_assistant.application import hindsight, memory_sync, service
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantSignal,
    PersonalMemorySearchAudit,
    PersonalMemorySyncState,
)
from flowweave.modules.users.application.security import USER_USER_ID, tenant_bypass, tenant_user
from flowweave.runtime.base import RuntimeEvent, RuntimeEventBatch, RuntimeHandle
from flowweave.shared.errors import DomainError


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
    with db_session_factory() as db:
        with tenant_bypass():
            signal = db.scalar(select(PersonalAssistantSignal))
    assert signal is not None
    assert signal.source_binding_id == binding_id
    assert signal.source_event_id == "user-1"


def test_historical_event_backfill_queues_only_synced_formal_identities(
    db_session_factory,
) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            binding = _binding(owner_user_id=USER_USER_ID, identity="historical-event")
            db.add(binding)
            db.flush()
            db.add(
                PersonalMemorySyncState(
                    owner_user_id=USER_USER_ID,
                    binding_id=binding.id,
                    document_id=f"flowweave-conversation-{binding.id}",
                    state="SYNCED",
                    synced_head_event_id="formal-head",
                )
            )
            db.commit()
        with tenant_bypass():
            assert memory_sync.queue_historical_event_backfill(db, owner_user_id=USER_USER_ID) == 1
            assert memory_sync.queue_historical_event_backfill(db, owner_user_id=USER_USER_ID) == 0
        db.commit()
        with tenant_bypass():
            signals = list(db.scalars(select(PersonalAssistantSignal)))

    assert len(signals) == 1
    assert signals[0].signal_type == "HISTORICAL_MEMORY_BACKFILL"
    assert signals[0].source_binding_id == binding.id
    assert signals[0].source_event_id == "formal-head"


def test_memory_sync_appends_only_events_after_the_formal_checkpoint(
    db_session_factory, monkeypatch
) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            binding = _binding(owner_user_id=USER_USER_ID, identity="incremental")
            db.add(binding)
            db.flush()
            db.add(
                PersonalMemorySyncState(
                    owner_user_id=USER_USER_ID,
                    binding_id=binding.id,
                    document_id=f"flowweave-conversation-{binding.id}",
                    synced_head_event_id="checkpoint",
                )
            )
            db.commit()

        handle = RuntimeHandle(job_id="job", conversation_id="conversation")
        calls: list[RuntimeHandle] = []

        class Runtime:
            def reload_conversation(self, _handle):
                return None

            def read_active_events(self, requested_handle):
                calls.append(requested_handle)
                return RuntimeEventBatch(
                    events=(
                        RuntimeEvent(
                            cursor="next-message",
                            event_type="MESSAGE",
                            payload={"source": "user", "content": "Only this is new."},
                        ),
                    ),
                    cursor="next-message",
                )

        monkeypatch.setattr(memory_sync, "resolve_handle", lambda _db, _id: handle)
        monkeypatch.setattr(memory_sync, "get_runtime", lambda: Runtime())
        with tenant_bypass():
            transcript = memory_sync.read_transcript(
                db, memory_sync.MemorySyncClaim(binding.id, USER_USER_ID)
            )

    assert calls == [replace(handle, cursor="checkpoint")]
    assert transcript.content == "User (event_id=next-message): Only this is new."
    assert transcript.head_event_id == "next-message"
    assert transcript.replace_document is False


def test_memory_sync_replaces_complete_branch_when_checkpoint_is_not_an_ancestor(
    db_session_factory, monkeypatch
) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            binding = _binding(owner_user_id=USER_USER_ID, identity="rewritten")
            db.add(binding)
            db.flush()
            db.add(
                PersonalMemorySyncState(
                    owner_user_id=USER_USER_ID,
                    binding_id=binding.id,
                    document_id=f"flowweave-conversation-{binding.id}",
                    synced_head_event_id="detached",
                )
            )
            db.commit()

        handle = RuntimeHandle(job_id="job", conversation_id="conversation")
        calls: list[RuntimeHandle] = []

        class Runtime:
            def reload_conversation(self, _handle):
                return None

            def read_active_events(self, requested_handle):
                calls.append(requested_handle)
                if requested_handle.cursor == "detached":
                    raise DomainError("RUNTIME_EVENT_IDENTITY_MISMATCH", "Detached", 409)
                return RuntimeEventBatch(
                    events=(
                        RuntimeEvent(
                            cursor="replacement-message",
                            event_type="MESSAGE",
                            payload={"source": "assistant", "content": "Replacement branch."},
                        ),
                    ),
                    cursor="replacement-message",
                )

        monkeypatch.setattr(memory_sync, "resolve_handle", lambda _db, _id: handle)
        monkeypatch.setattr(memory_sync, "get_runtime", lambda: Runtime())
        with tenant_bypass():
            transcript = memory_sync.read_transcript(
                db, memory_sync.MemorySyncClaim(binding.id, USER_USER_ID)
            )

    assert calls == [replace(handle, cursor="detached"), handle]
    assert transcript.content == "Assistant (event_id=replacement-message): Replacement branch."
    assert transcript.replace_document is True


def test_memory_sync_uses_hindsight_append_for_incremental_transcripts(
    db_session_factory, settings, monkeypatch
) -> None:
    captured: list[hindsight.HindsightDocument] = []
    monkeypatch.setattr(hindsight, "retain", lambda _settings, document: captured.append(document))
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            binding = _binding(owner_user_id=USER_USER_ID, identity="append")
            db.add(binding)
            db.flush()
            db.add(
                PersonalMemorySyncState(
                    owner_user_id=USER_USER_ID,
                    binding_id=binding.id,
                    document_id=f"flowweave-conversation-{binding.id}",
                    synced_head_event_id="previous",
                )
            )
            db.commit()
        with tenant_bypass():
            assert memory_sync.sync_transcript(
                db,
                memory_sync.MemorySyncClaim(binding.id, USER_USER_ID),
                memory_sync.MemoryTranscript(
                    content="User (event_id=next): Added context.",
                    head_event_id="next",
                    occurred_at=None,
                    replace_document=False,
                ),
                settings,
            )

    assert captured[0].update_mode == "append"


def test_shared_flow_node_memory_is_removed_from_hindsight_and_outreach(
    db_session_factory, settings, monkeypatch
) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            binding = _binding(owner_user_id=USER_USER_ID, identity="shared-flow-node")
            binding.host_kind = "FLOW_NODE"
            binding.flow_run_id = "flow-run"
            binding.node_attempt_id = "node-attempt"
            db.add(binding)
            db.flush()
            state = PersonalMemorySyncState(
                owner_user_id=USER_USER_ID,
                binding_id=binding.id,
                document_id=f"flowweave-conversation-{binding.id}",
                state="SYNCED",
            )
            signal = PersonalAssistantSignal(
                owner_user_id=USER_USER_ID,
                source_binding_id=binding.id,
                source_event_id="formal-event",
                signal_type="MEMORY_UPDATED",
                dedupe_key=f"memory-sync:{binding.id}:formal-event",
            )
            db.add_all((state, signal))
            db.commit()
        deleted: list[tuple[str, str]] = []
        monkeypatch.setattr(
            hindsight,
            "delete_document",
            lambda _settings, bank_id, document_id: deleted.append((bank_id, document_id)),
        )
        with tenant_bypass():
            assert memory_sync.purge_shared_flow_node_memory(db, settings) == 1
        db.commit()
        with tenant_bypass():
            assert db.get(PersonalMemorySyncState, state.id) is None
            assert db.get(PersonalAssistantSignal, signal.id) is None

    assert deleted == [(f"flowweave-user-{USER_USER_ID}", state.document_id)]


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


def test_memory_claims_exclude_shared_flow_run_node_conversations(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            personal = _binding(owner_user_id=USER_USER_ID, identity="personal")
            flow_node = _binding(owner_user_id=USER_USER_ID, identity="flow-node")
            flow_node.host_kind = "FLOW_NODE"
            flow_node.workspace_id = None
            flow_node.flow_run_id = "flow-run"
            flow_node.node_attempt_id = "node-attempt"
            db.add_all((personal, flow_node))
            db.commit()

        with tenant_bypass():
            claims = memory_sync.claim_due_bindings(db, interval_seconds=60, limit=10)
        db.commit()

    assert claims == (memory_sync.MemorySyncClaim(personal.id, USER_USER_ID),)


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
                    state="SYNCED",
                    sync_after=datetime.now(UTC) - timedelta(seconds=1),
                )
            )
            db.commit()

        with tenant_bypass():
            claims = memory_sync.claim_due_bindings(db, interval_seconds=60, limit=1)
        db.commit()

    assert claims == (memory_sync.MemorySyncClaim(pending_initial.id, USER_USER_ID),)


def test_memory_claims_only_one_binding_per_runtime(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            same_runtime_first = _binding(
                owner_user_id=USER_USER_ID, identity="shared-runtime-first"
            )
            same_runtime_second = _binding(
                owner_user_id=USER_USER_ID, identity="shared-runtime-second"
            )
            same_runtime_second.runtime_session_id = same_runtime_first.runtime_session_id
            different_runtime = _binding(owner_user_id=USER_USER_ID, identity="other-runtime")
            db.add_all((same_runtime_first, same_runtime_second, different_runtime))
            db.commit()

        with tenant_bypass():
            claims = memory_sync.claim_due_bindings(db, interval_seconds=60, limit=2)
        db.commit()

    claimed_ids = {claim.binding_id for claim in claims}
    assert len(claimed_ids) == 2
    assert different_runtime.id in claimed_ids
    assert len({same_runtime_first.id, same_runtime_second.id} & claimed_ids) == 1


def test_memory_failure_keeps_existing_success_visible(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            binding = _binding(owner_user_id=USER_USER_ID, identity="previous-success")
            db.add(binding)
            db.flush()
            db.add(
                PersonalMemorySyncState(
                    owner_user_id=USER_USER_ID,
                    binding_id=binding.id,
                    document_id=f"flowweave-conversation-{binding.id}",
                    state="SYNCED",
                    content_digest="a" * 64,
                    synced_head_event_id="previous-event",
                )
            )
            db.commit()
        with tenant_bypass():
            memory_sync.record_failure(
                db,
                memory_sync.MemorySyncClaim(binding.id, USER_USER_ID),
                retry_seconds=60,
                code="EXECUTOR_UNAVAILABLE",
            )
        db.commit()
        with tenant_bypass():
            state = db.scalar(select(PersonalMemorySyncState))

    assert state is not None
    assert state.state == "SYNCED"
    assert state.last_error_code == "EXECUTOR_UNAVAILABLE"


def test_memory_library_derives_the_bank_from_current_user_and_audits_hash_only(
    db_session_factory, settings, monkeypatch
) -> None:
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(hindsight, "configured", lambda _settings: True)
    monkeypatch.setattr(
        hindsight,
        "recall",
        lambda _settings, bank_id, query, **_kwargs: (
            calls.append((bank_id, query))
            or {
                "results": [
                    {
                        "id": "memory-1",
                        "text": "The user prefers concise Chinese replies.",
                        "type": "observation",
                        "state": "valid",
                        "metadata": {"binding_id": "binding-1"},
                    }
                ]
            }
        ),
    )
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            result = service.list_memories(db, settings, query="How should I reply?", semantic=True)
            db.commit()
        with tenant_bypass():
            audit = db.scalar(select(PersonalMemorySearchAudit))

    assert calls == [(f"flowweave-user-{USER_USER_ID}", "How should I reply?")]
    assert audit is not None
    assert audit.query_digest != "How should I reply?"
    assert audit.result_count == 1
    assert result["items"] == [
        {
            "id": "memory-1",
            "text": "The user prefers concise Chinese replies.",
            "type": "observation",
            "state": "valid",
            "entities": [],
            "occurred_start": None,
            "mentioned_at": None,
            "document_id": None,
            "binding_id": "binding-1",
        }
    ]

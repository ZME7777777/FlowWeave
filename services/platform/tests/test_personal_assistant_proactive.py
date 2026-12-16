from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from flowweave.modules.personal_assistant.application import proactive
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantEvent,
    PersonalAssistantEventEvidence,
    PersonalAssistantConversation,
    PersonalAssistantProfile,
    PersonalAssistantProposal,
    PersonalAssistantSignal,
)
from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentConversationBinding,
)
from flowweave.modules.users.application.security import USER_USER_ID, tenant_bypass, tenant_user
from flowweave.shared.settings import settings_context


def _signal(
    *, dedupe_key: str, payload_json: dict[str, object] | None = None
) -> PersonalAssistantSignal:
    return PersonalAssistantSignal(
        owner_user_id=USER_USER_ID,
        source_binding_id="binding-1",
        source_event_id="event-1",
        signal_type="MEMORY_UPDATED",
        dedupe_key=dedupe_key,
        payload_json=payload_json or {},
    )


def test_reconcile_signals_queues_normal_candidates(db_session_factory, monkeypatch) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        proactive, "enqueue", lambda _db, **kwargs: enqueued.append(kwargs["aggregate_id"])
    )
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(_signal(dedupe_key="signal-1"))
            db.commit()
        with tenant_bypass():
            assert proactive.reconcile_signals(db) == 1
        db.commit()
        with tenant_bypass():
            signal = db.scalar(select(PersonalAssistantSignal))
            proposal = db.scalar(select(PersonalAssistantProposal))

    assert signal is not None and signal.state == "CONSUMED"
    assert proposal is not None
    assert proposal.state == "PENDING"
    assert proposal.priority == "NORMAL"
    assert enqueued == [proposal.id]
    assert proposal.source_refs_json == [{"binding_id": "binding-1", "event_id": "event-1"}]


def test_reconcile_signals_uses_platform_policy_not_legacy_profile_mode(
    db_session_factory, monkeypatch
) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        proactive, "enqueue", lambda _db, **kwargs: enqueued.append(kwargs["aggregate_id"])
    )
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(PersonalAssistantProfile(owner_user_id=USER_USER_ID, proactive_mode="OFF"))
            db.add(_signal(dedupe_key="signal-disabled"))
            db.commit()
        with tenant_bypass():
            assert proactive.reconcile_signals(db) == 1
        db.commit()
        with tenant_bypass():
            signal = db.scalar(select(PersonalAssistantSignal))
            proposal = db.scalar(select(PersonalAssistantProposal))

    assert signal is not None and signal.state == "CONSUMED"
    assert proposal is not None and proposal.state == "PENDING"
    assert enqueued == [proposal.id]


def test_high_priority_candidate_is_queued_even_with_legacy_suggestion_mode(
    db_session_factory, monkeypatch
) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        proactive, "enqueue", lambda _db, **kwargs: enqueued.append(kwargs["aggregate_id"])
    )
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(
                PersonalAssistantProfile(owner_user_id=USER_USER_ID, proactive_mode="SUGGEST_ONLY")
            )
            db.add(
                _signal(
                    dedupe_key="important",
                    payload_json={"priority": "HIGH", "content": "明天上午需要确认报价。"},
                )
            )
            db.commit()
        with tenant_bypass():
            assert proactive.reconcile_signals(db) == 1
        db.commit()
        with tenant_bypass():
            proposal = db.scalar(select(PersonalAssistantProposal))
    assert proposal is not None
    assert proposal.priority == "HIGH"
    assert proposal.content == "明天上午需要确认报价。"
    assert enqueued == [proposal.id]


def test_platform_policy_enqueues_ordinary_memory_candidate(
    db_session_factory, monkeypatch
) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        proactive, "enqueue", lambda _db, **kwargs: enqueued.append(kwargs["aggregate_id"])
    )
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(PersonalAssistantProfile(owner_user_id=USER_USER_ID, proactive_mode="AUTOMATIC"))
            db.add(_signal(dedupe_key="ordinary"))
            db.commit()
        with tenant_bypass():
            assert proactive.reconcile_signals(db) == 1
        db.commit()
        with tenant_bypass():
            proposal = db.scalar(select(PersonalAssistantProposal))
    assert proposal is not None and proposal.state == "PENDING"
    assert enqueued == [proposal.id]


def test_record_candidate_preserves_only_validated_signal_provenance(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            signal = _signal(dedupe_key="evaluated", payload_json={"host_kind": "AGENT_WORKSPACE"})
            db.add(signal)
            db.commit()
            signal_id = signal.id
        with tenant_bypass():
            proactive.record_candidate(
                db,
                signal_id=signal_id,
                candidate=proactive.ProactiveCandidate(
                    category="TASK_DUE",
                    priority="HIGH",
                    content="明天上午需要确认报价。",
                    due_at=datetime(2026, 12, 15, 1, tzinfo=UTC),
                    source_refs=(
                        proactive.ProactiveSourceRef(binding_id="binding-1", event_id="event-1"),
                    ),
                ),
            )
            assert proactive.reconcile_signals(db) == 1
        db.commit()
        with tenant_bypass():
            signal = db.get(PersonalAssistantSignal, signal_id)
            proposal = db.scalar(select(PersonalAssistantProposal))

    assert signal is not None
    assert signal.payload_json == {
        "host_kind": "AGENT_WORKSPACE",
        "candidate": {
            "category": "TASK_DUE",
            "priority": "HIGH",
            "content": "明天上午需要确认报价。",
            "due_at": "2026-12-15T01:00:00Z",
            "source_refs": [{"binding_id": "binding-1", "event_id": "event-1"}],
        },
    }
    assert proposal is not None
    assert proposal.priority == "HIGH"
    assert proposal.category == "TASK_DUE"
    assert proposal.content == "明天上午需要确认报价。"


def test_record_candidate_rejects_foreign_event_provenance(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            signal = _signal(dedupe_key="foreign-ref")
            db.add(signal)
            db.commit()
            signal_id = signal.id
        with tenant_bypass(), pytest.raises(Exception) as error:
            proactive.record_candidate(
                db,
                signal_id=signal_id,
                candidate=proactive.ProactiveCandidate(
                    category="WATCH",
                    priority="HIGH",
                    content="不应接受。",
                    source_refs=(
                        proactive.ProactiveSourceRef(
                            binding_id="other-binding", event_id="event-1"
                        ),
                    ),
                ),
            )

    assert getattr(error.value, "code", None) == "PERSONAL_ASSISTANT_CANDIDATE_SOURCE_INVALID"


def _due_event(*, priority: str = "HIGH") -> PersonalAssistantEvent:
    return PersonalAssistantEvent(
        owner_user_id=USER_USER_ID,
        event_key="unresolved:queue-due-event",
        event_type="UNRESOLVED",
        priority=priority,
        confidence=90,
        title="待跟进事项",
        summary="该事项尚未形成结论，需要继续处理。",
        source_refs_json=[{"binding_id": "binding-1", "event_id": "event-1"}],
        follow_up_after=datetime.now(UTC) - timedelta(minutes=1),
    )


def test_reconcile_event_pool_queues_one_due_high_priority_event(
    db_session_factory, monkeypatch
) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        proactive, "enqueue", lambda _db, **kwargs: enqueued.append(kwargs["aggregate_id"])
    )
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            event = _due_event()
            db.add(event)
            db.commit()
            event_id = event.id
        with tenant_bypass():
            assert proactive.reconcile_event_pool(db) == 1
            assert proactive.reconcile_event_pool(db) == 0
        db.commit()
        with tenant_bypass():
            proposals = list(db.scalars(select(PersonalAssistantProposal)))

    assert len(proposals) == 1
    assert proposals[0].event_id == event_id
    assert proposals[0].category == "MEMORY_FOLLOW_UP"
    assert enqueued == [proposals[0].id]


def test_reconcile_event_pool_queues_normal_priority_events(
    db_session_factory, monkeypatch
) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        proactive, "enqueue", lambda _db, **kwargs: enqueued.append(kwargs["aggregate_id"])
    )
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(_due_event(priority="NORMAL"))
            db.commit()
        with tenant_bypass():
            assert proactive.reconcile_event_pool(db) == 1
        db.commit()
        with tenant_bypass():
            proposal = db.scalar(select(PersonalAssistantProposal))
    assert proposal is not None
    assert enqueued == [proposal.id]


def test_topic_interest_requires_three_distinct_conversation_evidence(
    db_session_factory, monkeypatch
) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        proactive, "enqueue", lambda _db, **kwargs: enqueued.append(kwargs["aggregate_id"])
    )
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            event = _due_event()
            event.event_type = "TOPIC_INTEREST"
            db.add(event)
            db.flush()
            for number in range(2):
                db.add(
                    PersonalAssistantEventEvidence(
                        owner_user_id=USER_USER_ID,
                        event_id=event.id,
                        evidence_key=f"conversation:topic-{number}",
                        evidence_kind="CONVERSATION",
                        source_binding_id=f"binding-{number}",
                    )
                )
            db.commit()
        with tenant_bypass():
            assert proactive.reconcile_event_pool(db) == 0
            db.add(
                PersonalAssistantEventEvidence(
                    owner_user_id=USER_USER_ID,
                    event_id=event.id,
                    evidence_key="conversation:topic-3",
                    evidence_kind="CONVERSATION",
                    source_binding_id="binding-3",
                )
            )
            db.flush()
            assert proactive.reconcile_event_pool(db) == 1
        db.commit()

    assert len(enqueued) == 1


def test_weekly_review_summarizes_existing_open_events(db_session_factory, monkeypatch) -> None:
    monday = datetime(2026, 12, 14, 1, tzinfo=UTC)
    monkeypatch.setattr(proactive, "now", lambda: monday)
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(PersonalAssistantProfile(owner_user_id=USER_USER_ID))
            db.add(_due_event())
            db.commit()
        with tenant_bypass():
            assert proactive.reconcile_weekly_reviews(db) == 1
            assert proactive.reconcile_weekly_reviews(db) == 0
        db.commit()
        with tenant_bypass():
            review = db.scalar(
                select(PersonalAssistantEvent).where(
                    PersonalAssistantEvent.event_type == "WEEKLY_REVIEW"
                )
            )

    assert review is not None
    assert review.priority == "HIGH"
    assert review.next_action_at == monday


def test_delivered_proactive_message_uses_the_personal_assistant_directory(
    settings, db_session_factory, monkeypatch
) -> None:
    captured: list[dict[str, object]] = []

    def capture(_db, _workspace_id, **kwargs):
        captured.append(kwargs)
        binding_id = "delivered-binding"
        if _db.get(AgentConversationBinding, binding_id) is None:
            _db.add(
                AgentConversationBinding(
                    id=binding_id,
                    owner_user_id=USER_USER_ID,
                    workspace_id=_workspace_id,
                    runtime_session_id="runtime-1",
                    openhands_conversation_id="native-delivered",
                    host_kind="AGENT_WORKSPACE",
                    host_id=_workspace_id,
                    conversation_scope_id=_workspace_id,
                    create_idempotency_key=f"test-{binding_id}",
                    lifecycle="ACTIVE",
                )
            )
            _db.flush()
        return {"conversation": {"id": binding_id}}

    monkeypatch.setattr(proactive.conversations, "bootstrap_conversation", capture)
    monkeypatch.setattr(proactive, "_policy_allows", lambda *_args: None)
    monkeypatch.setattr(proactive, "now", lambda: datetime(2026, 12, 16, 6, tzinfo=UTC))
    with settings_context(settings), db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(
                PersonalAssistantProfile(
                    owner_user_id=USER_USER_ID, default_model_provider_id="provider-1"
                )
            )
            proposal = PersonalAssistantProposal(
                owner_user_id=USER_USER_ID,
                category="MEMORY_FOLLOW_UP",
                priority="NORMAL",
                dedupe_key="deliver-normal",
                content="需要跟进的事项。",
            )
            db.add(proposal)
            db.commit()
            proposal_id = proposal.id
        with tenant_user(USER_USER_ID):
            proactive.deliver_proposal(db, proposal_id)
            db.commit()
        with tenant_bypass():
            stored = db.get(PersonalAssistantProposal, proposal_id)
            work_directory_id = proactive._profile(db, USER_USER_ID).work_directory_id
            projected = db.scalar(
                select(PersonalAssistantConversation).where(
                    PersonalAssistantConversation.binding_id == "delivered-binding"
                )
            )

    assert captured
    assert captured[0]["work_directory_id"] == work_directory_id
    assert work_directory_id is not None
    assert stored is not None and stored.state == "DELIVERED"
    assert projected is not None and projected.origin == "PROACTIVE"

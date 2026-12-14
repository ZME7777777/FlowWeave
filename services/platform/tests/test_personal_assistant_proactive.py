from __future__ import annotations

from sqlalchemy import select

from flowweave.modules.personal_assistant.application import proactive
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantProfile,
    PersonalAssistantProposal,
    PersonalAssistantSignal,
)
from flowweave.modules.users.application.security import USER_USER_ID, tenant_bypass, tenant_user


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


def test_reconcile_signals_creates_suggestion_without_auto_delivery(db_session_factory) -> None:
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
    assert proposal.source_refs_json == [{"binding_id": "binding-1", "event_id": "event-1"}]


def test_reconcile_signals_respects_disabled_mode(db_session_factory) -> None:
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

    assert signal is not None and signal.state == "SUPPRESSED"
    assert proposal is None


def test_important_only_keeps_high_priority_candidate(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(
                PersonalAssistantProfile(
                    owner_user_id=USER_USER_ID, proactive_mode="IMPORTANT_ONLY"
                )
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


def test_automatic_does_not_enqueue_ordinary_memory_candidate(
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
    assert enqueued == []

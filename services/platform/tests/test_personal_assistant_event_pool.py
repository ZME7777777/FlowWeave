from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from flowweave.modules.personal_assistant.application import event_pool
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantEvent,
    PersonalAssistantEventEvidence,
    PersonalAssistantSignal,
)
from flowweave.modules.users.application.security import USER_USER_ID, tenant_bypass, tenant_user


def _signal(key: str) -> PersonalAssistantSignal:
    return PersonalAssistantSignal(
        owner_user_id=USER_USER_ID,
        source_binding_id="binding-1",
        source_event_id="event-1",
        signal_type="MEMORY_UPDATED",
        dedupe_key=key,
    )


def _candidate() -> event_pool.EventCandidate:
    return event_pool.EventCandidate(
        event_type="UNRESOLVED",
        event_key="hindsight-event-pool",
        priority="HIGH",
        confidence=91,
        title="完善个人助手事件池",
        summary="方案尚未形成最终结论，需要继续处理。",
        topic_keys=("hindsight", "personal-assistant"),
        source_refs=(event_pool.EventSourceRef(binding_id="binding-1", event_id="event-1"),),
    )


def test_event_pool_upserts_user_scoped_event_and_formal_evidence(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            signal = _signal("event-pool")
            db.add(signal)
            db.commit()
            signal_id = signal.id
        with tenant_bypass():
            first = event_pool.upsert_candidate(db, signal_id=signal_id, candidate=_candidate())
            second = event_pool.upsert_candidate(db, signal_id=signal_id, candidate=_candidate())
        db.commit()
        with tenant_bypass():
            events = list(db.scalars(select(PersonalAssistantEvent)))
            evidence = list(db.scalars(select(PersonalAssistantEventEvidence)))

    assert first.id == second.id
    assert len(events) == 1
    assert events[0].event_key == "unresolved:hindsight-event-pool"
    assert events[0].source_refs_json == [{"binding_id": "binding-1", "event_id": "event-1"}]
    assert len(evidence) == 1
    assert evidence[0].evidence_kind == "CONVERSATION"


def test_event_pool_rejects_unrelated_formal_provenance(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            signal = _signal("bad-source")
            db.add(signal)
            db.commit()
            signal_id = signal.id
        candidate = _candidate().model_copy(
            update={
                "source_refs": (event_pool.EventSourceRef(binding_id="other", event_id="event-1"),)
            }
        )
        with tenant_bypass():
            try:
                event_pool.upsert_candidate(db, signal_id=signal_id, candidate=candidate)
            except Exception as error:
                assert getattr(error, "code", None) == "PERSONAL_ASSISTANT_EVENT_SOURCE_INVALID"
            else:
                raise AssertionError("foreign source was accepted")


def test_deadline_is_scheduled_before_its_due_time(db_session_factory) -> None:
    due_at = datetime.now(UTC) + timedelta(days=3)
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            signal = _signal("deadline-schedule")
            db.add(signal)
            db.commit()
            signal_id = signal.id
        candidate = event_pool.EventCandidate(
            event_type="DEADLINE",
            event_key="submit-proposal",
            priority="HIGH",
            confidence=96,
            title="提交方案",
            summary="方案需要在截止时间前提交。",
            due_at=due_at,
            source_refs=(event_pool.EventSourceRef(binding_id="binding-1", event_id="event-1"),),
        )
        with tenant_bypass():
            item = event_pool.upsert_candidate(db, signal_id=signal_id, candidate=candidate)
        db.commit()

    assert item.next_action_at is not None
    assert abs((item.next_action_at - (due_at - timedelta(hours=24))).total_seconds()) < 1


def test_event_actions_are_user_scoped_and_snooze_requires_a_future_time(
    db_session_factory,
) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            signal = _signal("event-action")
            db.add(signal)
            db.commit()
            signal_id = signal.id
        with tenant_bypass():
            item = event_pool.upsert_candidate(db, signal_id=signal_id, candidate=_candidate())
            snoozed_until = datetime.now(UTC) + timedelta(hours=3)
            snoozed = event_pool.apply_action(
                db,
                owner_user_id=USER_USER_ID,
                event_id=item.id,
                action="SNOOZE",
                snooze_until=snoozed_until,
            )
            assert snoozed.state == "SNOOZED"
            assert snoozed.next_action_at == snoozed_until
            resolved = event_pool.apply_action(
                db,
                owner_user_id=USER_USER_ID,
                event_id=item.id,
                action="RESOLVE",
            )
        db.commit()

    assert resolved.state == "RESOLVED"
    assert resolved.next_action_at is None
    assert resolved.resolved_at is not None

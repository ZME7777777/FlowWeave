from __future__ import annotations

from sqlalchemy import select

from flowweave.modules.personal_assistant.application import proactive, proactive_evaluation
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantEvent,
    PersonalAssistantProfile,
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


def test_claim_skips_signals_without_a_configured_evaluator(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(_signal("unconfigured"))
            db.commit()
        with tenant_bypass():
            assert proactive_evaluation.claim_due_signals(db) == ()
        db.commit()
        with tenant_bypass():
            signal = db.scalar(select(PersonalAssistantSignal))
    assert signal is not None and signal.state == "PENDING"
    assert signal.evaluation_attempts == 0


def test_no_contact_evaluation_consumes_signal_without_proposal(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(
                PersonalAssistantProfile(owner_user_id=USER_USER_ID, default_model_provider_id="p")
            )
            signal = _signal("no-contact")
            db.add(signal)
            db.commit()
            signal_id = signal.id
        with tenant_bypass():
            claims = proactive_evaluation.claim_due_signals(db)
            assert len(claims) == 1
            proactive_evaluation.record_evaluation(
                db, claims[0], proactive_evaluation._ModelDecision(should_notify=False)
            )
        db.commit()
        with tenant_bypass():
            stored = db.get(PersonalAssistantSignal, signal_id)
            assert proactive.reconcile_signals(db) == 0
    assert stored is not None and stored.state == "CONSUMED"
    assert stored.evaluated_at is not None


def test_valid_model_decision_is_still_subject_to_reconciliation(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(
                PersonalAssistantProfile(owner_user_id=USER_USER_ID, default_model_provider_id="p")
            )
            signal = _signal("candidate")
            db.add(signal)
            db.commit()
        with tenant_bypass():
            claim = proactive_evaluation.claim_due_signals(db)[0]
            proactive_evaluation.record_evaluation(
                db,
                claim,
                proactive_evaluation._ModelDecision(
                    should_notify=True,
                    category="TASK_DUE",
                    priority="HIGH",
                    content="明天上午确认报价。",
                ),
            )
            assert proactive.reconcile_signals(db) == 1
        db.commit()
        with tenant_bypass():
            signal = db.scalar(select(PersonalAssistantSignal))
    assert signal is not None and signal.state == "CONSUMED"
    assert signal.payload_json["candidate"]["content"] == "明天上午确认报价。"


def test_evaluation_maintains_event_without_granting_delivery_authority(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(
                PersonalAssistantProfile(owner_user_id=USER_USER_ID, default_model_provider_id="p")
            )
            signal = _signal("unresolved-event")
            db.add(signal)
            db.commit()
        with tenant_bypass():
            claim = proactive_evaluation.claim_due_signals(db)[0]
            proactive_evaluation.record_evaluation(
                db,
                claim,
                proactive_evaluation._ModelDecision(
                    should_notify=False,
                    should_track=True,
                    event=proactive_evaluation.EventCandidate(
                        event_type="UNRESOLVED",
                        event_key="quote-follow-up",
                        priority="NORMAL",
                        confidence=88,
                        title="确认报价方案",
                        summary="会话中尚未形成报价结论。",
                        topic_keys=("quote",),
                        source_refs=(
                            proactive_evaluation.EventSourceRef(
                                binding_id="binding-1", event_id="event-1"
                            ),
                        ),
                    ),
                ),
            )
        db.commit()
        with tenant_bypass():
            event = db.scalar(select(PersonalAssistantEvent))
            signal = db.scalar(select(PersonalAssistantSignal))

    assert event is not None
    assert event.event_type == "UNRESOLVED"
    assert signal is not None and signal.state == "CONSUMED"


def test_evaluation_failure_retries_with_backoff(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(
                PersonalAssistantProfile(owner_user_id=USER_USER_ID, default_model_provider_id="p")
            )
            db.add(_signal("retry"))
            db.commit()
        with tenant_bypass():
            claim = proactive_evaluation.claim_due_signals(db)[0]
            proactive_evaluation.record_evaluation_failure(
                db, claim, code="PROACTIVE_EVALUATION_UNAVAILABLE"
            )
        db.commit()
        with tenant_bypass():
            signal = db.scalar(select(PersonalAssistantSignal))
    assert signal is not None
    assert signal.state == "PENDING"
    assert signal.evaluation_attempts == 1
    assert signal.evaluation_after is not None
    assert signal.evaluation_error_code == "PROACTIVE_EVALUATION_UNAVAILABLE"


def test_evaluation_configuration_error_is_parked_and_projected(db_session_factory) -> None:
    with db_session_factory() as db:
        with tenant_user(USER_USER_ID):
            db.add(PersonalAssistantProfile(owner_user_id=USER_USER_ID, default_model_provider_id="invalid-provider"))
            db.add(_signal("retry"))
            db.commit()
        with tenant_bypass():
            claim = proactive_evaluation.claim_due_signals(db)[0]
            signal = db.scalar(select(PersonalAssistantSignal))
            signal.evaluation_error_code = "PROACTIVE_EVALUATION_MODEL_CONFIG_INVALID"
            proactive_evaluation.record_evaluation_failure(
                db, claim, code="PROACTIVE_EVALUATION_MODEL_CONFIG_INVALID"
            )
        db.commit()
        with tenant_bypass():
            signal = db.scalar(
                select(PersonalAssistantSignal)
                .where(
                    PersonalAssistantSignal.owner_user_id == USER_USER_ID,
                    PersonalAssistantSignal.state == "PENDING",
                    PersonalAssistantSignal.evaluation_error_code
                    == "PROACTIVE_EVALUATION_MODEL_CONFIG_INVALID",
                )
            )
            assert signal is not None
            assert signal.evaluation_attempts == 0
            assert signal.evaluation_after is None
            assert signal.evaluation_error_code == "PROACTIVE_EVALUATION_MODEL_CONFIG_INVALID"
            status = proactive_evaluation.latest_evaluation_status(db, USER_USER_ID)
            assert status["configuration_error"] is True
            assert status["error_code"] == "PROACTIVE_EVALUATION_MODEL_CONFIG_INVALID"
            assert status["attempts"] == 0

"""User-isolated event pool for proactive personal-assistant work."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantEvent,
    PersonalAssistantEventEvidence,
    PersonalAssistantSignal,
)
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

EventType = Literal[
    "UNRESOLVED",
    "DEADLINE",
    "DECISION_BLOCKER",
    "TOPIC_INTEREST",
    "EXTERNAL_CHANGE",
    "INFORMATION_CONFLICT",
    "WEEKLY_REVIEW",
    "OPPORTUNITY",
]
Priority = Literal["LOW", "NORMAL", "HIGH", "URGENT"]
EventAction = Literal["RESOLVE", "DISMISS", "SNOOZE", "REOPEN"]
_EVENT_KEY = re.compile(r"[a-z0-9][a-z0-9:_-]{2,159}")
_WORKDAY_START_HOUR = 9
_SHANGHAI = ZoneInfo("Asia/Shanghai")


class EventSourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    binding_id: str = Field(min_length=1, max_length=36)
    event_id: str | None = Field(default=None, min_length=1, max_length=200)


class EventCandidate(BaseModel):
    """Strict model-to-event-pool boundary with no delivery authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    event_type: EventType
    event_key: str = Field(min_length=3, max_length=160)
    priority: Priority
    confidence: int = Field(ge=0, le=100)
    title: str = Field(min_length=1, max_length=240)
    summary: str = Field(min_length=1, max_length=2_000)
    topic_keys: tuple[str, ...] = Field(default_factory=tuple, max_length=8)
    due_at: datetime | None = None
    follow_up_after: datetime | None = None
    source_refs: tuple[EventSourceRef, ...] = Field(
        default_factory=tuple, min_length=1, max_length=1
    )


def next_action_at(candidate: EventCandidate, *, current: datetime) -> datetime | None:
    """Return the first governed action time, without creating a message."""

    if candidate.event_type == "DEADLINE" and candidate.due_at is not None:
        return max(current, candidate.due_at - timedelta(hours=24))
    if candidate.event_type == "UNRESOLVED":
        return candidate.follow_up_after or current + timedelta(hours=24)
    if candidate.event_type == "DECISION_BLOCKER":
        local = current.astimezone(_SHANGHAI).replace(
            hour=_WORKDAY_START_HOUR, minute=0, second=0, microsecond=0
        )
        if local <= current.astimezone(_SHANGHAI):
            local += timedelta(days=1)
        while local.weekday() >= 5:
            local += timedelta(days=1)
        return candidate.follow_up_after or local.astimezone(current.tzinfo)
    return candidate.follow_up_after


def upsert_candidate(
    db: Session, *, signal_id: str, candidate: EventCandidate
) -> PersonalAssistantEvent:
    """Upsert an event using only the signal's owner and formal provenance."""

    signal = db.scalar(
        select(PersonalAssistantSignal)
        .where(PersonalAssistantSignal.id == signal_id)
        .with_for_update()
    )
    if signal is None:
        raise DomainError("PERSONAL_ASSISTANT_SIGNAL_NOT_FOUND", "主动消息信号不存在", 404)
    expected = (
        EventSourceRef(binding_id=signal.source_binding_id, event_id=signal.source_event_id),
    )
    if not signal.source_binding_id or candidate.source_refs != expected:
        raise DomainError(
            "PERSONAL_ASSISTANT_EVENT_SOURCE_INVALID", "事件只能引用触发它的正式会话事件", 422
        )
    key = candidate.event_key.strip().lower()
    if not _EVENT_KEY.fullmatch(key):
        raise DomainError("PERSONAL_ASSISTANT_EVENT_KEY_INVALID", "事件标识格式无效", 422)
    event_key = f"{candidate.event_type.lower()}:{key}"
    item = db.scalar(
        select(PersonalAssistantEvent)
        .where(
            PersonalAssistantEvent.owner_user_id == signal.owner_user_id,
            PersonalAssistantEvent.event_key == event_key,
        )
        .with_for_update()
    )
    current = now()
    refs = [ref.model_dump(mode="json") for ref in candidate.source_refs]
    scheduled_action = next_action_at(candidate, current=current)
    if item is None:
        item = PersonalAssistantEvent(
            owner_user_id=signal.owner_user_id,
            event_key=event_key,
            event_type=candidate.event_type,
            priority=candidate.priority,
            confidence=candidate.confidence,
            title=candidate.title.strip(),
            summary=candidate.summary.strip(),
            topic_keys_json=list(candidate.topic_keys),
            source_refs_json=refs,
            due_at=candidate.due_at,
            follow_up_after=candidate.follow_up_after,
            next_action_at=scheduled_action,
            last_seen_at=current,
        )
        db.add(item)
        db.flush()
    else:
        item.state, item.priority, item.confidence = (
            "OPEN",
            candidate.priority,
            candidate.confidence,
        )
        item.title, item.summary = candidate.title.strip(), candidate.summary.strip()
        item.topic_keys_json, item.source_refs_json = list(candidate.topic_keys), refs
        (
            item.due_at,
            item.follow_up_after,
            item.next_action_at,
            item.last_seen_at,
            item.resolved_at,
        ) = (
            candidate.due_at,
            candidate.follow_up_after,
            scheduled_action,
            current,
            None,
        )
        # A newly observed formal event is a new action window, even when it
        # belongs to an existing semantic event key.
        item.last_notified_at = None
        item.notification_stage = 0
        item.last_action_reason = "observed_again"
    evidence_key = f"conversation:{signal.source_binding_id}:{signal.source_event_id or ''}"
    evidence = db.scalar(
        select(PersonalAssistantEventEvidence).where(
            PersonalAssistantEventEvidence.event_id == item.id,
            PersonalAssistantEventEvidence.evidence_key == evidence_key,
        )
    )
    if evidence is None:
        db.add(
            PersonalAssistantEventEvidence(
                owner_user_id=signal.owner_user_id,
                event_id=item.id,
                evidence_key=evidence_key,
                evidence_kind="CONVERSATION",
                source_binding_id=signal.source_binding_id,
                source_event_id=signal.source_event_id,
            )
        )
    db.flush()
    return item


def apply_action(
    db: Session,
    *,
    owner_user_id: str,
    event_id: str,
    action: EventAction,
    snooze_until: datetime | None = None,
) -> PersonalAssistantEvent:
    """Apply an explicit user lifecycle decision to one owned event."""

    item = db.scalar(
        select(PersonalAssistantEvent)
        .where(
            PersonalAssistantEvent.id == event_id,
            PersonalAssistantEvent.owner_user_id == owner_user_id,
        )
        .with_for_update()
    )
    if item is None:
        raise DomainError("PERSONAL_ASSISTANT_EVENT_NOT_FOUND", "事件不存在", 404)
    current = now()
    if action == "SNOOZE":
        if snooze_until is None or snooze_until <= current:
            raise DomainError(
                "PERSONAL_ASSISTANT_SNOOZE_INVALID", "稍后提醒时间必须晚于当前时间", 422
            )
        item.state = "SNOOZED"
        item.follow_up_after = snooze_until
        item.next_action_at = snooze_until
        item.last_action_reason = "snoozed"
    elif action == "RESOLVE":
        item.state = "RESOLVED"
        item.resolved_at = current
        item.next_action_at = None
        item.last_action_reason = "resolved_by_user"
    elif action == "DISMISS":
        item.state = "DISMISSED"
        item.next_action_at = None
        item.last_action_reason = "dismissed_by_user"
    else:
        item.state = "OPEN"
        item.resolved_at = None
        item.last_notified_at = None
        item.next_action_at = current
        item.last_action_reason = "reopened_by_user"
    db.flush()
    return item


__all__ = (
    "EventAction",
    "EventCandidate",
    "EventSourceRef",
    "apply_action",
    "next_action_at",
    "upsert_candidate",
)

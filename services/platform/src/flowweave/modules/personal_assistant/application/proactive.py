"""Governed conversion of memory signals into personal-assistant outreach."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.personal_assistant.application.service import (
    _profile,
    assistant_workspace_and_directory,
)
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantConversation,
    PersonalAssistantEvent,
    PersonalAssistantEventEvidence,
    PersonalAssistantProfile,
    PersonalAssistantProposal,
    PersonalAssistantSignal,
)
from flowweave.modules.tasks.public import enqueue
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

_SHANGHAI = ZoneInfo("Asia/Shanghai")
_TASK_TYPE = "DELIVER_PERSONAL_ASSISTANT_PROPOSAL"
_PRIORITIES = frozenset({"LOW", "NORMAL", "HIGH", "URGENT"})
_CATEGORIES = frozenset({"MEMORY_FOLLOW_UP", "TASK_DUE", "USER_REQUESTED", "WATCH"})
# The personal assistant has one platform-owned outreach policy.  It is not a
# per-user dial: a candidate must clear this threshold before it can create a
# notification.  Frequency and quiet-time limits below are deliberately
# fixed, so a profile update cannot weaken delivery safeguards.
_DELIVERABLE_PRIORITIES = frozenset({"HIGH", "URGENT", "NORMAL"})
_DAILY_DELIVERY_LIMIT = 3
_MINIMUM_INTERVAL_MINUTES = 120
_QUIET_HOURS_START = 22
_QUIET_HOURS_END = 8


class ProactiveSourceRef(BaseModel):
    """A formal event that supports one possible outreach message."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    binding_id: str = Field(min_length=1, max_length=36)
    event_id: str | None = Field(default=None, min_length=1, max_length=200)


class ProactiveCandidate(BaseModel):
    """Strict boundary between an evaluator and delivery policy.

    An evaluator, including a future model-backed evaluator, can only propose
    bounded user-facing content. It cannot select a user, a target
    conversation, or a delivery action.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    category: Literal["MEMORY_FOLLOW_UP", "TASK_DUE", "USER_REQUESTED", "WATCH"]
    priority: Literal["LOW", "NORMAL", "HIGH", "URGENT"]
    content: str = Field(min_length=1, max_length=1_000)
    due_at: datetime | None = None
    source_refs: tuple[ProactiveSourceRef, ...] = Field(default_factory=tuple, max_length=1)


def record_candidate(
    db: Session, *, signal_id: str, candidate: ProactiveCandidate
) -> PersonalAssistantSignal:
    """Persist a validated candidate without granting delivery authority.

    The signal's owner, delivery target and source provenance are all derived
    from the original signal. A caller therefore cannot turn a model response
    into a cross-user, cross-conversation, or unreferenced notification.
    """

    signal = db.scalar(
        select(PersonalAssistantSignal)
        .where(PersonalAssistantSignal.id == signal_id)
        .with_for_update()
    )
    if signal is None:
        raise DomainError("PERSONAL_ASSISTANT_SIGNAL_NOT_FOUND", "主动消息信号不存在", 404)
    if signal.state not in {"PENDING", "EVALUATING"}:
        raise DomainError(
            "PERSONAL_ASSISTANT_SIGNAL_NOT_EVALUATABLE",
            "该主动消息信号已完成处理，不能重新评估",
            409,
        )
    expected_refs = (
        (ProactiveSourceRef(binding_id=signal.source_binding_id, event_id=signal.source_event_id),)
        if signal.source_binding_id
        else ()
    )
    if candidate.source_refs != expected_refs:
        raise DomainError(
            "PERSONAL_ASSISTANT_CANDIDATE_SOURCE_INVALID",
            "主动消息候选只能引用触发它的原始会话事件",
            422,
        )
    # Preserve only harmless signal context plus the validated candidate.
    # Neither evaluator-specific prompt text nor arbitrary model fields become
    # durable delivery inputs.
    payload: dict[str, object] = {}
    if isinstance(signal.payload_json, dict) and isinstance(
        signal.payload_json.get("host_kind"), str
    ):
        payload["host_kind"] = signal.payload_json["host_kind"]
    payload["candidate"] = candidate.model_dump(mode="json")
    signal.payload_json = payload
    signal.due_at = candidate.due_at
    signal.state = "PENDING"
    db.flush()
    return signal


def _candidate(signal: PersonalAssistantSignal) -> tuple[str, str, str]:
    """Project only bounded, internal signal metadata into an auditable proposal.

    Memory synchronization creates ordinary candidates by default. Future
    evaluators may supply a validated category, priority and content through
    the durable signal payload, but free-form model output never becomes an
    executable delivery instruction.
    """

    payload = signal.payload_json or {}
    evaluated = payload.get("candidate") if isinstance(payload, dict) else None
    if isinstance(evaluated, dict):
        payload = evaluated
    category = str(payload.get("category") or "MEMORY_FOLLOW_UP").upper()
    priority = str(payload.get("priority") or "NORMAL").upper()
    content = payload.get("content")
    if category not in _CATEGORIES:
        category = "MEMORY_FOLLOW_UP"
    if priority not in _PRIORITIES:
        priority = "NORMAL"
    if not isinstance(content, str) or not 1 <= len(content.strip()) <= 1_000:
        content = "关联会话有新的长期记忆候选，建议在合适时机查看是否需要跟进。"
    return category, priority, content.strip()


def reconcile_signals(db: Session, *, limit: int = 50) -> int:
    """Turn durable signals into deduplicated proposals, never direct messages."""

    signals = list(
        db.scalars(
            select(PersonalAssistantSignal)
            .where(PersonalAssistantSignal.state == "PENDING")
            .order_by(PersonalAssistantSignal.created_at, PersonalAssistantSignal.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    reconciled = 0
    for signal in signals:
        profile = _profile(db, signal.owner_user_id)
        payload = signal.payload_json if isinstance(signal.payload_json, dict) else {}
        # A configured evaluator owns the decision to turn a raw signal into
        # outreach.  While it is retrying, never fall back to a generic
        # notification merely because this reconciliation pass ran first.
        if profile.default_model_provider_id and not isinstance(payload.get("candidate"), dict):
            continue
        reconciled += 1
        existing = db.scalar(
            select(PersonalAssistantProposal).where(
                PersonalAssistantProposal.owner_user_id == signal.owner_user_id,
                PersonalAssistantProposal.dedupe_key == signal.dedupe_key,
            )
        )
        category, priority, content = _candidate(signal)
        proposal = existing or PersonalAssistantProposal(
            owner_user_id=signal.owner_user_id,
            signal_id=signal.id,
            category=category,
            priority=priority,
            dedupe_key=signal.dedupe_key,
            content=content,
            source_refs_json=(
                [{"binding_id": signal.source_binding_id, "event_id": signal.source_event_id or ""}]
                if signal.source_binding_id
                else []
            ),
        )
        if existing is None:
            db.add(proposal)
            db.flush()
        signal.state = "CONSUMED"
        if proposal.priority in _DELIVERABLE_PRIORITIES:
            enqueue(
                db,
                task_type=_TASK_TYPE,
                aggregate_type="PERSONAL_ASSISTANT_PROPOSAL",
                aggregate_id=proposal.id,
                idempotency_key=f"deliver-personal-assistant-proposal:{proposal.id}",
            )
        elif existing is None:
            proposal.state = "SUPPRESSED"
            proposal.policy_reason = "below automatic delivery threshold"
    db.flush()
    return reconciled


def reconcile_event_pool(db: Session, *, limit: int = 20) -> int:
    """Queue one governed proposal for each due event, never a raw transcript."""

    current = now()
    events = list(
        db.scalars(
            select(PersonalAssistantEvent)
            .where(
                PersonalAssistantEvent.state.in_(("OPEN", "SNOOZED")),
                PersonalAssistantEvent.priority.in_(_DELIVERABLE_PRIORITIES),
                or_(
                    PersonalAssistantEvent.next_action_at <= current,
                    and_(
                        PersonalAssistantEvent.next_action_at.is_(None),
                        PersonalAssistantEvent.follow_up_after <= current,
                    ),
                ),
            )
            .order_by(PersonalAssistantEvent.next_action_at, PersonalAssistantEvent.due_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    queued = 0
    for event in events:
        if not _has_sufficient_evidence(db, event):
            continue
        if event.state == "SNOOZED":
            event.state = "OPEN"
            event.last_action_reason = "snooze_elapsed"
        if event.next_action_at is None:
            # Backfill compatibility for events written before lifecycle
            # scheduling was introduced.
            event.next_action_at = event.follow_up_after or event.due_at
        pending = db.scalar(
            select(PersonalAssistantProposal.id).where(
                PersonalAssistantProposal.event_id == event.id,
                PersonalAssistantProposal.state == "PENDING",
            )
        )
        if pending is not None:
            continue
        dedupe_key = _event_dedupe_key(event)
        if db.scalar(
            select(PersonalAssistantProposal.id).where(
                PersonalAssistantProposal.owner_user_id == event.owner_user_id,
                PersonalAssistantProposal.dedupe_key == dedupe_key,
            )
        ):
            continue
        proposal = PersonalAssistantProposal(
            owner_user_id=event.owner_user_id,
            event_id=event.id,
            category="TASK_DUE" if event.event_type == "DEADLINE" else "MEMORY_FOLLOW_UP",
            priority=event.priority,
            dedupe_key=dedupe_key,
            content=event.summary,
            source_refs_json=event.source_refs_json,
        )
        db.add(proposal)
        db.flush()
        enqueue(
            db,
            task_type=_TASK_TYPE,
            aggregate_type="PERSONAL_ASSISTANT_PROPOSAL",
            aggregate_id=proposal.id,
            idempotency_key=f"deliver-personal-assistant-event:{proposal.id}",
        )
        queued += 1
    return queued


def reconcile_weekly_reviews(db: Session) -> int:
    """Create one Monday review event per active personal-assistant user.

    The review is a compact event-pool digest, not a hidden model prompt and
    not a scan of Hindsight. It only summarizes already governed open events.
    """

    current = now()
    local = current.astimezone(_SHANGHAI)
    if local.weekday() != 0 or local.hour < 9:
        return 0
    monday = local.date().isoformat()
    created = 0
    owner_ids = list(db.scalars(select(PersonalAssistantProfile.owner_user_id)))
    for owner_user_id in owner_ids:
        open_events = list(
            db.scalars(
                select(PersonalAssistantEvent)
                .where(
                    PersonalAssistantEvent.owner_user_id == owner_user_id,
                    PersonalAssistantEvent.state.in_(("OPEN", "SNOOZED")),
                    PersonalAssistantEvent.event_type != "WEEKLY_REVIEW",
                )
                .order_by(
                    PersonalAssistantEvent.priority.desc(), PersonalAssistantEvent.updated_at.desc()
                )
                .limit(5)
            )
        )
        if not open_events:
            continue
        event_key = f"weekly_review:{monday}"
        exists = db.scalar(
            select(PersonalAssistantEvent.id).where(
                PersonalAssistantEvent.owner_user_id == owner_user_id,
                PersonalAssistantEvent.event_key == event_key,
            )
        )
        if exists is not None:
            continue
        titles = "；".join(item.title for item in open_events[:3])
        db.add(
            PersonalAssistantEvent(
                owner_user_id=owner_user_id,
                event_key=event_key,
                event_type="WEEKLY_REVIEW",
                priority="HIGH",
                confidence=100,
                title="本周关注回顾",
                summary=f"本周有 {len(open_events)} 项仍需关注：{titles}。",
                topic_keys_json=[],
                source_refs_json=[],
                next_action_at=current,
                last_seen_at=current,
                last_action_reason="weekly_review",
            )
        )
        created += 1
    db.flush()
    return created


def _has_sufficient_evidence(db: Session, event: PersonalAssistantEvent) -> bool:
    """Require corroboration before topic or external research outreach.

    A single conversation may form a useful private event, but recurring
    interests should only interrupt the user after three distinct
    conversations.  External-change and opportunity messages additionally
    require an audited external source; the platform never treats model text
    as evidence that an internet change occurred.
    """

    if event.event_type in {"EXTERNAL_CHANGE", "OPPORTUNITY"}:
        return (
            db.scalar(
                select(func.count())
                .select_from(PersonalAssistantEventEvidence)
                .where(
                    PersonalAssistantEventEvidence.event_id == event.id,
                    PersonalAssistantEventEvidence.owner_user_id == event.owner_user_id,
                    PersonalAssistantEventEvidence.evidence_kind == "EXTERNAL",
                )
            )
            or 0
        ) > 0
    if event.event_type != "TOPIC_INTEREST":
        return True
    distinct_bindings = db.scalar(
        select(func.count(distinct(PersonalAssistantEventEvidence.source_binding_id))).where(
            PersonalAssistantEventEvidence.event_id == event.id,
            PersonalAssistantEventEvidence.owner_user_id == event.owner_user_id,
            PersonalAssistantEventEvidence.evidence_kind == "CONVERSATION",
        )
    )
    return (distinct_bindings or 0) >= 3


def _event_dedupe_key(event: PersonalAssistantEvent) -> str:
    """Tie one proposal to one event action window.

    A deferred event gets a new window only after the policy calculates a
    future follow-up time.  This prevents a quiet-hours worker pass from
    creating a new suppressed proposal every reconciliation cycle.
    """

    action_at = event.next_action_at or event.updated_at
    return f"event:{event.id}:{action_at.isoformat()}"


def _policy_allows(db: Session, proposal: PersonalAssistantProposal) -> str | None:
    if proposal.priority not in _DELIVERABLE_PRIORITIES:
        return "proposal priority does not allow automatic delivery"
    current = now()
    local = current.astimezone(_SHANGHAI)
    if local.hour >= _QUIET_HOURS_START or local.hour < _QUIET_HOURS_END:
        return "quiet hours"
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(current.tzinfo)
    delivered_today = list(
        db.scalars(
            select(PersonalAssistantProposal.id).where(
                PersonalAssistantProposal.owner_user_id == proposal.owner_user_id,
                PersonalAssistantProposal.state == "DELIVERED",
                PersonalAssistantProposal.delivered_at >= day_start,
            )
        )
    )
    if len(delivered_today) >= _DAILY_DELIVERY_LIMIT:
        return "daily delivery limit"
    latest = db.scalar(
        select(PersonalAssistantProposal.delivered_at)
        .where(
            PersonalAssistantProposal.owner_user_id == proposal.owner_user_id,
            PersonalAssistantProposal.state == "DELIVERED",
        )
        .order_by(PersonalAssistantProposal.delivered_at.desc())
        .limit(1)
    )
    if latest and latest + timedelta(minutes=_MINIMUM_INTERVAL_MINUTES) > current:
        return "minimum interval"
    return None


def _next_event_attempt_at(
    db: Session, proposal: PersonalAssistantProposal, reason: str
) -> datetime:
    """Calculate a bounded retry time for a policy-deferred event proposal."""

    current = now()
    local = current.astimezone(_SHANGHAI)
    if reason == "quiet hours":
        if local.hour >= _QUIET_HOURS_START:
            return (
                (local + timedelta(days=1))
                .replace(hour=_QUIET_HOURS_END, minute=0, second=0, microsecond=0)
                .astimezone(current.tzinfo)
            )
        return local.replace(hour=_QUIET_HOURS_END, minute=0, second=0, microsecond=0).astimezone(
            current.tzinfo
        )
    if reason == "daily delivery limit":
        return (
            (local + timedelta(days=1))
            .replace(hour=_QUIET_HOURS_END, minute=0, second=0, microsecond=0)
            .astimezone(current.tzinfo)
        )
    if reason == "minimum interval":
        latest = db.scalar(
            select(PersonalAssistantProposal.delivered_at)
            .where(
                PersonalAssistantProposal.owner_user_id == proposal.owner_user_id,
                PersonalAssistantProposal.state == "DELIVERED",
            )
            .order_by(PersonalAssistantProposal.delivered_at.desc())
            .limit(1)
        )
        if latest is not None:
            return latest + timedelta(minutes=_MINIMUM_INTERVAL_MINUTES)
    return current + timedelta(hours=1)


def _next_deadline_stage_at(
    event: PersonalAssistantEvent, delivered_at: datetime
) -> datetime | None:
    """Advance a deadline through 24-hour, 2-hour and due-time notices."""

    if event.due_at is None:
        return None
    candidates = (event.due_at - timedelta(hours=2), event.due_at)
    for candidate in candidates[event.notification_stage :]:
        if candidate > delivered_at:
            return candidate
    return None


def deliver_proposal(db: Session, proposal_id: str) -> None:
    """Use a formal OpenHands turn after policy approval, never synthesize a message row."""

    proposal = db.get(PersonalAssistantProposal, proposal_id)
    if (
        proposal is None
        or proposal.owner_user_id != current_user_id()
        or proposal.state != "PENDING"
    ):
        return
    reason = _policy_allows(db, proposal)
    if reason:
        proposal.state = "SUPPRESSED"
        proposal.policy_reason = reason
        if proposal.event_id:
            event = db.get(PersonalAssistantEvent, proposal.event_id)
            if event is not None and event.owner_user_id == proposal.owner_user_id:
                event.follow_up_after = _next_event_attempt_at(db, proposal, reason)
                event.next_action_at = event.follow_up_after
                event.last_action_reason = f"deferred:{reason}"
        return
    profile = _profile(db, proposal.owner_user_id)
    if not profile.default_model_provider_id:
        proposal.state = "SUPPRESSED"
        proposal.policy_reason = "assistant model is not configured"
        return
    workspace, work_directory_id = assistant_workspace_and_directory(db)
    local_day = now().astimezone(_SHANGHAI).date()
    mapped = db.execute(
        select(PersonalAssistantConversation, AgentConversationBinding)
        .join(
            AgentConversationBinding,
            AgentConversationBinding.id == PersonalAssistantConversation.binding_id,
        )
        .where(
            PersonalAssistantConversation.owner_user_id == proposal.owner_user_id,
            PersonalAssistantConversation.date_bucket == local_day,
            PersonalAssistantConversation.conversation_kind == "DAILY_FOCUS",
            AgentConversationBinding.lifecycle == "ACTIVE",
        )
        .order_by(AgentConversationBinding.created_at.desc())
    ).first()
    references = tuple(
        {"source_binding_id": item["binding_id"], "source_event_id": item.get("event_id", "")}
        for item in proposal.source_refs_json
        if item.get("binding_id")
    )
    prompt = (
        "这是 FlowWeave 个人助手的后台关注请求。"
        + proposal.content
        + "只在确有价值时给出简洁、可执行的中文提醒；没有值得提醒的内容时明确说明无需打扰。"
    )
    if mapped is None:
        created = conversations.bootstrap_conversation(
            db,
            str(workspace["id"]),
            work_directory_id=work_directory_id,
            model_provider_id=profile.default_model_provider_id,
            model_name=profile.default_model_name,
            reasoning_effort=profile.default_reasoning_effort,
            content=prompt,
            references=references,
            capability_version_ids=tuple(profile.capability_version_ids_json or []),
            credential_ids=tuple(profile.credential_ids_json or []),
            idempotency_key=f"personal-focus:{proposal.id}",
            interactive=False,
        )
        binding_id = str(created["conversation"]["id"])
        binding = db.get(AgentConversationBinding, binding_id)
        if binding is None:
            raise DomainError("PERSONAL_ASSISTANT_BINDING_MISSING", "个人助手会话创建失败", 500)
        binding.display_title = "今日关注"
        binding.unread = True
        binding.unread_origin = "SYSTEM"
        db.add(
            PersonalAssistantConversation(
                owner_user_id=proposal.owner_user_id,
                binding_id=binding_id,
                date_bucket=local_day,
                origin="PROACTIVE",
                conversation_kind="DAILY_FOCUS",
            )
        )
        proposal.target_binding_id = binding_id
    else:
        personal, binding = mapped
        conversations.message(db, str(workspace["id"]), binding.id, prompt, references=references)
        binding.unread = True
        binding.unread_origin = "SYSTEM"
        proposal.target_binding_id = binding.id
    proposal.state = "DELIVERED"
    proposal.delivered_at = now()
    proposal.policy_reason = None
    if proposal.event_id:
        event = db.get(PersonalAssistantEvent, proposal.event_id)
        if event is not None and event.owner_user_id == proposal.owner_user_id:
            event.last_notified_at = proposal.delivered_at
            event.follow_up_after = None
            if event.event_type == "DEADLINE":
                event.notification_stage += 1
                event.next_action_at = _next_deadline_stage_at(event, proposal.delivered_at)
                event.last_action_reason = "deadline_notice"
            else:
                event.next_action_at = None
                event.last_action_reason = "notified"


__all__ = (
    "_TASK_TYPE",
    "ProactiveCandidate",
    "ProactiveSourceRef",
    "deliver_proposal",
    "record_candidate",
    "reconcile_event_pool",
    "reconcile_signals",
    "reconcile_weekly_reviews",
)

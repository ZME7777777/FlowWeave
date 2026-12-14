"""Governed conversion of memory signals into personal-assistant outreach."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.personal_assistant.application.service import _profile
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantConversation,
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
_AUTOMATIC_PRIORITIES = frozenset({"HIGH", "URGENT"})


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
        if profile.proactive_mode == "OFF":
            signal.state = "SUPPRESSED"
            continue
        category, priority, content = _candidate(signal)
        if profile.proactive_mode == "IMPORTANT_ONLY" and priority not in _AUTOMATIC_PRIORITIES:
            signal.state = "SUPPRESSED"
            continue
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
        if profile.proactive_mode == "AUTOMATIC" and proposal.priority in _AUTOMATIC_PRIORITIES:
            enqueue(
                db,
                task_type=_TASK_TYPE,
                aggregate_type="PERSONAL_ASSISTANT_PROPOSAL",
                aggregate_id=proposal.id,
                idempotency_key=f"deliver-personal-assistant-proposal:{proposal.id}",
            )
    db.flush()
    return reconciled


def _policy_allows(db: Session, proposal: PersonalAssistantProposal) -> str | None:
    profile = _profile(db, proposal.owner_user_id)
    if profile.proactive_mode != "AUTOMATIC":
        return "proactive mode does not allow automatic delivery"
    if proposal.priority not in _AUTOMATIC_PRIORITIES:
        return "proposal priority does not allow automatic delivery"
    current = now()
    local = current.astimezone(_SHANGHAI)
    quiet = profile.quiet_hours_json or {}
    start, end = quiet.get("start"), quiet.get("end")
    if isinstance(start, int) and isinstance(end, int) and start != end:
        hour = local.hour
        if (start < end and start <= hour < end) or (start > end and (hour >= start or hour < end)):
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
    if profile.daily_message_limit == 0 or len(delivered_today) >= profile.daily_message_limit:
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
    if latest and latest + timedelta(minutes=profile.minimum_interval_minutes) > current:
        return "minimum interval"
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
        return
    profile = _profile(db, proposal.owner_user_id)
    if not profile.default_model_provider_id:
        proposal.state = "SUPPRESSED"
        proposal.policy_reason = "assistant model is not configured"
        return
    workspace = conversations.default_workspace(db)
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
        + (f"\n用户补充指令：{profile.instructions}" if profile.instructions else "")
        + "只在确有价值时给出简洁、可执行的中文提醒；没有值得提醒的内容时明确说明无需打扰。"
    )
    if mapped is None:
        created = conversations.bootstrap_conversation(
            db,
            str(workspace["id"]),
            work_directory_id=None,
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


__all__ = (
    "_TASK_TYPE",
    "ProactiveCandidate",
    "ProactiveSourceRef",
    "deliver_proposal",
    "record_candidate",
    "reconcile_signals",
)

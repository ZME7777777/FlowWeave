"""User-facing personal assistant profile and formal-conversation projections."""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.agent_workspaces.application import service as agent_workspaces
from flowweave.modules.model_providers.infrastructure.models import ModelProvider
from flowweave.modules.agent_workspaces.application import work_directories
from flowweave.modules.personal_assistant.application import (
    event_pool,
    hindsight,
    memory_integration,
    memory_sync,
)
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantConversation,
    PersonalAssistantEvent,
    PersonalAssistantEventEvidence,
    PersonalAssistantProfile,
    PersonalMemorySearchAudit,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError, not_found


def _profile(db: Session, owner_user_id: str) -> PersonalAssistantProfile:
    profile = db.get(PersonalAssistantProfile, owner_user_id)
    if profile is None:
        profile = PersonalAssistantProfile(owner_user_id=owner_user_id)
        db.add(profile)
        db.flush()
    return profile


def _profile_dict(profile: PersonalAssistantProfile) -> dict[str, Any]:
    return {
        "default_model_provider_id": profile.default_model_provider_id,
        "default_model_name": profile.default_model_name,
        "default_reasoning_effort": profile.default_reasoning_effort,
        "work_directory_id": profile.work_directory_id,
        "workspace_id": profile.workspace_id,
        "capability_version_ids": profile.capability_version_ids_json,
        "credential_ids": profile.credential_ids_json,
    }


def _assistant_workspace(db: Session) -> dict[str, Any]:
    """Return the user's shared Agent Workspace without allocating a Runtime.

    The personal assistant is a product-level conversation projection, not a
    second execution host.  Its conversations use the user's existing Agent
    Runtime and are scoped to ``.flowweave/personal-assistant`` by their work
    directory.  The legacy profile workspace field is deliberately not read:
    it may reference the short-lived dedicated Runtime introduced by an older
    release, which must never be revived for new assistant sessions.
    """

    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    return conversations.get_workspace(db, workspace.id)


def _assistant_work_directory(
    db: Session, profile: PersonalAssistantProfile, workspace_id: str
) -> str:
    """Return the user's dedicated assistant work directory, creating it once."""

    if profile.work_directory_id:
        try:
            work_directories.get_work_directory(db, workspace_id, profile.work_directory_id)
            return profile.work_directory_id
        except DomainError:
            # A deleted/legacy directory must never route new assistant chats
            # back to the root workspace.  Allocate a fresh dedicated one.
            profile.work_directory_id = None
    directory = work_directories.create_personal_assistant_work_directory(
        db, workspace_id
    )
    profile.work_directory_id = str(directory["id"])
    db.flush()
    return profile.work_directory_id


def assistant_workspace_and_directory(db: Session) -> tuple[dict[str, Any], str]:
    """Resolve the shared Runtime Workspace and the assistant's own directory.

    Both interactive assistant chats and proactive outreach must use this
    entry point so no assistant conversation can land in the ordinary root
    workspace.
    """

    workspace = _assistant_workspace(db)
    owner_user_id = current_user_id()
    profile = _profile(db, owner_user_id)
    directory_id = _assistant_work_directory(db, profile, str(workspace["id"]))
    return workspace, directory_id


def get_profile(db: Session) -> dict[str, Any]:
    # Local import: proactive_evaluation depends on this module for _profile.
    from flowweave.modules.personal_assistant.application import proactive_evaluation

    profile = _profile(db, current_user_id())
    result = _profile_dict(profile)
    result["evaluation_status"] = proactive_evaluation.latest_evaluation_status(
        db, current_user_id()
    )
    return result


def get_workspace(db: Session) -> dict[str, Any]:
    return _assistant_workspace(db)


def update_profile(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    owner_user_id = current_user_id()
    profile = _profile(db, owner_user_id)
    model_selection_changed = False
    provider_id = payload.get("default_model_provider_id")
    if "default_model_provider_id" in payload:
        # An explicit null (or the normalized empty selection) clears the
        # default provider instead of silently keeping a stale one.
        if provider_id is None:
            profile.default_model_provider_id = None
            profile.default_model_name = None
            profile.default_reasoning_effort = None
        else:
            provider = db.get(ModelProvider, provider_id)
            if provider is None:
                raise not_found("model_provider", provider_id)
            profile.default_model_provider_id = provider_id
        model_selection_changed = True
    for field in (
        "default_model_name",
        "default_reasoning_effort",
    ):
        if field in payload:
            setattr(profile, field, payload[field])
            if field == "default_model_name":
                model_selection_changed = True
    if "capability_version_ids" in payload:
        profile.capability_version_ids_json = list(payload["capability_version_ids"])
    if "credential_ids" in payload:
        profile.credential_ids_json = list(payload["credential_ids"])
    if model_selection_changed and profile.default_model_provider_id:
        # A parked configuration error must retry immediately once the user
        # picks a model, instead of waiting for the far-future backoff.
        _rearm_parked_evaluations(db, owner_user_id)
    db.flush()
    return _profile_dict(profile)


def _rearm_parked_evaluations(db: Session, owner_user_id: str) -> None:
    from flowweave.modules.personal_assistant.application import proactive_evaluation

    db.execute(
        update(PersonalAssistantSignal)
        .where(
            PersonalAssistantSignal.owner_user_id == owner_user_id,
            PersonalAssistantSignal.state == "PENDING",
            PersonalAssistantSignal.evaluation_error_code.in_(
                tuple(proactive_evaluation._CONFIG_ERROR_CODES)
            ),
        )
        .values(evaluation_after=None, evaluation_attempts=0)
    )


def _date_bucket(value: datetime) -> datetime.date:
    return value.astimezone(ZoneInfo("Asia/Shanghai")).date()


def list_conversations(db: Session) -> dict[str, Any]:
    owner_user_id = current_user_id()
    items = list(
        db.execute(
            select(PersonalAssistantConversation, AgentConversationBinding)
            .join(
                AgentConversationBinding,
                AgentConversationBinding.id == PersonalAssistantConversation.binding_id,
            )
            .where(
                PersonalAssistantConversation.owner_user_id == owner_user_id,
                AgentConversationBinding.lifecycle.in_(("ACTIVE", "DELETE_PENDING")),
            )
            .order_by(
                PersonalAssistantConversation.date_bucket.desc(),
                AgentConversationBinding.last_message_at.desc().nullslast(),
                AgentConversationBinding.created_at.desc(),
            )
        )
    )
    groups: dict[str, list[dict[str, Any]]] = {}
    for personal, binding in items:
        day = personal.date_bucket.isoformat()
        groups.setdefault(day, []).append(
            {
                "id": binding.id,
                "display_title": binding.display_title,
                "lifecycle": binding.lifecycle,
                "unread": binding.unread,
                "unread_origin": binding.unread_origin,
                "origin": personal.origin,
                "conversation_kind": personal.conversation_kind,
                "created_at": binding.created_at.isoformat(),
                "last_message_at": (
                    binding.last_message_at.isoformat() if binding.last_message_at else None
                ),
            }
        )
    return {
        "groups": [
            {"date": date, "conversations": conversations} for date, conversations in groups.items()
        ]
    }


def session_conversation_page(db: Session) -> dict[str, Any]:
    """Return the shared workbench DTO restricted to personal-assistant bindings."""

    owner_user_id = current_user_id()
    bindings = list(
        db.scalars(
            select(AgentConversationBinding)
            .join(
                PersonalAssistantConversation,
                PersonalAssistantConversation.binding_id == AgentConversationBinding.id,
            )
            .where(
                PersonalAssistantConversation.owner_user_id == owner_user_id,
                AgentConversationBinding.lifecycle.in_(("ACTIVE", "DELETE_PENDING")),
                AgentConversationBinding.archived_at.is_(None),
            )
            .order_by(
                AgentConversationBinding.last_message_at.desc().nullslast(),
                AgentConversationBinding.created_at.desc(),
            )
        )
    )
    return {
        "items": [
            conversations._dict(db, item, write_available=True)  # noqa: SLF001
            for item in bindings
        ],
        "next_cursor": None,
    }


def create_conversation(
    db: Session,
    *,
    title: str | None,
    model_provider_id: str | None,
    idempotency_key: str,
) -> dict[str, Any]:
    owner_user_id = current_user_id()
    profile = _profile(db, owner_user_id)
    provider_id = model_provider_id or profile.default_model_provider_id
    if not provider_id:
        raise DomainError(
            "PERSONAL_ASSISTANT_MODEL_CONFIGURATION_REQUIRED",
            "请先在个人助手设置中选择可用的模型供应商",
            409,
        )
    workspace = _assistant_workspace(db)
    work_directory_id = _assistant_work_directory(db, profile, str(workspace["id"]))

    def prepare_native(binding: AgentConversationBinding) -> None:
        db.add(
            PersonalAssistantConversation(
                owner_user_id=owner_user_id,
                binding_id=binding.id,
                date_bucket=_date_bucket(binding.created_at),
            )
        )
        db.flush()
        memory_integration.prepare_creation(db, binding)

    created = conversations.create_conversation(
        db,
        str(workspace["id"]),
        title,
        provider_id,
        idempotency_key,
        work_directory_id=work_directory_id,
        prepare_native=prepare_native,
        system_message_suffix_append=memory_integration.SYSTEM_MESSAGE_SUFFIX,
    )
    binding_id = str(created["id"])
    existing = db.scalar(
        select(PersonalAssistantConversation).where(
            PersonalAssistantConversation.binding_id == binding_id
        )
    )
    if existing is None:
        # Compatibility for a binding made by a server version before
        # ``prepare_native`` installed the personal-assistant projection.
        binding = db.get(AgentConversationBinding, binding_id)
        if binding is None:
            raise DomainError("PERSONAL_ASSISTANT_BINDING_MISSING", "个人助手会话创建失败", 500)
        db.add(
            PersonalAssistantConversation(
                owner_user_id=owner_user_id,
                binding_id=binding_id,
                date_bucket=_date_bucket(binding.created_at),
            )
        )
        db.flush()
    return created


def attach_conversation(db: Session, binding_id: str) -> dict[str, Any]:
    """Classify a just-bootstrapped formal conversation as personal-assistant-owned."""

    owner_user_id = current_user_id()
    profile = _profile(db, owner_user_id)
    workspace = _assistant_workspace(db)
    binding = db.get(AgentConversationBinding, binding_id)
    if (
        binding is None
        or binding.workspace_id != str(workspace["id"])
        or binding.lifecycle not in {"ACTIVE", "PROVISIONING"}
    ):
        raise not_found("agent_conversation", binding_id)
    existing = db.scalar(
        select(PersonalAssistantConversation).where(
            PersonalAssistantConversation.binding_id == binding_id
        )
    )
    if existing is None:
        db.add(
            PersonalAssistantConversation(
                owner_user_id=owner_user_id,
                binding_id=binding_id,
                date_bucket=_date_bucket(binding.created_at),
            )
        )
        db.flush()
    return conversations.get_conversation(db, str(workspace["id"]), binding_id)


def require_conversation(db: Session, binding_id: str) -> AgentConversationBinding:
    item = db.scalar(
        select(AgentConversationBinding)
        .join(
            PersonalAssistantConversation,
            PersonalAssistantConversation.binding_id == AgentConversationBinding.id,
        )
        .where(
            PersonalAssistantConversation.binding_id == binding_id,
            PersonalAssistantConversation.owner_user_id == current_user_id(),
        )
    )
    if item is None:
        raise not_found("personal_assistant_conversation", binding_id)
    return item


def _memory_projection(item: object) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        return None
    metadata = item.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    binding_id = metadata.get("binding_id")
    return {
        "id": item["id"],
        "text": str(item.get("text") or ""),
        "type": str(item.get("type") or item.get("fact_type") or "experience"),
        "state": str(item.get("state") or "valid"),
        "entities": [str(value) for value in item.get("entities", []) if isinstance(value, str)][
            :20
        ],
        "occurred_start": (
            item.get("occurred_start") if isinstance(item.get("occurred_start"), str) else None
        ),
        "mentioned_at": (
            item.get("mentioned_at") if isinstance(item.get("mentioned_at"), str) else None
        ),
        "document_id": (
            item.get("document_id") if isinstance(item.get("document_id"), str) else None
        ),
        "binding_id": binding_id if isinstance(binding_id, str) else None,
    }


def list_memories(
    db: Session,
    settings: Any,
    *,
    query: str | None = None,
    state: str | None = None,
    fact_type: str | None = None,
    semantic: bool = False,
) -> dict[str, Any]:
    """Read only the current user's Hindsight bank and record private search metadata."""

    owner_user_id = current_user_id()
    if not hindsight.configured(settings):
        raise DomainError("HINDSIGHT_NOT_CONFIGURED", "记忆服务尚未配置", 503)
    normalized_query = (query or "").strip()
    bank_id = f"flowweave-user-{owner_user_id}"
    result = (
        hindsight.recall(settings, bank_id, normalized_query, fact_type=fact_type)
        if semantic and normalized_query
        else hindsight.list_memories(
            settings, bank_id, query=normalized_query or None, state=state, fact_type=fact_type
        )
    )
    candidates = result.get("results" if semantic and normalized_query else "items", [])
    memories = [projected for item in candidates if (projected := _memory_projection(item))]
    if normalized_query:
        db.add(
            PersonalMemorySearchAudit(
                owner_user_id=owner_user_id,
                query_digest=hashlib.sha256(normalized_query.encode("utf-8")).hexdigest(),
                result_count=len(memories),
            )
        )
        db.flush()
    return {"items": memories, "total": result.get("total", len(memories))}


def _event_projection(item: PersonalAssistantEvent) -> dict[str, Any]:
    return {
        "id": item.id,
        "event_key": item.event_key,
        "event_type": item.event_type,
        "state": item.state,
        "priority": item.priority,
        "confidence": item.confidence,
        "title": item.title,
        "summary": item.summary,
        "topic_keys": item.topic_keys_json,
        "due_at": item.due_at.isoformat() if item.due_at else None,
        "next_action_at": item.next_action_at.isoformat() if item.next_action_at else None,
        "last_notified_at": item.last_notified_at.isoformat() if item.last_notified_at else None,
        "last_action_reason": item.last_action_reason,
        "updated_at": item.updated_at.isoformat(),
    }


def list_events(db: Session, *, state: str | None = None) -> dict[str, Any]:
    query = select(PersonalAssistantEvent).where(
        PersonalAssistantEvent.owner_user_id == current_user_id()
    )
    if state is not None:
        query = query.where(PersonalAssistantEvent.state == state)
    items = list(
        db.scalars(
            query.order_by(
                PersonalAssistantEvent.next_action_at.asc().nullslast(),
                PersonalAssistantEvent.updated_at.desc(),
            )
        )
    )
    return {"items": [_event_projection(item) for item in items]}


def event_evidence(db: Session, event_id: str) -> dict[str, Any]:
    owner_user_id = current_user_id()
    event = db.scalar(
        select(PersonalAssistantEvent).where(
            PersonalAssistantEvent.id == event_id,
            PersonalAssistantEvent.owner_user_id == owner_user_id,
        )
    )
    if event is None:
        raise not_found("personal_assistant_event", event_id)
    items = list(
        db.scalars(
            select(PersonalAssistantEventEvidence)
            .where(
                PersonalAssistantEventEvidence.event_id == event_id,
                PersonalAssistantEventEvidence.owner_user_id == owner_user_id,
            )
            .order_by(PersonalAssistantEventEvidence.discovered_at.desc())
        )
    )
    return {
        "items": [
            {
                "id": item.id,
                "kind": item.evidence_kind,
                "binding_id": item.source_binding_id,
                "event_id": item.source_event_id,
                "uri": item.source_uri,
                "title": item.title,
                "excerpt": item.excerpt,
                "published_at": item.published_at.isoformat() if item.published_at else None,
                "discovered_at": item.discovered_at.isoformat(),
            }
            for item in items
        ]
    }


def apply_event_action(
    db: Session,
    *,
    event_id: str,
    action: event_pool.EventAction,
    snooze_until: datetime | None = None,
) -> dict[str, Any]:
    item = event_pool.apply_action(
        db,
        owner_user_id=current_user_id(),
        event_id=event_id,
        action=action,
        snooze_until=snooze_until,
    )
    return _event_projection(item)


def queue_historical_event_backfill(db: Session, *, limit: int = 1_000) -> dict[str, int]:
    """Start a user-requested event-pool pass over their synced history."""

    return {
        "queued": memory_sync.queue_historical_event_backfill(
            db, owner_user_id=current_user_id(), limit=limit
        )
    }


__all__ = (
    "attach_conversation",
    "apply_event_action",
    "create_conversation",
    "event_evidence",
    "get_profile",
    "list_memories",
    "list_conversations",
    "list_events",
    "queue_historical_event_backfill",
    "require_conversation",
    "session_conversation_page",
    "update_profile",
)

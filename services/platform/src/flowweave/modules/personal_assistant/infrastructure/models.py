"""Durable, user-isolated Hindsight synchronization state.

The state records only formal OpenHands identities and a content digest.  It
never copies a conversation body into FlowWeave's database.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from flowweave.shared.database import Base, now, uid


class PersonalMemorySyncState(Base):
    """One Hindsight document projection for one owned conversation binding."""

    __tablename__ = "personal_memory_sync_states"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "binding_id", name="uq_personal_memory_sync_owner_binding"
        ),
        CheckConstraint(
            "state IN ('PENDING', 'SYNCED', 'RETRY')", name="ck_personal_memory_sync_state"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    # The stable Hindsight document identity. It is deterministic from the
    # binding id, so an interrupted first sync remains idempotent.
    document_id: Mapped[str] = mapped_column(String(160), unique=True)
    state: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    synced_head_event_id: Mapped[str | None] = mapped_column(String(200))
    content_digest: Mapped[str | None] = mapped_column(String(64))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class PersonalAssistantProfile(Base):
    """One user-owned configuration boundary for the personal assistant."""

    __tablename__ = "personal_assistant_profiles"

    owner_user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    default_model_provider_id: Mapped[str | None] = mapped_column(String(36), index=True)
    default_model_name: Mapped[str | None] = mapped_column(String(240))
    default_reasoning_effort: Mapped[str | None] = mapped_column(String(30))
    # The assistant has a dedicated logical work directory in the user's
    # Agent Workspace.  It isolates assistant files and prevents new assistant
    # conversations from being created in the ordinary root workspace.
    work_directory_id: Mapped[str | None] = mapped_column(String(36), unique=True, index=True)
    # Legacy compatibility field from the brief independent-Runtime design.
    # New assistant conversations never read or write it: they share the
    # user's normal Agent Workspace and use ``work_directory_id`` for
    # filesystem isolation.
    workspace_id: Mapped[str | None] = mapped_column(String(36), unique=True, index=True)
    instructions: Mapped[str | None] = mapped_column(Text)
    capability_version_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    credential_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    proactive_mode: Mapped[str] = mapped_column(String(30), default="SUGGEST_ONLY")
    quiet_hours_json: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    daily_message_limit: Mapped[int] = mapped_column(default=3)
    minimum_interval_minutes: Mapped[int] = mapped_column(default=120)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

    __table_args__ = (
        CheckConstraint(
            "proactive_mode IN ('OFF', 'SUGGEST_ONLY', 'IMPORTANT_ONLY', 'AUTOMATIC')",
            name="ck_personal_assistant_profile_proactive_mode",
        ),
        CheckConstraint(
            "daily_message_limit >= 0", name="ck_personal_assistant_profile_daily_limit"
        ),
        CheckConstraint(
            "minimum_interval_minutes >= 0", name="ck_personal_assistant_profile_minimum_interval"
        ),
    )


class PersonalAssistantConversation(Base):
    """A personal-assistant view over one formal Agent conversation binding."""

    __tablename__ = "personal_assistant_conversations"
    __table_args__ = (
        UniqueConstraint("binding_id", name="uq_personal_assistant_conversation_binding"),
        CheckConstraint(
            "origin IN ('USER', 'PROACTIVE')", name="ck_personal_assistant_conversation_origin"
        ),
        CheckConstraint(
            "conversation_kind IN ('STANDARD', 'DAILY_FOCUS')",
            name="ck_personal_assistant_conversation_kind",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    date_bucket: Mapped[date] = mapped_column(Date, index=True)
    origin: Mapped[str] = mapped_column(String(20), default="USER")
    conversation_kind: Mapped[str] = mapped_column(String(20), default="STANDARD")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class PersonalAssistantSignal(Base):
    """A durable, deduplicable reason to assess whether outreach is useful."""

    __tablename__ = "personal_assistant_signals"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "dedupe_key", name="uq_personal_assistant_signal_owner_dedupe"
        ),
        CheckConstraint(
            "state IN ('PENDING', 'EVALUATING', 'CONSUMED', 'SUPPRESSED')",
            name="ck_personal_assistant_signal_state",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    source_binding_id: Mapped[str | None] = mapped_column(String(36), index=True)
    source_event_id: Mapped[str | None] = mapped_column(String(200))
    signal_type: Mapped[str] = mapped_column(String(60))
    dedupe_key: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    payload_json: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    evaluation_attempts: Mapped[int] = mapped_column(default=0)
    evaluation_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    evaluation_error_code: Mapped[str | None] = mapped_column(String(100))
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class PersonalAssistantEvent(Base):
    """A user-owned, durable item that may later merit assistant outreach."""

    __tablename__ = "personal_assistant_events"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "event_key", name="uq_personal_assistant_event_owner_key"
        ),
        CheckConstraint(
            "event_type IN ('UNRESOLVED', 'DEADLINE', 'DECISION_BLOCKER', "
            "'TOPIC_INTEREST', 'EXTERNAL_CHANGE', 'INFORMATION_CONFLICT', "
            "'WEEKLY_REVIEW', 'OPPORTUNITY')",
            name="ck_personal_assistant_event_type",
        ),
        CheckConstraint(
            "state IN ('OPEN', 'SNOOZED', 'RESOLVED', 'EXPIRED', 'DISMISSED')",
            name="ck_personal_assistant_event_state",
        ),
        CheckConstraint(
            "priority IN ('LOW', 'NORMAL', 'HIGH', 'URGENT')",
            name="ck_personal_assistant_event_priority",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    event_key: Mapped[str] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(40), index=True)
    state: Mapped[str] = mapped_column(String(20), default="OPEN", index=True)
    priority: Mapped[str] = mapped_column(String(20), default="NORMAL")
    confidence: Mapped[int] = mapped_column(default=0)
    title: Mapped[str] = mapped_column(String(240))
    summary: Mapped[str] = mapped_column(Text)
    topic_keys_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    source_refs_json: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    follow_up_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    notification_stage: Mapped[int] = mapped_column(default=0)
    last_action_reason: Mapped[str | None] = mapped_column(String(80))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class PersonalAssistantEventEvidence(Base):
    """Provenance for an event, including later governed external research."""

    __tablename__ = "personal_assistant_event_evidence"
    __table_args__ = (
        UniqueConstraint(
            "event_id", "evidence_key", name="uq_personal_assistant_event_evidence_key"
        ),
        CheckConstraint(
            "evidence_kind IN ('CONVERSATION', 'MEMORY', 'EXTERNAL')",
            name="ck_personal_assistant_event_evidence_kind",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    event_id: Mapped[str] = mapped_column(String(36), index=True)
    evidence_key: Mapped[str] = mapped_column(String(200))
    evidence_kind: Mapped[str] = mapped_column(String(20))
    source_binding_id: Mapped[str | None] = mapped_column(String(36), index=True)
    source_event_id: Mapped[str | None] = mapped_column(String(200))
    source_uri: Mapped[str | None] = mapped_column(String(2_000))
    title: Mapped[str | None] = mapped_column(String(500))
    excerpt: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PersonalAssistantProposal(Base):
    """Auditable candidate outreach, created only through the governed MCP path."""

    __tablename__ = "personal_assistant_proposals"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "dedupe_key", name="uq_personal_assistant_proposal_owner_dedupe"
        ),
        CheckConstraint(
            "state IN ('PENDING', 'DELIVERED', 'SUPPRESSED', 'DISMISSED', 'FAILED')",
            name="ck_personal_assistant_proposal_state",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    signal_id: Mapped[str | None] = mapped_column(String(36), index=True)
    event_id: Mapped[str | None] = mapped_column(String(36), index=True)
    target_binding_id: Mapped[str | None] = mapped_column(String(36), index=True)
    category: Mapped[str] = mapped_column(String(40))
    priority: Mapped[str] = mapped_column(String(20), default="NORMAL")
    dedupe_key: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    source_refs_json: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    policy_reason: Mapped[str | None] = mapped_column(String(240))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class PersonalMemorySearchAudit(Base):
    """Privacy-preserving audit metadata for a user-initiated memory search."""

    __tablename__ = "personal_memory_search_audits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    query_digest: Mapped[str] = mapped_column(String(64))
    result_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


__all__ = (
    "PersonalAssistantConversation",
    "PersonalAssistantEvent",
    "PersonalAssistantEventEvidence",
    "PersonalAssistantProfile",
    "PersonalAssistantProposal",
    "PersonalAssistantSignal",
    "PersonalMemorySearchAudit",
    "PersonalMemorySyncState",
)

"""Shared Agent-session locator and projection persistence mappings.

The table names deliberately remain stable while the default Agent Workspace
keeps compatibility imports.  A session binding belongs to the shared session
product; a product host only supplies its authorized host context and Runtime.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column

from flowweave.shared.database import Base, now, uid


class AgentConversationHistoryGrant(Base):
    """Revocable read-only authority; never stores native message bodies or bearer tokens."""

    __tablename__ = "agent_conversation_history_grants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    target_binding_id: Mapped[str] = mapped_column(String(36), index=True)
    source_binding_id: Mapped[str] = mapped_column(String(36), index=True)
    target_conversation_id: Mapped[str] = mapped_column(String(100))
    source_conversation_id: Mapped[str] = mapped_column(String(100))
    target_runtime_session_id: Mapped[str] = mapped_column(String(36))
    source_runtime_session_id: Mapped[str] = mapped_column(String(36))
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentHistorySession(Base):
    """A renewable history-only lease for one native target; tokens are encrypted at rest."""

    __tablename__ = "agent_history_sessions"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "target_binding_id", name="uq_agent_history_target"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    target_binding_id: Mapped[str] = mapped_column(String(36), index=True)
    target_conversation_id: Mapped[str] = mapped_column(String(100))
    target_runtime_session_id: Mapped[str] = mapped_column(String(36))
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    encrypted_token: Mapped[bytes] = mapped_column(LargeBinary)
    capability_version_id: Mapped[str | None] = mapped_column(String(36))
    capability_digest: Mapped[str | None] = mapped_column(String(64))
    runtime_manifest_json: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentHistorySource(Base):
    """An explicit, individually revocable source in a target session's allowlist."""

    __tablename__ = "agent_history_sources"
    __table_args__ = (
        UniqueConstraint("session_id", "source_binding_id", name="uq_agent_history_source"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    source_binding_id: Mapped[str] = mapped_column(String(36), index=True)
    source_conversation_id: Mapped[str] = mapped_column(String(100))
    source_runtime_session_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentConversationBinding(Base):
    __tablename__ = "agent_conversation_bindings"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id",
            "runtime_session_id",
            "openhands_conversation_id",
            name="uq_agent_conversation_owner_runtime_id",
        ),
        CheckConstraint(
            "host_kind IN ('AGENT_WORKSPACE', 'FLOW_NODE')",
            name="ck_agent_conversation_host_kind",
        ),
        UniqueConstraint(
            "owner_user_id",
            "create_idempotency_key",
            name="uq_agent_conversation_owner_create_key",
        ),
        CheckConstraint(
            "working_directory IS NULL "
            "OR working_directory = '/runtime/workspace/project' "
            "OR working_directory LIKE '/runtime/workspace/project/%' "
            "OR working_directory ~ '^/runtime/workspace/"
            "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
            "(/.*)?$'",
            name="ck_agent_conversation_working_directory",
        ),
        CheckConstraint(
            "lifecycle IN ('PROVISIONING', 'ACTIVE', 'DELETE_PENDING', 'FAILED')",
            name="ck_agent_conversation_lifecycle",
        ),
        CheckConstraint(
            "title_state IN ('PENDING', 'GENERATED', 'MANUAL', 'FALLBACK')",
            name="ck_agent_conversation_title_state",
        ),
        CheckConstraint("title_generation >= 1", name="ck_agent_conversation_title_generation"),
        CheckConstraint("stored_event_count >= 0", name="ck_agent_conversation_event_count"),
        CheckConstraint(
            "unread_origin IS NULL OR unread_origin IN ('MANUAL', 'SYSTEM')",
            name="ck_agent_conversation_unread_origin",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    # ``workspace_id`` remains the default-host compatibility reference.  A
    # FlowRun node uses the neutral host and lineage fields below instead.
    workspace_id: Mapped[str | None] = mapped_column(String(36), index=True)
    # Runtime Session identity is host-neutral: Agent Workspace and FlowRun
    # Runtime Sessions live in separate ownership tables.
    runtime_session_id: Mapped[str] = mapped_column(String(36), index=True)
    host_kind: Mapped[str] = mapped_column(String(30), default="AGENT_WORKSPACE", index=True)
    host_id: Mapped[str] = mapped_column(String(36), index=True)
    conversation_scope_id: Mapped[str] = mapped_column(String(36), index=True)
    flow_run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    node_run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    node_attempt_id: Mapped[str | None] = mapped_column(String(36), index=True)
    work_directory_version_id: Mapped[str | None] = mapped_column(String(36), index=True)
    working_directory: Mapped[str | None] = mapped_column(String(500))
    model_provider_id: Mapped[str | None] = mapped_column(String(36), index=True)
    model_name: Mapped[str | None] = mapped_column(String(240))
    reasoning_effort: Mapped[str | None] = mapped_column(String(30))
    # The model of the most recent user event actually sent; NULL until the
    # first send. Used only to project a "model changed" divider.
    last_sent_provider_id: Mapped[str | None] = mapped_column(String(36))
    last_sent_model_name: Mapped[str | None] = mapped_column(String(240))
    fallback_models_json: Mapped[list[dict[str, str | None]]] = mapped_column(JSON, default=list)
    streaming_callback_ready: Mapped[bool] = mapped_column(Boolean, default=True)
    # Immutable creation-time native parent authority. NULL means no opt-in;
    # never infer it from current deployment settings or a copied conversation.
    child_parent_manifest_json: Mapped[dict[str, object] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    # OpenHands identifiers are UUIDs today, but the formal Runtime contract
    # permits opaque identifiers. Keep the shared locator compatible with the
    # existing FlowRun locator rather than silently truncating a future host.
    openhands_conversation_id: Mapped[str] = mapped_column(String(100))
    display_title: Mapped[str | None] = mapped_column(String(240))
    title_state: Mapped[str] = mapped_column(String(20), default="FALLBACK")
    title_generation: Mapped[int] = mapped_column(Integer, default=1)
    lifecycle: Mapped[str] = mapped_column(String(20), default="PROVISIONING", index=True)
    create_idempotency_key: Mapped[str] = mapped_column(String(200))
    bootstrap_parent_event_id: Mapped[str | None] = mapped_column(String(200))
    initial_user_event_id: Mapped[str | None] = mapped_column(String(200))
    # A NULL value deliberately preserves the unknown state of historical and
    # native-forked conversations. We never infer secret injection from a
    # Conversation's environment or event history.
    credential_sync_initialized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # NULL keeps the default creation-time order; a dragged session has a
    # workspace-local explicit rank that later messages preserve.
    manual_sort_rank: Mapped[Decimal | None] = mapped_column(Numeric(30, 12))
    activity_was_running: Mapped[bool] = mapped_column(Boolean, default=False)
    terminal_reconciliation_pending: Mapped[bool] = mapped_column(Boolean, default=False)
    # A read scheduling watermark only. Native timestamps never identify a
    # message or authorize unread, which is deduplicated by formal event ID.
    child_completion_checked_activity_at: Mapped[str | None] = mapped_column(String(100))
    last_notified_completion_event_id: Mapped[str | None] = mapped_column(String(200))
    final_reply_preview_event_id: Mapped[str | None] = mapped_column(String(200))
    final_reply_preview_content: Mapped[str | None] = mapped_column(Text)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    unread: Mapped[bool] = mapped_column(Boolean, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    # The unread bit remains the server-owned fact. SYSTEM with unread=False
    # records that the user acknowledged the current abnormality.
    unread_origin: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    # Only a successfully accepted user message advances this value. It is
    # deliberately distinct from `updated_at`, which also records metadata,
    # unread, title and Runtime lifecycle changes.
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stored_event_count: Mapped[int | None] = mapped_column(BigInteger)
    # A Worker-owned scheduling projection. It is intentionally separate from
    # the authoritative OpenHands usage counters and is only used to throttle
    # best-effort, read-only reconciliation.
    usage_reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    usage_reconcile_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )


class AgentChildConversation(Base):
    """Governed native lineage and creation audit; never conversation state."""

    __tablename__ = "agent_child_conversations"
    __table_args__ = (
        UniqueConstraint("child_binding_id", name="uq_agent_child_binding"),
        UniqueConstraint(
            "runtime_session_id", "child_conversation_id", name="uq_agent_child_native"
        ),
        UniqueConstraint("parent_binding_id", "creation_id", name="uq_agent_child_creation"),
        UniqueConstraint(
            "parent_binding_id", "action_id", "tool_call_id", name="uq_agent_child_invocation"
        ),
        CheckConstraint(
            "parent_binding_id <> child_binding_id", name="ck_agent_child_distinct_binding"
        ),
        CheckConstraint(
            "parent_conversation_id <> child_conversation_id", name="ck_agent_child_distinct_native"
        ),
        CheckConstraint(
            "host_kind IN ('AGENT_WORKSPACE', 'FLOW_NODE')", name="ck_agent_child_host"
        ),
        CheckConstraint("accepted_generation >= 1", name="ck_agent_child_generation"),
        CheckConstraint(
            "length(action_id) > 0 AND length(tool_call_id) > 0 "
            "AND manifest_digest ~ '^[0-9a-f]{64}$'",
            name="ck_agent_child_audit",
        ),
        CheckConstraint(
            "(creation_policy_version IS NULL AND request_digest IS NULL "
            "AND expected_agent_digest IS NULL AND expected_persistence_dir IS NULL) OR "
            "(creation_policy_version IS NOT NULL "
            "AND creation_policy_version = 'binding-isolated-v1' "
            "AND request_digest IS NOT NULL "
            "AND request_digest ~ '^[0-9a-f]{64}$' AND expected_agent_digest IS NOT NULL "
            "AND expected_agent_digest ~ '^[0-9a-f]{64}$' AND expected_persistence_dir IS NOT NULL "
            "AND length(expected_persistence_dir) > 0)",
            name="ck_agent_child_creation_audit",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    host_kind: Mapped[str] = mapped_column(String(30))
    host_id: Mapped[str] = mapped_column(String(36), index=True)
    conversation_scope_id: Mapped[str] = mapped_column(String(36))
    runtime_session_id: Mapped[str] = mapped_column(String(36), index=True)
    parent_binding_id: Mapped[str] = mapped_column(String(36), index=True)
    child_binding_id: Mapped[str] = mapped_column(String(36))
    parent_conversation_id: Mapped[str] = mapped_column(String(100))
    child_conversation_id: Mapped[str] = mapped_column(String(100))
    creation_id: Mapped[str] = mapped_column(String(36))
    action_id: Mapped[str] = mapped_column(String(200))
    tool_call_id: Mapped[str] = mapped_column(String(200))
    accepted_generation: Mapped[int] = mapped_column(Integer)
    manifest_digest: Mapped[str] = mapped_column(String(64))
    creation_policy_version: Mapped[str | None] = mapped_column(String(50))
    request_digest: Mapped[str | None] = mapped_column(String(64))
    expected_agent_digest: Mapped[str | None] = mapped_column(String(64))
    expected_persistence_dir: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AgentConversationSchedule(Base):
    __tablename__ = "agent_conversation_schedules"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'PAUSED')", name="ck_agent_schedule_status"),
        CheckConstraint(
            "workspace_mode IN ('AUTOMATION', 'EXISTING')", name="ck_agent_schedule_workspace_mode"
        ),
        CheckConstraint(
            "conversation_mode IN ('NEW', 'CONTINUE')", name="ck_agent_schedule_conversation_mode"
        ),
        CheckConstraint("length(cron_expression) > 0", name="ck_agent_schedule_cron_present"),
        CheckConstraint("row_version >= 1", name="ck_agent_schedule_row_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    # Only CONTINUE mode owns a durable conversation. NEW mode creates one per occurrence.
    binding_id: Mapped[str | None] = mapped_column(String(36), index=True)
    work_directory_id: Mapped[str | None] = mapped_column(String(36), index=True)
    workspace_mode: Mapped[str] = mapped_column(String(20), default="AUTOMATION")
    conversation_mode: Mapped[str] = mapped_column(String(20), default="NEW")
    model_provider_id: Mapped[str | None] = mapped_column(String(36), index=True)
    model_name: Mapped[str | None] = mapped_column(String(240))
    reasoning_effort: Mapped[str | None] = mapped_column(String(30))
    capability_version_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    credential_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    credentials_configured: Mapped[bool] = mapped_column(Boolean, default=False)
    name: Mapped[str] = mapped_column(String(220))
    prompt: Mapped[str] = mapped_column(Text)
    cron_expression: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AgentConversationScheduleOccurrence(Base):
    __tablename__ = "agent_conversation_schedule_occurrences"
    __table_args__ = (
        UniqueConstraint("schedule_id", "scheduled_for", name="uq_agent_schedule_occurrence_slot"),
        CheckConstraint(
            "trigger_kind IN ('SCHEDULED', 'MANUAL')", name="ck_agent_schedule_occurrence_trigger"
        ),
        CheckConstraint(
            "state IN ('PENDING', 'STARTED', 'FAILED')", name="ck_agent_schedule_occurrence_state"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    schedule_id: Mapped[str] = mapped_column(String(36), index=True)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger_kind: Mapped[str] = mapped_column(String(20), default="SCHEDULED")
    state: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    message_cursor: Mapped[str | None] = mapped_column(String(200))
    error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AgentSidebarConversation(Base):
    """A short-lived side conversation linked to one authorized source binding."""

    __tablename__ = "agent_sidebar_conversations"
    __table_args__ = (UniqueConstraint("sidebar_binding_id", name="uq_agent_sidebar_binding"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    source_binding_id: Mapped[str] = mapped_column(String(36), index=True)
    sidebar_binding_id: Mapped[str] = mapped_column(String(36), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AgentConversationMessageAttachment(Base):
    """A display projection for files attached to a formal user MessageEvent."""

    __tablename__ = "agent_conversation_message_attachments"
    __table_args__ = (
        UniqueConstraint(
            "binding_id", "event_id", "path", name="uq_agent_conversation_message_attachment"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    event_id: Mapped[str] = mapped_column(String(200), index=True)
    content: Mapped[str] = mapped_column(Text, default="")
    filename: Mapped[str] = mapped_column(String(240))
    mime_type: Mapped[str] = mapped_column(String(200))
    byte_size: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AgentMessageModelChange(Base):
    """Display projection: the model differed from the previous user event."""

    __tablename__ = "agent_message_model_changes"
    __table_args__ = (
        UniqueConstraint("binding_id", "event_id", name="uq_agent_message_model_change"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    event_id: Mapped[str] = mapped_column(String(200))
    from_provider_id: Mapped[str | None] = mapped_column(String(36))
    from_model_name: Mapped[str | None] = mapped_column(String(240))
    from_label: Mapped[str] = mapped_column(String(300))
    to_provider_id: Mapped[str | None] = mapped_column(String(36))
    to_model_name: Mapped[str | None] = mapped_column(String(240))
    to_label: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AgentAttachmentUpload(Base):
    """Resumable transfer state; completion creates an attachment or workspace file."""

    __tablename__ = "agent_attachment_uploads"
    __table_args__ = (
        CheckConstraint(
            "host_kind IN ('AGENT_WORKSPACE', 'FLOW_NODE')",
            name="ck_agent_attachment_upload_host_kind",
        ),
        CheckConstraint(
            "upload_kind IN ('ATTACHMENT', 'WORKSPACE_FILE')",
            name="ck_agent_attachment_upload_kind",
        ),
        CheckConstraint(
            "total_size > 0 AND total_size <= 104857600",
            name="ck_agent_attachment_upload_total_size",
        ),
        CheckConstraint("chunk_size = 262144", name="ck_agent_attachment_upload_chunk_size"),
        CheckConstraint(
            "status IN ('ACTIVE', 'COMPLETED', 'CANCELLED')",
            name="ck_agent_attachment_upload_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    host_kind: Mapped[str] = mapped_column(String(30), index=True)
    host_id: Mapped[str] = mapped_column(String(36), index=True)
    host_scope_id: Mapped[str | None] = mapped_column(String(36), index=True)
    binding_id: Mapped[str | None] = mapped_column(String(36), index=True)
    work_directory_id: Mapped[str | None] = mapped_column(String(36), index=True)
    attachment_owner_id: Mapped[str | None] = mapped_column(String(36), index=True)
    upload_kind: Mapped[str] = mapped_column(String(20), default="ATTACHMENT")
    target_path: Mapped[str | None] = mapped_column(String(500))
    filename: Mapped[str] = mapped_column(String(240))
    mime_type: Mapped[str] = mapped_column(String(200))
    total_size: Mapped[int] = mapped_column(Integer)
    chunk_size: Mapped[int] = mapped_column(Integer, default=262144)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AgentAttachmentUploadPart(Base):
    """One validated 256 KiB chunk belonging to a private upload session."""

    __tablename__ = "agent_attachment_upload_parts"
    __table_args__ = (
        UniqueConstraint("upload_id", "part_number", name="uq_agent_attachment_upload_part"),
        CheckConstraint("part_number >= 0", name="ck_agent_attachment_upload_part_number"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    upload_id: Mapped[str] = mapped_column(String(36), index=True)
    part_number: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AgentConversationCapability(Base):
    """Immutable registration history; last position per capability is current."""

    __tablename__ = "agent_conversation_capabilities"
    __table_args__ = (
        UniqueConstraint(
            "binding_id", "capability_version_id", name="uq_agent_conversation_capability"
        ),
        UniqueConstraint(
            "binding_id", "position", name="uq_agent_conversation_capability_position"
        ),
        CheckConstraint(
            "capability_type IN ('SKILL', 'MCP', 'PLUGIN', 'CONTEXT', 'AGENT_DEFINITION', 'HOOK')",
            name="ck_agent_conversation_capability_type",
        ),
        CheckConstraint("position >= 0", name="ck_agent_conversation_capability_position"),
        CheckConstraint(
            "(frozen_snapshot_json IS NULL AND frozen_snapshot_digest IS NULL) OR "
            "(frozen_snapshot_json IS NOT NULL AND frozen_snapshot_digest IS NOT NULL)",
            name="ck_conversation_capability_snapshot_pair",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    capability_version_id: Mapped[str] = mapped_column(String(36), index=True)
    capability_type: Mapped[str] = mapped_column(String(20))
    capability_key: Mapped[str] = mapped_column(String(160))
    digest: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer)
    # NULL means the legacy repository-dependent registration has not been
    # migrated. Never interpret it as an empty, independently restorable bundle.
    frozen_snapshot_json: Mapped[dict[str, object] | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    frozen_snapshot_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AgentConversationCredentialSync(Base):
    """Non-secret record of one credential version sent to a Conversation."""

    __tablename__ = "agent_conversation_credential_syncs"
    __table_args__ = (
        UniqueConstraint(
            "binding_id", "credential_id", name="uq_agent_conversation_credential_sync"
        ),
        CheckConstraint(
            "credential_row_version >= 1", name="ck_agent_conversation_credential_sync_version"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    credential_id: Mapped[str] = mapped_column(String(36), index=True)
    credential_row_version: Mapped[int] = mapped_column(Integer)
    context_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AgentConversationCommand(Base):
    __tablename__ = "agent_conversation_commands"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id",
            "idempotency_key",
            name="uq_agent_conversation_command_owner_key",
        ),
        CheckConstraint(
            "command_type IN ('CREATE', 'DELETE', 'RENAME', 'FORK')", name="ck_agent_command_type"
        ),
        CheckConstraint(
            "state IN ('PENDING', 'SUCCEEDED', 'AMBIGUOUS', 'FAILED')",
            name="ck_agent_command_state",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    workspace_id: Mapped[str | None] = mapped_column(String(36), index=True)
    host_kind: Mapped[str] = mapped_column(String(30), default="AGENT_WORKSPACE", index=True)
    host_id: Mapped[str] = mapped_column(String(36), index=True)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    command_type: Mapped[str] = mapped_column(String(20))
    idempotency_key: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(20), default="PENDING")
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    failure_summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AgentConversationUsageBucket(Base):
    """Durable, monotonic projection of one OpenHands usage bucket.

    OpenHands keeps the authoritative absolute counters in Conversation state.
    ``baseline_*`` freezes the counters inherited when this binding was created
    (notably for forks); ``observed_*`` is the greatest valid source snapshot.
    Aggregates therefore use ``observed - baseline`` and never add a repeated
    event read twice.
    """

    __tablename__ = "agent_conversation_usage_buckets"
    __table_args__ = (
        UniqueConstraint("binding_id", "usage_id", name="uq_agent_conversation_usage_bucket"),
        CheckConstraint(
            "baseline_prompt_tokens >= 0 AND baseline_completion_tokens >= 0 "
            "AND baseline_cache_read_tokens >= 0 AND baseline_cache_write_tokens >= 0 "
            "AND baseline_reasoning_tokens >= 0 AND baseline_cost_usd >= 0 "
            "AND observed_prompt_tokens >= baseline_prompt_tokens "
            "AND observed_completion_tokens >= baseline_completion_tokens "
            "AND observed_cache_read_tokens >= baseline_cache_read_tokens "
            "AND observed_cache_write_tokens >= baseline_cache_write_tokens "
            "AND observed_reasoning_tokens >= baseline_reasoning_tokens "
            "AND observed_cost_usd >= baseline_cost_usd",
            name="ck_agent_conversation_usage_monotonic",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    # The locator can be deleted after the cost has been attributed; do not use
    # a database FK/cascade here or historical Attempt/NodeRun totals vanish.
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    flow_run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    node_run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    node_attempt_id: Mapped[str | None] = mapped_column(String(36), index=True)
    openhands_conversation_id: Mapped[str] = mapped_column(String(100), index=True)
    usage_id: Mapped[str] = mapped_column(String(200))
    usage_kind: Mapped[str] = mapped_column(String(20), default="AUXILIARY")
    model_name: Mapped[str] = mapped_column(String(200), default="default")
    baseline_cost_usd: Mapped[float] = mapped_column(Numeric(20, 8), default=0)
    observed_cost_usd: Mapped[float] = mapped_column(Numeric(20, 8), default=0)
    baseline_prompt_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    observed_prompt_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    baseline_completion_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    observed_completion_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    baseline_cache_read_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    observed_cache_read_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    baseline_cache_write_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    observed_cache_write_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    baseline_reasoning_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    observed_reasoning_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AgentConversationSearch(Base):
    """Durable native-conversation search request; never stores message bodies."""

    __tablename__ = "agent_conversation_searches"
    __table_args__ = (
        CheckConstraint(
            "state IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED')",
            name="ck_agent_conversation_search_state",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    query: Mapped[str] = mapped_column(String(500))
    # ``None`` means every work directory in the Agent Workspace. A concrete
    # list freezes the user-selected directory groups for this durable job;
    # historical bindings retain their original version but still belong to
    # that stable group identity.
    work_directory_ids: Mapped[list[str] | None] = mapped_column(JSON)
    include_root: Mapped[bool] = mapped_column(Boolean, default=True)
    state: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    # A completed search may deliberately stop after its low-priority budget.
    # This is a successful, newest-first partial result rather than a failure.
    is_partial: Mapped[bool] = mapped_column(Boolean, default=False)
    partial_summary: Mapped[str | None] = mapped_column(Text)
    failure_summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentConversationSearchHit(Base):
    """Formal native Event identity returned by one durable search."""

    __tablename__ = "agent_conversation_search_hits"
    __table_args__ = (
        UniqueConstraint(
            "search_id", "binding_id", "event_id", name="uq_agent_conversation_search_hit"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    search_id: Mapped[str] = mapped_column(String(36), index=True)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    event_id: Mapped[str] = mapped_column(String(200))
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


def _normalize_default_host(
    _mapper: object,
    _connection: object,
    target: AgentConversationBinding | AgentConversationCommand,
) -> None:
    """Retain the historical Workspace-only construction contract.

    Direct callers predating the multi-host locator supplied only
    ``workspace_id``. FlowRun callers always provide explicit host lineage.
    """

    workspace_id = cast(str | None, getattr(target, "workspace_id", None))
    host_kind = cast(str | None, getattr(target, "host_kind", None))
    if host_kind not in {None, "AGENT_WORKSPACE"} or not workspace_id:
        return
    target.host_kind = "AGENT_WORKSPACE"
    if not cast(str | None, getattr(target, "host_id", None)):
        target.host_id = workspace_id
    if isinstance(target, AgentConversationBinding) and not cast(
        str | None, getattr(target, "conversation_scope_id", None)
    ):
        target.conversation_scope_id = workspace_id


event.listen(AgentConversationBinding, "before_insert", _normalize_default_host)
event.listen(AgentConversationCommand, "before_insert", _normalize_default_host)


__all__ = (
    "AgentChildConversation",
    "AgentConversationBinding",
    "AgentConversationHistoryGrant",
    "AgentSidebarConversation",
    "AgentConversationCapability",
    "AgentConversationCommand",
    "AgentMessageSubmission",
    "AgentConversationMessageAttachment",
    "AgentConversationSearch",
    "AgentConversationSearchHit",
)


class AgentMessageSubmission(Base):
    """Cancellation/delivery fence for one HTTP submission; never stores message text.

    ``event_id`` is the formal OpenHands user event created by a DELIVERED
    submission, so a browser that lost the HTTP response can claim it.
    """

    __tablename__ = "agent_message_submissions"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "binding_id", "submission_id", name="uq_agent_submission"
        ),
        CheckConstraint(
            "phase IN ('PREPARING', 'DISPATCHING', 'DELIVERED', 'FAILED', 'AMBIGUOUS', "
            "'CANCELLED')",
            name="ck_agent_submission_phase",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    binding_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_conversation_bindings.id", ondelete="CASCADE"), index=True
    )
    submission_id: Mapped[str] = mapped_column(String(200))
    phase: Mapped[str] = mapped_column(String(20), default="PREPARING")
    event_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    pause_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

"""Persistence models for isolated event response spaces."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from flowweave.shared.database import Base, now, uid


class ResponseSpace(Base):
    """One user's isolated event intake and response boundary."""

    __tablename__ = "response_spaces"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "name", name="uq_response_space_owner_name"),
        UniqueConstraint("owner_user_id", "id", name="uq_response_space_owner_id"),
        CheckConstraint("length(trim(name)) > 0", name="ck_response_space_name_nonblank"),
        CheckConstraint(
            "status IN ('ACTIVE', 'PAUSED', 'ARCHIVED')", name="ck_response_space_status"
        ),
        CheckConstraint("dispatch_concurrency = 1", name="ck_response_space_single_triage"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="PAUSED", index=True)
    triage_configuration_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    triage_configuration_version: Mapped[int] = mapped_column(Integer, default=1)
    handler_configuration_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    handler_configuration_version: Mapped[int] = mapped_column(Integer, default=1)
    dispatch_concurrency: Mapped[int] = mapped_column(Integer, default=1)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai")
    triage_day_cutover: Mapped[str] = mapped_column(String(5), default="00:00")
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ResponseTrigger(Base):
    """A Feishu group source and its body-matching rule."""

    __tablename__ = "response_triggers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "bot_webhook_secret_ref"],
            [
                "response_webhook_secrets.owner_user_id",
                "response_webhook_secrets.space_id",
                "response_webhook_secrets.id",
            ],
            ondelete="RESTRICT",
            name="fk_response_trigger_webhook_scope",
        ),
        ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="CASCADE",
            name="fk_response_trigger_owner_space",
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "name", name="uq_response_trigger_space_name"
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_trigger_owner_space_id"
        ),
        CheckConstraint("length(trim(name)) > 0", name="ck_response_trigger_name_nonblank"),
        CheckConstraint(
            "length(trim(feishu_chat_id)) > 0", name="ck_response_trigger_chat_nonblank"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    name: Mapped[str] = mapped_column(String(160))
    feishu_chat_id: Mapped[str] = mapped_column(String(200), index=True)
    bot_webhook_secret_ref: Mapped[str | None] = mapped_column(String(240))
    message_pattern: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    rule_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ResponseIssue(Base):
    """One durable problem; one issue has one primary Agent binding."""

    __tablename__ = "response_issues"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="CASCADE",
            name="fk_response_issue_owner_space",
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_issue_owner_space_id"
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "issue_number", name="uq_response_issue_space_number"
        ),
        UniqueConstraint(
            "owner_user_id", "primary_binding_id", name="uq_response_issue_primary_binding"
        ),
        CheckConstraint(
            "status IN ('OPEN', 'INVESTIGATING', 'OBSERVING', 'RESOLVED', 'CLOSED', 'MERGED')",
            name="ck_response_issue_status",
        ),
        CheckConstraint(
            "severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')", name="ck_response_issue_severity"
        ),
        CheckConstraint(
            "evidence_version >= 0 AND attention_version >= 0 AND reviewed_attention_version >= 0",
            name="ck_response_issue_versions_nonnegative",
        ),
        CheckConstraint(
            "reviewed_attention_version <= attention_version",
            name="ck_response_issue_review_watermark",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    issue_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    service_key: Mapped[str | None] = mapped_column(String(200), index=True)
    status: Mapped[str] = mapped_column(String(24), default="OPEN", index=True)
    severity: Mapped[str] = mapped_column(String(16), default="MEDIUM", index=True)
    evidence_version: Mapped[int] = mapped_column(Integer, default=0)
    attention_version: Mapped[int] = mapped_column(Integer, default=0)
    reviewed_attention_version: Mapped[int] = mapped_column(Integer, default=0)
    handler_configuration_version: Mapped[int] = mapped_column(Integer, default=1)
    handler_configuration_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    primary_binding_id: Mapped[str | None] = mapped_column(String(36), index=True)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ResponseEvent(Base):
    """Immutable source delivery retained independently from triage outcomes."""

    __tablename__ = "response_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="CASCADE",
            name="fk_response_event_owner_space",
        ),
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "trigger_id"],
            [
                "response_triggers.owner_user_id",
                "response_triggers.space_id",
                "response_triggers.id",
            ],
            ondelete="RESTRICT",
            name="fk_response_event_owner_trigger",
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "source_key", name="uq_response_event_space_source"
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_event_owner_space_id"
        ),
        CheckConstraint(
            "triage_state IN ('PENDING', 'CLAIMED', 'DECIDED', 'RETRY', 'REVIEW')",
            name="ck_response_event_triage_state",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    trigger_id: Mapped[str] = mapped_column(String(36), index=True)
    source_key: Mapped[str] = mapped_column(String(240))
    source_message_id: Mapped[str | None] = mapped_column(String(240), index=True)
    source_revision: Mapped[str | None] = mapped_column(String(120))
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    original_payload_ref: Mapped[str] = mapped_column(String(500))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    normalized_content: Mapped[str] = mapped_column(Text, default="")
    trigger_rule_version: Mapped[int] = mapped_column(Integer, default=1)
    rule_matched: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    triage_state: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    triage_decision_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ResponseIssueEvent(Base):
    """Append-only event-to-issue association, including later corrections."""

    __tablename__ = "response_issue_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "issue_id"],
            ["response_issues.owner_user_id", "response_issues.space_id", "response_issues.id"],
            ondelete="CASCADE",
            name="fk_response_issue_event_issue_scope",
        ),
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "event_id"],
            ["response_events.owner_user_id", "response_events.space_id", "response_events.id"],
            ondelete="CASCADE",
            name="fk_response_issue_event_event_scope",
        ),
        UniqueConstraint(
            "owner_user_id",
            "space_id",
            "issue_id",
            "event_id",
            "relation_version",
            name="uq_response_issue_event_version",
        ),
        CheckConstraint("relation_version >= 1", name="ck_response_issue_event_version_positive"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    issue_id: Mapped[str] = mapped_column(String(36), index=True)
    event_id: Mapped[str] = mapped_column(String(36), index=True)
    relation_version: Mapped[int] = mapped_column(Integer, default=1)
    relation_kind: Mapped[str] = mapped_column(String(40), default="EVIDENCE")
    decision_ref: Mapped[str | None] = mapped_column(String(36))
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ResponseIssueEvidence(Base):
    """Immutable, versioned evidence and business changes for an issue."""

    __tablename__ = "response_issue_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "issue_id"],
            ["response_issues.owner_user_id", "response_issues.space_id", "response_issues.id"],
            ondelete="CASCADE",
            name="fk_response_issue_evidence_issue_scope",
        ),
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "source_event_id"],
            ["response_events.owner_user_id", "response_events.space_id", "response_events.id"],
            ondelete="RESTRICT",
            name="fk_response_issue_evidence_source_event_scope",
        ),
        UniqueConstraint(
            "owner_user_id",
            "space_id",
            "issue_id",
            "version",
            name="uq_response_issue_evidence_version",
        ),
        CheckConstraint("version >= 1", name="ck_response_issue_evidence_version_positive"),
        CheckConstraint(
            "change_kind IN ('INITIAL', 'NEW_EVIDENCE', 'IMPACT_CHANGED', "
            "'SEVERITY_CHANGED', 'FINDING', 'RECOVERY', 'CORRECTION')",
            name="ck_response_issue_evidence_kind",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    issue_id: Mapped[str] = mapped_column(String(36), index=True)
    version: Mapped[int] = mapped_column(Integer)
    change_kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(300))
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source_event_id: Mapped[str | None] = mapped_column(String(36), index=True)
    source_binding_id: Mapped[str | None] = mapped_column(String(36), index=True)
    requires_attention: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    attention_version: Mapped[int | None] = mapped_column(Integer)
    supersedes_evidence_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class ResponseTriageSession(Base):
    """One formal OpenHands triage Binding segment within a local business day."""

    __tablename__ = "response_triage_sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="CASCADE",
            name="fk_response_triage_session_owner_space",
        ),
        UniqueConstraint(
            "owner_user_id",
            "space_id",
            "business_date",
            "segment_no",
            name="uq_response_triage_session_day_segment",
        ),
        UniqueConstraint("owner_user_id", "binding_id", name="uq_response_triage_session_binding"),
        UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_triage_session_scope"
        ),
        CheckConstraint("segment_no >= 1", name="ck_response_triage_session_segment_positive"),
        CheckConstraint(
            "state IN ('ACTIVE', 'WAITING', 'SEALED', 'FAILED')",
            name="ck_response_triage_session_state",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    segment_no: Mapped[int] = mapped_column(Integer, default=1)
    binding_id: Mapped[str | None] = mapped_column(String(36), index=True)
    state: Mapped[str] = mapped_column(String(16), default="WAITING", index=True)
    config_version: Mapped[int] = mapped_column(Integer, default=1)
    seal_reason: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ResponseTriageBatch(Base):
    """A frozen, serially claimed set of events for one triage session."""

    __tablename__ = "response_triage_batches"
    __table_args__ = (
        CheckConstraint(
            "(configuration_snapshot_json IS NULL AND configuration_version IS NULL) OR "
            "(configuration_snapshot_json IS NOT NULL AND configuration_version IS NOT NULL "
            "AND configuration_version >= 1)",
            name="ck_response_batch_configuration_pair",
        ),
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "triage_session_id"],
            [
                "response_triage_sessions.owner_user_id",
                "response_triage_sessions.space_id",
                "response_triage_sessions.id",
            ],
            ondelete="CASCADE",
            name="fk_response_triage_batch_session_scope",
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_triage_batch_owner_space_id"
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "batch_key", name="uq_response_triage_batch_key"
        ),
        CheckConstraint(
            "state IN ('PENDING', 'CLAIMED', 'DISPATCHING', 'RUNNING', "
            "'SUCCEEDED', 'RETRY', 'FAILED')",
            name="ck_response_triage_batch_state",
        ),
        CheckConstraint(
            "fencing_generation >= 0 AND attempts >= 0",
            name="ck_response_triage_batch_counters_nonnegative",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    triage_session_id: Mapped[str] = mapped_column(String(36), index=True)
    batch_key: Mapped[str] = mapped_column(String(200))
    configuration_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    configuration_version: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    event_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    input_high_watermark: Mapped[str | None] = mapped_column(String(36))
    fencing_generation: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(160))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    last_error_code: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ResponseTriageBatchEvent(Base):
    """Frozen membership of a source event in its triage batch."""

    __tablename__ = "response_triage_batch_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "batch_id"],
            [
                "response_triage_batches.owner_user_id",
                "response_triage_batches.space_id",
                "response_triage_batches.id",
            ],
            ondelete="CASCADE",
            name="fk_response_triage_batch_event_batch_scope",
        ),
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "event_id"],
            ["response_events.owner_user_id", "response_events.space_id", "response_events.id"],
            ondelete="RESTRICT",
            name="fk_response_triage_batch_event_event_scope",
        ),
        UniqueConstraint(
            "owner_user_id",
            "space_id",
            "batch_id",
            "event_id",
            name="uq_response_triage_batch_event",
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "event_id", name="uq_response_triage_event_claim"
        ),
        CheckConstraint(
            "decision_state IN ('PENDING', 'DECIDED', 'RETRY', 'REVIEW')",
            name="ck_response_triage_batch_event_decision_state",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    batch_id: Mapped[str] = mapped_column(String(36), index=True)
    event_id: Mapped[str] = mapped_column(String(36), index=True)
    decision_state: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    decision_ref: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


Index(
    "ix_response_events_pending_space_received",
    ResponseEvent.__table__.c.owner_user_id,
    ResponseEvent.__table__.c.space_id,
    ResponseEvent.__table__.c.received_at,
    postgresql_where=(ResponseEvent.triage_state == "PENDING")
    & ResponseEvent.rule_matched.is_(True),
)
Index(
    "uq_response_triage_batch_one_active_per_space",
    ResponseTriageBatch.__table__.c.owner_user_id,
    ResponseTriageBatch.__table__.c.space_id,
    unique=True,
    postgresql_where=ResponseTriageBatch.state.in_(["CLAIMED", "DISPATCHING", "RUNNING"]),
)


__all__ = (
    "ResponseEvent",
    "ResponseIssue",
    "ResponseIssueEvent",
    "ResponseIssueEvidence",
    "ResponseSpace",
    "ResponseTrigger",
    "ResponseTriageBatch",
    "ResponseTriageBatchEvent",
    "ResponseTriageSession",
)


class ResponseWebhookSecret(Base):
    """Encrypted outbound webhook; never an Agent credential."""

    __tablename__ = "response_webhook_secrets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="RESTRICT",
            name="fk_response_webhook_secret_space",
        ),
        UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_webhook_secret_scope"
        ),
        CheckConstraint("row_version >= 1", name="ck_response_webhook_secret_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    encrypted_value: Mapped[bytes] = mapped_column(LargeBinary)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ResponseFeishuConnection(Base):
    """Space-owned event subscription credentials, separate from outgoing hooks."""

    __tablename__ = "response_feishu_connections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="RESTRICT",
            name="fk_response_feishu_connection_space",
        ),
        UniqueConstraint("owner_user_id", "space_id", name="uq_response_feishu_connection_space"),
        UniqueConstraint("callback_id", name="uq_response_feishu_callback_id"),
        CheckConstraint("row_version >= 1", name="ck_response_feishu_connection_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    callback_id: Mapped[str] = mapped_column(String(36), default=uid)
    app_id: Mapped[str] = mapped_column(String(120))
    encrypted_verification_token: Mapped[bytes] = mapped_column(LargeBinary)
    encrypted_encrypt_key: Mapped[bytes] = mapped_column(LargeBinary)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ResponseToolGrant(Base):
    """Revocable native-MCP grant; content lives in issue/event records."""

    __tablename__ = "response_tool_grants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "batch_id"],
            [
                "response_triage_batches.owner_user_id",
                "response_triage_batches.space_id",
                "response_triage_batches.id",
            ],
            ondelete="RESTRICT",
            name="fk_response_tool_grant_batch",
        ),
        UniqueConstraint("owner_user_id", "batch_id", name="uq_response_tool_grant_batch"),
        CheckConstraint("fencing_generation >= 1", name="ck_response_tool_grant_fence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    batch_id: Mapped[str] = mapped_column(String(36), index=True)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    runtime_session_id: Mapped[str] = mapped_column(String(36))
    native_conversation_id: Mapped[str] = mapped_column(String(36))
    work_directory_version_id: Mapped[str] = mapped_column(String(36))
    capability_version_id: Mapped[str] = mapped_column(String(36))
    capability_digest: Mapped[str] = mapped_column(String(64))
    runtime_manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    token_digest: Mapped[str] = mapped_column(String(64))
    encrypted_token: Mapped[bytes] = mapped_column(LargeBinary)
    fencing_generation: Mapped[int] = mapped_column(Integer, default=1)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ResponseIssueWork(Base):
    """One durable processing intent, independent from native execution state."""

    __tablename__ = "response_issue_work"
    __table_args__ = (
        CheckConstraint(
            "delivered_evidence_version >= 0 AND "
            "(target_evidence_version IS NULL OR "
            "delivered_evidence_version <= target_evidence_version)",
            name="ck_response_work_delivered_evidence",
        ),
        UniqueConstraint("owner_user_id", "space_id", "id", name="uq_response_issue_work_scope"),
        CheckConstraint(
            "target_evidence_version IS NULL OR target_evidence_version >= 1",
            name="ck_response_work_evidence_target",
        ),
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "issue_id"],
            ["response_issues.owner_user_id", "response_issues.space_id", "response_issues.id"],
            ondelete="RESTRICT",
            name="fk_response_issue_work_scope",
        ),
        UniqueConstraint(
            "owner_user_id",
            "issue_id",
            "target_attention_version",
            name="uq_response_issue_work_target",
        ),
        CheckConstraint("target_attention_version >= 1", name="ck_response_issue_work_target"),
        CheckConstraint(
            "state IN ('PENDING','DISPATCHING','RUNNING','SUCCEEDED','FAILED','UNKNOWN')",
            name="ck_response_issue_work_state",
        ),
        Index(
            "uq_response_issue_work_active",
            "owner_user_id",
            "issue_id",
            unique=True,
            postgresql_where=text("state IN ('PENDING','DISPATCHING','RUNNING','UNKNOWN')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    issue_id: Mapped[str] = mapped_column(String(36), index=True)
    target_attention_version: Mapped[int] = mapped_column(Integer)
    target_evidence_version: Mapped[int | None] = mapped_column(Integer)
    delivered_evidence_version: Mapped[int] = mapped_column(Integer, default=0)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    binding_id: Mapped[str | None] = mapped_column(String(36))
    last_error_code: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ResponseHandlerGrant(Base):
    """Revocable issue-processing grant; tokens never carry event content."""

    __tablename__ = "response_handler_grants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_user_id", "space_id", "work_id"],
            [
                "response_issue_work.owner_user_id",
                "response_issue_work.space_id",
                "response_issue_work.id",
            ],
            ondelete="RESTRICT",
            name="fk_response_handler_grant_work",
        ),
        UniqueConstraint("owner_user_id", "work_id", name="uq_response_handler_grant_work"),
        CheckConstraint("fencing_generation >= 1", name="ck_response_handler_grant_fence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    space_id: Mapped[str] = mapped_column(String(36), index=True)
    work_id: Mapped[str] = mapped_column(String(36), index=True)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    runtime_session_id: Mapped[str] = mapped_column(String(36))
    native_conversation_id: Mapped[str] = mapped_column(String(36))
    work_directory_version_id: Mapped[str] = mapped_column(String(36))
    capability_version_id: Mapped[str] = mapped_column(String(36))
    capability_digest: Mapped[str] = mapped_column(String(64))
    runtime_manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    token_digest: Mapped[str] = mapped_column(String(64))
    encrypted_token: Mapped[bytes] = mapped_column(LargeBinary)
    fencing_generation: Mapped[int] = mapped_column(Integer, default=1)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ResponseListenerBot(Base):
    """One platform-wide listener; credentials never belong to a space."""

    __tablename__ = "response_listener_bot"
    __tenant_scoped__: ClassVar[bool] = False
    owner_user_id: ClassVar[None] = None
    __table_args__ = (
        CheckConstraint("id = 'singleton'", name="ck_response_listener_singleton"),
        CheckConstraint("row_version >= 1", name="ck_response_listener_version"),
    )

    id: Mapped[str] = mapped_column(String(20), primary_key=True, default="singleton")
    app_id: Mapped[str] = mapped_column(String(120))
    encrypted_app_secret: Mapped[bytes] = mapped_column(LargeBinary)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_user_id: Mapped[str] = mapped_column(String(36))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

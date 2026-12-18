"""Create isolated response-space, event, issue, and triage tables.

Revision ID: 0220_response_space_core_tables
Revises: 0219_stop_legacy_personal_assistant_runtime
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0220_response_space_core_tables"
down_revision = "0219_stop_legacy_personal_assistant_runtime"
branch_labels = None
depends_on = None


TABLES = (
    "response_spaces",
    "response_triggers",
    "response_events",
    "response_issues",
    "response_issue_events",
    "response_issue_evidence",
    "response_triage_sessions",
    "response_triage_batches",
    "response_triage_batch_events",
)


def _owner_scope() -> str:
    return (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )


def upgrade() -> None:
    op.create_table(
        "response_spaces",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("triage_configuration_json", sa.JSON(), nullable=False),
        sa.Column("triage_configuration_version", sa.Integer(), nullable=False),
        sa.Column("handler_configuration_json", sa.JSON(), nullable=False),
        sa.Column("handler_configuration_version", sa.Integer(), nullable=False),
        sa.Column("dispatch_concurrency", sa.Integer(), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("triage_day_cutover", sa.String(5), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_user_id", "name", name="uq_response_space_owner_name"),
        sa.UniqueConstraint("owner_user_id", "id", name="uq_response_space_owner_id"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_response_space_name_nonblank"),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'PAUSED', 'ARCHIVED')", name="ck_response_space_status"
        ),
        sa.CheckConstraint("dispatch_concurrency = 1", name="ck_response_space_single_triage"),
    )
    op.create_index("ix_response_spaces_owner_user_id", "response_spaces", ["owner_user_id"])
    op.create_index("ix_response_spaces_status", "response_spaces", ["status"])

    op.create_table(
        "response_triggers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("feishu_chat_id", sa.String(200), nullable=False),
        sa.Column("bot_webhook_secret_ref", sa.String(240)),
        sa.Column("message_pattern", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="CASCADE",
            name="fk_response_trigger_owner_space",
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "name", name="uq_response_trigger_space_name"
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_trigger_owner_space_id"
        ),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_response_trigger_name_nonblank"),
        sa.CheckConstraint(
            "length(trim(feishu_chat_id)) > 0", name="ck_response_trigger_chat_nonblank"
        ),
    )
    for column in ("owner_user_id", "space_id", "feishu_chat_id", "enabled"):
        op.create_index(f"ix_response_triggers_{column}", "response_triggers", [column])

    op.create_table(
        "response_issues",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("issue_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("service_key", sa.String(200)),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("evidence_version", sa.Integer(), nullable=False),
        sa.Column("attention_version", sa.Integer(), nullable=False),
        sa.Column("reviewed_attention_version", sa.Integer(), nullable=False),
        sa.Column("handler_configuration_version", sa.Integer(), nullable=False),
        sa.Column("primary_binding_id", sa.String(36)),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="CASCADE",
            name="fk_response_issue_owner_space",
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_issue_owner_space_id"
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "issue_number", name="uq_response_issue_space_number"
        ),
        sa.UniqueConstraint(
            "owner_user_id", "primary_binding_id", name="uq_response_issue_primary_binding"
        ),
        sa.CheckConstraint(
            "status IN ('OPEN', 'INVESTIGATING', 'OBSERVING', 'RESOLVED', 'CLOSED', 'MERGED')",
            name="ck_response_issue_status",
        ),
        sa.CheckConstraint(
            "severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')", name="ck_response_issue_severity"
        ),
        sa.CheckConstraint(
            "evidence_version >= 0 AND attention_version >= 0 AND reviewed_attention_version >= 0",
            name="ck_response_issue_versions_nonnegative",
        ),
        sa.CheckConstraint(
            "reviewed_attention_version <= attention_version",
            name="ck_response_issue_review_watermark",
        ),
    )
    for column in (
        "owner_user_id",
        "space_id",
        "service_key",
        "status",
        "severity",
        "primary_binding_id",
        "last_seen_at",
    ):
        op.create_index(f"ix_response_issues_{column}", "response_issues", [column])

    op.create_table(
        "response_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("trigger_id", sa.String(36), nullable=False),
        sa.Column("source_key", sa.String(240), nullable=False),
        sa.Column("source_message_id", sa.String(240)),
        sa.Column("source_revision", sa.String(120)),
        sa.Column("occurred_at", sa.DateTime(timezone=True)),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("original_payload_ref", sa.String(500), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("normalized_content", sa.Text(), nullable=False),
        sa.Column("trigger_rule_version", sa.Integer(), nullable=False),
        sa.Column("rule_matched", sa.Boolean(), nullable=False),
        sa.Column("triage_state", sa.String(16), nullable=False),
        sa.Column("triage_decision_json", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="CASCADE",
            name="fk_response_event_owner_space",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "trigger_id"],
            [
                "response_triggers.owner_user_id",
                "response_triggers.space_id",
                "response_triggers.id",
            ],
            ondelete="RESTRICT",
            name="fk_response_event_owner_trigger",
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "source_key", name="uq_response_event_space_source"
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_event_owner_space_id"
        ),
        sa.CheckConstraint(
            "triage_state IN ('PENDING', 'CLAIMED', 'DECIDED', 'RETRY', 'REVIEW')",
            name="ck_response_event_triage_state",
        ),
    )
    for column in (
        "owner_user_id",
        "space_id",
        "trigger_id",
        "source_message_id",
        "occurred_at",
        "received_at",
        "rule_matched",
        "triage_state",
    ):
        op.create_index(f"ix_response_events_{column}", "response_events", [column])
    op.create_index(
        "ix_response_events_pending_space_received",
        "response_events",
        ["owner_user_id", "space_id", "received_at"],
        postgresql_where=sa.text("triage_state = 'PENDING' AND rule_matched"),
    )

    op.create_table(
        "response_issue_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("issue_id", sa.String(36), nullable=False),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("relation_version", sa.Integer(), nullable=False),
        sa.Column("relation_kind", sa.String(40), nullable=False),
        sa.Column("decision_ref", sa.String(36)),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "issue_id"],
            ["response_issues.owner_user_id", "response_issues.space_id", "response_issues.id"],
            ondelete="CASCADE",
            name="fk_response_issue_event_issue_scope",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "event_id"],
            ["response_events.owner_user_id", "response_events.space_id", "response_events.id"],
            ondelete="CASCADE",
            name="fk_response_issue_event_event_scope",
        ),
        sa.UniqueConstraint(
            "owner_user_id",
            "space_id",
            "issue_id",
            "event_id",
            "relation_version",
            name="uq_response_issue_event_version",
        ),
        sa.CheckConstraint(
            "relation_version >= 1", name="ck_response_issue_event_version_positive"
        ),
    )
    for column in ("owner_user_id", "space_id", "issue_id", "event_id", "is_current"):
        op.create_index(f"ix_response_issue_events_{column}", "response_issue_events", [column])

    op.create_table(
        "response_issue_evidence",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("issue_id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("change_kind", sa.String(32), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("detail_json", sa.JSON(), nullable=False),
        sa.Column("source_event_id", sa.String(36)),
        sa.Column("source_binding_id", sa.String(36)),
        sa.Column("requires_attention", sa.Boolean(), nullable=False),
        sa.Column("attention_version", sa.Integer()),
        sa.Column("supersedes_evidence_id", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "issue_id"],
            ["response_issues.owner_user_id", "response_issues.space_id", "response_issues.id"],
            ondelete="CASCADE",
            name="fk_response_issue_evidence_issue_scope",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "source_event_id"],
            ["response_events.owner_user_id", "response_events.space_id", "response_events.id"],
            ondelete="RESTRICT",
            name="fk_response_issue_evidence_source_event_scope",
        ),
        sa.UniqueConstraint(
            "owner_user_id",
            "space_id",
            "issue_id",
            "version",
            name="uq_response_issue_evidence_version",
        ),
        sa.CheckConstraint("version >= 1", name="ck_response_issue_evidence_version_positive"),
        sa.CheckConstraint(
            "change_kind IN ('INITIAL', 'NEW_EVIDENCE', 'IMPACT_CHANGED', "
            "'SEVERITY_CHANGED', 'FINDING', 'RECOVERY', 'CORRECTION')",
            name="ck_response_issue_evidence_kind",
        ),
    )
    for column in (
        "owner_user_id",
        "space_id",
        "issue_id",
        "source_event_id",
        "source_binding_id",
        "requires_attention",
        "created_at",
    ):
        op.create_index(f"ix_response_issue_evidence_{column}", "response_issue_evidence", [column])

    op.create_table(
        "response_triage_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("segment_no", sa.Integer(), nullable=False),
        sa.Column("binding_id", sa.String(36)),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("config_version", sa.Integer(), nullable=False),
        sa.Column("seal_reason", sa.String(32)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("sealed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="CASCADE",
            name="fk_response_triage_session_owner_space",
        ),
        sa.UniqueConstraint(
            "owner_user_id",
            "space_id",
            "business_date",
            "segment_no",
            name="uq_response_triage_session_day_segment",
        ),
        sa.UniqueConstraint(
            "owner_user_id", "binding_id", name="uq_response_triage_session_binding"
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_triage_session_scope"
        ),
        sa.CheckConstraint("segment_no >= 1", name="ck_response_triage_session_segment_positive"),
        sa.CheckConstraint(
            "state IN ('ACTIVE', 'WAITING', 'SEALED', 'FAILED')",
            name="ck_response_triage_session_state",
        ),
    )
    for column in ("owner_user_id", "space_id", "business_date", "binding_id", "state"):
        op.create_index(
            f"ix_response_triage_sessions_{column}", "response_triage_sessions", [column]
        )

    op.create_table(
        "response_triage_batches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("triage_session_id", sa.String(36), nullable=False),
        sa.Column("batch_key", sa.String(200), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("event_ids_json", sa.JSON(), nullable=False),
        sa.Column("input_high_watermark", sa.String(36)),
        sa.Column("fencing_generation", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.String(160)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error_code", sa.String(120)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "triage_session_id"],
            [
                "response_triage_sessions.owner_user_id",
                "response_triage_sessions.space_id",
                "response_triage_sessions.id",
            ],
            ondelete="CASCADE",
            name="fk_response_triage_batch_session_scope",
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_triage_batch_owner_space_id"
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "batch_key", name="uq_response_triage_batch_key"
        ),
        sa.CheckConstraint(
            "state IN ('PENDING', 'CLAIMED', 'DISPATCHING', 'RUNNING', "
            "'SUCCEEDED', 'RETRY', 'FAILED')",
            name="ck_response_triage_batch_state",
        ),
        sa.CheckConstraint(
            "fencing_generation >= 0 AND attempts >= 0",
            name="ck_response_triage_batch_counters_nonnegative",
        ),
    )
    for column in (
        "owner_user_id",
        "space_id",
        "triage_session_id",
        "state",
        "lease_expires_at",
        "available_at",
    ):
        op.create_index(f"ix_response_triage_batches_{column}", "response_triage_batches", [column])
    op.create_index(
        "uq_response_triage_batch_one_active_per_space",
        "response_triage_batches",
        ["owner_user_id", "space_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('CLAIMED', 'DISPATCHING', 'RUNNING')"),
    )

    op.create_table(
        "response_triage_batch_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("decision_state", sa.String(16), nullable=False),
        sa.Column("decision_ref", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "batch_id"],
            [
                "response_triage_batches.owner_user_id",
                "response_triage_batches.space_id",
                "response_triage_batches.id",
            ],
            ondelete="CASCADE",
            name="fk_response_triage_batch_event_batch_scope",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "event_id"],
            ["response_events.owner_user_id", "response_events.space_id", "response_events.id"],
            ondelete="RESTRICT",
            name="fk_response_triage_batch_event_event_scope",
        ),
        sa.UniqueConstraint(
            "owner_user_id",
            "space_id",
            "batch_id",
            "event_id",
            name="uq_response_triage_batch_event",
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "event_id", name="uq_response_triage_event_claim"
        ),
        sa.CheckConstraint(
            "decision_state IN ('PENDING', 'DECIDED', 'RETRY', 'REVIEW')",
            name="ck_response_triage_batch_event_decision_state",
        ),
    )
    for column in (
        "owner_user_id",
        "space_id",
        "batch_id",
        "event_id",
        "decision_state",
    ):
        op.create_index(
            f"ix_response_triage_batch_events_{column}",
            "response_triage_batch_events",
            [column],
        )

    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        op.execute(
            f'CREATE POLICY "pl_tenant_{table}" ON "{table}" '
            f"USING ({_owner_scope()}) WITH CHECK ({_owner_scope()})"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)

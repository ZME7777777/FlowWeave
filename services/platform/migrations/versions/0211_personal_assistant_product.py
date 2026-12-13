"""Create user-isolated personal assistant product records.

Revision ID: 0211_personal_assistant_product
Revises: 0210_personal_memory_sync
"""

import sqlalchemy as sa
from alembic import op

revision = "0211_personal_assistant_product"
down_revision = "0210_personal_memory_sync"
branch_labels = None
depends_on = None


def _tenant_policy(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    policy = (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )
    op.execute(f"CREATE POLICY pl_tenant_{table} ON {table} USING ({policy}) WITH CHECK ({policy})")


def upgrade() -> None:
    op.create_table(
        "personal_assistant_profiles",
        sa.Column("owner_user_id", sa.String(length=36), primary_key=True),
        sa.Column("default_model_provider_id", sa.String(length=36)),
        sa.Column("default_model_name", sa.String(length=240)),
        sa.Column("default_reasoning_effort", sa.String(length=30)),
        sa.Column("instructions", sa.Text()),
        sa.Column("capability_version_ids_json", sa.JSON(), nullable=False),
        sa.Column("credential_ids_json", sa.JSON(), nullable=False),
        sa.Column("proactive_mode", sa.String(length=30), nullable=False),
        sa.Column("quiet_hours_json", sa.JSON(), nullable=False),
        sa.Column("daily_message_limit", sa.Integer(), nullable=False),
        sa.Column("minimum_interval_minutes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "proactive_mode IN ('OFF', 'SUGGEST_ONLY', 'IMPORTANT_ONLY', 'AUTOMATIC')",
            name="ck_personal_assistant_profile_proactive_mode",
        ),
        sa.CheckConstraint(
            "daily_message_limit >= 0", name="ck_personal_assistant_profile_daily_limit"
        ),
        sa.CheckConstraint(
            "minimum_interval_minutes >= 0",
            name="ck_personal_assistant_profile_minimum_interval",
        ),
    )
    op.create_index(
        "ix_personal_assistant_profiles_default_model_provider_id",
        "personal_assistant_profiles",
        ["default_model_provider_id"],
    )
    _tenant_policy("personal_assistant_profiles")

    op.create_table(
        "personal_assistant_conversations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("owner_user_id", sa.String(length=36), nullable=False),
        sa.Column("binding_id", sa.String(length=36), nullable=False),
        sa.Column("date_bucket", sa.Date(), nullable=False),
        sa.Column("origin", sa.String(length=20), nullable=False),
        sa.Column("conversation_kind", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("binding_id", name="uq_personal_assistant_conversation_binding"),
        sa.CheckConstraint(
            "origin IN ('USER', 'PROACTIVE')",
            name="ck_personal_assistant_conversation_origin",
        ),
        sa.CheckConstraint(
            "conversation_kind IN ('STANDARD', 'DAILY_FOCUS')",
            name="ck_personal_assistant_conversation_kind",
        ),
    )
    for column in ("owner_user_id", "binding_id", "date_bucket"):
        op.create_index(
            f"ix_personal_assistant_conversations_{column}",
            "personal_assistant_conversations",
            [column],
        )
    _tenant_policy("personal_assistant_conversations")

    op.create_table(
        "personal_assistant_signals",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("owner_user_id", sa.String(length=36), nullable=False),
        sa.Column("source_binding_id", sa.String(length=36)),
        sa.Column("source_event_id", sa.String(length=200)),
        sa.Column("signal_type", sa.String(length=60), nullable=False),
        sa.Column("dedupe_key", sa.String(length=200), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "owner_user_id", "dedupe_key", name="uq_personal_assistant_signal_owner_dedupe"
        ),
        sa.CheckConstraint(
            "state IN ('PENDING', 'EVALUATING', 'CONSUMED', 'SUPPRESSED')",
            name="ck_personal_assistant_signal_state",
        ),
    )
    for column in ("owner_user_id", "source_binding_id", "state", "due_at"):
        op.create_index(
            f"ix_personal_assistant_signals_{column}",
            "personal_assistant_signals",
            [column],
        )
    _tenant_policy("personal_assistant_signals")

    op.create_table(
        "personal_assistant_proposals",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("owner_user_id", sa.String(length=36), nullable=False),
        sa.Column("signal_id", sa.String(length=36)),
        sa.Column("target_binding_id", sa.String(length=36)),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("priority", sa.String(length=20), nullable=False),
        sa.Column("dedupe_key", sa.String(length=200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_refs_json", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("policy_reason", sa.String(length=240)),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "owner_user_id", "dedupe_key", name="uq_personal_assistant_proposal_owner_dedupe"
        ),
        sa.CheckConstraint(
            "state IN ('PENDING', 'DELIVERED', 'SUPPRESSED', 'DISMISSED', 'FAILED')",
            name="ck_personal_assistant_proposal_state",
        ),
    )
    for column in ("owner_user_id", "signal_id", "target_binding_id", "state"):
        op.create_index(
            f"ix_personal_assistant_proposals_{column}",
            "personal_assistant_proposals",
            [column],
        )
    _tenant_policy("personal_assistant_proposals")

    op.create_table(
        "personal_memory_search_audits",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("owner_user_id", sa.String(length=36), nullable=False),
        sa.Column("query_digest", sa.String(length=64), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_personal_memory_search_audits_owner_user_id",
        "personal_memory_search_audits",
        ["owner_user_id"],
    )
    _tenant_policy("personal_memory_search_audits")


def downgrade() -> None:
    for table in (
        "personal_memory_search_audits",
        "personal_assistant_proposals",
        "personal_assistant_signals",
        "personal_assistant_conversations",
        "personal_assistant_profiles",
    ):
        op.drop_table(table)

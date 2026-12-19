"""Add the user-isolated personal assistant event pool.

Revision ID: 0213_personal_assistant_event_pool
Revises: 0212_personal_assistant_signal_evaluation
"""

import sqlalchemy as sa
from alembic import op

revision = "0213_personal_assistant_event_pool"
down_revision = "0212_personal_assistant_signal_evaluation"
branch_labels = None
depends_on = None


def _tenant_policy(table: str) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    predicate = (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )
    op.execute(
        f'CREATE POLICY "pl_tenant_{table}" ON "{table}" '
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )


def upgrade() -> None:
    op.create_table(
        "personal_assistant_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("event_key", sa.String(200), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("priority", sa.String(20), nullable=False),
        sa.Column("confidence", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("topic_keys_json", sa.JSON(), nullable=False),
        sa.Column("source_refs_json", sa.JSON(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("follow_up_after", sa.DateTime(timezone=True)),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_notified_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "owner_user_id", "event_key", name="uq_personal_assistant_event_owner_key"
        ),
        sa.CheckConstraint(
            "event_type IN ('UNRESOLVED', 'DEADLINE', 'DECISION_BLOCKER', "
            "'TOPIC_INTEREST', 'EXTERNAL_CHANGE', 'INFORMATION_CONFLICT', "
            "'WEEKLY_REVIEW', 'OPPORTUNITY')",
            name="ck_personal_assistant_event_type",
        ),
        sa.CheckConstraint(
            "state IN ('OPEN', 'SNOOZED', 'RESOLVED', 'EXPIRED', 'DISMISSED')",
            name="ck_personal_assistant_event_state",
        ),
        sa.CheckConstraint(
            "priority IN ('LOW', 'NORMAL', 'HIGH', 'URGENT')",
            name="ck_personal_assistant_event_priority",
        ),
    )
    for column in ("owner_user_id", "event_type", "state", "due_at", "follow_up_after"):
        op.create_index(
            f"ix_personal_assistant_events_{column}", "personal_assistant_events", [column]
        )
    _tenant_policy("personal_assistant_events")

    op.create_table(
        "personal_assistant_event_evidence",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("evidence_key", sa.String(200), nullable=False),
        sa.Column("evidence_kind", sa.String(20), nullable=False),
        sa.Column("source_binding_id", sa.String(36)),
        sa.Column("source_event_id", sa.String(200)),
        sa.Column("source_uri", sa.String(2000)),
        sa.Column("title", sa.String(500)),
        sa.Column("excerpt", sa.Text()),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "event_id", "evidence_key", name="uq_personal_assistant_event_evidence_key"
        ),
        sa.CheckConstraint(
            "evidence_kind IN ('CONVERSATION', 'MEMORY', 'EXTERNAL')",
            name="ck_personal_assistant_event_evidence_kind",
        ),
    )
    for column in ("owner_user_id", "event_id", "source_binding_id"):
        op.create_index(
            f"ix_personal_assistant_event_evidence_{column}",
            "personal_assistant_event_evidence",
            [column],
        )
    _tenant_policy("personal_assistant_event_evidence")


def downgrade() -> None:
    op.drop_table("personal_assistant_event_evidence")
    op.drop_table("personal_assistant_events")

"""Persist bounded, deduplicated response issue processing intents."""

import sqlalchemy as sa
from alembic import op

revision = "0226_response_issue_work"
down_revision = "0225_response_issue_configuration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "response_issue_work",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("issue_id", sa.String(36), nullable=False),
        sa.Column("target_attention_version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("binding_id", sa.String(36)),
        sa.Column("last_error_code", sa.String(120)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "issue_id"],
            ["response_issues.owner_user_id", "response_issues.space_id", "response_issues.id"],
            ondelete="RESTRICT",
            name="fk_response_issue_work_scope",
        ),
        sa.UniqueConstraint(
            "owner_user_id",
            "issue_id",
            "target_attention_version",
            name="uq_response_issue_work_target",
        ),
        sa.CheckConstraint("target_attention_version >= 1", name="ck_response_issue_work_target"),
        sa.CheckConstraint(
            "state IN ('PENDING','DISPATCHING','RUNNING','SUCCEEDED','FAILED','UNKNOWN')",
            name="ck_response_issue_work_state",
        ),
    )
    for column in ("owner_user_id", "space_id", "issue_id", "state"):
        op.create_index(f"ix_response_issue_work_{column}", "response_issue_work", [column])
    op.create_index(
        "uq_response_issue_work_active",
        "response_issue_work",
        ["owner_user_id", "issue_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('PENDING','DISPATCHING','RUNNING','UNKNOWN')"),
    )
    op.execute("ALTER TABLE response_issue_work ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE response_issue_work FORCE ROW LEVEL SECURITY")
    predicate = (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )
    op.execute(
        "CREATE POLICY pl_tenant_response_issue_work ON response_issue_work "
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM response_issue_work")):
        raise RuntimeError("Cannot discard response processing history")
    op.drop_table("response_issue_work")

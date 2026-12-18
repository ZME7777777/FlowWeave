"""Encrypted response-space outbound webhooks.

Revision ID: 0221_response_webhook_secrets
Revises: 0220_response_space_core_tables
"""

import sqlalchemy as sa
from alembic import op

revision = "0221_response_webhook_secrets"
down_revision = "0220_response_space_core_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "response_webhook_secrets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("encrypted_value", sa.LargeBinary(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="RESTRICT",
            name="fk_response_webhook_secret_space",
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", "id", name="uq_response_webhook_secret_scope"
        ),
        sa.CheckConstraint("row_version >= 1", name="ck_response_webhook_secret_version"),
    )
    for column in ("owner_user_id", "space_id"):
        op.create_index(
            f"ix_response_webhook_secrets_{column}", "response_webhook_secrets", [column]
        )
    op.execute("ALTER TABLE response_webhook_secrets ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE response_webhook_secrets FORCE ROW LEVEL SECURITY")
    predicate = (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )
    op.execute(
        "CREATE POLICY pl_tenant_response_webhook_secrets ON response_webhook_secrets "
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )
    # Preserve historical references; require explicit remediation before migration.
    op.execute(
        "DO $$ DECLARE previous_bypass text := "
        "current_setting('flowweave.bypass', true); BEGIN "
        "PERFORM set_config('flowweave.bypass', 'on', true); "
        "IF EXISTS (SELECT 1 FROM response_triggers "
        "WHERE bot_webhook_secret_ref IS NOT NULL) THEN "
        "RAISE EXCEPTION 'Unverified response webhook references require explicit remediation'; "
        "END IF; "
        "PERFORM set_config('flowweave.bypass', COALESCE(previous_bypass, ''), true); "
        "END $$"
    )
    op.create_foreign_key(
        "fk_response_trigger_webhook_scope",
        "response_triggers",
        "response_webhook_secrets",
        ["owner_user_id", "space_id", "bot_webhook_secret_ref"],
        ["owner_user_id", "space_id", "id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    count = op.get_bind().scalar(sa.text("SELECT count(*) FROM response_webhook_secrets"))
    if count:
        raise RuntimeError("Cannot downgrade while response webhook secrets exist")
    op.drop_constraint("fk_response_trigger_webhook_scope", "response_triggers", type_="foreignkey")
    op.drop_table("response_webhook_secrets")

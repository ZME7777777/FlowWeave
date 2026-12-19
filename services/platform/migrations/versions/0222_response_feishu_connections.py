"""Space-scoped Feishu event subscription connections."""

import sqlalchemy as sa
from alembic import op

revision = "0222_response_feishu_connections"
down_revision = "0221_response_webhook_secrets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "response_feishu_connections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("space_id", sa.String(36), nullable=False),
        sa.Column("callback_id", sa.String(36), nullable=False),
        sa.Column("app_id", sa.String(120), nullable=False),
        sa.Column("encrypted_verification_token", sa.LargeBinary(), nullable=False),
        sa.Column("encrypted_encrypt_key", sa.LargeBinary(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id"],
            ["response_spaces.owner_user_id", "response_spaces.id"],
            ondelete="RESTRICT",
            name="fk_response_feishu_connection_space",
        ),
        sa.UniqueConstraint(
            "owner_user_id", "space_id", name="uq_response_feishu_connection_space"
        ),
        sa.UniqueConstraint("callback_id", name="uq_response_feishu_callback_id"),
        sa.CheckConstraint("row_version >= 1", name="ck_response_feishu_connection_version"),
    )
    for column in ("owner_user_id", "space_id"):
        op.create_index(
            f"ix_response_feishu_connections_{column}", "response_feishu_connections", [column]
        )
    op.execute("ALTER TABLE response_feishu_connections ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE response_feishu_connections FORCE ROW LEVEL SECURITY")
    predicate = (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )
    op.execute(
        "CREATE POLICY pl_tenant_response_feishu_connections ON response_feishu_connections "
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM response_feishu_connections")):
        raise RuntimeError("Cannot downgrade while Feishu event connections exist")
    op.drop_table("response_feishu_connections")

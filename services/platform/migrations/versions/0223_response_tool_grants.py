"""Scoped response Agent tool grants."""

import sqlalchemy as sa
from alembic import op

revision = "0223_response_tool_grants"
down_revision = "0222_response_feishu_connections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = [sa.Column("id", sa.String(36), primary_key=True)]
    for name in (
        "owner_user_id",
        "space_id",
        "batch_id",
        "binding_id",
        "runtime_session_id",
        "native_conversation_id",
        "work_directory_version_id",
        "capability_version_id",
    ):
        columns.append(sa.Column(name, sa.String(36), nullable=False))
    columns.extend(
        [
            sa.Column("capability_digest", sa.String(64), nullable=False),
            sa.Column("runtime_manifest_json", sa.JSON(), nullable=False),
            sa.Column("token_digest", sa.String(64), nullable=False),
            sa.Column("encrypted_token", sa.LargeBinary(), nullable=False),
            sa.Column("fencing_generation", sa.Integer(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True)),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        ]
    )
    op.create_table(
        "response_tool_grants",
        *columns,
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "batch_id"],
            [
                "response_triage_batches.owner_user_id",
                "response_triage_batches.space_id",
                "response_triage_batches.id",
            ],
            ondelete="RESTRICT",
            name="fk_response_tool_grant_batch",
        ),
        sa.UniqueConstraint("owner_user_id", "batch_id", name="uq_response_tool_grant_batch"),
        sa.CheckConstraint("fencing_generation >= 1", name="ck_response_tool_grant_fence"),
    )
    for column in ("owner_user_id", "space_id", "batch_id", "binding_id"):
        op.create_index(f"ix_response_tool_grants_{column}", "response_tool_grants", [column])
    op.execute("ALTER TABLE response_tool_grants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE response_tool_grants FORCE ROW LEVEL SECURITY")
    predicate = (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )
    op.execute(
        "CREATE POLICY pl_tenant_response_tool_grants ON response_tool_grants "
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM response_tool_grants")):
        raise RuntimeError("Cannot drop response tool authorization history")
    op.drop_table("response_tool_grants")

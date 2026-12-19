"""Scoped response Agent tool grants."""

import sqlalchemy as sa
from alembic import op

revision = "0228_response_handler_grants"
down_revision = "0227_response_work_evidence_target"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_response_issue_work_scope", "response_issue_work", ["owner_user_id", "space_id", "id"]
    )
    columns = [sa.Column("id", sa.String(36), primary_key=True)]
    for name in (
        "owner_user_id",
        "space_id",
        "work_id",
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
        "response_handler_grants",
        *columns,
        sa.ForeignKeyConstraint(
            ["owner_user_id", "space_id", "work_id"],
            [
                "response_issue_work.owner_user_id",
                "response_issue_work.space_id",
                "response_issue_work.id",
            ],
            ondelete="RESTRICT",
            name="fk_response_handler_grant_work",
        ),
        sa.UniqueConstraint("owner_user_id", "work_id", name="uq_response_handler_grant_work"),
        sa.CheckConstraint("fencing_generation >= 1", name="ck_response_handler_grant_fence"),
    )
    for column in ("owner_user_id", "space_id", "work_id", "binding_id"):
        op.create_index(f"ix_response_handler_grants_{column}", "response_handler_grants", [column])
    op.execute("ALTER TABLE response_handler_grants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE response_handler_grants FORCE ROW LEVEL SECURITY")
    predicate = (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )
    op.execute(
        "CREATE POLICY pl_tenant_response_handler_grants ON response_handler_grants "
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM response_handler_grants")):
        raise RuntimeError("Cannot drop response tool authorization history")
    op.drop_table("response_handler_grants")
    op.drop_constraint("uq_response_issue_work_scope", "response_issue_work", type_="unique")

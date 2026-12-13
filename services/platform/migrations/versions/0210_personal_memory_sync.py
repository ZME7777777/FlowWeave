"""Persist user-isolated Hindsight synchronization state.

Revision ID: 0210_personal_memory_sync
Revises: 0209_session_mcp_auth_audit
"""

import sqlalchemy as sa
from alembic import op

revision = "0210_personal_memory_sync"
down_revision = "0209_session_mcp_auth_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    table = "personal_memory_sync_states"
    op.create_table(
        table,
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_user_id", sa.String(length=36), nullable=False),
        sa.Column("binding_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=160), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("synced_head_event_id", sa.String(length=200)),
        sa.Column("content_digest", sa.String(length=64)),
        sa.Column("synced_at", sa.DateTime(timezone=True)),
        sa.Column("sync_after", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(length=100)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('PENDING', 'SYNCED', 'RETRY')", name="ck_personal_memory_sync_state"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id"),
        sa.UniqueConstraint(
            "owner_user_id", "binding_id", name="uq_personal_memory_sync_owner_binding"
        ),
    )
    for column in ("owner_user_id", "binding_id", "state", "sync_after"):
        op.create_index(f"ix_{table}_{column}", table, [column])
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    policy = (
        "current_setting('flowweave.bypass', true) = 'on' OR "
        "owner_user_id = current_setting('flowweave.user_id', true)"
    )
    op.execute(f"CREATE POLICY pl_tenant_{table} ON {table} USING ({policy}) WITH CHECK ({policy})")


def downgrade() -> None:
    op.drop_table("personal_memory_sync_states")

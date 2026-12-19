"""Keep session MCP authentication provenance after catalog deletion."""

import sqlalchemy as sa
from alembic import op

revision = "0209_session_mcp_auth_audit"
down_revision = "0208_session_capability_snapshot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    for fk in sa.inspect(bind).get_foreign_keys("mcp_authentication_uses"):
        if fk["constrained_columns"] == ["capability_version_id"]:
            op.drop_constraint(fk["name"], "mcp_authentication_uses", type_="foreignkey")


def downgrade() -> None:
    # Refuse orphaned audit rows rather than silently deleting session credentials.
    op.create_foreign_key(
        "mcp_authentication_uses_capability_version_id_fkey",
        "mcp_authentication_uses",
        "capability_versions",
        ["capability_version_id"],
        ["id"],
        ondelete="CASCADE",
    )

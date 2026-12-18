"""Separate business evaluation acknowledgement from access revocation."""

import sqlalchemy as sa
from alembic import op

revision = "0230_response_work_evaluation"
down_revision = "0229_response_evidence_delivery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Revocation alone is deliberately not backfilled as successful evaluation.
    op.add_column(
        "response_issue_work",
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT count(*) FROM response_issue_work WHERE evaluated_at IS NOT NULL")
    ):
        raise RuntimeError("Cannot discard processing evaluation acknowledgements")
    op.drop_column("response_issue_work", "evaluated_at")

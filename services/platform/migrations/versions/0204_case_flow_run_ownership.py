"""Record whether a Case created or merely observes each linked FlowRun.

Revision ID: 0204_case_flow_run_ownership
Revises: 0203_message_submission_outcome
"""

import sqlalchemy as sa
from alembic import op

revision = "0204_case_flow_run_ownership"
down_revision = "0203_message_submission_outcome"
branch_labels = None
depends_on = None

_TABLE = "case_flow_runs"
_CHECK = "ck_case_flow_run_ownership"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("ownership", sa.String(20), nullable=False, server_default="OBSERVED"),
    )
    op.create_check_constraint(_CHECK, _TABLE, "ownership IN ('EXECUTION', 'OBSERVED')")
    # Only links produced by Case execution flows are marked owned: current stage
    # executions, sources and results of Case copy plans, and copies dispatched by
    # Case decisions. Anything else stays OBSERVED so deleting a Case never
    # removes an externally attached record.
    op.execute(
        f"UPDATE {_TABLE} AS link SET ownership = 'EXECUTION' "
        "WHERE EXISTS (SELECT 1 FROM case_stages AS stage "
        "WHERE stage.case_id = link.case_id "
        "AND stage.current_execution_flow_run_id = link.flow_run_id) "
        "OR EXISTS (SELECT 1 FROM case_control_plans AS plan "
        "WHERE plan.case_id = link.case_id AND ("
        "plan.execution_flow_run_id = link.flow_run_id "
        "OR plan.result_json ->> 'execution_flow_run_id' = link.flow_run_id)) "
        "OR EXISTS (SELECT 1 FROM case_decision_proposals AS proposal "
        "WHERE proposal.case_id = link.case_id "
        "AND proposal.action = 'COPY_AUTOMATIC_RUN' "
        "AND proposal.result_json -> 'flow_run' ->> 'id' = link.flow_run_id) "
        "OR EXISTS (SELECT 1 FROM case_execution_events AS event "
        "WHERE event.case_id = link.case_id "
        "AND event.execution_flow_run_id = link.flow_run_id) "
        "OR EXISTS (SELECT 1 FROM case_artifact_references AS reference "
        "WHERE reference.case_id = link.case_id "
        "AND reference.execution_flow_run_id = link.flow_run_id)"
    )
    # A stage template is never an execution, whatever history says.
    op.execute(
        f"UPDATE {_TABLE} AS link SET ownership = 'OBSERVED' "
        "WHERE EXISTS (SELECT 1 FROM case_stages AS stage "
        "WHERE stage.flow_run_id = link.flow_run_id)"
    )


def downgrade() -> None:
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.drop_column(_TABLE, "ownership")

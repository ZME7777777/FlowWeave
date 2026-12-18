"""Read native readiness outside row locks, then reconcile exact batch identity."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.response_spaces.application.triage_reconciliation import (
    reconcile_completed_batch,
)
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseTriageBatch,
    ResponseTriageSession,
)
from flowweave.modules.tasks.application.service import TaskDeferred
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def poll_completed_batch(db: Session, batch_id: str) -> None:
    owner = current_user_id()
    batch = db.scalar(
        select(ResponseTriageBatch).where(
            ResponseTriageBatch.owner_user_id == owner, ResponseTriageBatch.id == batch_id
        )
    )
    if batch is None or batch.state != "SUCCEEDED":
        return
    segment = db.scalar(
        select(ResponseTriageSession).where(
            ResponseTriageSession.owner_user_id == owner,
            ResponseTriageSession.space_id == batch.space_id,
            ResponseTriageSession.id == batch.triage_session_id,
        )
    )
    if segment is None or segment.state != "ACTIVE" or not segment.binding_id:
        return
    binding = db.scalar(
        select(AgentConversationBinding).where(
            AgentConversationBinding.owner_user_id == owner,
            AgentConversationBinding.id == segment.binding_id,
        )
    )
    if binding is None or not binding.workspace_id:
        raise DomainError("RESPONSE_TRIAGE_BINDING_MISSING", "分诊会话绑定需要核对", 409)
    identity = dict(
        space_id=batch.space_id,
        segment_id=segment.id,
        batch_id=batch.id,
        binding_id=binding.id,
        fencing_generation=batch.fencing_generation,
    )
    workspace_id = binding.workspace_id
    db.commit()
    try:
        readiness = conversations.input_readiness(db, workspace_id, identity["binding_id"])
    except DomainError as exc:
        if exc.status >= 500:
            # An observation outage is not evidence of native completion.
            # Keep the fence and retry without exhausting the delivery budget.
            raise TaskDeferred("RESPONSE_TRIAGE_READINESS_UNAVAILABLE", delay_seconds=15) from None
        raise
    db.expire_all()
    action = reconcile_completed_batch(db, **identity, readiness=readiness)
    if action == "WAIT":
        raise TaskDeferred("RESPONSE_TRIAGE_NATIVE_STILL_ACTIVE", delay_seconds=5)

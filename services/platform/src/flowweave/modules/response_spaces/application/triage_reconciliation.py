"""Apply observed native readiness only to an unchanged completed batch.

The scheduler must read readiness without holding these rows, then provide the
exact segment/batch/binding identities it observed. An outdated observation
cannot release a newer dispatch's execution fence.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.triage_readiness import disposition
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseTriageBatch,
    ResponseTriageSession,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import now


def reconcile_completed_batch(
    db: Session,
    *,
    space_id: str,
    segment_id: str,
    batch_id: str,
    binding_id: str,
    fencing_generation: int,
    readiness: dict[str, Any],
) -> str:
    owner = current_user_id()
    segment = db.scalar(
        select(ResponseTriageSession)
        .where(
            ResponseTriageSession.owner_user_id == owner,
            ResponseTriageSession.space_id == space_id,
            ResponseTriageSession.id == segment_id,
        )
        .with_for_update()
    )
    batch = db.scalar(
        select(ResponseTriageBatch)
        .where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.space_id == space_id,
            ResponseTriageBatch.id == batch_id,
            ResponseTriageBatch.triage_session_id == segment_id,
        )
        .with_for_update()
    )
    if (
        segment is None
        or batch is None
        or segment.binding_id != binding_id
        or segment.state != "ACTIVE"
        or batch.state != "SUCCEEDED"
        or batch.fencing_generation != fencing_generation
    ):
        return "UNCHANGED"
    # Reject a late observation from an older batch even if it used the same
    # long-lived native conversation.
    competing = db.scalar(
        select(ResponseTriageBatch.id)
        .where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.space_id == space_id,
            ResponseTriageBatch.triage_session_id == segment_id,
            ResponseTriageBatch.id != batch_id,
            ResponseTriageBatch.state.in_(
                ["PENDING", "CLAIMED", "DISPATCHING", "RUNNING", "RETRY"]
            ),
        )
        .limit(1)
    )
    if competing is not None:
        return "UNCHANGED"
    action = disposition(readiness, batch_completed=True)
    if action == "CONTINUE":
        segment.state = "WAITING"
    elif action == "SEAL":
        segment.state = "SEALED"
        segment.seal_reason = "NATIVE_FINISHED"
        segment.sealed_at = now()
    elif action == "NEEDS_REVIEW":
        segment.state = "FAILED"
        segment.seal_reason = "NATIVE_REVIEW_REQUIRED"
        segment.sealed_at = now()
    else:
        return "WAIT"
    db.flush()
    return action

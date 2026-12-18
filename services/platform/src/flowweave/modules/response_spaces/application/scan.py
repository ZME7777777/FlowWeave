"""Bounded Worker scan for owned event queues; no model or Runtime calls."""

import logging

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.triage_batches import prepare_batch
from flowweave.modules.response_spaces.infrastructure.models import ResponseEvent, ResponseSpace
from flowweave.modules.tasks.application.service import enqueue
from flowweave.modules.users.application.security import tenant_user

logger = logging.getLogger(__name__)


def scan_pending_spaces(db: Session, *, limit: int = 50) -> int:
    """Called in the existing privileged Worker transaction, per-space savepoints."""
    candidates = db.scalars(
        select(ResponseSpace)
        .where(
            ResponseSpace.status == "ACTIVE",
            exists(
                select(ResponseEvent.id).where(
                    ResponseEvent.owner_user_id == ResponseSpace.owner_user_id,
                    ResponseEvent.space_id == ResponseSpace.id,
                    ResponseEvent.rule_matched.is_(True),
                    ResponseEvent.triage_state == "PENDING",
                )
            ),
        )
        .order_by(ResponseSpace.updated_at, ResponseSpace.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    count = 0
    for space in candidates:
        owner, space_id = space.owner_user_id, space.id
        try:
            with db.begin_nested(), tenant_user(owner):
                batch_id = prepare_batch(db, space_id)
                if batch_id is not None:
                    enqueue(
                        db,
                        task_type="DISPATCH_RESPONSE_TRIAGE",
                        aggregate_type="RESPONSE_TRIAGE_BATCH",
                        aggregate_id=batch_id,
                        idempotency_key=f"response-triage:{batch_id}",
                    )
                    count += 1
        except Exception:
            # Never log message bodies, connection identities or secret references.
            logger.warning("Response queue preparation failed", exc_info=False)
    return count


def recover_completed_batch_polls(db: Session, *, limit: int = 50) -> int:
    """Restore missing observation intents even when no new messages arrive.

    Existing task records, including DEAD records, are preserved. Recovery
    cannot erase an exhausted failure or restart an arbitrary native action.
    """
    from flowweave.modules.response_spaces.infrastructure.models import (
        ResponseTriageBatch,
        ResponseTriageSession,
    )
    from flowweave.modules.tasks.infrastructure.models import BackgroundTask

    candidates = db.scalars(
        select(ResponseTriageBatch)
        .join(
            ResponseTriageSession,
            (ResponseTriageSession.owner_user_id == ResponseTriageBatch.owner_user_id)
            & (ResponseTriageSession.space_id == ResponseTriageBatch.space_id)
            & (ResponseTriageSession.id == ResponseTriageBatch.triage_session_id),
        )
        .where(
            ResponseTriageBatch.state == "SUCCEEDED",
            ResponseTriageSession.state == "ACTIVE",
            ResponseTriageSession.binding_id.is_not(None),
            ~exists(
                select(BackgroundTask.id).where(
                    BackgroundTask.owner_user_id == ResponseTriageBatch.owner_user_id,
                    BackgroundTask.idempotency_key
                    == ("response-triage-poll:" + ResponseTriageBatch.id),
                )
            ),
        )
        .order_by(ResponseTriageBatch.updated_at, ResponseTriageBatch.id)
        .limit(limit)
        .with_for_update(of=ResponseTriageBatch, skip_locked=True)
    ).all()
    for batch in candidates:
        with tenant_user(batch.owner_user_id):
            enqueue(
                db,
                task_type="POLL_RESPONSE_TRIAGE",
                aggregate_type="RESPONSE_TRIAGE_BATCH",
                aggregate_id=batch.id,
                idempotency_key=f"response-triage-poll:{batch.id}",
            )
    return len(candidates)


def recover_missing_dispatches(db: Session, *, limit: int = 50) -> int:
    """Restore missing dispatch intents without resetting existing task history."""
    from flowweave.modules.response_spaces.infrastructure.models import ResponseTriageBatch
    from flowweave.modules.tasks.infrastructure.models import BackgroundTask

    candidates = db.scalars(
        select(ResponseTriageBatch)
        .join(
            ResponseSpace,
            (ResponseSpace.owner_user_id == ResponseTriageBatch.owner_user_id)
            & (ResponseSpace.id == ResponseTriageBatch.space_id),
        )
        .where(
            ResponseSpace.status == "ACTIVE",
            ResponseTriageBatch.state.in_(["PENDING", "DISPATCHING"]),
            ~exists(
                select(BackgroundTask.id).where(
                    BackgroundTask.owner_user_id == ResponseTriageBatch.owner_user_id,
                    BackgroundTask.idempotency_key == ("response-triage:" + ResponseTriageBatch.id),
                )
            ),
        )
        .order_by(ResponseTriageBatch.created_at, ResponseTriageBatch.id)
        .limit(limit)
        .with_for_update(of=ResponseTriageBatch, skip_locked=True)
    ).all()
    for batch in candidates:
        with tenant_user(batch.owner_user_id):
            enqueue(
                db,
                task_type="DISPATCH_RESPONSE_TRIAGE",
                aggregate_type="RESPONSE_TRIAGE_BATCH",
                aggregate_id=batch.id,
                idempotency_key=f"response-triage:{batch.id}",
            )
    return len(candidates)

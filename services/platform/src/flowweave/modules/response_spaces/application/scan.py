"""Bounded Worker scan for owned event queues; no model or Runtime calls."""

import logging

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.triage_batches import prepare_batch
from flowweave.modules.response_spaces.infrastructure.models import ResponseEvent, ResponseSpace
from flowweave.modules.tasks.application.service import enqueue
from flowweave.modules.users.application.security import tenant_user

logger = logging.getLogger(__name__)


def recover_completed_work_polls(db: Session, *, limit: int = 50) -> int:
    """Restore lost poll intents only for explicit evaluation acknowledgements."""
    from flowweave.modules.response_spaces.infrastructure.models import ResponseIssueWork
    from flowweave.modules.tasks.infrastructure.models import BackgroundTask

    candidates = db.scalars(
        select(ResponseIssueWork)
        .where(
            ResponseIssueWork.state.in_(["DISPATCHING", "RUNNING"]),
            ResponseIssueWork.evaluated_at.is_not(None),
            ResponseIssueWork.binding_id.is_not(None),
            ~exists(
                select(BackgroundTask.id).where(
                    BackgroundTask.owner_user_id == ResponseIssueWork.owner_user_id,
                    BackgroundTask.idempotency_key
                    == ("response-handler-poll:" + ResponseIssueWork.id),
                )
            ),
        )
        .order_by(ResponseIssueWork.updated_at, ResponseIssueWork.id)
        .limit(limit)
        .with_for_update(of=ResponseIssueWork, skip_locked=True)
    ).all()
    for work in candidates:
        with tenant_user(work.owner_user_id):
            enqueue(
                db,
                task_type="POLL_RESPONSE_HANDLER",
                aggregate_type="RESPONSE_ISSUE_WORK",
                aggregate_id=work.id,
                idempotency_key=f"response-handler-poll:{work.id}",
            )
    return len(candidates)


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


def recover_missing_handler_dispatches(db: Session, *, limit: int = 50) -> int:
    """Restore only absent handler intents, preserving every existing task outcome."""
    from flowweave.modules.response_spaces.infrastructure.models import ResponseIssueWork
    from flowweave.modules.tasks.infrastructure.models import BackgroundTask

    candidates = db.scalars(
        select(ResponseIssueWork)
        .join(
            ResponseSpace,
            (ResponseSpace.owner_user_id == ResponseIssueWork.owner_user_id)
            & (ResponseSpace.id == ResponseIssueWork.space_id),
        )
        .where(
            ResponseSpace.status == "ACTIVE",
            ResponseIssueWork.state.in_(["PENDING", "DISPATCHING"]),
            ~exists(
                select(BackgroundTask.id).where(
                    BackgroundTask.owner_user_id == ResponseIssueWork.owner_user_id,
                    BackgroundTask.idempotency_key == ("response-handler:" + ResponseIssueWork.id),
                )
            ),
        )
        .order_by(ResponseIssueWork.created_at, ResponseIssueWork.id)
        .limit(limit)
        .with_for_update(of=ResponseIssueWork, skip_locked=True)
    ).all()
    for work in candidates:
        with tenant_user(work.owner_user_id):
            enqueue(
                db,
                task_type="DISPATCH_RESPONSE_HANDLER",
                aggregate_type="RESPONSE_ISSUE_WORK",
                aggregate_id=work.id,
                idempotency_key=f"response-handler:{work.id}",
            )
    return len(candidates)


def prepare_pending_issue_work(db: Session, *, limit: int = 50) -> int:
    """Prepare bounded processing intents; native delivery is a separate step."""
    from flowweave.modules.response_spaces.application.issue_work import prepare_issue_work
    from flowweave.modules.response_spaces.infrastructure.models import (
        ResponseIssue,
        ResponseIssueWork,
    )

    candidates = db.scalars(
        select(ResponseIssue)
        .join(
            ResponseSpace,
            (ResponseSpace.owner_user_id == ResponseIssue.owner_user_id)
            & (ResponseSpace.id == ResponseIssue.space_id),
        )
        .where(
            ResponseSpace.status == "ACTIVE",
            ResponseIssue.status.in_(["OPEN", "INVESTIGATING", "OBSERVING"]),
            ResponseIssue.attention_version > ResponseIssue.reviewed_attention_version,
            ~exists(
                select(ResponseIssueWork.id).where(
                    ResponseIssueWork.owner_user_id == ResponseIssue.owner_user_id,
                    ResponseIssueWork.space_id == ResponseIssue.space_id,
                    ResponseIssueWork.issue_id == ResponseIssue.id,
                    ResponseIssueWork.state.in_(["PENDING", "DISPATCHING", "RUNNING", "UNKNOWN"]),
                )
            ),
        )
        # A terminal attempt at this exact target must not occupy every scan
        # page forever. Explicit recovery owns that attempt; scan other issues.
        .where(
            ~exists(
                select(ResponseIssueWork.id).where(
                    ResponseIssueWork.owner_user_id == ResponseIssue.owner_user_id,
                    ResponseIssueWork.space_id == ResponseIssue.space_id,
                    ResponseIssueWork.issue_id == ResponseIssue.id,
                    ResponseIssueWork.target_attention_version == ResponseIssue.attention_version,
                )
            )
        )
        .order_by(ResponseIssue.last_seen_at, ResponseIssue.id)
        .limit(limit)
    ).all()
    count = 0
    for item in candidates:
        owner, space_id, issue_id = item.owner_user_id, item.space_id, item.id
        try:
            with db.begin_nested(), tenant_user(owner):
                work_id = prepare_issue_work(db, space_id, issue_id)
                if work_id is not None:
                    enqueue(
                        db,
                        task_type="DISPATCH_RESPONSE_HANDLER",
                        aggregate_type="RESPONSE_ISSUE_WORK",
                        aggregate_id=work_id,
                        idempotency_key=f"response-handler:{work_id}",
                    )
                    count += 1
        except Exception:
            logger.warning("Response issue work preparation failed", exc_info=False)
    return count

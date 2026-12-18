"""Owned, bounded triage history and frozen batch context reads."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseEvent,
    ResponseTriageBatch,
    ResponseTriageBatchEvent,
    ResponseTriageSession,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def sessions(db: Session, space_id: str, offset: int, limit: int) -> dict:
    read_space(db, space_id)
    owner = current_user_id()
    rows = db.scalars(
        select(ResponseTriageSession)
        .where(
            ResponseTriageSession.owner_user_id == owner,
            ResponseTriageSession.space_id == space_id,
        )
        .order_by(
            ResponseTriageSession.business_date.desc(), ResponseTriageSession.segment_no.desc()
        )
        .offset(offset)
        .limit(limit + 1)
    ).all()
    page = rows[:limit]
    counts = {}
    if page:
        count_rows = db.execute(
            select(
                ResponseTriageBatch.triage_session_id,
                func.count(func.distinct(ResponseTriageBatch.id)),
                func.count(ResponseTriageBatchEvent.id),
                func.count(func.distinct(ResponseTriageBatchEvent.decision_ref)),
            )
            .outerjoin(
                ResponseTriageBatchEvent,
                (ResponseTriageBatchEvent.owner_user_id == ResponseTriageBatch.owner_user_id)
                & (ResponseTriageBatchEvent.space_id == ResponseTriageBatch.space_id)
                & (ResponseTriageBatchEvent.batch_id == ResponseTriageBatch.id),
            )
            .where(
                ResponseTriageBatch.owner_user_id == owner,
                ResponseTriageBatch.space_id == space_id,
                ResponseTriageBatch.triage_session_id.in_([row.id for row in page]),
            )
            .group_by(ResponseTriageBatch.triage_session_id)
        ).all()
        counts = {
            session_id: (int(batches), int(events), int(issues or 0))
            for session_id, batches, events, issues in count_rows
        }
    return {
        "items": [
            {
                key: getattr(row, key)
                for key in (
                    "id",
                    "business_date",
                    "segment_no",
                    "binding_id",
                    "state",
                    "config_version",
                    "started_at",
                    "sealed_at",
                )
            }
            | dict(
                zip(
                    ("batch_count", "event_count", "issue_count"),
                    counts.get(row.id, (0, 0, 0)),
                    strict=True,
                )
            )
            for row in page
        ],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def batch_events(db: Session, space_id: str, batch_id: str, offset: int, limit: int) -> dict:
    read_space(db, space_id)
    owner = current_user_id()
    batch = db.scalar(
        select(ResponseTriageBatch).where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.space_id == space_id,
            ResponseTriageBatch.id == batch_id,
        )
    )
    if batch is None:
        raise DomainError("RESPONSE_BATCH_NOT_FOUND", "分诊批次不存在", 404)
    rows = db.execute(
        select(ResponseTriageBatchEvent, ResponseEvent)
        .join(
            ResponseEvent,
            (ResponseEvent.owner_user_id == ResponseTriageBatchEvent.owner_user_id)
            & (ResponseEvent.space_id == ResponseTriageBatchEvent.space_id)
            & (ResponseEvent.id == ResponseTriageBatchEvent.event_id),
        )
        .where(
            ResponseTriageBatchEvent.owner_user_id == owner,
            ResponseTriageBatchEvent.space_id == space_id,
            ResponseTriageBatchEvent.batch_id == batch_id,
        )
        .order_by(ResponseEvent.received_at, ResponseEvent.id)
        .offset(offset)
        .limit(limit + 1)
    ).all()
    return {
        "batch_id": batch.id,
        "state": batch.state,
        "triage_session_id": batch.triage_session_id,
        "items": [
            {
                "event_id": event.id,
                "trigger_id": event.trigger_id,
                "content": event.normalized_content,
                "decision_state": member.decision_state,
                "received_at": event.received_at,
            }
            for member, event in rows[:limit]
        ],
        "next_offset": offset + limit if len(rows) > limit else None,
    }

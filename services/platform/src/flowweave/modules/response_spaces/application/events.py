"""Bounded source-event projections with independent original-payload reads."""

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import ResponseEvent, ResponseTrigger
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def list_events(
    db: Session,
    space_id: str,
    *,
    cursor: str | None,
    limit: int,
    trigger_id: str | None,
    state: str | None,
) -> dict:
    read_space(db, space_id)
    owner = current_user_id()
    query = (
        select(ResponseEvent, ResponseTrigger.name)
        .join(
            ResponseTrigger,
            (ResponseTrigger.owner_user_id == ResponseEvent.owner_user_id)
            & (ResponseTrigger.space_id == ResponseEvent.space_id)
            & (ResponseTrigger.id == ResponseEvent.trigger_id),
        )
        .where(ResponseEvent.owner_user_id == owner, ResponseEvent.space_id == space_id)
    )
    if trigger_id:
        query = query.where(ResponseEvent.trigger_id == trigger_id)
    if state:
        query = query.where(ResponseEvent.triage_state == state)
    if cursor:
        anchor = db.scalar(
            select(ResponseEvent).where(
                ResponseEvent.owner_user_id == owner,
                ResponseEvent.space_id == space_id,
                ResponseEvent.id == cursor,
            )
        )
        if anchor is None:
            raise DomainError("RESPONSE_EVENT_CURSOR_INVALID", "事件分页位置无效", 422)
        query = query.where(
            or_(
                ResponseEvent.received_at < anchor.received_at,
                and_(ResponseEvent.received_at == anchor.received_at, ResponseEvent.id < anchor.id),
            )
        )
    rows = db.execute(
        query.order_by(ResponseEvent.received_at.desc(), ResponseEvent.id.desc()).limit(limit + 1)
    ).all()
    return {
        "items": [
            {
                "id": event.id,
                "trigger_id": event.trigger_id,
                "trigger_name": name,
                "content": event.normalized_content,
                "source_message_id": event.source_message_id,
                "received_at": event.received_at,
                "occurred_at": event.occurred_at,
                "rule_matched": event.rule_matched,
                "trigger_rule_version": event.trigger_rule_version,
                "triage_state": event.triage_state,
                "triage_decision": event.triage_decision_json,
            }
            for event, name in rows[:limit]
        ],
        "next_cursor": rows[limit - 1][0].id if len(rows) > limit else None,
    }

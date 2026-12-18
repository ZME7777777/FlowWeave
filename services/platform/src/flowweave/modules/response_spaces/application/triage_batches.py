"""Durable serial batch preparation; OpenHands dispatch is a separate lifecycle."""

from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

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
from flowweave.shared.database import now, uid

ACTIVE_BATCH_STATES = ("PENDING", "CLAIMED", "DISPATCHING", "RUNNING", "RETRY")


def prepare_batch(db: Session, space_id: str, *, at: datetime | None = None) -> str | None:
    owner = current_user_id()
    space = read_space(db, space_id, lock=True)
    if space.status != "ACTIVE":
        return None
    if db.scalar(
        select(ResponseTriageBatch.id)
        .where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.space_id == space_id,
            ResponseTriageBatch.state.in_(ACTIVE_BATCH_STATES),
        )
        .limit(1)
    ):
        return None
    # Business completion is not native execution completion. Keep the queue
    # fenced until the dispatcher reconciles the formally running session.
    if db.scalar(
        select(ResponseTriageSession.id)
        .where(
            ResponseTriageSession.owner_user_id == owner,
            ResponseTriageSession.space_id == space_id,
            ResponseTriageSession.state == "ACTIVE",
        )
        .limit(1)
    ):
        return None
    instant = at or now()
    events = db.scalars(
        select(ResponseEvent)
        .where(
            ResponseEvent.owner_user_id == owner,
            ResponseEvent.space_id == space_id,
            ResponseEvent.rule_matched.is_(True),
            ResponseEvent.triage_state == "PENDING",
        )
        .order_by(ResponseEvent.received_at, ResponseEvent.id)
        .limit(50)
        .with_for_update()
    ).all()
    if not events:
        return None
    if len(events) < 30 and (instant - events[0].received_at).total_seconds() < 5:
        return None
    # Fixed content budget; never starve an individually large event.
    selected = []
    size = 0
    for event in events:
        cost = len(event.normalized_content.encode())
        if selected and size + cost > 64_000:
            break
        selected.append(event)
        size += cost
    day = instant.astimezone(ZoneInfo("Asia/Shanghai")).date()
    session = db.scalar(
        select(ResponseTriageSession)
        .where(
            ResponseTriageSession.owner_user_id == owner,
            ResponseTriageSession.space_id == space_id,
            ResponseTriageSession.business_date == day,
            ResponseTriageSession.state.in_(["WAITING", "ACTIVE"]),
        )
        .order_by(ResponseTriageSession.segment_no.desc())
        .limit(1)
    )
    if session is not None and session.config_version != space.triage_configuration_version:
        # ACTIVE sessions were excluded above. Change defaults only at this
        # idle batch boundary and retain the old native conversation history.
        session.state = "SEALED"
        session.seal_reason = "CONFIGURATION_CHANGED"
        session.sealed_at = instant
        session = None
    if session is None:
        old = db.scalars(
            select(ResponseTriageSession).where(
                ResponseTriageSession.owner_user_id == owner,
                ResponseTriageSession.space_id == space_id,
                ResponseTriageSession.state.in_(["WAITING", "ACTIVE"]),
            )
        ).all()
        for item in old:
            item.state, item.seal_reason, item.sealed_at = "SEALED", "DAY_CUTOVER", instant
        segment = (
            db.scalar(
                select(func.max(ResponseTriageSession.segment_no)).where(
                    ResponseTriageSession.owner_user_id == owner,
                    ResponseTriageSession.space_id == space_id,
                    ResponseTriageSession.business_date == day,
                )
            )
            or 0
        )
        session = ResponseTriageSession(
            id=uid(),
            owner_user_id=owner,
            space_id=space_id,
            business_date=day,
            segment_no=segment + 1,
            state="WAITING",
            config_version=space.triage_configuration_version,
        )
        db.add(session)
        db.flush()
    batch = ResponseTriageBatch(
        id=uid(),
        owner_user_id=owner,
        space_id=space_id,
        triage_session_id=session.id,
        batch_key=uid(),
        configuration_snapshot_json=deepcopy(space.triage_configuration_json),
        configuration_version=space.triage_configuration_version,
        state="PENDING",
        event_ids_json=[event.id for event in selected],
        input_high_watermark=selected[-1].id,
    )
    db.add(batch)
    db.flush()
    for event in selected:
        event.triage_state = "CLAIMED"
        db.add(
            ResponseTriageBatchEvent(
                id=uid(),
                owner_user_id=owner,
                space_id=space_id,
                batch_id=batch.id,
                event_id=event.id,
                decision_state="PENDING",
            )
        )
    db.flush()
    return batch.id

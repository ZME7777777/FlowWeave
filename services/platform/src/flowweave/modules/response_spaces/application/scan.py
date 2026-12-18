"""Bounded Worker scan for owned event queues; no model or Runtime calls."""

import logging

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.triage_batches import prepare_batch
from flowweave.modules.response_spaces.infrastructure.models import ResponseEvent, ResponseSpace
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
                if prepare_batch(db, space_id) is not None:
                    count += 1
        except Exception:
            # Never log message bodies, connection identities or secret references.
            logger.warning("Response queue preparation failed", exc_info=False)
    return count

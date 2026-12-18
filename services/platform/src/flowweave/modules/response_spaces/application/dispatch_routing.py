"""Choose bootstrap versus continuation from durable batch lineage."""

from collections.abc import Callable

from sqlalchemy import Engine, and_, or_, select
from sqlalchemy.orm import Session, sessionmaker

from flowweave.modules.response_spaces.infrastructure.models import ResponseTriageBatch
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def dispatch_batch(
    db: Session, batch_id: str, *, sessions: Callable[[], Session] | None = None
) -> dict:
    from flowweave.modules.response_spaces.application.continuation_dispatch import (
        dispatch_continuation,
    )
    from flowweave.modules.response_spaces.application.triage_dispatch import dispatch_initial_batch

    owner = current_user_id()
    batch = db.scalar(
        select(ResponseTriageBatch).where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.id == batch_id,
        )
    )
    if batch is None:
        raise DomainError("RESPONSE_BATCH_NOT_FOUND", "分诊批次不存在", 404)
    # The earliest batch of a segment owns bootstrap forever, including a
    # retry after its Binding reservation was committed. Later batches must
    # never interpret DISPATCHING as permission to create another conversation.
    preceding = db.scalar(
        select(ResponseTriageBatch.id)
        .where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.space_id == batch.space_id,
            ResponseTriageBatch.triage_session_id == batch.triage_session_id,
            or_(
                ResponseTriageBatch.created_at < batch.created_at,
                and_(
                    ResponseTriageBatch.created_at == batch.created_at,
                    ResponseTriageBatch.id < batch.id,
                ),
            ),
        )
        .order_by(ResponseTriageBatch.created_at, ResponseTriageBatch.id)
        .limit(1)
    )
    if preceding is None:
        return dispatch_initial_batch(db, batch_id)
    if sessions is None:
        bind = db.get_bind()
        if not isinstance(bind, Engine):
            raise DomainError(
                "RESPONSE_DISPATCH_SESSION_FACTORY_REQUIRED", "续批需要独立控制事务连接", 503
            )
        sessions = sessionmaker(bind=bind, expire_on_commit=False)
    return dispatch_continuation(db, batch_id, sessions)

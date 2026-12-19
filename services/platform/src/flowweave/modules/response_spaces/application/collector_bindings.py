"""Read trusted collector destinations from enabled Feishu connections and triggers."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseFeishuConnection,
    ResponseSpace,
    ResponseTrigger,
)


@dataclass(frozen=True)
class CollectorBinding:
    owner_user_id: str
    space_id: str
    chat_ids: frozenset[str]


def bindings_for_application(db: Session, app_id: str) -> tuple[CollectorBinding, ...]:
    """Worker privileged scan; each delivery re-enters the returned owner's scope.

    Paused spaces still receive events. Archived spaces and disabled connections
    or triggers never become destinations. This query does not authorize a CLI
    process: its application identity must be independently verified by Provider.
    """
    if not isinstance(app_id, str) or not app_id.startswith("cli_") or len(app_id) > 120:
        raise ValueError("Invalid Feishu application identity")
    rows = db.execute(
        select(ResponseSpace.owner_user_id, ResponseSpace.id, ResponseTrigger.feishu_chat_id)
        .join(
            ResponseFeishuConnection,
            (ResponseFeishuConnection.owner_user_id == ResponseSpace.owner_user_id)
            & (ResponseFeishuConnection.space_id == ResponseSpace.id),
        )
        .join(
            ResponseTrigger,
            (ResponseTrigger.owner_user_id == ResponseSpace.owner_user_id)
            & (ResponseTrigger.space_id == ResponseSpace.id),
        )
        .where(
            ResponseFeishuConnection.app_id == app_id,
            ResponseFeishuConnection.enabled.is_(True),
            ResponseTrigger.enabled.is_(True),
            ResponseSpace.status.in_(["ACTIVE", "PAUSED"]),
        )
        .order_by(ResponseSpace.owner_user_id, ResponseSpace.id, ResponseTrigger.id)
    ).all()
    grouped: dict[tuple[str, str], set[str]] = {}
    for owner, space, chat in rows:
        grouped.setdefault((owner, space), set()).add(chat)
    return tuple(
        CollectorBinding(owner, space, frozenset(chats))
        for (owner, space), chats in grouped.items()
    )


def bindings_for_listener(db: Session) -> tuple[CollectorBinding, ...]:
    """All enabled group triggers share the platform ingress identity."""
    rows = db.execute(
        select(ResponseSpace.owner_user_id, ResponseSpace.id, ResponseTrigger.feishu_chat_id)
        .join(
            ResponseTrigger,
            (ResponseTrigger.owner_user_id == ResponseSpace.owner_user_id)
            & (ResponseTrigger.space_id == ResponseSpace.id),
        )
        .where(ResponseTrigger.enabled.is_(True), ResponseSpace.status.in_(["ACTIVE", "PAUSED"]))
        .order_by(ResponseSpace.owner_user_id, ResponseSpace.id, ResponseTrigger.id)
    ).all()
    grouped = {}
    for owner, space, chat in rows:
        grouped.setdefault((owner, space), set()).add(chat)
    return tuple(
        CollectorBinding(owner, space, frozenset(chats))
        for (owner, space), chats in grouped.items()
    )

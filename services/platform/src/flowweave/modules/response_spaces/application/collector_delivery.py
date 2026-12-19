"""Commit collector deliveries through the existing owned intake service.

The collector binds its destination when configured. Incoming events can never
select an owner or a space. Each attempt uses an independent transaction, so
an ACK cannot escape before the event and its original payload are durable.
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.cli_intake import deliver_cli_event
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import ResponseFeishuConnection
from flowweave.modules.users.application.security import tenant_enforced_user
from flowweave.shared.application.transactions import run_commit_actions, run_rollback_actions
from flowweave.shared.errors import DomainError


class CommittedCollectorDelivery:
    def __init__(
        self,
        sessions: Callable[[], Session],
        *,
        owner_user_id: str,
        space_id: str,
        app_id: str | None = None,
    ) -> None:
        if not owner_user_id or not space_id:
            raise ValueError("Collector destination identity is required")
        self.sessions = sessions
        self.owner_user_id = owner_user_id
        self.space_id = space_id
        self.app_id = app_id

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        with tenant_enforced_user(self.owner_user_id), self.sessions() as db:
            try:
                if self.app_id is not None:
                    # Configuration writes take space then connection locks.
                    # Use that same order to avoid a disable/intake deadlock.
                    read_space(db, self.space_id, lock=True)
                    connection = db.scalar(
                        select(ResponseFeishuConnection.id)
                        .where(
                            ResponseFeishuConnection.owner_user_id == self.owner_user_id,
                            ResponseFeishuConnection.space_id == self.space_id,
                            ResponseFeishuConnection.app_id == self.app_id,
                            ResponseFeishuConnection.enabled.is_(True),
                        )
                        .with_for_update()
                    )
                    if connection is None:
                        raise DomainError(
                            "RESPONSE_COLLECTOR_CONNECTION_CHANGED",
                            "飞书连接已停用或变更，待投递事件已保留",
                            409,
                        )
                result = deliver_cli_event(db, self.space_id, payload)
                if result.get("accepted") is True and (
                    result.get("space_id") != self.space_id
                    or not isinstance(result.get("event_id"), str)
                    or not result["event_id"].strip()
                ):
                    raise DomainError(
                        "RESPONSE_COLLECTOR_ACK_INVALID",
                        "事件入库回执与目标空间不一致，待投递事件已保留",
                        409,
                    )
                db.commit()
            except BaseException:
                db.rollback()
                run_rollback_actions(db)
                raise
            run_commit_actions(db)
            return result

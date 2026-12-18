"""Commit collector deliveries through the existing owned intake service.

The collector binds its destination when configured. Incoming events can never
select an owner or a space. Each attempt uses an independent transaction, so
an ACK cannot escape before the event and its original payload are durable.
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.cli_intake import deliver_cli_event
from flowweave.modules.users.application.security import tenant_enforced_user
from flowweave.shared.application.transactions import run_commit_actions, run_rollback_actions


class CommittedCollectorDelivery:
    def __init__(
        self, sessions: Callable[[], Session], *, owner_user_id: str, space_id: str
    ) -> None:
        if not owner_user_id or not space_id:
            raise ValueError("Collector destination identity is required")
        self.sessions = sessions
        self.owner_user_id = owner_user_id
        self.space_id = space_id

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        with tenant_enforced_user(self.owner_user_id), self.sessions() as db:
            try:
                result = deliver_cli_event(db, self.space_id, payload)
                db.commit()
            except BaseException:
                db.rollback()
                run_rollback_actions(db)
                raise
            run_commit_actions(db)
            return result

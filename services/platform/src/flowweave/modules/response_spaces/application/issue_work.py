"""Prepare one processing intent per issue under the issue row lock."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.issues import issue
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import ResponseIssueWork
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import uid

ACTIVE_STATES = ("PENDING", "DISPATCHING", "RUNNING", "UNKNOWN")


def prepare_issue_work(db: Session, space_id: str, issue_id: str) -> str | None:
    space = read_space(db, space_id, lock=True)
    item = issue(db, space_id, issue_id, lock=True)
    if space.status != "ACTIVE" or item.status not in {"OPEN", "INVESTIGATING", "OBSERVING"}:
        return None
    if item.attention_version <= item.reviewed_attention_version:
        return None
    existing = db.scalar(
        select(ResponseIssueWork).where(
            ResponseIssueWork.owner_user_id == current_user_id(),
            ResponseIssueWork.space_id == space_id,
            ResponseIssueWork.issue_id == issue_id,
            ResponseIssueWork.state.in_(ACTIVE_STATES),
        )
    )
    if existing is not None:
        # Keep the original assignment immutable; later evidence remains pending.
        return existing.id
    previous = db.scalar(
        select(ResponseIssueWork).where(
            ResponseIssueWork.owner_user_id == current_user_id(),
            ResponseIssueWork.space_id == space_id,
            ResponseIssueWork.issue_id == issue_id,
            ResponseIssueWork.target_attention_version == item.attention_version,
        )
    )
    if previous is not None:
        # A failed attempt requires explicit recovery, not an endless retry loop.
        return None
    work = ResponseIssueWork(
        id=uid(),
        owner_user_id=current_user_id(),
        space_id=space_id,
        issue_id=issue_id,
        target_attention_version=item.attention_version,
        binding_id=item.primary_binding_id,
        state="PENDING",
    )
    db.add(work)
    db.flush()
    return work.id

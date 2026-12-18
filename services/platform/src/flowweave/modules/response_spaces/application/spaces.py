"""User-owned response-space configuration commands."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.infrastructure.models import ResponseSpace
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import uid
from flowweave.shared.errors import DomainError


def list_spaces(db: Session) -> list[dict[str, object]]:
    return [
        project(s)
        for s in db.scalars(
            select(ResponseSpace)
            .where(ResponseSpace.owner_user_id == current_user_id())
            .order_by(ResponseSpace.created_at, ResponseSpace.id)
        ).all()
    ]


def create_space(db: Session, name: str) -> dict[str, object]:
    owner = current_user_id()
    name = name.strip()
    if not name or len(name) > 120:
        raise DomainError("RESPONSE_SPACE_NAME_INVALID", "空间名称不能为空且不能超过120字符", 422)
    if db.scalar(
        select(ResponseSpace.id).where(
            ResponseSpace.owner_user_id == owner, ResponseSpace.name == name
        )
    ):
        raise DomainError("RESPONSE_SPACE_NAME_CONFLICT", "空间名称已存在", 409)
    space = ResponseSpace(id=uid(), owner_user_id=owner, name=name)
    db.add(space)
    db.flush()
    return project(space)


def project(space: ResponseSpace) -> dict[str, object]:
    return {
        "id": space.id,
        "name": space.name,
        "status": space.status,
        "row_version": space.row_version,
        "created_at": space.created_at,
        "updated_at": space.updated_at,
    }

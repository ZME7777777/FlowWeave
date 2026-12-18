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


def read_space(db: Session, space_id: str, *, lock: bool = False) -> ResponseSpace:
    query = select(ResponseSpace).where(
        ResponseSpace.owner_user_id == current_user_id(), ResponseSpace.id == space_id
    )
    if lock:
        query = query.with_for_update()
    space = db.scalar(query)
    if space is None:
        raise DomainError("RESPONSE_SPACE_NOT_FOUND", "响应空间不存在", 404)
    return space


def update_space(
    db: Session, space_id: str, *, expected_row_version: int, name: str, status: str
) -> dict[str, object]:
    space = read_space(db, space_id, lock=True)
    if space.row_version != expected_row_version:
        raise DomainError("VERSION_CONFLICT", "空间配置已更新，请重新读取", 409)
    name = name.strip()
    if not name or len(name) > 120:
        raise DomainError("RESPONSE_SPACE_NAME_INVALID", "空间名称不能为空且不能超过120字符", 422)
    if status not in {"ACTIVE", "PAUSED", "ARCHIVED"}:
        raise DomainError("RESPONSE_SPACE_STATUS_INVALID", "空间状态无效", 422)
    if status == "ACTIVE" and (
        not space.triage_configuration_json or not space.handler_configuration_json
    ):
        raise DomainError("RESPONSE_SPACE_NOT_CONFIGURED", "请先保存分诊和处理配置", 409)
    if status == "ACTIVE":
        from flowweave.modules.response_spaces.application.configuration import (
            validate_configuration,
        )

        validate_configuration(db, space.triage_configuration_json)
        validate_configuration(db, space.handler_configuration_json)
    conflict = db.scalar(
        select(ResponseSpace.id).where(
            ResponseSpace.owner_user_id == current_user_id(),
            ResponseSpace.name == name,
            ResponseSpace.id != space_id,
        )
    )
    if conflict:
        raise DomainError("RESPONSE_SPACE_NAME_CONFLICT", "空间名称已存在", 409)
    space.name, space.status = name, status
    space.row_version += 1
    db.flush()
    return project(space)

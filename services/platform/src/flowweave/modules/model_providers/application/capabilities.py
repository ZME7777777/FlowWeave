"""Global model capability management shared by every provider and user."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flowweave.modules.model_providers.domain.capabilities import default_supports_vision
from flowweave.modules.model_providers.infrastructure.models import ModelCapability, ProviderModel
from flowweave.modules.users.application.security import current_principal, tenant_bypass
from flowweave.shared.application.transactions import finish
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError
from flowweave.shared.schemas import ModelCapabilityRead


def supports_vision(db: Session, model_name: str) -> bool:
    """Resolve the effective vision capability of one model name."""

    name = model_name.strip()
    override = db.scalar(
        select(ModelCapability.supports_vision).where(ModelCapability.model_name == name)
    )
    return default_supports_vision(name) if override is None else bool(override)


def _require_admin() -> None:
    principal = current_principal()
    if principal is None or not principal.is_super_admin:
        raise DomainError("AUTHORIZATION_REQUIRED", "只有超级管理员可以管理全局模型能力", 403)


def _model_capability(name: str, override: bool | None) -> ModelCapabilityRead:
    default = default_supports_vision(name)
    return ModelCapabilityRead(
        model_name=name,
        supports_vision=default if override is None else override,
        default_supports_vision=default,
        customized=override is not None,
    )


def list_model_capabilities(db: Session) -> list[ModelCapabilityRead]:
    """Project configured names only; provider details remain tenant-isolated."""

    _require_admin()
    names = select(ProviderModel.model_name).distinct().subquery()
    # This must be the first SQL on the route's dedicated unit of work so
    # PostgreSQL binds the bypass for this transaction as well as the ORM.
    with tenant_bypass():
        rows = db.execute(
            select(names.c.model_name, ModelCapability.supports_vision).outerjoin(
                ModelCapability, ModelCapability.model_name == names.c.model_name
            )
        ).all()
    return [
        _model_capability(name, override)
        for name, override in sorted(rows, key=lambda row: (row[0].casefold(), row[0]))
    ]


def set_model_vision(db: Session, model_name: str, value: bool | None) -> ModelCapabilityRead:
    _require_admin()
    name = model_name.strip()
    if not name or len(name) > 240:
        raise DomainError("MODEL_NAME_INVALID", "模型名称无效", 422)
    # As in the list endpoint, only the configured model name crosses tenants.
    with tenant_bypass():
        exists = db.scalar(
            select(ProviderModel.model_name).where(ProviderModel.model_name == name).limit(1)
        )
    if exists is None:
        raise DomainError("RESOURCE_NOT_FOUND", "没有供应商配置这个模型", 404)
    if value is None:
        db.execute(delete(ModelCapability).where(ModelCapability.model_name == name))
    else:
        statement = insert(ModelCapability).values(model_name=name, supports_vision=value)
        db.execute(
            statement.on_conflict_do_update(
                constraint="uq_model_capability_name",
                set_={"supports_vision": statement.excluded.supports_vision, "updated_at": now()},
            )
        )
    finish(db)
    return _model_capability(name, value)


__all__ = ("list_model_capabilities", "set_model_vision", "supports_vision")

"""Validated, secret-free defaults for response-space Agent roles."""

from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.catalog.application.capability_repository import (
    is_builtin_capability,
    resolve_version,
)
from flowweave.modules.credentials.infrastructure.models import WebsiteCredential
from flowweave.modules.model_providers.infrastructure.models import ModelProvider, ProviderModel
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def validate_configuration(db: Session, config: dict[str, Any]) -> dict[str, Any]:
    owner = current_user_id()
    provider = db.scalar(
        select(ModelProvider).where(
            ModelProvider.id == config["model_provider_id"],
            ModelProvider.owner_user_id == owner,
        )
    )
    if provider is None:
        raise DomainError("RESPONSE_PROVIDER_INVALID", "模型供应商不可用", 422)
    model = db.scalar(
        select(ProviderModel).where(
            ProviderModel.owner_user_id == owner,
            ProviderModel.provider_id == provider.id,
            ProviderModel.model_name == config["model_name"],
            ProviderModel.enabled.is_(True),
        )
    )
    if model is None:
        raise DomainError("RESPONSE_MODEL_INVALID", "模型不可用", 422)
    effort = config.get("reasoning_effort")
    if effort and effort not in (model.supported_reasoning_efforts or []):
        raise DomainError("RESPONSE_REASONING_INVALID", "模型不支持该思考程度", 422)
    capabilities = config.get("capability_version_ids", [])
    credentials = config.get("credential_ids", [])
    if len(capabilities) != len(set(capabilities)) or len(credentials) != len(set(credentials)):
        raise DomainError("RESPONSE_CONFIGURATION_DUPLICATE", "配置引用不能重复", 422)
    supplied_versions = config.get("capability_versions")
    expected_digests = None
    if supplied_versions is not None:
        if not isinstance(supplied_versions, list) or len(supplied_versions) != len(capabilities):
            raise DomainError("RESPONSE_CAPABILITY_SNAPSHOT_INVALID", "能力快照不完整", 409)
        expected_digests = {}
        for entry in supplied_versions:
            if not isinstance(entry, dict) or set(entry) != {"version_id", "digest"}:
                raise DomainError("RESPONSE_CAPABILITY_SNAPSHOT_INVALID", "能力快照无效", 409)
            identifier, digest = entry["version_id"], entry["digest"]
            if (
                not isinstance(identifier, str)
                or not isinstance(digest, str)
                or identifier in expected_digests
            ):
                raise DomainError("RESPONSE_CAPABILITY_SNAPSHOT_INVALID", "能力快照无效", 409)
            expected_digests[identifier] = digest
        if set(expected_digests) != set(capabilities):
            raise DomainError("RESPONSE_CAPABILITY_SNAPSHOT_INVALID", "能力快照引用不一致", 409)
    frozen_capabilities = []
    for identifier in capabilities:
        published = resolve_version(db, identifier)
        if is_builtin_capability(
            published.package.capability_type, published.package.capability_key
        ):
            raise DomainError("RESPONSE_BUILTIN_CAPABILITY_FORBIDDEN", "内置能力不能手动选择", 422)
        if (
            expected_digests is not None
            and expected_digests[identifier] != published.version.digest
        ):
            raise DomainError("RESPONSE_CAPABILITY_DIGEST_MISMATCH", "冻结能力摘要不一致", 409)
        frozen_capabilities.append({"version_id": identifier, "digest": published.version.digest})
    for identifier in credentials:
        credential = db.scalar(
            select(WebsiteCredential.id).where(
                WebsiteCredential.id == identifier,
                WebsiteCredential.owner_user_id == owner,
            )
        )
        if credential is None:
            raise DomainError("RESPONSE_CREDENTIAL_INVALID", "认证不可用", 422)
    return {**config, "capability_versions": frozen_capabilities}


def save_configuration(
    db: Session,
    space_id: str,
    role: Literal["triage", "handler"],
    config: dict[str, Any],
    expected_row_version: int,
) -> dict[str, Any]:
    space = read_space(db, space_id, lock=True)
    if space.row_version != expected_row_version:
        raise DomainError("VERSION_CONFLICT", "空间配置已更新，请重新读取", 409)
    validated = validate_configuration(db, config)
    if role == "triage":
        space.triage_configuration_json = validated
        space.triage_configuration_version += 1
        version = space.triage_configuration_version
    else:
        space.handler_configuration_json = validated
        space.handler_configuration_version += 1
        version = space.handler_configuration_version
    space.row_version += 1
    db.flush()
    return {
        "configuration": validated,
        "configuration_version": version,
        "row_version": space.row_version,
    }


def get_configuration(
    db: Session, space_id: str, role: Literal["triage", "handler"]
) -> dict[str, Any]:
    space = read_space(db, space_id)
    return {
        "configuration": space.triage_configuration_json
        if role == "triage"
        else space.handler_configuration_json,
        "configuration_version": space.triage_configuration_version
        if role == "triage"
        else space.handler_configuration_version,
        "row_version": space.row_version,
    }

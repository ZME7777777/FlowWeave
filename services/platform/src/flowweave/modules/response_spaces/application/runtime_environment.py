"""Resolve the published terminal environment selected for the shared Runtime."""

import re

from sqlalchemy.orm import Session

from flowweave.modules.environments.public import (
    lock_referenceable_version,
    validate_runtime_manifest,
)
from flowweave.shared.errors import DomainError
from flowweave.shared.settings import get_settings


def selected_environment_digest(db: Session) -> str:
    settings = get_settings()
    identifier = settings.response_workspace_environment_version_id
    if not identifier:
        raise DomainError(
            "RESPONSE_RUNTIME_ENVIRONMENT_REQUIRED", "请绑定响应空间专用终端环境的已发布版本", 409
        )
    version = lock_referenceable_version(db, identifier)
    if version is None:
        raise DomainError("RESPONSE_RUNTIME_ENVIRONMENT_UNAVAILABLE", "运行环境版本不可用", 409)
    if re.fullmatch(r"sha256:[0-9a-f]{64}", version.image_digest) is None:
        raise DomainError("RESPONSE_RUNTIME_IMAGE_INVALID", "运行环境镜像摘要无效", 409)
    validate_runtime_manifest(
        version.manifest_json,
        environment_version_id=version.id,
        expected_runtime_capabilities=tuple(version.runtime_capabilities or []),
        runtime_protocol_profile=version.runtime_protocol_profile,
    )
    configured_digest = settings.response_workspace_runtime_image
    if configured_digest and configured_digest != version.image_digest:
        raise DomainError("RESPONSE_RUNTIME_IMAGE_CONFLICT", "运行环境版本与镜像配置不一致", 409)
    return version.image_digest

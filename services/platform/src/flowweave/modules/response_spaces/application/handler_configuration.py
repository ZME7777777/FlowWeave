"""Resolve an issue's frozen handler settings without consulting current defaults."""

from copy import deepcopy
from typing import Any

from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.configuration import validate_configuration
from flowweave.modules.response_spaces.infrastructure.models import ResponseIssue
from flowweave.shared.errors import DomainError


def resolve_handler_configuration(db: Session, issue: ResponseIssue) -> dict[str, Any]:
    snapshot = issue.handler_configuration_snapshot_json
    version = issue.handler_configuration_version
    if not isinstance(snapshot, dict) or type(version) is not int or version < 1:
        raise DomainError(
            "RESPONSE_HANDLER_CONFIGURATION_UNKNOWN", "问题缺少冻结处理配置，需显式恢复", 409
        )
    required = {"model_provider_id", "model_name", "capability_version_ids", "credential_ids"}
    if not required <= snapshot.keys():
        raise DomainError("RESPONSE_HANDLER_CONFIGURATION_INVALID", "问题处理配置不完整", 409)
    for field in ("model_provider_id", "model_name"):
        if not isinstance(snapshot[field], str) or not snapshot[field].strip():
            raise DomainError("RESPONSE_HANDLER_CONFIGURATION_INVALID", "问题模型配置无效", 409)
    for field in ("capability_version_ids", "credential_ids"):
        values = snapshot[field]
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not value for value in values
        ):
            raise DomainError("RESPONSE_HANDLER_CONFIGURATION_INVALID", "问题能力引用无效", 409)
    if snapshot["capability_version_ids"] and "capability_versions" not in snapshot:
        raise DomainError("RESPONSE_HANDLER_CONFIGURATION_INVALID", "问题缺少冻结能力摘要", 409)
    return validate_configuration(db, deepcopy(snapshot))

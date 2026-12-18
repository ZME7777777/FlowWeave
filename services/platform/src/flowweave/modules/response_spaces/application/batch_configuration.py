"""Resolve only the configuration frozen on the assigned triage batch."""

from copy import deepcopy
from typing import Any

from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.configuration import validate_configuration
from flowweave.modules.response_spaces.infrastructure.models import ResponseTriageBatch
from flowweave.shared.errors import DomainError


def resolve_batch_configuration(db: Session, batch: ResponseTriageBatch) -> dict[str, Any]:
    snapshot = batch.configuration_snapshot_json
    if (
        not isinstance(snapshot, dict)
        or type(batch.configuration_version) is not int
        or batch.configuration_version < 1
    ):
        raise DomainError(
            "RESPONSE_BATCH_CONFIGURATION_UNKNOWN",
            "批次缺少冻结配置，请保留事件并显式恢复批次",
            409,
        )
    required = {"model_provider_id", "model_name", "capability_version_ids", "credential_ids"}
    if not required <= snapshot.keys():
        raise DomainError("RESPONSE_BATCH_CONFIGURATION_INVALID", "批次冻结配置不完整", 409)
    for field in ("model_provider_id", "model_name"):
        if not isinstance(snapshot[field], str) or not snapshot[field].strip():
            raise DomainError("RESPONSE_BATCH_CONFIGURATION_INVALID", "批次模型配置无效", 409)
    for field in ("capability_version_ids", "credential_ids"):
        values = snapshot[field]
        if not isinstance(values, list) or any(not isinstance(v, str) or not v for v in values):
            raise DomainError("RESPONSE_BATCH_CONFIGURATION_INVALID", "批次能力引用无效", 409)
    if snapshot["capability_version_ids"] and "capability_versions" not in snapshot:
        raise DomainError("RESPONSE_BATCH_CONFIGURATION_INVALID", "批次缺少能力摘要", 409)
    return validate_configuration(db, deepcopy(snapshot))

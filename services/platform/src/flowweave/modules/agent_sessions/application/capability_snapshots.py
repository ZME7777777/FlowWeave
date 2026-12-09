"""Independent, content-verified capability inputs owned by a session binding."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationCapability
from flowweave.shared.artifact_store import get_artifact_store
from flowweave.shared.errors import DomainError


def snapshot_digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def freeze_snapshot(binding_id: str, material: dict[str, Any]) -> dict[str, Any]:
    """Copy every declared storage object, retaining no catalog storage dependency.

    Only pre-authentication, governed material may enter this boundary. Secrets
    are supplied separately through the existing OpenHands secret lifecycle.
    """
    owner = str(UUID(binding_id))
    assets: list[dict[str, Any]] = []
    store = get_artifact_store()

    def freeze(value: Any, path: str = "") -> Any:
        if isinstance(value, dict):
            result = {}
            for key, child in value.items():
                if (key == "storage_key" or key.endswith("_storage_key")) and child:
                    if not isinstance(child, str):
                        raise DomainError(
                            "SESSION_CAPABILITY_SNAPSHOT_INVALID", "能力资产引用无效", 409
                        )
                    if child.startswith("builtin://"):
                        result[key] = child
                        continue
                    content = store.read(child)
                    digest = hashlib.sha256(content).hexdigest()
                    target = f"session-capabilities/{owner}/{digest}"
                    if not store.exists(target):
                        store.put(target, content)
                    elif hashlib.sha256(store.read(target)).hexdigest() != digest:
                        raise DomainError(
                            "SESSION_CAPABILITY_ASSET_CORRUPT", "会话能力资产校验失败", 409
                        )
                    assets.append(
                        {
                            "field": f"{path}/{key}",
                            "storage_key": target,
                            "sha256": digest,
                            "size": len(content),
                        }
                    )
                    result[key] = target
                else:
                    result[key] = freeze(child, f"{path}/{key}")
            return result
        if isinstance(value, list):
            return [freeze(child, f"{path}/{index}") for index, child in enumerate(value)]
        return copy.deepcopy(value)

    frozen = freeze(material)
    return {"schema_version": 1, "material": frozen, "assets": assets}


def snapshot_fields(binding_id: str, material: dict[str, Any]) -> dict[str, Any]:
    snapshot = freeze_snapshot(binding_id, material)
    return {"frozen_snapshot_json": snapshot, "frozen_snapshot_digest": snapshot_digest(snapshot)}


def published_snapshot_fields(binding_id: str, published: Any) -> dict[str, Any]:
    return snapshot_fields(
        binding_id,
        {
            **published.runtime_config(),
            "capability_type": published.package.capability_type,
            "capability_key": published.package.capability_key,
        },
    )


def lock_catalog_version(db: Session, version_id: str) -> None:
    """Serialize snapshot preparation with removal of the source version."""
    from flowweave.shared.models import CapabilityVersion

    if (
        db.scalar(
            select(CapabilityVersion.id).where(CapabilityVersion.id == version_id).with_for_update()
        )
        is None
    ):
        raise DomainError("CAPABILITY_REFERENCE_INVALID", "能力版本已删除，请重新选择", 409)


def ensure_snapshot(db: Session, reference: AgentConversationCapability) -> dict[str, Any]:
    """Backfill a legacy registration once before using its independent input."""
    if reference.frozen_snapshot_json is None:
        from flowweave.modules.catalog.public import resolve_version

        lock_catalog_version(db, reference.capability_version_id)
        published = resolve_version(db, reference.capability_version_id, include_retired=True)
        if (
            published.package.capability_type != reference.capability_type
            or published.package.capability_key != reference.capability_key
            or published.version.digest != reference.digest
        ):
            raise DomainError("SESSION_CAPABILITY_SNAPSHOT_INVALID", "历史能力身份不一致", 409)
        fields = published_snapshot_fields(reference.binding_id, published)
        reference.frozen_snapshot_json = fields["frozen_snapshot_json"]
        reference.frozen_snapshot_digest = fields["frozen_snapshot_digest"]
        db.flush()
    return read_snapshot(reference)


def clone_snapshot(
    db: Session, reference: AgentConversationCapability, target_id: str
) -> dict[str, Any]:
    from flowweave.shared.models import MCPAuthenticationUse

    usage = db.scalar(
        select(MCPAuthenticationUse).where(
            MCPAuthenticationUse.consumer_id == f"conversation:{reference.binding_id}",
            MCPAuthenticationUse.capability_version_id == reference.capability_version_id,
        )
    )
    if (
        usage is not None
        and db.scalar(
            select(MCPAuthenticationUse.id).where(
                MCPAuthenticationUse.consumer_id == f"conversation:{target_id}",
                MCPAuthenticationUse.capability_version_id == reference.capability_version_id,
            )
        )
        is None
    ):
        db.add(
            MCPAuthenticationUse(
                consumer_id=f"conversation:{target_id}",
                capability_version_id=reference.capability_version_id,
                reference_json=copy.deepcopy(usage.reference_json),
            )
        )
    return snapshot_fields(target_id, ensure_snapshot(db, reference))


def read_snapshot(reference: AgentConversationCapability) -> dict[str, Any]:
    snapshot = reference.frozen_snapshot_json
    if not snapshot or snapshot_digest(snapshot) != reference.frozen_snapshot_digest:
        raise DomainError("SESSION_CAPABILITY_SNAPSHOT_INVALID", "会话能力快照缺失或校验失败", 409)
    material = snapshot.get("material")
    if snapshot.get("schema_version") != 1 or not isinstance(material, dict):
        raise DomainError("SESSION_CAPABILITY_SNAPSHOT_INVALID", "会话能力快照格式不受支持", 409)
    if (
        material.get("capability_version_id") != reference.capability_version_id
        or material.get("capability_type") != reference.capability_type
        or material.get("capability_key") != reference.capability_key
        or material.get("digest") != reference.digest
    ):
        raise DomainError("SESSION_CAPABILITY_SNAPSHOT_INVALID", "会话能力快照身份不一致", 409)
    assets = snapshot.get("assets")
    if not isinstance(assets, list):
        raise DomainError("SESSION_CAPABILITY_SNAPSHOT_INVALID", "会话能力资产清单无效", 409)
    expected_prefix = f"session-capabilities/{UUID(reference.binding_id)}/"
    store = get_artifact_store()
    declared = set()
    for asset in assets:
        if not isinstance(asset, dict):
            raise DomainError("SESSION_CAPABILITY_SNAPSHOT_INVALID", "会话能力资产项无效", 409)
        key = asset["storage_key"]
        if not isinstance(key, str) or not key.startswith(expected_prefix):
            raise DomainError("SESSION_CAPABILITY_SNAPSHOT_INVALID", "会话能力资产路径无效", 409)
        declared.add(key)
        content = store.read(key)
        if len(content) != asset["size"] or hashlib.sha256(content).hexdigest() != asset["sha256"]:
            raise DomainError("SESSION_CAPABILITY_ASSET_CORRUPT", "会话能力资产校验失败", 409)

    def verify_references(value: Any) -> None:
        if isinstance(value, dict):
            for field, child in value.items():
                if (field == "storage_key" or field.endswith("_storage_key")) and child:
                    if not isinstance(child, str) or (
                        not child.startswith("builtin://") and child not in declared
                    ):
                        raise DomainError(
                            "SESSION_CAPABILITY_SNAPSHOT_INVALID", "能力资产未独立冻结", 409
                        )
                else:
                    verify_references(child)
        elif isinstance(value, list):
            for child in value:
                verify_references(child)

    verify_references(material)
    return copy.deepcopy(material)


def release_binding_assets(db: Session, binding_id: str) -> None:
    """Release only exact bundle objects owned by this binding after DB commit.

    Native Marketplace paths may still be referenced by forks and are not
    touched here. Fork/child bundle objects are copied into their own prefix.
    """
    from flowweave.shared.application.transactions import register_commit_action

    prefix = f"session-capabilities/{UUID(binding_id)}/"
    keys = set()
    for row in db.scalars(
        select(AgentConversationCapability).where(
            AgentConversationCapability.binding_id == binding_id
        )
    ):
        snapshot = row.frozen_snapshot_json or {}
        for asset in snapshot.get("assets", []):
            key = asset.get("storage_key")
            if isinstance(key, str) and key.startswith(prefix):
                suffix = key.removeprefix(prefix)
                if len(suffix) == 64 and all(c in "0123456789abcdef" for c in suffix):
                    keys.add(key)
    if not keys:
        return
    store = get_artifact_store()
    for key in keys:
        register_commit_action(db, lambda key=key: store.delete(key))


def backfill_snapshots(db: Session, *, limit: int = 100) -> dict[str, Any]:
    """Bounded owner-scoped backfill; errors leave the original reference intact."""

    if not 1 <= limit <= 1000:
        raise ValueError("Snapshot backfill limit must be between 1 and 1000")

    rows = db.scalars(
        select(AgentConversationCapability)
        .where(AgentConversationCapability.frozen_snapshot_json.is_(None))
        .order_by(AgentConversationCapability.id)
        .limit(limit)
        .with_for_update()
    ).all()
    completed, failed = [], []
    for row in rows:
        try:
            ensure_snapshot(db, row)
            completed.append(row.id)
        except (DomainError, OSError, ValueError):
            failed.append(row.id)
    db.flush()
    return {"completed_ids": completed, "failed_ids": failed}

"""Freeze native issue-handler MCP registration and grant before OpenHands creation."""

import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application.capability_snapshots import (
    published_snapshot_fields,
)
from flowweave.modules.agent_sessions.infrastructure.models import (
    AgentConversationBinding,
    AgentConversationCapability,
)
from flowweave.modules.catalog.public import (
    PlatformMcp,
    ensure_platform_mcp,
    resolve_version,
    validated_url,
)
from flowweave.modules.response_spaces.application.handler_authorization import (
    MCP_PATH,
    SECRET_NAME,
    SERVER_NAME,
)
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseHandlerGrant,
    ResponseIssue,
    ResponseIssueWork,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.credentials_crypto import decrypt_secret, encrypt_secret
from flowweave.shared.database import now, uid
from flowweave.shared.errors import DomainError
from flowweave.shared.settings import get_settings


def prepare(db: Session, work_id: str, binding: AgentConversationBinding) -> dict[str, str]:
    owner = current_user_id()
    work = db.scalar(
        select(ResponseIssueWork)
        .where(ResponseIssueWork.owner_user_id == owner, ResponseIssueWork.id == work_id)
        .with_for_update()
    )
    issue = (
        db.scalar(
            select(ResponseIssue).where(
                ResponseIssue.owner_user_id == owner,
                ResponseIssue.id == work.issue_id,
                ResponseIssue.space_id == work.space_id,
            )
        )
        if work
        else None
    )
    if (
        work is None
        or issue is None
        or binding.owner_user_id != owner
        or issue.primary_binding_id != binding.id
        or work.binding_id != binding.id
        or work.state != "DISPATCHING"
        or not binding.work_directory_version_id
    ):
        raise DomainError("RESPONSE_NATIVE_SCOPE_INVALID", "问题处理会话范围无效", 409)
    reference = db.scalar(
        select(AgentConversationCapability).where(
            AgentConversationCapability.owner_user_id == owner,
            AgentConversationCapability.binding_id == binding.id,
            AgentConversationCapability.capability_key == SERVER_NAME,
        )
    )
    grant = db.scalar(
        select(ResponseHandlerGrant).where(
            ResponseHandlerGrant.owner_user_id == owner, ResponseHandlerGrant.work_id == work.id
        )
    )
    if grant:
        if (
            grant.binding_id != binding.id
            or grant.space_id != work.space_id
            or grant.runtime_session_id != binding.runtime_session_id
            or grant.native_conversation_id != binding.openhands_conversation_id
            or grant.work_directory_version_id != binding.work_directory_version_id
            or grant.fencing_generation != 1
            or grant.revoked_at
            or grant.expires_at <= now()
        ):
            raise DomainError("RESPONSE_NATIVE_GRANT_INVALID", "问题处理授权需恢复核对", 409)
        published = resolve_version(db, grant.capability_version_id)
        if published.version.digest != grant.capability_digest:
            raise DomainError("RESPONSE_NATIVE_DIGEST_INVALID", "问题处理能力身份无效", 409)
    else:
        if reference is not None:
            # A continuation keeps the capability frozen on the native session.
            # Installing today's version would conflict with its existing MCP.
            published = resolve_version(db, reference.capability_version_id)
        else:
            base_url = get_settings().platform_mcp_base_url
            if not base_url:
                raise DomainError("RESPONSE_MCP_UNCONFIGURED", "平台 MCP 地址未配置", 409)
            published = ensure_platform_mcp(
                db,
                PlatformMcp(
                    SERVER_NAME, MCP_PATH, "Bearer ${" + SECRET_NAME + "}", "响应空间问题处理"
                ),
                validated_url(base_url, MCP_PATH),
            )
        grant_id = uid()
        token = f"fwh1.{owner}.{grant_id}.{secrets.token_urlsafe(32)}"
        grant = ResponseHandlerGrant(
            id=grant_id,
            owner_user_id=owner,
            space_id=work.space_id,
            work_id=work.id,
            binding_id=binding.id,
            runtime_session_id=binding.runtime_session_id,
            native_conversation_id=binding.openhands_conversation_id,
            work_directory_version_id=binding.work_directory_version_id,
            capability_version_id=published.version.id,
            capability_digest=published.version.digest,
            token_digest=hashlib.sha256(token.encode()).hexdigest(),
            encrypted_token=encrypt_secret(token),
            fencing_generation=1,
            expires_at=now() + timedelta(hours=2),
            runtime_manifest_json={
                "schema_version": 1,
                "capabilities": [
                    {
                        "type": "MCP",
                        "key": SERVER_NAME,
                        "version_id": published.version.id,
                        "digest": published.version.digest,
                        "blob_id": published.blob.id,
                        "content_hash": published.blob.content_hash,
                    }
                ],
            },
        )
        db.add(grant)
    if reference and (
        reference.capability_version_id != published.version.id
        or reference.digest != published.version.digest
    ):
        raise DomainError("RESPONSE_NATIVE_REGISTRATION_CONFLICT", "问题处理能力登记冲突", 409)
    if reference is None:
        position = db.scalar(
            select(func.max(AgentConversationCapability.position)).where(
                AgentConversationCapability.binding_id == binding.id
            )
        )
        db.add(
            AgentConversationCapability(
                owner_user_id=owner,
                binding_id=binding.id,
                capability_type="MCP",
                capability_key=SERVER_NAME,
                capability_version_id=published.version.id,
                digest=published.version.digest,
                position=(position if position is not None else -1) + 1,
                **published_snapshot_fields(binding.id, published),
            )
        )
    db.flush()
    db.commit()
    return {SECRET_NAME: decrypt_secret(grant.encrypted_token)}


def update_native_access(db: Session, work_id: str, binding: AgentConversationBinding) -> None:
    """Rotate the scoped task grant at an idle native conversation boundary."""
    from flowweave.modules.agent_sessions.application.conversations import (
        usage_reconciliation_handle,
    )
    from flowweave.modules.tasks.application.service import TaskDeferred
    from flowweave.runtime.dependencies import get_runtime

    if binding.owner_user_id != current_user_id() or binding.lifecycle != "ACTIVE":
        raise DomainError("RESPONSE_NATIVE_SCOPE_INVALID", "处理会话范围无效", 409)
    handle = usage_reconciliation_handle(db, binding)
    runtime = get_runtime()
    readiness = runtime.input_readiness(handle)
    if readiness.execution_status == "finished":
        raise DomainError(
            "RESPONSE_HANDLER_CONVERSATION_FINISHED",
            "原处理会话已结束，需显式处理接续；本轮证据已保留",
            409,
        )
    if readiness.execution_status != "idle" or readiness.ready is not True:
        raise TaskDeferred("RESPONSE_HANDLER_NOT_IDLE", delay_seconds=15)
    values = prepare(db, work_id, binding)
    runtime.update_conversation_secrets(handle, values)

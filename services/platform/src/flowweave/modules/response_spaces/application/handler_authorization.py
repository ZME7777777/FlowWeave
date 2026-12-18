"""Native processing tools are restricted to a single assigned issue."""

import hashlib
import hmac
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.infrastructure.models import (
    AgentConversationBinding,
    AgentConversationCapability,
)
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseHandlerGrant,
    ResponseIssue,
    ResponseIssueWork,
    ResponseSpace,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

SERVER_NAME = "flowweave-response-handler"
SECRET_NAME = "FLOWWEAVE_RESPONSE_HANDLER_ACCESS"
MCP_PATH = "/api/v1/response-handler-mcp"


def denied() -> DomainError:
    return DomainError("RESPONSE_HANDLER_ACCESS_DENIED", "问题处理工具授权无效或已过期", 401)


def identity(token: str) -> tuple[str, str]:
    try:
        prefix, owner, grant_id, secret = token.split(".")
        if prefix != "fwh1" or not 32 <= len(secret) <= 128 or len(token) > 512:
            raise ValueError()
        if str(UUID(owner)) != owner or str(UUID(grant_id)) != grant_id:
            raise ValueError()
        return owner, grant_id
    except (AttributeError, ValueError):
        raise denied() from None


def authenticate(db: Session, token: str, *, write: bool = False) -> ResponseHandlerGrant:
    owner, identifier = identity(token)
    if owner != current_user_id():
        raise denied()
    query = select(ResponseHandlerGrant).where(
        ResponseHandlerGrant.owner_user_id == owner, ResponseHandlerGrant.id == identifier
    )
    grant = db.scalar(query.with_for_update() if write else query)
    if (
        grant is None
        or grant.revoked_at is not None
        or grant.expires_at <= now()
        or not hmac.compare_digest(grant.token_digest, hashlib.sha256(token.encode()).hexdigest())
    ):
        raise denied()
    space = db.scalar(
        select(ResponseSpace).where(
            ResponseSpace.owner_user_id == owner, ResponseSpace.id == grant.space_id
        )
    )
    work = db.scalar(
        select(ResponseIssueWork).where(
            ResponseIssueWork.owner_user_id == owner,
            ResponseIssueWork.space_id == grant.space_id,
            ResponseIssueWork.id == grant.work_id,
        )
    )
    issue = (
        db.scalar(
            select(ResponseIssue).where(
                ResponseIssue.owner_user_id == owner,
                ResponseIssue.space_id == grant.space_id,
                ResponseIssue.id == work.issue_id,
            )
        )
        if work
        else None
    )
    binding = db.scalar(
        select(AgentConversationBinding).where(
            AgentConversationBinding.owner_user_id == owner,
            AgentConversationBinding.id == grant.binding_id,
        )
    )
    capability = db.scalar(
        select(AgentConversationCapability).where(
            AgentConversationCapability.owner_user_id == owner,
            AgentConversationCapability.binding_id == grant.binding_id,
            AgentConversationCapability.capability_key == SERVER_NAME,
        )
    )
    if (
        space is None
        # Pausing stops new dispatches; it must not interrupt assigned work.
        or space.status not in {"ACTIVE", "PAUSED"}
        or work is None
        or work.state not in {"DISPATCHING", "RUNNING"}
        or issue is None
        or work.binding_id != grant.binding_id
        or issue.primary_binding_id != grant.binding_id
        or binding is None
        or binding.lifecycle not in {"PROVISIONING", "ACTIVE"}
        or binding.runtime_session_id != grant.runtime_session_id
        or binding.openhands_conversation_id != grant.native_conversation_id
        or binding.work_directory_version_id != grant.work_directory_version_id
        or capability is None
        or capability.capability_type != "MCP"
        or capability.capability_version_id != grant.capability_version_id
        or capability.digest != grant.capability_digest
    ):
        raise denied()
    return grant

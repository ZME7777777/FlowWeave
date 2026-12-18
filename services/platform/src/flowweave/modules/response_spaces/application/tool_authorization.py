"""Fail-closed scope validation for native response triage tool tokens."""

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
    ResponseSpace,
    ResponseToolGrant,
    ResponseTriageBatch,
    ResponseTriageSession,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

SERVER_NAME = "flowweave-response-triage"
SECRET_NAME = "FLOWWEAVE_RESPONSE_ACCESS"
MCP_PATH = "/api/v1/response-triage-mcp"


def denied() -> DomainError:
    return DomainError("RESPONSE_TOOL_ACCESS_DENIED", "响应空间工具授权无效或已过期", 401)


def identity(token: str) -> tuple[str, str]:
    try:
        prefix, owner, grant_id, secret = token.split(".")
        if prefix != "fwr1" or len(secret) < 32 or len(token) > 512:
            raise ValueError()
        if str(UUID(owner)) != owner or str(UUID(grant_id)) != grant_id:
            raise ValueError()
        return owner, grant_id
    except (ValueError, AttributeError):
        raise denied() from None


def authenticate(db: Session, token: str, *, write: bool = False) -> ResponseToolGrant:
    owner, grant_id = identity(token)
    if owner != current_user_id():
        raise denied()
    query = select(ResponseToolGrant).where(
        ResponseToolGrant.owner_user_id == owner,
        ResponseToolGrant.id == grant_id,
    )
    grant = db.scalar(query.with_for_update() if write else query)
    if grant is None or not hmac.compare_digest(
        grant.token_digest, hashlib.sha256(token.encode()).hexdigest()
    ):
        raise denied()
    if grant.revoked_at is not None or grant.expires_at <= now():
        raise denied()
    space = db.scalar(
        select(ResponseSpace).where(
            ResponseSpace.owner_user_id == owner, ResponseSpace.id == grant.space_id
        )
    )
    batch = db.scalar(
        select(ResponseTriageBatch).where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.space_id == grant.space_id,
            ResponseTriageBatch.id == grant.batch_id,
        )
    )
    segment = (
        db.scalar(
            select(ResponseTriageSession).where(
                ResponseTriageSession.owner_user_id == owner,
                ResponseTriageSession.space_id == grant.space_id,
                ResponseTriageSession.id == batch.triage_session_id,
            )
        )
        if batch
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
        # Pausing gates new batches, not tools for an already assigned batch.
        or space.status not in {"ACTIVE", "PAUSED"}
        or batch is None
        or batch.state not in {"DISPATCHING", "RUNNING"}
        or batch.fencing_generation != grant.fencing_generation
        or segment is None
        or segment.binding_id != grant.binding_id
        or segment.state not in {"WAITING", "ACTIVE"}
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

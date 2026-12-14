"""Short-lived, binding-scoped authority for Personal Memory MCP."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.personal_assistant.infrastructure.models import PersonalAssistantConversation
from flowweave.modules.users.application.security import tenant_user
from flowweave.modules.users.application.service import agent_session_principal
from flowweave.shared.errors import DomainError
from flowweave.shared.settings import get_settings

PREFIX = "fwpm1"


@dataclass(frozen=True, slots=True)
class PersonalMemoryAccess:
    owner_user_id: str
    binding_id: str
    expires_at: int


def denied() -> DomainError:
    return DomainError("PERSONAL_MEMORY_ACCESS_DENIED", "个人记忆访问凭据无效或已失效", 401)


def _key() -> bytes:
    # This deliberately uses the server-only credentials master key. The
    # derived key is never stored, logged, injected into a Runtime manifest,
    # or sent to the browser.
    configured = get_settings().credentials_master_key
    material = configured.encode("utf-8") if configured else b"flowweave-development-credentials"
    return hashlib.sha256(b"flowweave:personal-memory-mcp:v1:\0" + material).digest()


def _signature(value: str) -> str:
    return (
        base64.urlsafe_b64encode(hmac.new(_key(), value.encode("ascii"), hashlib.sha256).digest())
        .decode("ascii")
        .rstrip("=")
    )


def _uuid(value: str) -> str:
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError):
        raise denied() from None
    if str(parsed) != value:
        raise denied()
    return value


def issue(owner_user_id: str, binding_id: str, *, ttl_seconds: int = 3600) -> str:
    """Issue an unpersisted access token for one active personal binding."""

    if not 60 <= ttl_seconds <= 3600:
        raise ValueError("ttl_seconds must be between 60 and 3600")
    owner = _uuid(owner_user_id)
    binding = _uuid(binding_id)
    expires_at = int(time.time()) + ttl_seconds
    payload = ".".join((PREFIX, owner, binding, str(expires_at), secrets.token_urlsafe(24)))
    return f"{payload}.{_signature(payload)}"


def parse(token: str) -> PersonalMemoryAccess:
    if not isinstance(token, str) or len(token) > 1024:
        raise denied()
    try:
        prefix, owner, binding, expires_raw, nonce, signature = token.split(".")
        expires_at = int(expires_raw)
    except (ValueError, AttributeError):
        raise denied() from None
    if (
        prefix != PREFIX
        or not 32 <= len(nonce) <= 128
        or expires_at <= int(time.time())
        or expires_at > int(time.time()) + 3601
        or not hmac.compare_digest(
            _signature(".".join((prefix, owner, binding, expires_raw, nonce))), signature
        )
    ):
        raise denied()
    return PersonalMemoryAccess(_uuid(owner), _uuid(binding), expires_at)


def authorize(db: Session, token: str) -> PersonalMemoryAccess:
    """Revalidate scope against the control plane before each Hindsight read."""

    access = parse(token)
    with tenant_user(access.owner_user_id):
        binding = db.scalar(
            select(AgentConversationBinding)
            .join(
                PersonalAssistantConversation,
                PersonalAssistantConversation.binding_id == AgentConversationBinding.id,
            )
            .where(
                AgentConversationBinding.id == access.binding_id,
                AgentConversationBinding.owner_user_id == access.owner_user_id,
                # The native MCP handshake happens while a newly-created
                # conversation remains provisioning. A token for that narrow
                # interval is only issued to the pending native start.
                AgentConversationBinding.lifecycle.in_(("ACTIVE", "PROVISIONING")),
                PersonalAssistantConversation.owner_user_id == access.owner_user_id,
            )
        )
        if binding is None or agent_session_principal(db, access.owner_user_id) is None:
            raise denied()
    return access


__all__ = ("PREFIX", "PersonalMemoryAccess", "authorize", "denied", "issue", "parse")

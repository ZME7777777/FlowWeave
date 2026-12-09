"""Native MCP registration and server-derived authority for Case coordinators."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application.capability_snapshots import (
    published_snapshot_fields,
)
from flowweave.modules.agent_sessions.infrastructure.models import (
    AgentConversationBinding,
    AgentConversationCapability,
)
from flowweave.modules.agent_workspaces.infrastructure.models import AgentWorkDirectoryVersion
from flowweave.modules.cases.infrastructure.models import (
    Case,
    CaseControlRound,
    CaseFlowToolGrant,
    CaseMaterialToolGrant,
    CaseToolGrant,
)
from flowweave.modules.catalog.public import (
    PlatformMcp,
    PublishedCapability,
    ensure_platform_mcp,
    resolve_version,
    validated_url,
)
from flowweave.modules.users.application.security import current_user_id, tenant_user
from flowweave.modules.users.application.service import agent_session_principal
from flowweave.runtime.base import RuntimeHandle
from flowweave.runtime.dependencies import get_runtime
from flowweave.shared.artifact_store import get_artifact_store
from flowweave.shared.credentials_crypto import decrypt_secret, encrypt_secret
from flowweave.shared.domain.capability_digest import capability_version_digest
from flowweave.shared.errors import DomainError
from flowweave.shared.settings import get_settings

SERVER_NAME = "flowweave-case-context"
SECRET_NAME = "FLOWWEAVE_CASE_ACCESS"
AUTH_HEADER = "Bearer ${FLOWWEAVE_CASE_ACCESS}"
MCP_PATH = "/api/v1/case-tools-mcp"


@dataclass(frozen=True)
class ToolContract:
    server_name: str
    secret_name: str
    path: str
    prefix: str
    grant_model: type[CaseToolGrant] | type[CaseFlowToolGrant] | type[CaseMaterialToolGrant]
    display_name: str

    @property
    def auth_header(self) -> str:
        return "Bearer ${" + self.secret_name + "}"


CONTEXT = ToolContract(SERVER_NAME, SECRET_NAME, MCP_PATH, "fwc1", CaseToolGrant, "Case context")
FLOWS = ToolContract(
    "flowweave-case-flows",
    "FLOWWEAVE_CASE_FLOW_ACCESS",
    "/api/v1/case-flow-tools-mcp",
    "fwcf1",
    CaseFlowToolGrant,
    "Case flows",
)


MATERIALS = ToolContract(
    "flowweave-case-materials",
    "FLOWWEAVE_CASE_MATERIAL_ACCESS",
    "/api/v1/case-material-tools-mcp",
    "fwcm1",
    CaseMaterialToolGrant,
    "Case materials",
)


def denied() -> DomainError:
    return DomainError("CASE_TOOL_ACCESS_DENIED", "场景工具授权无效或已失效", 401)


def unavailable() -> DomainError:
    return DomainError("CASE_TOOL_CAPABILITY_UNAVAILABLE", "场景工具未配置或冻结版本无效", 409)


def token_identity(token: str, *, contract: ToolContract = CONTEXT) -> tuple[str, str]:
    # Claims only route RLS. The stored digest below authenticates the credential.
    try:
        prefix, owner, grant_id, nonce = token.split(".")
        if prefix != contract.prefix or not 40 <= len(nonce) <= 64:
            raise ValueError
        if str(UUID(owner)) != owner or str(UUID(grant_id)) != grant_id:
            raise ValueError
        return owner, grant_id
    except (ValueError, AttributeError):
        raise denied() from None


def _scope(db: Session, round_id: str, binding_id: str) -> tuple[CaseControlRound, Case]:
    owner = current_user_id()
    entry = db.get(CaseControlRound, round_id, populate_existing=True)
    item = db.get(Case, entry.case_id, populate_existing=True) if entry else None
    binding = db.get(AgentConversationBinding, binding_id, populate_existing=True)
    directory = (
        db.get(AgentWorkDirectoryVersion, binding.work_directory_version_id) if binding else None
    )
    if (
        entry is None
        or item is None
        or binding is None
        or directory is None
        or entry.owner_user_id != owner
        or item.owner_user_id != owner
        or binding.owner_user_id != owner
        or directory.owner_user_id != owner
        or entry.binding_id != binding.id
        or item.current_control_round_id != entry.id
        or item.control_conversation_binding_id != binding.id
        or entry.state not in {"PENDING", "STARTED"}
        or item.state in {"COMPLETED", "ARCHIVED"}
        or binding.host_kind != "AGENT_WORKSPACE"
        or binding.host_id != entry.workspace_id
        or binding.workspace_id != entry.workspace_id
        or binding.lifecycle not in {"ACTIVE", "PROVISIONING"}
        or directory.work_directory_id != entry.work_directory_id
        or item.control_work_directory_id != entry.work_directory_id
        or agent_session_principal(db, owner) is None
    ):
        raise denied()
    return entry, item


def authenticate(
    db: Session, token: str, *, contract: ToolContract = CONTEXT
) -> tuple[CaseToolGrant | CaseFlowToolGrant | CaseMaterialToolGrant, Case]:
    owner, grant_id = token_identity(token, contract=contract)
    with tenant_user(owner):
        grant = db.get(contract.grant_model, grant_id, populate_existing=True)
        if (
            grant is None
            or grant.owner_user_id != owner
            or not hmac.compare_digest(
                grant.token_digest, hashlib.sha256(token.encode()).hexdigest()
            )
        ):
            raise denied()
        _, item = _scope(db, grant.round_id, grant.binding_id)
        binding = db.get(AgentConversationBinding, grant.binding_id)
        frozen = db.scalar(
            select(AgentConversationCapability).where(
                AgentConversationCapability.binding_id == grant.binding_id,
                AgentConversationCapability.capability_key == contract.server_name,
            )
        )
        if (
            binding is None
            or binding.work_directory_version_id != grant.work_directory_version_id
            or binding.runtime_session_id != grant.runtime_session_id
            or binding.openhands_conversation_id != grant.native_conversation_id
            or frozen is None
            or frozen.capability_version_id != grant.capability_version_id
            or frozen.digest != grant.capability_digest
        ):
            raise denied()
        return grant, item


def _validate_published(
    published: PublishedCapability, *, contract: ToolContract, expected_url: str | None
) -> PublishedCapability:
    config = published.version.normalized_config_json
    url = config.get("url", "")
    if not isinstance(url, str):
        raise unavailable()
    parsed = urlsplit(url)
    if (
        published.package.capability_type != "MCP"
        or published.package.capability_key != contract.server_name
        or parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not parsed.path.endswith(contract.path)
        or (expected_url is not None and url != expected_url)
        or config.get("transport") != "streamable-http"
        or config.get("headers") != {"Authorization": contract.auth_header}
        or set(config) - {"url", "transport", "headers"}
        or published.version.digest
        != capability_version_digest(
            "MCP", contract.server_name, published.blob.content_hash, config
        )
    ):
        raise unavailable()
    content = get_artifact_store().read(published.blob.storage_key)
    if hashlib.sha256(content).hexdigest() != published.blob.content_hash:
        raise unavailable()
    return published


def _published(
    db: Session, version_id: str | None = None, *, contract: ToolContract = CONTEXT
) -> PublishedCapability:
    """Resolve a frozen version, or install the current one from the platform base URL."""

    try:
        if version_id:
            return _validate_published(
                resolve_version(db, version_id), contract=contract, expected_url=None
            )
        base_url = get_settings().platform_mcp_base_url
        if not base_url:
            raise unavailable()
        url = validated_url(base_url, contract.path)
        installed = ensure_platform_mcp(
            db,
            PlatformMcp(
                contract.server_name, contract.path, contract.auth_header, contract.display_name
            ),
            url,
        )
        return _validate_published(installed, contract=contract, expected_url=url)
    except (DomainError, OSError, ValueError, TypeError):
        raise unavailable() from None


def configured_version_id(db: Session, contract: ToolContract) -> str:
    """Return the system-configured, validated version for one built-in server."""
    return _published(db, contract=contract).version.id


def frozen_endpoint(db: Session, version_id: str, *, contract: ToolContract) -> str:
    """Return only the URL from a validated immutable native capability."""
    return str(_published(db, version_id, contract=contract).version.normalized_config_json["url"])


def prepare_creation(
    db: Session,
    round_id: str,
    binding: AgentConversationBinding,
    *,
    contract: ToolContract = CONTEXT,
) -> dict[str, str]:
    """Commit a frozen reference and scoped grant before native MCP initialization.

    Called only by Case bootstrap. Generic sessions never receive Case authority.
    Retry keeps the same credential and version, even if defaults have changed.
    """
    entry, _ = _scope(db, round_id, binding.id)
    grant = db.scalar(select(contract.grant_model).where(contract.grant_model.round_id == entry.id))
    published = _published(db, grant.capability_version_id if grant else None, contract=contract)
    reference = db.scalar(
        select(AgentConversationCapability).where(
            AgentConversationCapability.binding_id == binding.id,
            AgentConversationCapability.capability_key == contract.server_name,
        )
    )
    if reference is not None and (
        reference.capability_version_id != published.version.id
        or reference.digest != published.version.digest
    ):
        raise unavailable()
    if grant is None:
        grant_id = str(uuid4())
        token = f"{contract.prefix}.{entry.owner_user_id}.{grant_id}.{secrets.token_urlsafe(32)}"
        grant = contract.grant_model(
            id=grant_id,
            owner_user_id=entry.owner_user_id,
            round_id=entry.id,
            binding_id=binding.id,
            work_directory_version_id=binding.work_directory_version_id,
            runtime_session_id=binding.runtime_session_id,
            native_conversation_id=binding.openhands_conversation_id,
            token_digest=hashlib.sha256(token.encode()).hexdigest(),
            encrypted_token=encrypt_secret(token),
            capability_version_id=published.version.id,
            capability_digest=published.version.digest,
            runtime_manifest_json={
                "schema_version": 1,
                "capabilities": [
                    {
                        "type": "MCP",
                        "key": contract.server_name,
                        "version_id": published.version.id,
                        "digest": published.version.digest,
                        "blob_id": published.blob.id,
                        "content_hash": published.blob.content_hash,
                    }
                ],
            },
        )
        db.add(grant)
    if reference is None:
        position = db.scalar(
            select(func.max(AgentConversationCapability.position)).where(
                AgentConversationCapability.binding_id == binding.id
            )
        )
        db.add(
            AgentConversationCapability(
                binding_id=binding.id,
                capability_type="MCP",
                capability_key=contract.server_name,
                capability_version_id=published.version.id,
                digest=published.version.digest,
                position=(position if position is not None else -1) + 1,
                **published_snapshot_fields(binding.id, published),
            )
        )
    db.flush()
    token = decrypt_secret(grant.encrypted_token)
    authenticate(db, token, contract=contract)
    db.commit()
    return {contract.secret_name: token}


def assert_native_registration(
    db: Session, binding_id: str, handle: RuntimeHandle, *, contract: ToolContract = CONTEXT
) -> None:
    """Recovery may adopt a native conversation only with its frozen Case MCP."""
    grant = db.scalar(
        select(contract.grant_model).where(contract.grant_model.binding_id == binding_id)
    )
    if grant is None:
        raise unavailable()
    published = _published(db, grant.capability_version_id, contract=contract)
    if not get_runtime().conversation_mcp_configured(
        handle, contract.server_name, published.version.normalized_config_json["url"]
    ):
        # Preserve the existing native identity for reconciliation. Deleting it
        # as a definitively failed reservation would discard unknown history.
        raise DomainError(
            "CASE_TOOL_REGISTRATION_MISMATCH",
            "原生场景工具配置需要核对，请保留原轮次重试",
            409,
            {"outcome_unknown": True},
        )


def prepare_coordinator_tools(
    db: Session, round_id: str, binding: AgentConversationBinding
) -> dict[str, str]:
    # Each credential is bound to one immutable tool contract. Neither endpoint
    # accepts the other's credential, even for the same coordinator.
    return {
        **prepare_creation(db, round_id, binding),
        **prepare_creation(db, round_id, binding, contract=FLOWS),
        **prepare_creation(db, round_id, binding, contract=MATERIALS),
    }


def assert_coordinator_tools(db: Session, binding_id: str, handle: RuntimeHandle) -> None:
    assert_native_registration(db, binding_id, handle)
    assert_native_registration(db, binding_id, handle, contract=FLOWS)
    assert_native_registration(db, binding_id, handle, contract=MATERIALS)


def coordinator_tool_endpoints(db: Session, binding_id: str) -> tuple[tuple[str, str], ...]:
    """Prepare frozen registration checks without doing native network I/O."""
    endpoints: list[tuple[str, str]] = []
    for contract in (CONTEXT, FLOWS, MATERIALS):
        grant = db.scalar(
            select(contract.grant_model).where(
                contract.grant_model.binding_id == binding_id,
            )
        )
        if grant is None:
            raise unavailable()
        authenticate(db, decrypt_secret(grant.encrypted_token), contract=contract)
        endpoints.append(
            (
                contract.server_name,
                frozen_endpoint(
                    db,
                    grant.capability_version_id,
                    contract=contract,
                ),
            )
        )
    return tuple(endpoints)


def ensure_installed(db: Session) -> list[str]:
    """Install the current version of every Case MCP from the platform base URL.

    Idempotent and safe on every start: an unchanged URL resolves to the same
    immutable version, a changed one publishes the next. Returns the installed
    version ids. Without a base URL nothing is installed and Case coordination
    stays unavailable, which is reported when a coordinator is started.
    """

    if not get_settings().platform_mcp_base_url:
        return []
    return [_published(db, contract=item).version.id for item in (CONTEXT, FLOWS, MATERIALS)]

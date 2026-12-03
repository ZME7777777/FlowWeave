from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from cryptography.fernet import Fernet
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from flowweave.modules.model_providers.domain.protocols import (
    ANTHROPIC_VERSION,
    ModelProtocol,
    openai_base_url,
    resolve_model_protocol,
)
from flowweave.modules.model_providers.domain.usage_query import ProviderUsageQuery
from flowweave.modules.model_providers.infrastructure.codex_oauth import (
    CODEX_BASE_URL,
    CodexModelProfile,
    DeviceAuthorization,
    OAuthTokens,
    refresh_access_token,
)
from flowweave.runtime.model_catalog import declared_context_window
from flowweave.shared.application.transactions import finish
from flowweave.shared.errors import DomainError, conflict, not_found
from flowweave.shared.models import (
    AgentConversationBinding,
    FlowRun,
    ModelProvider,
    ProviderModel,
)
from flowweave.shared.schemas import (
    ModelProviderDiscoveryWrite,
    ModelProviderUsagePreviewWrite,
    ModelProviderWrite,
    ProviderModelWrite,
)
from flowweave.shared.settings import get_settings

_DEVELOPMENT_CREDENTIALS_KEY = b"I84eBL_TIqLl5IVk_DTjGPtUDyVz3pl6pVCHyT8woaE="
ProviderProtocol = Literal["CHAT_COMPLETIONS", "RESPONSES"]


def _automatic_run_provider_models(run: FlowRun, provider_id: str) -> set[str]:
    models: set[str] = set()
    raw_nodes_value: object = (run.automation_plan_json or {}).get("node_plans") or {}
    if not isinstance(raw_nodes_value, dict):
        return models
    raw_nodes = cast(dict[object, object], raw_nodes_value)
    for raw_plan_value in raw_nodes.values():
        if not isinstance(raw_plan_value, dict):
            continue
        raw_plan = cast(dict[str, object], raw_plan_value)
        presets: list[object] = [raw_plan.get("agent_preset")]
        gates_value = raw_plan.get("gates")
        if isinstance(gates_value, list):
            for gate_value in cast(list[object], gates_value):
                if isinstance(gate_value, dict):
                    gate = cast(dict[str, object], gate_value)
                    presets.append(gate.get("agent_preset"))
        for preset_value in presets:
            if not isinstance(preset_value, dict):
                continue
            preset = cast(dict[str, object], preset_value)
            if preset.get("model_provider_id") == provider_id:
                model_name = preset.get("model_name")
                if isinstance(model_name, str) and model_name:
                    models.add(model_name)
            fallback_models = preset.get("fallback_models")
            if not isinstance(fallback_models, list):
                continue
            for fallback_value in fallback_models:
                if not isinstance(fallback_value, dict):
                    continue
                fallback = cast(dict[str, object], fallback_value)
                if fallback.get("model_provider_id") != provider_id:
                    continue
                model_name = fallback.get("model_name")
                if isinstance(model_name, str) and model_name:
                    models.add(model_name)
    return models


def _provider_references(db: Session, provider_id: str) -> list[dict[str, str]]:
    references: list[dict[str, str]] = []
    references.extend(
        {"id": binding.id, "name": binding.display_title or binding.id}
        for binding in db.scalars(
            select(AgentConversationBinding)
            .where(AgentConversationBinding.model_provider_id == provider_id)
            .order_by(AgentConversationBinding.created_at, AgentConversationBinding.id)
        )
    )
    references.extend(
        {"id": binding.id, "name": binding.display_title or binding.id}
        for binding in db.scalars(
            select(AgentConversationBinding)
            .where(AgentConversationBinding.model_provider_id != provider_id)
            .order_by(AgentConversationBinding.created_at, AgentConversationBinding.id)
        )
        if any(
            isinstance(item, dict) and item.get("model_provider_id") == provider_id
            for item in (binding.fallback_models_json or [])
        )
    )
    references.extend(
        {"id": run.id, "name": run.name}
        for run in db.scalars(
            select(FlowRun)
            .where(FlowRun.run_mode == "AUTOMATIC")
            .order_by(FlowRun.started_at, FlowRun.id)
        )
        if _automatic_run_provider_models(run, provider_id)
    )
    return references


def _fallback_provider_references(db: Session, provider_ids: set[str]) -> list[dict[str, str]]:
    """Return bindings whose immutable fallback policy names a provider."""

    return [
        {"id": binding.id, "name": binding.display_title or binding.id}
        for binding in db.scalars(
            select(AgentConversationBinding).order_by(
                AgentConversationBinding.created_at, AgentConversationBinding.id
            )
        )
        if any(
            isinstance(item, dict) and item.get("model_provider_id") in provider_ids
            for item in (binding.fallback_models_json or [])
        )
    ]


def _fernet() -> Fernet:
    configured = get_settings().credentials_master_key.encode()
    return Fernet(configured or _DEVELOPMENT_CREDENTIALS_KEY)


def provider_api_key(item: ModelProvider) -> str:
    return _fernet().decrypt(item.encrypted_api_key).decode() if item.encrypted_api_key else ""


def provider_auth_headers(item: ModelProvider) -> dict[str, str]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if item.encrypted_api_key:
        headers["Authorization"] = f"Bearer {provider_api_key(item)}"
    return headers


def _dual_auth_headers(api_key: str) -> dict[str, str]:
    """Headers for provider-level probes that cannot know the model protocol.

    Model lists and budget endpoints are served by gateways that accept either
    the Bearer or the Anthropic ``x-api-key`` form; sending both lets one probe
    work for every protocol the provider multiplexes.
    """

    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = ANTHROPIC_VERSION
    return headers


def model_protocol(model: ProviderModel) -> ModelProtocol:
    return resolve_model_protocol(model.model_name, model.protocol)


def infer_protocols(model_names: list[str]) -> dict[str, ModelProtocol]:
    """Automatic protocol per model name, shown to the user before saving."""

    return {name: resolve_model_protocol(name, None) for name in model_names}


def provider_model_protocol(db: Session, provider_id: str, model_name: str) -> ModelProtocol:
    row = db.scalar(
        select(ProviderModel).where(
            ProviderModel.provider_id == provider_id, ProviderModel.model_name == model_name
        )
    )
    return resolve_model_protocol(model_name, row.protocol if row is not None else None)


def provider_dict(db: Session, item: ModelProvider) -> dict[str, Any]:
    models = db.scalars(
        select(ProviderModel)
        .where(ProviderModel.provider_id == item.id)
        .order_by(ProviderModel.model_name)
    ).all()
    return {
        "id": item.id,
        "name": item.name,
        "base_url": item.base_url,
        "auth_type": item.auth_type,
        "api_protocol": item.api_protocol,
        "protocols": sorted({model_protocol(x) for x in models if x.enabled}),
        "usage_query": item.usage_query_json,
        "has_api_key": item.encrypted_api_key is not None,
        "api_key_hint": item.api_key_hint,
        "connection_state": item.connection_state,
        "oauth_connected": item.encrypted_oauth_refresh_token is not None,
        "oauth_account_email": item.oauth_email,
        "oauth_device_pending": bool(
            item.encrypted_oauth_device_auth_id
            and item.oauth_device_expires_at
            and item.oauth_device_expires_at > datetime.now(UTC)
        ),
        "reference_node_count": len(_provider_references(db, item.id)),
        "available_for_nodes": item.connection_state == "CONNECTED"
        and provider_has_runtime_credentials(item)
        and any(model.enabled and model.is_default for model in models),
        "available_for_prompt_gates": item.connection_state == "CONNECTED"
        and provider_has_runtime_credentials(item)
        and any(
            model.enabled and model.is_default and model_protocol(model) != "ANTHROPIC"
            for model in models
        ),
        "is_primary": item.is_primary,
        "row_version": item.row_version,
        "models": [
            {
                "id": x.id,
                "model_name": x.model_name,
                "enabled": x.enabled,
                "is_default": x.is_default,
                "protocol": x.protocol,
                "effective_protocol": model_protocol(x),
                "default_reasoning_effort": x.default_reasoning_effort,
                "supported_reasoning_efforts": list(x.supported_reasoning_efforts or []),
                # The pinned Runtime catalog owns these exact model limits;
                # unknown custom names stay ``null`` rather than guessed.
                "context_window": declared_context_window(x.model_name),
            }
            for x in models
        ],
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


def provider_details(db: Session, provider_id: str) -> dict[str, Any]:
    """Read one provider with its current optimistic-lock version."""

    return provider_dict(db, get_provider(db, provider_id))


def list_providers(db: Session) -> list[dict[str, Any]]:
    return [
        provider_dict(db, x)
        for x in db.scalars(
            select(ModelProvider).order_by(ModelProvider.is_primary.desc(), ModelProvider.name)
        )
    ]


def set_primary_provider(db: Session, provider_id: str, primary: bool) -> dict[str, Any]:
    """Mark one provider as the user's default, or clear the mark.

    Only a connected provider that can actually start a conversation may be
    primary, so the default never points at something unusable.
    """

    item = get_provider(db, provider_id)
    if primary:
        provider = provider_dict(db, item)
        if not provider["available_for_nodes"]:
            raise conflict("only a connected provider with a default model can be primary")
        db.execute(
            update(ModelProvider)
            .where(ModelProvider.id != item.id, ModelProvider.is_primary.is_(True))
            .values(is_primary=False)
        )
    item.is_primary = primary
    finish(db)
    db.refresh(item)
    return provider_dict(db, item)


def get_provider(db: Session, provider_id: str) -> ModelProvider:
    item = db.get(ModelProvider, provider_id)
    if not item:
        raise not_found("model_provider", provider_id)
    return item


def provider_has_runtime_credentials(item: ModelProvider) -> bool:
    """Whether a provider can supply credentials when OpenHands starts."""

    if item.auth_type == "API_KEY":
        return item.encrypted_api_key is not None
    if item.auth_type == "CODEX_OAUTH":
        return (
            item.encrypted_oauth_access_token is not None
            and item.encrypted_oauth_refresh_token is not None
        )
    return False


def has_connected_default_model(db: Session, provider_id: str) -> bool:
    item = db.get(ModelProvider, provider_id)
    if (
        item is None
        or item.connection_state != "CONNECTED"
        or not provider_has_runtime_credentials(item)
    ):
        return False
    return (
        db.scalar(
            select(ProviderModel.id).where(
                ProviderModel.provider_id == provider_id,
                ProviderModel.enabled.is_(True),
                ProviderModel.is_default.is_(True),
            )
        )
        is not None
    )


def require_codex_oauth_provider(db: Session, provider_id: str) -> None:
    item = get_provider(db, provider_id)
    if item.auth_type != "CODEX_OAUTH":
        raise conflict("device authorization requires a Codex OAuth provider")


def _validate_frozen_flow_model_references(
    db: Session, provider_id: str, removed_names: set[str]
) -> None:
    """Block removing models still frozen into FlowRun records.

    FlowRun node sessions and automatic run plans are run records: their
    frozen model identity is audit evidence and cannot be repointed here, so
    removing such a model stays blocked with an explicit reason.  Ordinary
    Agent Workspace sessions are reconfigured instead of blocking.
    """

    referenced_names: set[str] = {
        name
        for name in db.scalars(
            select(AgentConversationBinding.model_name).where(
                AgentConversationBinding.model_provider_id == provider_id,
                AgentConversationBinding.host_kind == "FLOW_NODE",
                AgentConversationBinding.model_name.is_not(None),
            )
        )
        if name is not None
    }
    for fallback_models in db.scalars(
        select(AgentConversationBinding.fallback_models_json).where(
            AgentConversationBinding.host_kind == "FLOW_NODE"
        )
    ):
        if not isinstance(fallback_models, list):
            continue
        for fallback_value in fallback_models:
            if not isinstance(fallback_value, dict):
                continue
            fallback = cast(dict[str, object], fallback_value)
            if fallback.get("model_provider_id") != provider_id:
                continue
            model_name = fallback.get("model_name")
            if isinstance(model_name, str) and model_name:
                referenced_names.add(model_name)
    for run in db.scalars(select(FlowRun).where(FlowRun.run_mode == "AUTOMATIC")):
        referenced_names.update(_automatic_run_provider_models(run, provider_id))
    unavailable = sorted(referenced_names & removed_names)
    if unavailable:
        raise DomainError(
            "MODEL_PROVIDER_MODEL_IN_USE",
            "以下模型仍被 FlowRun 节点会话或自动运行引用，请先在对应运行记录中调整模型配置，"
            f"再停用或移除：{', '.join(unavailable)}",
            409,
            {"models": unavailable},
        )


def _removed_enabled_model_names(
    db: Session, provider_id: str, models: list[ProviderModelWrite]
) -> set[str]:
    enabled_names = {model.model_name for model in models if model.enabled}
    previous_enabled = {
        name
        for name in db.scalars(
            select(ProviderModel.model_name).where(
                ProviderModel.provider_id == provider_id,
                ProviderModel.enabled.is_(True),
            )
        )
        if name is not None
    }
    return previous_enabled - enabled_names


def _reconfigure_workspace_sessions_for_removed_models(
    db: Session, provider_id: str, removed_names: set[str]
) -> int:
    """Repoint Agent Workspace sessions whose frozen model was removed.

    Sessions must not block provider model hygiene: a removed or disabled
    model would otherwise make every send fail with MODEL_UNAVAILABLE.  Each
    affected session falls back to the primary provider's default model, or
    to an unconfigured state when no connected provider offers one, mirroring
    the provider-deletion contract.  FlowRun node sessions keep their frozen
    identity and are guarded separately.
    """

    replacement = _deterministic_replacement_model(db, excluded_provider_ids=set())
    reconfigured = 0
    bindings = db.scalars(
        select(AgentConversationBinding).where(
            AgentConversationBinding.host_kind == "AGENT_WORKSPACE",
            AgentConversationBinding.model_provider_id == provider_id,
            AgentConversationBinding.model_name.in_(sorted(removed_names)),
        )
    ).all()
    for binding in bindings:
        if replacement is None:
            binding.model_provider_id = None
            binding.model_name = None
        else:
            binding.model_provider_id, binding.model_name = replacement
        binding.reasoning_effort = None
        reconfigured += 1
    fallback_bindings = db.scalars(
        select(AgentConversationBinding).where(
            AgentConversationBinding.host_kind == "AGENT_WORKSPACE",
            AgentConversationBinding.fallback_models_json.is_not(None),
        )
    ).all()
    for binding in fallback_bindings:
        fallbacks = cast(list[dict[str, object]] | None, binding.fallback_models_json)
        if not fallbacks:
            continue
        kept: list[dict[str, object]] = [
            entry
            for entry in fallbacks
            if not (
                entry.get("model_provider_id") == provider_id
                and entry.get("model_name") in removed_names
            )
        ]
        if len(kept) != len(fallbacks):
            binding.fallback_models_json = cast(list[dict[str, str | None]], kept)
            reconfigured += 1
    return reconfigured


def delete_providers(db: Session, provider_ids: list[str]) -> dict[str, Any]:
    ids = list(dict.fromkeys(provider_ids))
    items = [get_provider(db, provider_id) for provider_id in ids]
    deleted_ids = [item.id for item in items]
    frozen_fallback_references = _fallback_provider_references(db, set(deleted_ids))
    if frozen_fallback_references:
        raise conflict(
            "providers frozen as Agent fallback models cannot be deleted",
            references=frozen_fallback_references,
        )
    session_reconfigured = (
        db.execute(
            update(AgentConversationBinding)
            .where(AgentConversationBinding.model_provider_id.in_(deleted_ids))
            .values(model_provider_id=None, model_name=None, reasoning_effort=None)
        ).rowcount
        or 0
    )
    replacement = _deterministic_replacement_model(db, excluded_provider_ids=set(deleted_ids))
    automatic_reconfigured = 0
    automatic_needs_model_configuration = 0
    for run in db.scalars(select(FlowRun).where(FlowRun.run_mode == "AUTOMATIC")):
        changed, removed = _replace_automatic_run_provider(
            run, deleted_provider_ids=set(deleted_ids), replacement=replacement
        )
        if changed:
            automatic_reconfigured += 1
        if removed:
            automatic_needs_model_configuration += 1

    db.execute(delete(ProviderModel).where(ProviderModel.provider_id.in_(deleted_ids)))
    db.execute(delete(ModelProvider).where(ModelProvider.id.in_(deleted_ids)))
    finish(db)
    return {
        "deleted_ids": deleted_ids,
        "blocked": [],
        "session_reconfigured": session_reconfigured,
        "automatic_reconfigured": automatic_reconfigured,
        "automatic_needs_model_configuration": automatic_needs_model_configuration,
    }


def _deterministic_replacement_model(
    db: Session, *, excluded_provider_ids: set[str]
) -> tuple[str, str] | None:
    providers = db.scalars(
        select(ModelProvider)
        .where(ModelProvider.connection_state == "CONNECTED")
        .order_by(ModelProvider.is_primary.desc(), ModelProvider.name, ModelProvider.id)
    ).all()
    for provider in providers:
        if provider.id in excluded_provider_ids:
            continue
        if not provider_has_runtime_credentials(provider):
            continue
        model = db.scalar(
            select(ProviderModel).where(
                ProviderModel.provider_id == provider.id,
                ProviderModel.enabled.is_(True),
                ProviderModel.is_default.is_(True),
            )
        )
        if model is not None:
            return provider.id, model.model_name
    return None


def _replace_automatic_run_provider(
    run: FlowRun, *, deleted_provider_ids: set[str], replacement: tuple[str, str] | None
) -> tuple[bool, bool]:
    plan = deepcopy(run.automation_plan_json or {})
    raw_nodes: object = plan.get("node_plans")
    if not isinstance(raw_nodes, dict):
        return False, False
    changed = False
    removed = False
    node_plans = cast(dict[str, object], raw_nodes)
    for raw_node_value in node_plans.values():
        if not isinstance(raw_node_value, dict):
            continue
        raw_node = cast(dict[str, object], raw_node_value)
        presets: list[dict[str, object]] = []
        preset = raw_node.get("agent_preset")
        if isinstance(preset, dict):
            presets.append(cast(dict[str, object], preset))
        gates: object = raw_node.get("gates")
        if isinstance(gates, list):
            for gate_value in cast(list[object], gates):
                if not isinstance(gate_value, dict):
                    continue
                gate = cast(dict[str, object], gate_value)
                gate_preset = gate.get("agent_preset")
                if isinstance(gate_preset, dict):
                    presets.append(cast(dict[str, object], gate_preset))
        for selected in presets:
            if selected.get("model_provider_id") not in deleted_provider_ids:
                continue
            changed = True
            if replacement is None:
                selected["model_provider_id"] = None
                selected["model_name"] = None
                selected["reasoning_effort"] = None
                removed = True
            else:
                selected["model_provider_id"], selected["model_name"] = replacement
                selected["reasoning_effort"] = None
    if changed:
        run.automation_plan_json = plan
    return changed, removed


def save_provider(
    db: Session, payload: ModelProviderWrite, provider_id: str | None = None
) -> dict[str, Any]:
    removed_names: set[str] = set()
    if provider_id:
        item = get_provider(db, provider_id)
        if payload.row_version != item.row_version:
            raise conflict(
                "model provider was modified", expected=payload.row_version, actual=item.row_version
            )
        removed_names = _removed_enabled_model_names(db, item.id, payload.models)
        if removed_names:
            _validate_frozen_flow_model_references(db, item.id, removed_names)
        item.row_version += 1
    else:
        base_url = (
            CODEX_BASE_URL
            if payload.auth_type == "CODEX_OAUTH"
            else payload.base_url.strip().rstrip("/")
        )
        item = ModelProvider(
            name=payload.name.strip(),
            base_url=base_url,
            auth_type=payload.auth_type,
        )
        db.add(item)
        db.flush()
    item.name = payload.name.strip()
    previous_auth_type = item.auth_type
    item.auth_type = payload.auth_type
    # Deprecated display field; runtime resolution uses each model's protocol.
    item.api_protocol = (
        "RESPONSES"
        if payload.auth_type == "CODEX_OAUTH"
        else payload.api_protocol or item.api_protocol or "CHAT_COMPLETIONS"
    )
    item.base_url = (
        CODEX_BASE_URL
        if payload.auth_type == "CODEX_OAUTH"
        else payload.base_url.strip().rstrip("/")
    )
    if payload.auth_type == "CODEX_OAUTH":
        item.usage_query_json = None
    elif "usage_query" in payload.model_fields_set:
        query = payload.usage_query
        api_key = payload.api_key or (
            _fernet().decrypt(item.encrypted_api_key).decode() if item.encrypted_api_key else ""
        )
        validate_usage_query_secret(query, api_key)
        item.usage_query_json = query.model_dump() if query else None
    item.connection_state = (
        "CONNECTED"
        if payload.auth_type == "CODEX_OAUTH" and item.encrypted_oauth_refresh_token
        else "UNTESTED"
    )
    if payload.auth_type == "API_KEY" and payload.api_key:
        item.encrypted_api_key = _fernet().encrypt(payload.api_key.encode())
        item.api_key_hint = f"••••{payload.api_key[-4:]}"
    if previous_auth_type != payload.auth_type:
        if payload.auth_type == "API_KEY":
            _clear_oauth(item)
            if previous_auth_type == "API_KEY" and not payload.api_key:
                item.encrypted_api_key = None
                item.api_key_hint = None
        else:
            item.encrypted_api_key = None
            item.api_key_hint = None
    if payload.legacy_anthropic:
        item.connection_state = "CONNECTED" if item.encrypted_api_key else "UNTESTED"
    previous_models = {
        model.model_name: model
        for model in db.scalars(
            select(ProviderModel).where(ProviderModel.provider_id == item.id)
        ).all()
    }
    db.execute(delete(ProviderModel).where(ProviderModel.provider_id == item.id))
    for model in payload.models:
        previous = previous_models.get(model.model_name)
        db.add(
            ProviderModel(
                provider_id=item.id,
                **model.model_dump(),
                default_reasoning_effort=(
                    previous.default_reasoning_effort if previous is not None else None
                ),
                supported_reasoning_efforts=(
                    list(previous.supported_reasoning_efforts or []) if previous is not None else []
                ),
            )
        )
    session_reconfigured = (
        _reconfigure_workspace_sessions_for_removed_models(db, item.id, removed_names)
        if provider_id and removed_names
        else 0
    )
    finish(db)
    result = provider_dict(db, item)
    result["session_reconfigured"] = session_reconfigured
    return result


@dataclass(frozen=True, slots=True)
class PromptProviderSnapshot:
    base_url: str
    headers: dict[str, str]
    model: str
    protocol: ProviderProtocol


def prompt_provider_snapshot(
    db: Session, provider_id: str, requested_model: str | None
) -> PromptProviderSnapshot:
    """Freeze prompt-gate connection data inside a short read transaction."""

    item = get_provider(db, provider_id)
    model = requested_model
    if not model:
        row = db.scalar(
            select(ProviderModel).where(
                ProviderModel.provider_id == provider_id,
                ProviderModel.enabled.is_(True),
                ProviderModel.is_default.is_(True),
            )
        )
        if row is None:
            row = db.scalar(
                select(ProviderModel).where(
                    ProviderModel.provider_id == provider_id,
                    ProviderModel.enabled.is_(True),
                )
            )
        if row is None:
            raise ValueError("提示词门禁的模型供应商没有启用模型")
        model = row.model_name
    if item.auth_type == "CODEX_OAUTH":
        credentials = codex_runtime_credentials(db, provider_id)
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {credentials.access_token}",
            "originator": "codex_cli_rs",
            "OpenAI-Beta": "responses=experimental",
            "User-Agent": "FlowWeave/prompt-gate",
        }
        if credentials.account_id:
            headers["chatgpt-account-id"] = credentials.account_id
        return PromptProviderSnapshot(CODEX_BASE_URL, headers, model, "RESPONSES")
    if item.auth_type != "API_KEY":
        raise ValueError("提示词门禁的模型供应商凭据不可用")
    protocol = provider_model_protocol(db, provider_id, model)
    if protocol == "ANTHROPIC":
        raise ValueError("提示词门禁暂不支持 Anthropic Messages 模型")
    return PromptProviderSnapshot(
        base_url=openai_base_url(item.base_url),
        headers=provider_auth_headers(item),
        model=model,
        protocol=protocol,
    )


@dataclass(frozen=True, slots=True)
class ProviderConnectionSnapshot:
    provider_id: str
    base_url: str
    headers: dict[str, str]
    usage_query: ProviderUsageQuery | None = None


def provider_connection_snapshot(db: Session, provider_id: str) -> ProviderConnectionSnapshot:
    """Read and decrypt provider connection data inside a short transaction."""

    item = get_provider(db, provider_id)
    if item.auth_type != "API_KEY":
        raise ValueError("Only API-key providers expose a model-list endpoint")
    return ProviderConnectionSnapshot(
        provider_id=item.id,
        base_url=openai_base_url(item.base_url),
        headers=_dual_auth_headers(provider_api_key(item)),
        usage_query=ProviderUsageQuery.model_validate(item.usage_query_json)
        if item.usage_query_json
        else None,
    )


@dataclass(frozen=True, slots=True)
class TitleProviderSnapshot:
    """Credentials for one isolated, non-OpenHands title request."""

    base_url: str
    headers: dict[str, str]
    model: str
    protocol: ProviderProtocol


def title_provider_snapshot(
    db: Session, provider_id: str, model_name: str
) -> TitleProviderSnapshot:
    """Resolve a title-only request without exposing stored credentials in a task.

    API-key providers use their configured OpenAI-compatible protocol. Codex
    OAuth always uses native Responses.
    Neither route reaches the OpenHands Agent Server or a Conversation.
    """

    item = get_provider(db, provider_id)
    model = model_name.strip()
    if not model:
        raise ValueError("title provider model is required")
    if item.auth_type == "CODEX_OAUTH":
        credentials = codex_runtime_credentials(db, provider_id)
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {credentials.access_token}",
            "originator": "codex_cli_rs",
            "OpenAI-Beta": "responses=experimental",
            "User-Agent": "FlowWeave/title-metadata",
        }
        if credentials.account_id:
            headers["chatgpt-account-id"] = credentials.account_id
        return TitleProviderSnapshot(CODEX_BASE_URL, headers, model, "RESPONSES")
    if item.auth_type != "API_KEY" or not item.encrypted_api_key:
        raise ValueError("title provider credentials are unavailable")
    protocol = provider_model_protocol(db, provider_id, model)
    if protocol == "ANTHROPIC":
        raise ValueError("title generation does not support Anthropic Messages models")
    return TitleProviderSnapshot(
        openai_base_url(item.base_url),
        provider_auth_headers(item),
        model,
        protocol,
    )


def preview_provider_connection_snapshot(
    db: Session, payload: ModelProviderDiscoveryWrite
) -> ProviderConnectionSnapshot:
    """Build a non-persistent connection snapshot for model discovery."""

    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    api_key = payload.api_key.get_secret_value() if payload.api_key is not None else ""
    if api_key:
        headers = _dual_auth_headers(api_key)
    elif payload.provider_id:
        item = get_provider(db, payload.provider_id)
        if item.auth_type != "API_KEY":
            raise conflict("model discovery preview requires an API-key provider")
        headers = _dual_auth_headers(provider_api_key(item))
    return ProviderConnectionSnapshot(
        provider_id=payload.provider_id or "preview",
        base_url=openai_base_url(payload.base_url),
        headers=headers,
    )


def validate_usage_query_secret(query: ProviderUsageQuery | None, api_key: str) -> None:
    if query and api_key and api_key in query.model_dump_json():
        raise DomainError(
            "MODEL_PROVIDER_USAGE_QUERY_INVALID", "查询配置中的密钥须使用 {key} 占位符", 422
        )


def preview_provider_usage_snapshot(
    db: Session, payload: ModelProviderUsagePreviewWrite
) -> ProviderConnectionSnapshot:
    # Always authorize a referenced provider, even when a new key is supplied.
    if payload.provider_id:
        get_provider(db, payload.provider_id)
    snapshot = preview_provider_connection_snapshot(db, payload)
    api_key = snapshot.headers.get("Authorization", "").removeprefix("Bearer ")
    if not api_key:
        raise DomainError("MODEL_PROVIDER_USAGE_QUERY_INVALID", "请先配置 API Key", 422)
    validate_usage_query_secret(payload.usage_query, api_key)
    return replace(snapshot, usage_query=payload.usage_query)


def provider_usage_snapshot(db: Session, provider_id: str) -> ProviderConnectionSnapshot:
    return provider_connection_snapshot(db, provider_id)


def mark_provider_connection_state(db: Session, provider_id: str, state: str) -> None:
    """Persist a probe result in a separate short write transaction."""

    item = get_provider(db, provider_id)
    item.connection_state = state
    finish(db)


def _clear_device_authorization(item: ModelProvider) -> None:
    item.encrypted_oauth_device_auth_id = None
    item.oauth_user_code = None
    item.oauth_device_expires_at = None
    item.oauth_poll_interval = None


def _clear_oauth(item: ModelProvider) -> None:
    item.encrypted_oauth_access_token = None
    item.encrypted_oauth_refresh_token = None
    item.oauth_access_expires_at = None
    item.oauth_account_id = None
    item.oauth_email = None
    _clear_device_authorization(item)


def save_device_authorization(
    db: Session, provider_id: str, authorization: DeviceAuthorization
) -> dict[str, Any]:
    item = get_provider(db, provider_id)
    if item.auth_type != "CODEX_OAUTH":
        raise conflict("device authorization requires a Codex OAuth provider")
    item.encrypted_oauth_device_auth_id = _fernet().encrypt(authorization.device_auth_id.encode())
    item.oauth_user_code = authorization.user_code
    item.oauth_device_expires_at = authorization.expires_at
    item.oauth_poll_interval = authorization.interval
    item.connection_state = "AUTHORIZING"
    finish(db)
    return {
        "verification_url": "https://auth.openai.com/codex/device",
        "user_code": authorization.user_code,
        "expires_at": authorization.expires_at.isoformat(),
        "interval": authorization.interval,
    }


@dataclass(frozen=True, slots=True)
class DeviceAuthorizationSnapshot:
    device_auth_id: str
    user_code: str


def device_authorization_snapshot(db: Session, provider_id: str) -> DeviceAuthorizationSnapshot:
    item = get_provider(db, provider_id)
    if item.auth_type != "CODEX_OAUTH":
        raise conflict("device authorization requires a Codex OAuth provider")
    if (
        not item.encrypted_oauth_device_auth_id
        or not item.oauth_user_code
        or not item.oauth_device_expires_at
    ):
        raise conflict("Codex device authorization has not been started")
    if item.oauth_device_expires_at <= datetime.now(UTC):
        _clear_device_authorization(item)
        item.connection_state = "FAILED"
        finish(db)
        raise conflict("Codex device authorization expired; start again")
    return DeviceAuthorizationSnapshot(
        device_auth_id=_fernet().decrypt(item.encrypted_oauth_device_auth_id).decode(),
        user_code=item.oauth_user_code,
    )


def save_oauth_tokens(db: Session, provider_id: str, tokens: OAuthTokens) -> dict[str, Any]:
    item = get_provider(db, provider_id)
    if item.auth_type != "CODEX_OAUTH":
        raise conflict("OAuth credentials require a Codex OAuth provider")
    item.encrypted_oauth_access_token = _fernet().encrypt(tokens.access_token.encode())
    item.encrypted_oauth_refresh_token = _fernet().encrypt(tokens.refresh_token.encode())
    item.oauth_access_expires_at = tokens.expires_at
    item.oauth_account_id = tokens.account_id or item.oauth_account_id
    item.oauth_email = tokens.email or item.oauth_email
    item.connection_state = "CONNECTED"
    item.row_version += 1
    _clear_device_authorization(item)
    finish(db)
    return provider_dict(db, item)


def sync_codex_models(
    db: Session, provider_id: str, profiles: list[CodexModelProfile]
) -> dict[str, Any]:
    """Persist an authenticated Codex catalog while preserving user choices."""

    item = get_provider(db, provider_id)
    if item.auth_type != "CODEX_OAUTH":
        raise conflict("model synchronization requires a Codex OAuth provider")

    profile_by_name = {profile.model_name: profile for profile in profiles}
    discovered = list(profile_by_name)
    existing = {
        model.model_name: model
        for model in db.scalars(
            select(ProviderModel).where(ProviderModel.provider_id == provider_id)
        ).all()
    }
    referenced: set[str] = {
        name
        for name in db.scalars(
            select(AgentConversationBinding.model_name).where(
                AgentConversationBinding.model_provider_id == provider_id,
                AgentConversationBinding.model_name.is_not(None),
            )
        )
        if name is not None
    }
    retained = [name for name in existing if name in referenced and name not in discovered]
    synchronized_names = [*discovered, *retained]

    models: list[ProviderModelWrite] = []
    for name in synchronized_names:
        previous = existing.get(name)
        models.append(
            ProviderModelWrite(
                model_name=name,
                enabled=previous.enabled if previous is not None else True,
                is_default=previous.is_default if previous is not None else False,
            )
        )

    defaults = [model for model in models if model.enabled and model.is_default]
    if len(defaults) > 1:
        for model in defaults[1:]:
            model.is_default = False
    elif not defaults and models:
        first_enabled = next((model for model in models if model.enabled), None)
        if first_enabled is None:
            models[0].enabled = True
            first_enabled = models[0]
        first_enabled.is_default = True

    db.execute(delete(ProviderModel).where(ProviderModel.provider_id == provider_id))
    for model in models:
        profile = profile_by_name.get(model.model_name)
        previous = existing.get(model.model_name)
        db.add(
            ProviderModel(
                provider_id=provider_id,
                **model.model_dump(),
                default_reasoning_effort=(
                    profile.default_reasoning_effort
                    if profile is not None
                    else previous.default_reasoning_effort
                    if previous is not None
                    else None
                ),
                supported_reasoning_efforts=(
                    list(profile.supported_reasoning_efforts)
                    if profile is not None
                    else list(previous.supported_reasoning_efforts or [])
                    if previous is not None
                    else []
                ),
            )
        )
    item.connection_state = "CONNECTED"
    item.row_version += 1
    finish(db)
    return provider_dict(db, item)


def oauth_status(db: Session, provider_id: str) -> dict[str, Any]:
    item = get_provider(db, provider_id)
    if item.auth_type != "CODEX_OAUTH":
        raise conflict("OAuth status requires a Codex OAuth provider")
    return {
        "state": item.connection_state,
        "connected": item.encrypted_oauth_refresh_token is not None,
        "account_email": item.oauth_email,
    }


def disconnect_oauth(db: Session, provider_id: str) -> dict[str, Any]:
    item = get_provider(db, provider_id)
    if item.auth_type != "CODEX_OAUTH":
        raise conflict("OAuth disconnect requires a Codex OAuth provider")
    _clear_oauth(item)
    item.connection_state = "UNTESTED"
    item.row_version += 1
    finish(db)
    return provider_dict(db, item)


@dataclass(frozen=True, slots=True)
class CodexRuntimeCredentials:
    access_token: str
    account_id: str | None


def codex_runtime_credentials(db: Session, provider_id: str) -> CodexRuntimeCredentials:
    item = db.get(ModelProvider, provider_id)
    if item is None:
        raise not_found("model_provider", provider_id)
    if item.auth_type != "CODEX_OAUTH":
        raise conflict("provider is not configured for Codex OAuth")
    if not item.encrypted_oauth_access_token or not item.encrypted_oauth_refresh_token:
        raise conflict("Codex OAuth login is required before running this node")
    expires_at = item.oauth_access_expires_at
    if expires_at is not None and expires_at > datetime.now(UTC) + timedelta(minutes=5):
        return CodexRuntimeCredentials(
            access_token=_fernet().decrypt(item.encrypted_oauth_access_token).decode(),
            account_id=item.oauth_account_id,
        )

    # Never hold a database transaction while waiting for OpenAI. The encrypted
    # refresh token is used as an optimistic fence so concurrent workers cannot
    # overwrite a newer rotated credential. Runtime request construction only
    # reaches this path from worker-owned, read-only preparation transactions.
    encrypted_refresh = item.encrypted_oauth_refresh_token
    refresh_token = _fernet().decrypt(encrypted_refresh).decode()
    previous_account_id = item.oauth_account_id
    previous_email = item.oauth_email
    db.rollback()
    tokens = refresh_access_token(refresh_token)
    encrypted_access = _fernet().encrypt(tokens.access_token.encode())
    next_encrypted_refresh = _fernet().encrypt(tokens.refresh_token.encode())
    updated_id = db.scalar(
        update(ModelProvider)
        .where(
            ModelProvider.id == provider_id,
            ModelProvider.auth_type == "CODEX_OAUTH",
            ModelProvider.encrypted_oauth_refresh_token == encrypted_refresh,
        )
        .values(
            encrypted_oauth_access_token=encrypted_access,
            encrypted_oauth_refresh_token=next_encrypted_refresh,
            oauth_access_expires_at=tokens.expires_at,
            oauth_account_id=tokens.account_id or previous_account_id,
            oauth_email=tokens.email or previous_email,
            connection_state="CONNECTED",
            row_version=ModelProvider.row_version + 1,
        )
        .returning(ModelProvider.id)
        .execution_options(synchronize_session=False)
    )
    if updated_id is not None:
        db.commit()
        return CodexRuntimeCredentials(
            access_token=tokens.access_token,
            account_id=tokens.account_id or previous_account_id,
        )

    db.rollback()
    current = get_provider(db, provider_id)
    if not current.encrypted_oauth_access_token:
        raise conflict("Codex OAuth credentials changed during refresh; retry the run")
    return CodexRuntimeCredentials(
        access_token=_fernet().decrypt(current.encrypted_oauth_access_token).decode(),
        account_id=current.oauth_account_id,
    )


def provider_model_label(db: Session, provider_id: str | None, model_name: str | None) -> str:
    """Return the display text "<model> · <provider>" used by model-change dividers."""

    provider = db.get(ModelProvider, provider_id) if provider_id else None
    name = provider.name if provider is not None else ""
    model = model_name or ""
    if model and name:
        return f"{model} · {name}"
    return model or name or "未知模型"

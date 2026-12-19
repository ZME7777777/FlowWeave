from __future__ import annotations

import ipaddress
import re
from typing import Any, Literal, cast
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from talos.modules.model_providers.domain.usage_query import ProviderUsageQuery
from talos.runtime.protocol_profiles import (
    DEFAULT_FLOW_RUN_PROTOCOL_PROFILE,
    FlowRunProtocolProfile,
)
from talos.shared.domain.runtime_capabilities import normalize_runtime_capabilities


def _empty_any_dict() -> dict[str, Any]:
    return {}


def _empty_str_dict() -> dict[str, str]:
    return {}


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class WorkspaceGitSwitchWrite(ApiModel):
    ref: str = Field(min_length=1, max_length=1024, pattern=r"^refs/(heads|remotes)/")
    expected_head: str = Field(pattern=r"^[0-9a-fA-F]{40,64}$")
    expected_ref: str = Field(default="", max_length=1024, pattern=r"^(refs/heads/.+)?$")


_EVENT_TRIGGER_SOURCES = {"OPENHANDS", "RUNTIME", "ORCHESTRATION"}
_EVENT_TRIGGER_FAILURE_CLASSES = {
    "TRANSIENT_NETWORK",
    "TRANSIENT_TIMEOUT",
    "TRANSIENT_UNAVAILABLE",
    "AUTHENTICATION",
    "QUOTA",
    "CONTENT_POLICY",
    "CONTEXT_LIMIT",
    "INVALID_REQUEST",
    "UNKNOWN",
}


def _empty_event_trigger_actions() -> list[EventTriggerActionWrite]:
    return []


class EventTriggerActionWrite(ApiModel):
    action_type: Literal[
        "WEBHOOK",
        "NOTIFY",
        "CREATE_TASK",
    ]
    config: dict[str, Any] = Field(default_factory=_empty_any_dict)
    description: str = Field(default="", max_length=2_000)

    @model_validator(mode="after")
    def validate_config(self) -> EventTriggerActionWrite:
        if len(str(self.config)) > 20_000:
            raise ValueError("event trigger action config is too large")
        forbidden = {"api_key", "apikey", "authorization", "password", "secret", "token"}

        def scan(value: object) -> None:
            if isinstance(value, dict):
                for key, nested in cast(dict[object, object], value).items():
                    if str(key).casefold() in forbidden:
                        raise ValueError("event trigger action config cannot contain secrets")
                    scan(nested)
            elif isinstance(value, list):
                for nested in cast(list[object], value):
                    scan(nested)

        scan(self.config)
        return self


class EventTriggerWrite(ApiModel):
    trigger_key: str = Field(pattern=r"^[a-z][a-z0-9._-]{0,119}$")
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    event_types: list[str] = Field(default_factory=list, max_length=20)
    sources: list[str] = Field(default_factory=list, max_length=3)
    failure_classes: list[str] = Field(default_factory=list, max_length=9)
    flow_run_ids: list[str] = Field(default_factory=list, max_length=100)
    node_run_ids: list[str] = Field(default_factory=list, max_length=100)
    actions: list[EventTriggerActionWrite] = Field(
        default_factory=_empty_event_trigger_actions, min_length=1, max_length=20
    )

    @model_validator(mode="after")
    def validate_filter_values(self) -> EventTriggerWrite:
        if len(self.event_types) != len(set(self.event_types)):
            raise ValueError("event trigger event_types must be unique")
        if any(not item or item != item.upper() for item in self.event_types):
            raise ValueError("event trigger event_types must use uppercase names")
        if len(self.sources) != len(set(self.sources)):
            raise ValueError("event trigger sources must be unique")
        if any(item not in _EVENT_TRIGGER_SOURCES for item in self.sources):
            raise ValueError("event trigger sources contain an unsupported value")
        if len(self.failure_classes) != len(set(self.failure_classes)):
            raise ValueError("event trigger failure_classes must be unique")
        if any(item not in _EVENT_TRIGGER_FAILURE_CLASSES for item in self.failure_classes):
            raise ValueError("event trigger failure_classes contain an unsupported value")
        if len(self.flow_run_ids) != len(set(self.flow_run_ids)):
            raise ValueError("event trigger flow_run_ids must be unique")
        if len(self.node_run_ids) != len(set(self.node_run_ids)):
            raise ValueError("event trigger node_run_ids must be unique")
        return self


def _http_url(value: str, label: str) -> str:
    parsed = urlparse(value.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError(f"{label} must be an HTTP(S) URL without credentials")
    return value.strip()


class DirectoryWrite(ApiModel):
    name: str = Field(min_length=1, max_length=160)
    parent_id: str | None = None
    position: int = Field(default=0, ge=0)


class IOFieldWrite(ApiModel):
    field_key: str = Field(default="", pattern=r"^(?:[A-Za-z][A-Za-z0-9_]{0,99})?$")
    display_name: str = Field(default="", max_length=160)
    data_type: Literal["URL", "FILE"] = "URL"
    description: str = ""
    # Kept only to accept older saved clients during rollout. It is ignored and
    # never persisted, projected, or passed to the Runtime.
    template_url: str = Field(default="", exclude=True)


class RuntimePortFieldWrite(IOFieldWrite):
    """A run-level port as clients echo it back.

    Saved runtime ports carry server-owned markers (``required``, ``runtime_port``).
    A client that re-submits the ports it read must not be rejected for them; the
    service always re-derives those markers.
    """

    model_config = ConfigDict(extra="ignore")


def _empty_io_fields() -> list[IOFieldWrite]:
    return []


class ExecutorWrite(ApiModel):
    startup_prompt: str = ""
    context_prompt: str = ""
    context_capability_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_context_capabilities(self) -> ExecutorWrite:
        if len(self.context_capability_ids) != len(set(self.context_capability_ids)):
            raise ValueError("Context capability versions must be unique")
        return self


class NodeAssetWrite(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    directory_id: str | None = None
    description: str = ""
    icon_kind: str = "LUCIDE"
    icon_value: str = "bot"
    row_version: int | None = None
    inputs: list[IOFieldWrite] = Field(default_factory=_empty_io_fields)
    outputs: list[IOFieldWrite] = Field(default_factory=_empty_io_fields)
    executor: ExecutorWrite = Field(default_factory=ExecutorWrite)


class TerminalEnvironmentWrite(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    row_version: int | None = None


class WebsiteCredentialWrite(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    target_host: str = Field(min_length=1, max_length=253)
    target_path: str = Field(default="/", min_length=1, max_length=2048)
    include_subdomains: bool = False
    auth_type: Literal["USERNAME_PASSWORD", "PASSWORD", "TOKEN", "BEARER_TOKEN"] = (
        "USERNAME_PASSWORD"
    )
    username: str | None = Field(default=None, max_length=320)
    secret: SecretStr | None = Field(default=None, max_length=4096)
    row_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def normalize_target_host(self) -> WebsiteCredentialWrite:
        value = self.target_host.strip().lower()
        if not value or "/" in value or "@" in value:
            raise ValueError("target_host must be a DNS name or IP address, optionally with a port")
        is_ip_address = False
        has_port = False
        if value.startswith("["):
            match = re.fullmatch(r"\[([0-9a-f:]+)\](?::([0-9]{1,5}))?", value)
            if match is None:
                raise ValueError("target_host must use brackets around an IPv6 address")
            try:
                address = ipaddress.ip_address(match.group(1))
            except ValueError as exc:
                raise ValueError("target_host must contain a valid IP address") from exc
            if address.version != 6:
                raise ValueError("target_host brackets are only valid for IPv6 addresses")
            is_ip_address = True
            port = match.group(2)
            if port is not None and not 1 <= int(port) <= 65535:
                raise ValueError("target_host port must be between 1 and 65535")
            has_port = port is not None
            self.target_host = f"[{address.compressed}]" + (f":{int(port)}" if port else "")
        else:
            host, separator, port = value.rpartition(":")
            if separator:
                if not host or ":" in host or not port.isdigit():
                    raise ValueError(
                        "target_host must use a DNS name or IPv4 address with an optional port"
                    )
            else:
                host, port = value, None
            host = host.rstrip(".")
            try:
                normalized_host = str(ipaddress.ip_address(host))
                is_ip_address = True
            except ValueError as exc:
                if not all(
                    part and len(part) <= 63 and part.replace("-", "").isalnum()
                    for part in host.split(".")
                ):
                    raise ValueError(
                        "target_host must contain a valid DNS name or IP address"
                    ) from exc
                normalized_host = host
            if port is not None:
                port_number = int(port)
                if not 1 <= port_number <= 65535:
                    raise ValueError("target_host port must be between 1 and 65535")
                has_port = True
                normalized_host = f"{normalized_host}:{port_number}"
            self.target_host = normalized_host
        if self.include_subdomains and (is_ip_address or has_port):
            raise ValueError("include_subdomains requires a DNS name without a port")
        path = self.target_path.strip()
        if (
            not path.startswith("/")
            or path.startswith("//")
            or "?" in path
            or "#" in path
            or "\\" in path
        ):
            raise ValueError("target_path must be an absolute URL path without query or fragment")
        segments = path.split("/")
        if any(segment in {".", ".."} for segment in segments):
            raise ValueError("target_path must not contain dot segments")
        self.target_path = "/" if path == "/" else path.rstrip("/")
        # Keep rolling clients compatible while ensuring every new persisted
        # credential uses the protocol-neutral Token type.
        if self.auth_type == "BEARER_TOKEN":
            self.auth_type = "TOKEN"
        self.name = self.name.strip()
        if self.username is not None:
            self.username = self.username.strip() or None
        return self


class CredentialBulkDeleteWrite(ApiModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class EnvironmentPublishWrite(ApiModel):
    description: str = Field(default="", max_length=2000)
    # This is a compiled Runtime adapter choice, not an image tag or a source
    # revision. The selected value becomes immutable with the Environment Version.
    runtime_protocol_profile: FlowRunProtocolProfile = DEFAULT_FLOW_RUN_PROTOCOL_PROFILE
    # Browser is part of the product Runtime baseline. Clients can still send
    # an explicit empty list when they intentionally need a minimal image.
    runtime_capabilities: list[str] = Field(default_factory=lambda: ["browser"], max_length=3)

    @model_validator(mode="after")
    def validate_runtime_capabilities(self) -> EnvironmentPublishWrite:
        try:
            self.runtime_capabilities = list(
                normalize_runtime_capabilities(self.runtime_capabilities)
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return self


class EnvironmentSetupWrite(ApiModel):
    base_version_id: str | None = None


class NodeAssetBulkDeleteWrite(ApiModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class NodeDirectoryBulkDeleteWrite(ApiModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class CapabilityBulkDeleteWrite(ApiModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class CapabilitySkillRevisionWrite(ApiModel):
    content: str = Field(min_length=1, max_length=1_048_576)


class CapabilityPackageRevisionWrite(ApiModel):
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    files: dict[str, str] = Field(min_length=1, max_length=1000)


class AgentProfileRevisionWrite(ApiModel):
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    document: dict[str, Any]


class AgentProfileCopyWrite(ApiModel):
    capability_key: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$",
    )


class AgentProfileRetireWrite(ApiModel):
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class CapabilityCollectionWrite(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    category: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)
    capability_ids: list[str] = Field(min_length=1, max_length=100)
    row_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_collection(self) -> CapabilityCollectionWrite:
        self.name = self.name.strip()
        self.category = self.category.strip()
        self.description = self.description.strip()
        if not self.name:
            raise ValueError("name cannot be blank")
        if len(self.capability_ids) != len(set(self.capability_ids)):
            raise ValueError("Capability collection members must be unique")
        return self


class ProviderModelWrite(ApiModel):
    model_name: str = Field(min_length=1, max_length=240)
    enabled: bool = True
    is_default: bool = False
    # ``None`` = automatic: Talos derives the protocol from the model name.
    protocol: Literal["CHAT_COMPLETIONS", "RESPONSES", "ANTHROPIC"] | None = None


def _empty_provider_models() -> list[ProviderModelWrite]:
    return []


class ModelProviderBulkDeleteWrite(ApiModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class ModelProviderDiscoveryWrite(ApiModel):
    base_url: str = Field(min_length=1, max_length=2000)
    api_key: SecretStr | None = None
    provider_id: str | None = None

    @model_validator(mode="after")
    def validate_connection(self) -> ModelProviderDiscoveryWrite:
        self.base_url = self.base_url.strip().rstrip("/")
        if not self.base_url:
            raise ValueError("base_url cannot be blank")
        return self


class ModelProviderUsagePreviewWrite(ModelProviderDiscoveryWrite):
    auth_type: Literal["API_KEY", "ANTHROPIC_API_KEY"] = "API_KEY"
    usage_query: ProviderUsageQuery | None = None


class ModelVisionWrite(ApiModel):
    model_name: str = Field(min_length=1, max_length=240)
    supports_vision: bool | None = Field(strict=True)


class ModelCapabilityRead(ApiModel):
    model_name: str
    supports_vision: bool
    default_supports_vision: bool
    customized: bool


class ModelProviderWrite(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    # ``ANTHROPIC_API_KEY`` is a deprecated alias of ``API_KEY`` whose models
    # default to the Anthropic protocol.
    auth_type: Literal["API_KEY", "ANTHROPIC_API_KEY", "CODEX_OAUTH"] = "API_KEY"
    # Deprecated: the protocol is chosen per model.  Only used as the default
    # for models that carry no protocol of their own.
    api_protocol: Literal["CHAT_COMPLETIONS", "RESPONSES"] | None = None
    base_url: str = ""
    api_key: str | None = None
    usage_query: ProviderUsageQuery | None = None
    row_version: int | None = None
    models: list[ProviderModelWrite] = Field(default_factory=_empty_provider_models)
    # Set only by the deprecated ``ANTHROPIC_API_KEY`` alias, whose providers
    # were never probed because Anthropic exposes no OpenAI model list.
    legacy_anthropic: bool = Field(default=False, exclude=True)

    @model_validator(mode="after")
    def validate_models(self) -> ModelProviderWrite:
        self.base_url = self.base_url.strip()
        if self.auth_type == "ANTHROPIC_API_KEY":
            self.auth_type = "API_KEY"
            self.legacy_anthropic = True
            for model in self.models:
                model.protocol = model.protocol or "ANTHROPIC"
        elif self.api_protocol is not None and self.auth_type == "API_KEY":
            for model in self.models:
                model.protocol = model.protocol or self.api_protocol
        if self.auth_type == "CODEX_OAUTH":
            self.api_protocol = "RESPONSES"
            if self.usage_query is not None:
                raise ValueError("Codex OAuth 不支持自定义 API Key 余额查询")
        if self.auth_type == "API_KEY" and not self.base_url:
            raise ValueError("base_url is required for API-key providers")
        if self.auth_type == "API_KEY" and not self.models:
            raise ValueError("at least one model is required for this provider")
        names = [item.model_name for item in self.models]
        if len(names) != len(set(names)):
            raise ValueError("model names must be unique")
        if sum(item.is_default for item in self.models) > 1:
            raise ValueError("only one default model is allowed")
        if self.models and not any(item.is_default and item.enabled for item in self.models):
            self.models[0].enabled = True
            self.models[0].is_default = True
        return self


class ModelFallbackWrite(ApiModel):
    """One explicitly approved alternate model for a launch policy."""

    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)


class AgentPresetWrite(ApiModel):
    """One launch-scoped Agent configuration.

    The caller names published capability versions; the service resolves and
    freezes their identities when it reserves the native Conversation.
    """

    capability_version_ids: list[str] = Field(default_factory=list)
    model_provider_id: str | None = Field(default=None, min_length=1, max_length=36)
    model_name: str | None = Field(default=None, min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)
    fallback_models: list[ModelFallbackWrite] = Field(default_factory=list, max_length=3)
    node_context_enabled: bool = False
    # An optional launch-only replacement for the node's saved free-text
    # context. It is persisted only on this Attempt, never back to the Node.
    node_context_prompt: str | None = Field(default=None, max_length=200_000)

    @model_validator(mode="after")
    def validate_preset(self) -> AgentPresetWrite:
        if len(self.capability_version_ids) != len(set(self.capability_version_ids)):
            raise ValueError("Agent capability versions must be unique")
        if self.model_name and not self.model_provider_id:
            raise ValueError("model_provider_id is required when model_name is selected")
        identities = [
            (item.model_provider_id, item.model_name, item.reasoning_effort or "")
            for item in self.fallback_models
        ]
        if len(identities) != len(set(identities)):
            raise ValueError("fallback models must be unique")
        if (
            self.model_provider_id
            and self.model_name
            and any(
                item.model_provider_id == self.model_provider_id
                and item.model_name == self.model_name
                for item in self.fallback_models
            )
        ):
            raise ValueError("a fallback model must differ from the primary model")
        return self


class GateAgentPresetWrite(ApiModel):
    """The model-only configuration of an isolated gate Agent.

    Gate Agents deliberately do not inherit the primary launch's capabilities
    or node context.  They receive only the frozen gate payload in a separate
    native Conversation.
    """

    model_provider_id: str | None = Field(default=None, min_length=1, max_length=36)
    model_name: str | None = Field(default=None, min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)

    @model_validator(mode="after")
    def validate_preset(self) -> GateAgentPresetWrite:
        if self.model_name and not self.model_provider_id:
            raise ValueError("model_provider_id is required when model_name is selected")
        return self


class GateWrite(ApiModel):
    stage: Literal["START", "END"]
    position: int = Field(ge=0)
    # A gate is always evaluated by an isolated Agent configuration.  Python
    # is an optional instruction/tool payload for that Agent, not a separate
    # platform-owned gate mode.
    gate_type: Literal["PROMPT", "PYTHON"] = "PROMPT"
    enabled: bool = True
    # Evaluation time is a Runtime safety bound, not a user-configurable gate
    # decision. The Agent's JSON decision is the only product-level outcome.
    timeout_seconds: int = Field(default=300, ge=1, le=300)
    config: dict[str, Any] = Field(default_factory=_empty_any_dict)
    # Gates are always evaluated by their own isolated Agent conversation.
    # There is no default/workspace fallback for a gate.
    agent_preset: GateAgentPresetWrite

    @model_validator(mode="after")
    def validate_gate_config(self) -> GateWrite:
        prompt = self.config.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Gate prompt must be non-empty text")
        code = self.config.get("code")
        if code is not None:
            if not isinstance(code, str):
                raise ValueError("Python gate code must be text")
            if len(code.encode()) > 256 * 1024:
                raise ValueError("Python gate scripts cannot exceed 256 KiB")
            filename = self.config.get("script_filename")
            if filename is not None and (
                not isinstance(filename, str) or not filename.endswith(".py")
            ):
                raise ValueError("Python gate script_filename must end in .py")
        if "on_fail" in self.config:
            from talos.shared.domain.gate_failure_policy import validate_on_fail

            if self.stage != "END":
                raise ValueError("on_fail is only valid for END gates")
            problem = validate_on_fail(self.config["on_fail"])
            if problem:
                raise ValueError(problem)
        contract = self.config.get("business_result_contract")
        if contract is not None:
            if self.stage != "END" or not isinstance(contract, dict):
                raise ValueError("business_result_contract is only valid for END gates")
            if contract.get("schema_version") != 1:
                raise ValueError("business_result_contract schema_version must be 1")
            if str(contract.get("node_kind") or "").upper() not in {
                "COLLECTION",
                "INVESTIGATION",
                "REPAIR",
            }:
                raise ValueError("business_result_contract node_kind is invalid")
            for name in ("result_output_keys", "required_evidence_paths"):
                values = contract.get(name)
                if (
                    not isinstance(values, list)
                    or not values
                    or not all(isinstance(value, str) and value.strip() for value in values)
                ):
                    raise ValueError(f"business_result_contract {name} must be non-empty text")
            statuses = contract.get("allowed_statuses")
            if statuses is not None and (
                not isinstance(statuses, list)
                or not statuses
                or not all(isinstance(value, str) and value.strip() for value in statuses)
            ):
                raise ValueError("business_result_contract allowed_statuses must be non-empty text")
            normalized_statuses = {str(value).upper() for value in statuses or ["SUCCESS"]}
            if not normalized_statuses <= {"SUCCESS", "NO_FINDINGS"} or (
                "NO_FINDINGS" in normalized_statuses
                and str(contract.get("node_kind") or "").upper() != "COLLECTION"
            ):
                raise ValueError(
                    "business_result_contract only allows SUCCESS; COLLECTION may allow NO_FINDINGS"
                )
        return self


def _empty_gates() -> list[GateWrite]:
    return []


class FlowNodeWrite(ApiModel):
    instance_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,99}$")
    node_asset_id: str
    alias: str | None = None
    position_x: int = 0
    position_y: int = 0
    config_override: dict[str, Any] = Field(default_factory=_empty_any_dict)
    gates: list[GateWrite] = Field(default_factory=_empty_gates)


class PortMappingWrite(ApiModel):
    source_instance_key: str
    source_output_key: str
    target_instance_key: str
    target_input_key: str


class FlowEdgeWrite(ApiModel):
    source_instance_key: str
    target_instance_key: str
    position: int = Field(default=0, ge=0)


def _empty_edges() -> list[FlowEdgeWrite]:
    return []


def _empty_port_mappings() -> list[PortMappingWrite]:
    return []


class FlowWrite(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    # Accepted only so pre-FR-15 clients can save a template while rolling out.
    # Flow Definitions never persist or use this legacy Runtime selection.
    environment_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    default_entry_key: str | None = None
    row_version: int | None = None
    # Definitions may be saved as drafts before the first node is composed.
    # Runtime launch validates that a draft contains an executable start node.
    nodes: list[FlowNodeWrite] = Field(default_factory=list)
    edges: list[FlowEdgeWrite] = Field(default_factory=_empty_edges)
    port_mappings: list[PortMappingWrite] = Field(default_factory=_empty_port_mappings)


class ArtifactWrite(ApiModel):
    field_key: str = Field(min_length=1, max_length=100)
    artifact_type: Literal["URL", "FILE"] = "URL"
    inline_content: str | None = None
    uri: str | None = None
    mime_type: str = "text/plain"
    metadata: dict[str, Any] = Field(default_factory=_empty_any_dict)

    @model_validator(mode="after")
    def has_content(self) -> ArtifactWrite:
        if self.artifact_type == "URL":
            if self.inline_content is not None:
                raise ValueError("URL artifacts must use uri, not inline_content")
            if self.uri is None:
                raise ValueError("URL artifact requires a URL")
            self.uri = _http_url(self.uri, "artifact uri")
            self.mime_type = "text/uri-list"
            return self
        if self.uri is not None:
            raise ValueError("FILE artifacts must upload content, not use uri")
        if self.inline_content is None or not self.inline_content:
            raise ValueError("FILE artifact requires uploaded or inline content")
        filename = str(self.metadata.get("filename") or "").strip()
        if (
            not filename
            or filename != filename.split("/")[-1]
            or filename != filename.split("\\")[-1]
        ):
            raise ValueError("FILE artifact requires a safe filename")
        return self


def _empty_artifacts() -> list[ArtifactWrite]:
    return []


class RunStart(ApiModel):
    name: str | None = None
    environment_version_id: str = Field(min_length=1, max_length=36)
    # Backward-compatible command shape. New clients omit these fields and
    # create an empty run before activating a node explicitly.
    flow_node_key: str | None = None
    artifacts: list[ArtifactWrite] = Field(default_factory=_empty_artifacts)
    input_bindings: dict[str, str] = Field(default_factory=_empty_str_dict)


class GitIdentityWrite(ApiModel):
    author: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f<>]+$")
    email: str = Field(
        min_length=3,
        max_length=320,
        pattern=r"^[^\x00-\x1f\x7f\s@<>]+@[^\x00-\x1f\x7f\s@<>]+$",
    )

    @model_validator(mode="after")
    def normalize_identity(self) -> GitIdentityWrite:
        self.author = self.author.strip()
        if not self.author:
            raise ValueError("请填写 Git 用户")
        return self


class StepwiseRunRecordWrite(ApiModel):
    """Create one manually advanced execution record below a FlowRun.

    The parent already owns the selected Environment Version.  Accepting an
    environment from the browser here would make a record appear to belong to
    one FlowRun while executing against another frozen environment.
    """

    name: str | None = Field(default=None, max_length=220)
    start_node_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,99}$")


class StepwiseRunRecordCopyWrite(ApiModel):
    """Name a copy without allowing its configured start node to be changed."""

    name: str | None = Field(default=None, max_length=220)


class AutomaticNodePlanWrite(ApiModel):
    """Editable, pre-runtime configuration for one automatic flow node."""

    startup_prompt: str = Field(min_length=1, max_length=200_000)
    agent_preset: AgentPresetWrite
    gates: list[GateWrite] = Field(default_factory=_empty_gates)
    artifact_ids: dict[str, str] = Field(default_factory=_empty_str_dict)
    input_urls: dict[str, str] = Field(default_factory=_empty_str_dict)

    @model_validator(mode="after")
    def validate_input_urls(self) -> AutomaticNodePlanWrite:
        self.input_urls = {
            field_key: _http_url(value, f"input URL for {field_key}")
            for field_key, value in self.input_urls.items()
        }
        return self


class AutomaticRunDraftWrite(ApiModel):
    name: str | None = Field(default=None, max_length=220)
    environment_version_id: str = Field(min_length=1, max_length=36)
    start_node_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,99}$")
    node_plans: dict[str, AutomaticNodePlanWrite] = Field(default_factory=dict, max_length=200)


class AutomaticRunDraftUpdateWrite(ApiModel):
    expected_row_version: int = Field(ge=1)
    name: str | None = Field(default=None, max_length=220)
    start_node_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,99}$")
    node_plans: dict[str, AutomaticNodePlanWrite] = Field(default_factory=dict, max_length=200)


class AutomaticRunStartWrite(ApiModel):
    """Optimistic-lock the one-way transition from editable draft to Runtime work."""

    expected_row_version: int = Field(ge=1)


class AutomaticRunLegacyPlanRecoveryWrite(ApiModel):
    """Authorize the narrow repair of a pre-FR-221 frozen automatic plan."""

    expected_row_version: int = Field(ge=1)


class AutomaticRunCopyWrite(ApiModel):
    """Name an independent draft copied from one frozen automatic run."""

    name: str | None = Field(default=None, max_length=220)


class AutomaticRecordConfigExportWrite(ApiModel):
    """Export initial configuration from one or more continuous records."""

    record_ids: list[str] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_record_ids(self) -> AutomaticRecordConfigExportWrite:
        if len(self.record_ids) != len(set(self.record_ids)):
            raise ValueError("record_ids must be unique")
        return self


class AutomaticRecordConfigWrite(ApiModel):
    """Portable metadata, deliberately without Environment or Runtime state."""

    name: str | None = Field(default=None, max_length=220)
    start_node_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,99}$")
    node_plans: dict[str, AutomaticNodePlanWrite] = Field(default_factory=dict, max_length=200)


class AutomaticRecordConfigImportWrite(ApiModel):
    """Versioned JSON document used to import continuous-record configuration."""

    format: Literal["talos.continuous-record-config", "flowweave.continuous-record-config"]
    version: Literal[1]
    exported_at: str | None = Field(default=None, max_length=64)
    source: dict[str, str] | None = None
    records: list[AutomaticRecordConfigWrite] = Field(min_length=1, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def drop_legacy_git_identity(cls, value: object) -> object:
        if not isinstance(value, dict) or not isinstance(value.get("records"), list):
            return value
        return {
            **value,
            "records": [
                {key: item for key, item in record.items() if key != "git_identity"}
                if isinstance(record, dict)
                else record
                for record in value["records"]
            ],
        }


class StepwiseRecordConfigExportWrite(ApiModel):
    """Export initial configuration from one or more stepwise records."""

    record_ids: list[str] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_record_ids(self) -> StepwiseRecordConfigExportWrite:
        if len(self.record_ids) != len(set(self.record_ids)):
            raise ValueError("record_ids must be unique")
        return self


class StepwiseInitialConfigurationWrite(ApiModel):
    """Portable first-node configuration for a stepwise record."""

    startup_prompt: str | None = Field(default=None, max_length=200_000)
    agent_preset: AgentPresetWrite = Field(default_factory=AgentPresetWrite)
    gates: list[GateWrite] = Field(default_factory=_empty_gates)
    input_urls: dict[str, str] = Field(default_factory=_empty_str_dict)

    @model_validator(mode="after")
    def validate_input_urls(self) -> StepwiseInitialConfigurationWrite:
        self.input_urls = {
            field_key: _http_url(value, f"input URL for {field_key}")
            for field_key, value in self.input_urls.items()
        }
        return self


class StepwiseRecordConfigWrite(ApiModel):
    """Portable metadata for one stepwise record."""

    name: str | None = Field(default=None, max_length=220)
    start_node_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,99}$")
    initial_configuration: StepwiseInitialConfigurationWrite


class StepwiseRecordConfigImportWrite(ApiModel):
    """Versioned JSON document used to import stepwise configuration."""

    format: Literal["talos.stepwise-record-config", "flowweave.stepwise-record-config"]
    version: Literal[1]
    exported_at: str | None = Field(default=None, max_length=64)
    source: dict[str, str] | None = None
    records: list[StepwiseRecordConfigWrite] = Field(min_length=1, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def drop_legacy_git_identity(cls, value: object) -> object:
        if not isinstance(value, dict) or not isinstance(value.get("records"), list):
            return value
        return {
            **value,
            "records": [
                {key: item for key, item in record.items() if key != "git_identity"}
                if isinstance(record, dict)
                else record
                for record in value["records"]
            ],
        }


class NodeRunCopyWrite(ApiModel):
    """Create a fresh manual record from a prior record's launch configuration."""

    name: str | None = Field(default=None, max_length=220)
    source_version: Literal["TEMPLATE", "RUNTIME"] = "RUNTIME"
    artifact_mode: Literal["RULES_ONLY", "CANDIDATE_BINDINGS", "REUSE_BINDINGS"] = (
        "CANDIDATE_BINDINGS"
    )


class NodeRunStart(ApiModel):
    startup_mode: Literal["PROMPT", "CHAT"] = "PROMPT"
    startup_prompt: str | None = Field(default=None, max_length=200_000)
    artifact_ids: dict[str, str] = Field(default_factory=_empty_str_dict)
    input_urls: dict[str, str] = Field(default_factory=_empty_str_dict)
    gates: list[GateWrite] = Field(default_factory=_empty_gates)
    agent_preset: AgentPresetWrite | None = None

    @model_validator(mode="after")
    def validate_input_urls(self) -> NodeRunStart:
        if self.startup_mode == "PROMPT" and self.agent_preset is None:
            raise ValueError("agent_preset is required for PROMPT startup")
        normalized: dict[str, str] = {}
        for field_key, value in self.input_urls.items():
            normalized[field_key] = _http_url(value, f"input URL for {field_key}")
        self.input_urls = normalized
        return self


class CaseStageWrite(ApiModel):
    stage_key: str = Field(pattern=r"^[a-z][a-z0-9._-]{0,99}$")
    name: str = Field(min_length=1, max_length=220)
    objective: str = Field(default="", max_length=10_000)


class CaseMaterialWrite(ApiModel):
    kind: Literal["LINK", "FILE"]
    name: str = Field(min_length=1, max_length=220)
    value: str = Field(min_length=1, max_length=2000)


class CaseBasicsWrite(ApiModel):
    name: str = Field(min_length=1, max_length=220)
    description: str = Field(default="", max_length=20_000)
    objective: str = Field(default="", max_length=20_000)
    work_directory_id: str | None = Field(default=None, min_length=1, max_length=36)
    materials: list[CaseMaterialWrite] = Field(
        default_factory=lambda: list[CaseMaterialWrite](), max_length=100
    )

    @model_validator(mode="after")
    def validate_name(self) -> CaseBasicsWrite:
        if not self.name.strip():
            raise ValueError("名称不能为空")
        return self


class CaseUpdateWrite(CaseBasicsWrite):
    expected_row_version: int = Field(ge=1)


class CaseCreateWrite(CaseBasicsWrite):
    name: str = Field(min_length=1, max_length=220)
    objective: str = Field(default="", max_length=20_000)
    stages: list[CaseStageWrite] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def validate_stages(self) -> CaseCreateWrite:
        keys = [stage.stage_key for stage in self.stages]
        if len(keys) != len(set(keys)):
            raise ValueError("case stage keys must be unique")
        return self


class CaseBundleLinkWrite(ApiModel):
    kind: Literal["LINK"]
    name: str = Field(min_length=1, max_length=220)
    value: str = Field(min_length=1, max_length=2000)


class CaseBundleFileWrite(ApiModel):
    name: str = Field(min_length=1, max_length=220)
    # None records a file whose bytes were unavailable at export time (reported on import).
    content_base64: str | None = Field(default=None, max_length=90_000_000)


class CaseBundleStageWrite(ApiModel):
    stage_key: str = Field(pattern=r"^[a-z][a-z0-9._-]{0,99}$")
    name: str = Field(min_length=1, max_length=220)
    objective: str = Field(default="", max_length=10_000)
    execution_mode: Literal["STEPWISE", "CONTINUOUS"] = "STEPWISE"
    template_flow_run_id: str | None = Field(default=None, min_length=1, max_length=36)


class CaseBundleEntryWrite(ApiModel):
    name: str = Field(min_length=1, max_length=220)
    description: str = Field(default="", max_length=20_000)
    objective: str = Field(default="", max_length=20_000)
    work_directory_id: str | None = Field(default=None, min_length=1, max_length=36)
    link_materials: list[CaseBundleLinkWrite] = Field(default_factory=list, max_length=100)
    file_materials: list[CaseBundleFileWrite] = Field(default_factory=list, max_length=100)
    stages: list[CaseBundleStageWrite] = Field(default_factory=list, max_length=50)
    session_config: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_unique_stage_keys(self) -> CaseBundleEntryWrite:
        keys = [stage.stage_key for stage in self.stages]
        if len(keys) != len(set(keys)):
            raise ValueError("case stage keys must be unique")
        return self


class CaseBundleImportWrite(ApiModel):
    """Versioned document produced by ``POST /cases/export``."""

    format: Literal["talos.case-bundle", "flowweave.case-bundle"]
    version: Literal[1]
    exported_at: str | None = Field(default=None, max_length=64)
    cases: list[CaseBundleEntryWrite] = Field(min_length=1, max_length=50)


class CaseExportWrite(ApiModel):
    case_ids: list[str] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_unique(self) -> CaseExportWrite:
        if len(self.case_ids) != len(set(self.case_ids)):
            raise ValueError("case_ids must be unique")
        return self


class CasePathCardWrite(ApiModel):
    id: str | None = Field(default=None, min_length=1, max_length=36)
    flow_run_id: str | None = Field(default=None, min_length=1, max_length=36)

    @model_validator(mode="after")
    def validate_source(self) -> CasePathCardWrite:
        if bool(self.id) == bool(self.flow_run_id):
            raise ValueError("请选择已有卡片或流程运行记录")
        return self


class CasePathWrite(ApiModel):
    expected_row_version: int = Field(ge=1)
    cards: list[CasePathCardWrite] = Field(max_length=50)


class CaseCoordinationStateWrite(ApiModel):
    expected_row_version: int = Field(ge=1)
    state: Literal["ACTIVE", "PAUSED"]


class CaseConclusionDecisionWrite(ApiModel):
    expected_row_version: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=2000)


class CaseStageStateWrite(ApiModel):
    expected_case_row_version: int = Field(ge=1)
    state: Literal["PENDING", "ACTIVE", "COMPLETED", "SKIPPED"]


class CaseStageFlowRunWrite(ApiModel):
    flow_run_id: str = Field(min_length=1, max_length=36)
    execution_mode: Literal["STEPWISE", "CONTINUOUS"]


class CaseStageLaunchWrite(ApiModel):
    name: str | None = Field(default=None, max_length=220)


class CaseStageExecutionStartWrite(ApiModel):
    reason: str = Field(default="启动当前事项阶段执行副本", min_length=1, max_length=2_000)


class CaseControlPlanWrite(ApiModel):
    stage_id: str = Field(min_length=1, max_length=36)
    action: Literal[
        "CREATE_EXECUTION_COPY",
        "CONFIGURE_EXECUTION",
        "START_EXECUTION",
        "START_STEPWISE_NODE",
        "ACCEPT_STEPWISE_ATTEMPT",
        "REJECT_STEPWISE_ATTEMPT",
        "CANCEL_STEPWISE_ATTEMPT",
        "STOP_EXECUTION",
        "RERUN_STEPWISE_NODE",
        "COPY_CONTINUOUS_EXECUTION",
        "COPY_STEPWISE_EXECUTION",
        "ADVANCE_CASE_STAGE",
        "COMPLETE_CASE",
        "CONCLUDE_CASE",
    ]
    idempotency_key: str = Field(pattern=r"^[a-z][a-z0-9._:-]{0,139}$")
    reason: str = Field(min_length=1, max_length=2_000)
    node_run_id: str | None = Field(default=None, min_length=1, max_length=36)
    node_attempt_id: str | None = Field(default=None, min_length=1, max_length=36)
    input_snapshot: dict[str, Any] = Field(default_factory=_empty_any_dict)


class CaseControlConversationWrite(ApiModel):
    model_provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=240)
    reasoning_effort: str | None = Field(default=None, max_length=30)
    capability_version_ids: list[str] = Field(default_factory=list, max_length=100)
    credential_ids: list[str] = Field(default_factory=list, max_length=100)


class CaseStartWrite(ApiModel):
    """The single Case start request: wake the coordinator with a start event.

    ``session`` decides whether the request is appended to the current coordinator conversation
    or opens a fresh coordination round. The platform never launches a stage itself.
    """

    session: Literal["CURRENT", "NEW"] = "CURRENT"
    note: str = Field(default="", max_length=2_000)
    expected_row_version: int = Field(ge=1)


class CaseSessionConfigWrite(CaseControlConversationWrite):
    expected_row_version: int = Field(ge=1)


class CaseFlowRunWrite(ApiModel):
    flow_run_id: str = Field(min_length=1, max_length=36)


class CaseControlSuggestionWrite(ApiModel):
    suggestion_key: str = Field(pattern=r"^[a-z][a-z0-9._:-]{0,119}$")
    action: Literal[
        "CREATE_EXECUTION_COPY",
        "START_EXECUTION",
        "START_STEPWISE_NODE",
        "STOP_EXECUTION",
        "RERUN_STEPWISE_NODE",
    ]
    reason: str = Field(min_length=1, max_length=2_000)
    node_run_id: str | None = Field(default=None, min_length=1, max_length=36)
    node_attempt_id: str | None = Field(default=None, min_length=1, max_length=36)
    evidence: dict[str, Any] = Field(default_factory=_empty_any_dict)


class CaseDecisionProposalWrite(ApiModel):
    flow_run_id: str = Field(min_length=1, max_length=36)
    proposal_key: str = Field(pattern=r"^[a-z][a-z0-9._-]{0,119}$")
    action: Literal[
        "CONTINUE_STEPWISE",
        "STOP_FLOW_RUN",
        "RERUN_STEPWISE_NODE",
        "COPY_AUTOMATIC_RUN",
    ]
    reason: str = Field(min_length=1, max_length=2_000)
    node_run_id: str | None = Field(default=None, min_length=1, max_length=36)
    node_attempt_id: str | None = Field(default=None, min_length=1, max_length=36)
    source_task_id: str | None = Field(default=None, min_length=1, max_length=36)
    payload: dict[str, Any] = Field(default_factory=_empty_any_dict)


class StepwiseNodeDraftWrite(NodeRunStart):
    """Editable node configuration for one stepwise record.

    Saving this command never creates an Attempt. The configuration is copied
    into an immutable Attempt only by the explicit node-start command.
    """

    expected_row_version: int = Field(ge=1)


class StepwiseRuntimePortMappingWrite(ApiModel):
    source_instance_key: str = Field(min_length=1, max_length=100)
    source_output_key: str = Field(min_length=1, max_length=100)
    target_instance_key: str = Field(min_length=1, max_length=100)
    target_input_key: str = Field(min_length=1, max_length=100)


class StepwiseRuntimePortsWrite(ApiModel):
    expected_active_snapshot_version: int = Field(ge=1)
    # Per node, the COMPLETE set of run-level ports: a port left out is deleted.
    node_ports: dict[str, dict[str, list[RuntimePortFieldWrite]]] = Field(default_factory=dict)
    # When non-empty, run-level connections touching the nodes in node_ports are replaced by
    # this list (send the ones to keep too). A target input takes one connection.
    port_mappings: list[StepwiseRuntimePortMappingWrite] = Field(
        default_factory=list, max_length=500
    )
    # Run-level connections to delete. A connection whose port was deleted is dropped too.
    remove_port_mappings: list[StepwiseRuntimePortMappingWrite] = Field(
        default_factory=list, max_length=500
    )


class StepwiseNodeDraftStartWrite(ApiModel):
    """Optimistic-lock one draft before materialising its first Attempt."""

    expected_row_version: int = Field(ge=1)


class StepwiseNodeRerunEditWrite(ApiModel):
    node_run_id: str = Field(min_length=1, max_length=36)


class FlowRunScheduleWrite(ApiModel):
    """A recurring execution frozen from one ready continuous-run record."""

    name: str = Field(min_length=1, max_length=220)
    source_flow_run_id: str = Field(min_length=1, max_length=36)
    cron_expression: str = Field(min_length=9, max_length=120)

    @model_validator(mode="after")
    def validate_input_urls(self) -> FlowRunScheduleWrite:
        self.name = self.name.strip()
        self.cron_expression = " ".join(self.cron_expression.split())
        return self


class FlowRunScheduleStateWrite(ApiModel):
    expected_row_version: int = Field(ge=1)
    status: Literal["ACTIVE", "PAUSED"]


class AttemptVersionWrite(ApiModel):
    expected_state_version: int = Field(ge=1)


class GateRetryWithProviderWrite(AttemptVersionWrite):
    """Retry one failed author gate with this Attempt's editable Gate copy."""

    evaluation_id: str = Field(min_length=1, max_length=36)
    agent_preset: GateAgentPresetWrite
    prompt: str = Field(min_length=1, max_length=200_000)
    code: str | None = Field(default=None, max_length=256 * 1024)

    @model_validator(mode="after")
    def validate_gate_copy(self) -> GateRetryWithProviderWrite:
        if not self.prompt.strip():
            raise ValueError("Gate prompt must be non-empty text")
        return self


class GateRiskAcceptanceWrite(AttemptVersionWrite):
    reason: str = Field(min_length=1, max_length=4000)


class GateRemediationWrite(AttemptVersionWrite):
    """Request an auditable native-Fork revision after an END-gate failure."""

    pass


class RuntimeCompletionReconciliationWrite(AttemptVersionWrite):
    """Authorize one audited projection replay from a native FinishAction."""


class ManualAttemptOutputWrite(ApiModel):
    artifact_type: Literal["URL", "FILE"]
    uri: str | None = None
    path: str | None = None
    artifact_id: str | None = None

    @model_validator(mode="after")
    def validate_value(self) -> ManualAttemptOutputWrite:
        if self.artifact_id:
            if self.uri is not None or self.path is not None:
                raise ValueError("artifact_id cannot be combined with uri or path")
            return self
        if self.artifact_type == "URL":
            if self.path is not None or self.uri is None:
                raise ValueError("URL output requires uri and does not accept path")
            self.uri = _http_url(self.uri, "manual output uri")
            return self
        if self.uri is not None or self.path is None or not self.path.strip():
            raise ValueError("FILE output requires path and does not accept uri")
        self.path = self.path.strip()
        return self


class ManualAttemptOutputsWrite(AttemptVersionWrite):
    outputs: dict[str, ManualAttemptOutputWrite] = Field(max_length=100)
    force_advance: bool = False


class RuntimeCancelRecoveryWrite(AttemptVersionWrite):
    mode: Literal["RECONCILE_PARENT", "DELETE_MANAGED_RUNTIME"] = "RECONCILE_PARENT"


class AttemptStartWrite(AttemptVersionWrite):
    startup_mode: Literal["SKILL", "PROMPT"] = "PROMPT"
    capability_key: str | None = None
    prompt: str | None = None

    @model_validator(mode="after")
    def validate_startup(self) -> AttemptStartWrite:
        if self.startup_mode == "SKILL" and not self.capability_key:
            raise ValueError("capability_key is required for SKILL startup")
        if self.startup_mode == "PROMPT" and self.prompt is not None and not self.prompt.strip():
            raise ValueError("prompt cannot be blank")
        return self


class HumanInputWrite(AttemptVersionWrite):
    content: str = Field(min_length=1)


class RuntimeConfirmationDecisionWrite(ApiModel):
    accept: bool
    reason: str = Field(min_length=1, max_length=4000)


class RejectWrite(AttemptVersionWrite):
    reason: str = Field(min_length=1)
    copy_input_bindings: bool = True


class SyncSnapshotWrite(ApiModel):
    expected_active_version: int | None = None


class MCPScriptWrite(ApiModel):
    server: str = Field(min_length=1, max_length=200)
    filename: str = Field(min_length=1, max_length=240)
    content_base64: str = Field(min_length=1)


def _empty_mcp_scripts() -> list[MCPScriptWrite]:
    return []


class MCPAuthenticationWrite(ApiModel):
    strategy: Literal["none", "bearer"] = "none"
    credential_id: str | None = None
    expected_row_version: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_binding(self) -> MCPAuthenticationWrite:
        if (self.strategy == "bearer") != bool(self.credential_id):
            raise ValueError("Bearer authentication requires exactly one credential")
        return self


class CapabilityMcpRevisionWrite(CapabilitySkillRevisionWrite):
    mcp_authentication: MCPAuthenticationWrite | None = None
    mcp_scripts: list[MCPScriptWrite] = Field(default_factory=_empty_mcp_scripts, max_length=20)


class HookScriptWrite(ApiModel):
    filename: str = Field(min_length=1, max_length=240)
    content_base64: str = Field(min_length=1)


def _empty_hook_scripts() -> list[HookScriptWrite]:
    return []


class ContextBundleDocumentWrite(ApiModel):
    path: str = Field(min_length=1, max_length=1000)
    title: str = Field(min_length=1, max_length=200)


class ContextBundleManifestWrite(ApiModel):
    """User-confirmed presentation metadata for an already validated Bundle."""

    entrypoint: str | None = Field(default=None, max_length=1000)
    documents: list[ContextBundleDocumentWrite] = Field(min_length=1, max_length=100)
    conflict_policy: Literal["ORDERED_DOCUMENTS_LATER_WINS"] = "ORDERED_DOCUMENTS_LATER_WINS"


class CapabilityValidateWrite(ApiModel):
    capability_type: Literal[
        "SKILL",
        "PLUGIN",
        "MCP",
        "HOOK",
        "AGENT_DEFINITION",
        "CONTEXT",
        "CONTEXT_POLICY",
        "MEMORY_POLICY",
        "CRITIC_POLICY",
        "AGENT_PROFILE",
    ]
    filename: str
    content_base64: str
    context_title: str | None = Field(default=None, max_length=200)
    context_description: str | None = Field(default=None, max_length=2000)
    context_bundle_manifest: ContextBundleManifestWrite | None = None
    mcp_scripts: list[MCPScriptWrite] = Field(default_factory=_empty_mcp_scripts, max_length=20)
    hook_scripts: list[HookScriptWrite] = Field(default_factory=_empty_hook_scripts, max_length=20)
    # Hook v2 is deliberately a small product form, rather than an exposed
    # OpenHands hooks.json editor. The uploaded file is either a prompt or a
    # shell script; Talos compiles the remaining native HookConfig fields.
    hook_name: str | None = Field(default=None, max_length=200)
    hook_description: str | None = Field(default=None, max_length=2000)
    hook_event: (
        Literal[
            "pre_tool_use",
            "post_tool_use",
            "user_prompt_submit",
            "session_start",
            "session_end",
            "stop",
        ]
        | None
    ) = None
    hook_matcher: str | None = Field(default=None, max_length=240)
    hook_mode: Literal["PROMPT", "SCRIPT"] | None = None


class CapabilityCommitWrite(ApiModel):
    import_token: str
    mcp_authentication: MCPAuthenticationWrite | None = None


class MCPReadOnlyToolCallWrite(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=_empty_any_dict)


class MCPWorkspaceProbeWrite(ApiModel):
    read_only_tool_call: MCPReadOnlyToolCallWrite | None = None


class MCPProbeWrite(ApiModel):
    environment_version_id: str
    timeout: float = Field(default=15.0, gt=0, le=120)
    read_only_tool_call: MCPReadOnlyToolCallWrite | None = None
    oauth_secret_reference_id: str | None = None
    expected_oauth_secret_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_oauth_reference(self) -> MCPProbeWrite:
        if (self.oauth_secret_reference_id is None) != (self.expected_oauth_secret_version is None):
            raise ValueError(
                "oauth_secret_reference_id and expected_oauth_secret_version "
                "must be supplied together"
            )
        return self


class MCPOAuthSecretReferenceWrite(ApiModel):
    environment_version_id: str


class MCPOAuthSecretReferenceRevokeWrite(ApiModel):
    expected_state_version: int = Field(ge=1)


class MCPOAuthAuthorizationStartWrite(ApiModel):
    expected_state_version: int = Field(ge=1)
    timeout: float = Field(default=15.0, gt=0, le=120)


class MCPOAuthAuthorizationCallbackWrite(ApiModel):
    expected_authorization_version: int = Field(ge=1)
    callback_url: SecretStr


class PluginSourceResolveWrite(ApiModel):
    source_url: str = Field(min_length=1, max_length=2048)
    commit: str = Field(pattern=r"^[0-9a-fA-F]{40}$")
    repo_path: str | None = Field(
        default=None,
        max_length=500,
        pattern=r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$",
    )


class MarketplacePluginSourceResolveWrite(ApiModel):
    marketplace_source_url: str = Field(min_length=1, max_length=2048)
    marketplace_commit: str = Field(pattern=r"^[0-9a-fA-F]{40}$")
    marketplace_repo_path: str | None = Field(
        default=None,
        max_length=500,
        pattern=r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$",
    )
    plugin_name: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$",
    )


class MarketplaceCatalogWrite(ApiModel):
    marketplace_source_url: str = Field(min_length=1, max_length=2048)
    marketplace_commit: str = Field(pattern=r"^[0-9a-fA-F]{40}$")
    marketplace_repo_path: str | None = Field(
        default=None,
        max_length=500,
        pattern=r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$",
    )


class MarketplaceCatalogPluginRead(ApiModel):
    name: str
    description: str | None = None
    version: str | None = None
    category: str | None = None
    author: str | None = None


class MarketplaceCatalogRead(ApiModel):
    schema_version: Literal[1]
    source: str
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    repo_path: str | None = None
    marketplace_name: str
    description: str | None = None
    version: str | None = None
    owner: str
    plugins: list[MarketplaceCatalogPluginRead]


class PluginSourcePublishWrite(ApiModel):
    expected_state_version: int = Field(ge=1)


class PluginProbeWrite(ApiModel):
    environment_version_id: str


class MemorySourceCreateWrite(ApiModel):
    source_key: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$",
    )
    display_name: str = Field(min_length=1, max_length=200)
    owner_id: str = Field(min_length=1, max_length=200)
    scope: Literal["USER", "PROJECT"]
    scope_key: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=262_144)


class MemorySourceRevisionWrite(ApiModel):
    content: str = Field(min_length=1, max_length=262_144)


class MemorySourceReviewWrite(ApiModel):
    expected_governance_version: int = Field(ge=1)
    decision: Literal["APPROVE", "REJECT"]
    note: str = Field(default="", max_length=2000)


class MemorySourceScanWrite(ApiModel):
    expected_governance_version: int = Field(ge=1)


class MemorySourceActivateWrite(ApiModel):
    expected_governance_version: int = Field(ge=1)
    retention_days: int = Field(default=30, ge=1, le=3650)


class MemorySourceLifecycleWrite(ApiModel):
    expected_governance_version: int = Field(ge=1)


class ConversationCreateWrite(ApiModel):
    title: str | None = Field(default=None, max_length=160)
    expected_attempt_state_version: int = Field(ge=1)
    work_directory_id: str | None = Field(default=None, min_length=1, max_length=36)


class FlowRunConversationCreateWrite(ApiModel):
    node_attempt_id: str = Field(min_length=1, max_length=36)
    title: str | None = Field(default=None, max_length=160)
    work_directory_id: str | None = Field(default=None, min_length=1, max_length=36)


class ConversationPatchWrite(ApiModel):
    title: str = Field(min_length=1, max_length=160)


class ConversationGoalWrite(ApiModel):
    action: Literal["START", "STOP", "RESUME"]
    objective: str | None = Field(default=None, max_length=20_000)
    max_iterations: int = Field(default=10, ge=1, le=20)

    @model_validator(mode="after")
    def validate_goal_action(self) -> ConversationGoalWrite:
        if self.action == "START" and not (self.objective or "").strip():
            raise ValueError("Goal START requires an objective")
        if self.action != "START" and self.objective is not None:
            raise ValueError("Goal STOP/RESUME cannot replace the frozen objective")
        if self.action != "START" and "max_iterations" in self.model_fields_set:
            raise ValueError("Goal STOP/RESUME cannot replace frozen governance limits")
        return self


class ConversationAskAgentWrite(ApiModel):
    question: str = Field(min_length=1, max_length=20_000)
    timeout_seconds: int = Field(default=30, ge=1, le=120)


class TextPartWrite(ApiModel):
    type: Literal["text"] = "text"
    text: str = Field(min_length=1)


class AttachmentPartWrite(ApiModel):
    type: Literal["attachment"] = "attachment"
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(default="application/octet-stream", min_length=1, max_length=160)
    content_base64: str = Field(min_length=1)


class ConversationQuestionWrite(ApiModel):
    client_question_id: str = Field(min_length=1, max_length=100)
    content: list[TextPartWrite | AttachmentPartWrite] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_attachments(self) -> ConversationQuestionWrite:
        if sum(item.type == "attachment" for item in self.content) > 4:
            raise ValueError("a question may contain at most 4 attachments")
        return self


class RuntimeReplacementWrite(ApiModel):
    expected_generation: int = Field(ge=1)
    expected_session_row_version: int = Field(ge=1)


class RuntimeLifecycleWrite(RuntimeReplacementWrite):
    """Optimistic-concurrency fence for a FlowRun Runtime pause/start command."""

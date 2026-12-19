from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import asynccontextmanager
from contextvars import copy_context
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from anyio import CancelScope
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from flowweave.bootstrap.settings import Settings
from flowweave.modules.environments.infrastructure import docker as environments_docker
from flowweave.modules.sandboxes.infrastructure.docker import (
    _LIST_LISTENING_PROCESSES,
    _STOP_LISTENING_PROCESS,
    DockerSandboxProvider,
    backend_name,
)
from flowweave.modules.sandboxes.infrastructure.models import ManagedSandbox
from flowweave.shared.application.plugin_resolver import (
    MarketplaceCatalogRequest,
    MarketplacePluginResolveRequest,
    PluginResolveRequest,
)
from flowweave.shared.errors import DomainError
from flowweave.shared.infrastructure.browser_proxy import BrowserFetchPool
from flowweave.shared.infrastructure.dependency_builder import DockerDependencyBuilder
from flowweave.shared.infrastructure.docker_control import (
    DockerControlError,
    DockerOwnershipError,
    inspect_owned_container,
)
from flowweave.shared.infrastructure.docker_controller import (
    authorize_controller_request,
    validate_owned_runtime_plugin,
)
from flowweave.shared.infrastructure.plugin_resolver import (
    DockerPluginResolver,
    configured_plugin_hosts,
)
from flowweave.shared.infrastructure.sandbox import DockerSandbox
from flowweave.shared.observability import Metrics
from flowweave.shared.secret_redaction import SecretRedactionFilter
from flowweave.shared.settings import bind_settings, reset_settings

_MAX_REQUEST_BYTES = 2 * 1024 * 1024
_RELAY_CONTROL_KEY = "_flowweave_runtime_event_relay_v2"
_RELAY_MARKER = "FLOWWEAVE_EVENT_RELAY_V2"
_RELAY_HEARTBEAT_SECONDS = 10.0
_RELAY_MAX_LIFETIME_SECONDS = 300.0
_RELAY_IDLE_GRACE_SECONDS = 300.0
_RELAY_MAX_HUBS = 128
_RELAY_MAX_SUBSCRIBERS_PER_HUB = 8
_RELAY_SUBSCRIBER_QUEUE_SIZE = 32
_TERMINAL_SESSION_NAME = re.compile(r"[^a-z0-9_.-]+")
_ADMIN_OBSERVABILITY_AGENT_WORKSPACE_USAGE_WORKERS = 4
_ADMIN_OBSERVABILITY_FLOW_RUN_USAGE_WORKERS = 4
_ADMIN_OBSERVABILITY_SERVICE_USAGE_WORKERS = 8
_ADMIN_OBSERVABILITY_USAGE_BUDGET_SECONDS = 3.0
_ADMIN_OBSERVABILITY_AGENT_WORKSPACE_USAGE_EXECUTOR = ThreadPoolExecutor(
    max_workers=_ADMIN_OBSERVABILITY_AGENT_WORKSPACE_USAGE_WORKERS,
    thread_name_prefix="flowweave-admin-agent-workspace-usage",
)
_ADMIN_OBSERVABILITY_FLOW_RUN_USAGE_EXECUTOR = ThreadPoolExecutor(
    max_workers=_ADMIN_OBSERVABILITY_FLOW_RUN_USAGE_WORKERS,
    thread_name_prefix="flowweave-admin-flow-run-usage",
)
_ADMIN_OBSERVABILITY_SERVICE_USAGE_EXECUTOR = ThreadPoolExecutor(
    max_workers=_ADMIN_OBSERVABILITY_SERVICE_USAGE_WORKERS,
    thread_name_prefix="flowweave-admin-service-usage",
)

logger = logging.getLogger(__name__)


def _configure_runtime_provider_logging(level: str) -> None:
    """Emit provider lifecycle diagnostics independently of Uvicorn's logger tree."""

    if not any(handler.get_name() == "flowweave-runtime-provider" for handler in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        handler.addFilter(SecretRedactionFilter())
        handler.set_name("flowweave-runtime-provider")
        logger.addHandler(handler)
    logger.setLevel(level.upper())
    logger.propagate = False


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScopedRequest(_StrictModel):
    manager_scope: str = Field(min_length=1, max_length=128)


class SetupSandboxSpec(_StrictModel):
    environment_id: UUID
    base_version_id: UUID | None
    base_version_no: int | None = Field(ge=1)
    base_image_reference: str = Field(min_length=1, max_length=500)
    base_image_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class RuntimeProviderSpec(_StrictModel):
    workspace_relative: str | None = Field(
        default=None,
        max_length=500,
        pattern=r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$",
    )
    port: Literal[8000]
    cpu_limit: str | None = Field(default=None, max_length=32)
    memory_limit: str | None = Field(default=None, max_length=32)
    storage_limit: str | None = Field(default=None, max_length=32)
    environment_id: UUID | None = None
    environment_version_id: UUID | None = None
    environment_version_no: int | None = Field(default=None, ge=1)
    runtime_openhands_version: str | None = Field(default=None, min_length=1, max_length=32)
    runtime_source_commit: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    runtime_source_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    flow_run_id: UUID | None = None
    node_attempt_id: UUID | None = None
    agent_workspace_id: UUID | None = None
    agent_user_id: UUID | None = None
    runtime_allocation_id: UUID | None = None
    runtime_allocation_relative: str | None = Field(
        default=None,
        max_length=500,
        pattern=(
            r"^\.(?:flow-run-runtimes/[0-9a-f]{32}/[0-9a-f-]{36}|"
            r"agent-workspaces/(?:platform-default|response-spaces))$"
        ),
    )
    runtime_secret_reference_id: UUID | None = None
    project_flow_run_id: UUID | None = None
    project_allocation_id: UUID | None = None
    project_allocation_relative: str | None = Field(
        default=None,
        max_length=500,
        pattern=r"^\.flow-run-runtimes/[0-9a-f]{32}/[0-9a-f-]{36}$",
    )
    project_record_id: UUID | None = None

    @field_validator("workspace_relative")
    @classmethod
    def validate_workspace_relative(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if any(part in {"", ".", ".."} for part in value.split("/")):
            raise ValueError("workspace_relative must not contain dot path segments")
        return value

    @model_validator(mode="after")
    def validate_workspace_contract(self):
        allocation_fields = (
            self.runtime_allocation_id,
            self.runtime_allocation_relative,
            self.runtime_secret_reference_id,
        )
        shared_project_fields = (
            self.project_flow_run_id,
            self.project_allocation_id,
            self.project_allocation_relative,
        )
        # An Attempt Runtime is still scoped to its containing FlowRun, so its
        # contract deliberately carries both identities. The Agent Workspace
        # remains a distinct persistent owner.
        if self.agent_workspace_id is not None and (
            self.flow_run_id is not None or self.node_attempt_id is not None
        ):
            raise ValueError("Persistent Runtime owner contracts are mutually exclusive")
        if self.agent_workspace_id is not None and self.agent_user_id is None:
            raise ValueError("Agent Workspace Runtime requires its user identity")
        if self.agent_workspace_id is None and self.agent_user_id is not None:
            raise ValueError("Only an Agent Workspace Runtime may select a user identity")
        if self.node_attempt_id is not None and self.flow_run_id is None:
            raise ValueError("Node Attempt Runtime requires its FlowRun identity")
        if self.node_attempt_id is not None:
            if not all(value is not None for value in shared_project_fields):
                raise ValueError(
                    "Node Attempt Runtime shared project fields must be provided together"
                )
        elif any(value is not None for value in shared_project_fields):
            raise ValueError("Only a Node Attempt Runtime may select a shared project allocation")
        persistent_runtime = any(
            value is not None
            for value in (self.flow_run_id, self.node_attempt_id, self.agent_workspace_id)
        )
        if persistent_runtime and not all(allocation_fields):
            raise ValueError("Persistent Runtime allocation fields must be provided together")
        if persistent_runtime and self.project_record_id is None and any(shared_project_fields):
            raise ValueError("Shared project Runtime requires a project record identity")
        if not persistent_runtime and self.project_record_id is not None:
            raise ValueError("Temporary Runtime must not select a project record")
        if not persistent_runtime and any(value is not None for value in allocation_fields):
            raise ValueError("Persistent Runtime allocation requires an explicit owner")
        if persistent_runtime == (self.workspace_relative is not None):
            raise ValueError(
                "Persistent and temporary Runtime workspace contracts are mutually exclusive"
            )
        if self.agent_workspace_id is not None:
            environment_fields = (
                self.environment_id,
                self.environment_version_id,
                self.environment_version_no,
            )
            response_root = self.runtime_allocation_relative == ".agent-workspaces/response-spaces"
            if any(value is not None for value in environment_fields):
                if not response_root or not all(value is not None for value in environment_fields):
                    raise ValueError(
                        "Only a response Workspace may bind a complete Environment identity"
                    )
        elif (
            self.environment_id is None
            or self.environment_version_id is None
            or self.environment_version_no is None
        ):
            raise ValueError("Runtime environment identity is required")
        return self


class _SandboxResourceBase(ScopedRequest):
    id: UUID
    owner_id: UUID
    backend_resource_name: str = Field(min_length=1, max_length=100)
    image_reference: str = Field(min_length=1, max_length=500)
    created_at: datetime


class SetupSandboxResourceWrite(_SandboxResourceBase):
    kind: Literal["ENVIRONMENT_SETUP"]
    owner_type: Literal["SETUP_SESSION"]
    spec: SetupSandboxSpec


class RuntimeProviderResourceWrite(_SandboxResourceBase):
    kind: Literal["AGENT_RUNTIME"]
    owner_type: Literal[
        "FLOW_RUN",
        "FLOW_NODE_ATTEMPT",
        "AGENT_WORKSPACE",
        "CAPABILITY_VALIDATION",
        "MCP_OAUTH_AUTHORIZATION",
    ]
    image_reference: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    spec: RuntimeProviderSpec
    runtime_secret_key: SecretStr | None = None

    @model_validator(mode="after")
    def validate_runtime_secret(self):
        has_allocation = self.spec.runtime_allocation_relative is not None
        if has_allocation != (self.runtime_secret_key is not None):
            raise ValueError(
                "runtime_secret_key must be injected exactly for persistent Runtime allocations"
            )
        persistent_owners = {
            "FLOW_RUN": self.spec.flow_run_id,
            "FLOW_NODE_ATTEMPT": self.spec.node_attempt_id,
            "AGENT_WORKSPACE": self.spec.agent_workspace_id,
        }
        expected_owner_id = persistent_owners.get(self.owner_type)
        if has_allocation != (expected_owner_id is not None):
            raise ValueError("Persistent Runtime allocation owner is invalid")
        if expected_owner_id is not None and expected_owner_id != self.owner_id:
            raise ValueError("Persistent Runtime owner does not match its allocation")
        if (
            self.runtime_secret_key is not None
            and len(self.runtime_secret_key.get_secret_value()) < 32
        ):
            raise ValueError("runtime_secret_key is too short")
        return self


SandboxResourceWrite = Annotated[
    SetupSandboxResourceWrite | RuntimeProviderResourceWrite, Field(discriminator="kind")
]


class SandboxNameWrite(ScopedRequest):
    # Accept both legacy fw-sbx-<uuid> names and the newer owner-labelled
    # deterministic names. Resource-ID labels remain the ownership authority.
    resource_name: str = Field(min_length=8, max_length=100, pattern=r"^fw-sbx-[a-z0-9-]+$")


class SandboxDeleteWrite(SandboxNameWrite):
    resource_id: UUID
    network_owner_id: UUID | None = None
    remove_network: bool = True


class RuntimeNetworkDeleteWrite(ScopedRequest):
    flow_run_id: UUID


class ResolveContainerWrite(SandboxDeleteWrite):
    environment_id: UUID


class RuntimeServiceScanWrite(SandboxDeleteWrite):
    pass


class RuntimeServiceStopWrite(RuntimeServiceScanWrite):
    pid: int = Field(ge=2)
    started_ticks: str = Field(min_length=1, max_length=40, pattern=r"^[0-9]+$")
    process_group_id: int | None = Field(default=None, ge=1)


class LegacyRemoveWrite(ScopedRequest):
    resource_name: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$",
    )
    resource_id: Literal["legacy"]
    environment_id: UUID


class RemoveImageWrite(ScopedRequest):
    reference: str = Field(
        pattern=r"^flowweave/environment-[a-z0-9_.-]+:v[1-9][0-9]*-[0-9a-f]{32}$"
    )
    expected_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    environment_id: UUID
    version_id: UUID
    version_no: int | None = Field(default=None, ge=1)


class ResolveBaseImageWrite(ScopedRequest):
    reference: str = Field(
        max_length=512,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._/@:+-]{0,511}$",
    )


class PublishImageWrite(SandboxDeleteWrite):
    environment_id: UUID
    version_id: UUID
    version_no: int = Field(ge=1)
    base_image_reference: str = Field(min_length=1, max_length=500)
    base_image_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    runtime_capabilities: list[str] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def validate_runtime_capabilities(self) -> PublishImageWrite:
        from flowweave.shared.domain.runtime_capabilities import normalize_runtime_capabilities

        try:
            self.runtime_capabilities = list(
                normalize_runtime_capabilities(self.runtime_capabilities)
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return self


class EnvironmentCredentialsWrite(ScopedRequest):
    environment_id: UUID


class GateExecuteWrite(ScopedRequest):
    language: Literal["PYTHON", "JAVASCRIPT"]
    code: str = Field(min_length=1, max_length=32_768)
    context: dict[str, Any]
    timeout_seconds: int = Field(ge=1, le=300)


class DependencyBuildWrite(ScopedRequest):
    dependencies: dict[str, dict[str, str]]

    @field_validator("dependencies")
    @classmethod
    def validate_dependencies(cls, value: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        if set(value) - {"python", "node", "cli"}:
            raise ValueError("unsupported dependency ecosystem")
        if sum(len(group) for group in value.values()) > 50:
            raise ValueError("too many dependencies")
        name_pattern = r"^[A-Za-z0-9][A-Za-z0-9._@/-]{0,127}$"
        version_pattern = r"^[0-9]+(?:\.[0-9]+){1,3}(?:[-+][A-Za-z0-9.-]+)?$"
        for group in value.values():
            for name, version in group.items():
                if (
                    not re.fullmatch(name_pattern, name)
                    or ".." in name
                    or name.startswith(("/", "."))
                    or not re.fullmatch(version_pattern, version)
                ):
                    raise ValueError("dependency names and versions must be exact and safe")
        return value


class PluginResolveWrite(ScopedRequest):
    source: str = Field(min_length=1, max_length=2048)
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    repo_path: str | None = Field(
        default=None,
        max_length=500,
        pattern=r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$",
    )


class MarketplacePluginResolveWrite(PluginResolveWrite):
    plugin_name: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$",
    )


class MarketplaceCatalogWrite(PluginResolveWrite):
    pass


class BrowserFetchWrite(SandboxDeleteWrite):
    scheme: Literal["http", "https"]
    port: int = Field(ge=1, le=65_535)
    path: str = Field(default="/", min_length=1, max_length=2_000)
    query: str = Field(default="", max_length=4_000)

    @model_validator(mode="after")
    def validate_target(self) -> BrowserFetchWrite:
        if not self.path.startswith("/") or "\\" in self.path or "//" in self.path:
            raise ValueError("browser path must be a normalized absolute path")
        return self


class TerminalStartWrite(SandboxDeleteWrite):
    environment_id: UUID | None = None
    session_name: str | None = Field(default=None, max_length=64)
    working_dir: str | None = Field(default=None, max_length=500)
    rows: int = Field(default=24, ge=2, le=200)
    columns: int = Field(default=80, ge=20, le=400)

    @model_validator(mode="after")
    def validate_working_dir(self) -> TerminalStartWrite:
        if self.working_dir is not None:
            path = PurePosixPath(self.working_dir)
            if (
                not path.is_absolute()
                or path.as_posix() != self.working_dir
                or any(part in {"", ".", ".."} for part in path.parts)
                or not path.is_relative_to(PurePosixPath("/runtime/workspace"))
            ):
                raise ValueError("working_dir must remain under a managed Runtime workspace")
            relative = path.relative_to(PurePosixPath("/runtime/workspace"))
            if relative == PurePosixPath("project"):
                # A FlowRun-level terminal is intentionally rooted at its
                # single active Runtime's global project mount. Its container
                # ownership is still verified below; record and user terminals
                # keep their narrower workspace identities.
                identity = None
            elif len(relative.parts) == 1:
                # Attempt-private Runtime containers created before the
                # FlowRun-shared Runtime cutover exposed their frozen record
                # at this legacy location. Keep this read-only compatibility
                # route narrow; new FlowRun records use project/<record-id>.
                identity = relative.parts[0]
            elif relative.parts[:2] == ("project", "users") and len(relative.parts) >= 3:
                identity = relative.parts[2]
            elif relative.parts[:1] == ("project",) and len(relative.parts) >= 2:
                identity = relative.parts[1]
            else:
                raise ValueError("working_dir must use a managed record or user workspace root")
            if identity is not None:
                try:
                    canonical = str(UUID(identity))
                except ValueError as exc:
                    raise ValueError("working_dir workspace identity is invalid") from exc
                if canonical != identity:
                    raise ValueError("working_dir workspace identity is not canonical")
        if self.environment_id is not None and self.working_dir is not None:
            raise ValueError("setup terminals cannot set working_dir")
        if self.environment_id is None and self.working_dir is None:
            raise ValueError("Agent terminals require a managed workspace working_dir")
        return self


class TerminalIdWrite(ScopedRequest):
    terminal_id: str = Field(min_length=32, max_length=64)


class TerminalSessionWrite(SandboxDeleteWrite):
    session_name: str = Field(min_length=1, max_length=64)


class TerminalWrite(TerminalIdWrite):
    content_base64: str = Field(max_length=131_072)


class TerminalResizeWrite(TerminalIdWrite):
    rows: int = Field(ge=2, le=200)
    columns: int = Field(ge=20, le=400)


class ResponseCollectorResourceWrite(_SandboxResourceBase):
    kind: Literal["AGENT_RUNTIME"]
    owner_type: Literal["AGENT_WORKSPACE"]
    image_reference: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    spec: RuntimeProviderSpec

    @model_validator(mode="after")
    def validate_collector_owner(self):
        if (
            self.spec.agent_workspace_id != self.owner_id
            or self.spec.runtime_allocation_relative != ".agent-workspaces/response-spaces"
            or self.spec.environment_version_id is None
        ):
            raise ValueError("Collector requires its frozen response Workspace owner")
        return self


class ResponseCollectorWrite(ScopedRequest):
    resource: ResponseCollectorResourceWrite
    app_id: str = Field(pattern=r"^cli_[A-Za-z0-9_]{1,116}$")
    timeout_seconds: int = Field(default=60, ge=1, le=60)


class ResponseCollectorAckWrite(ScopedRequest):
    app_id: str = Field(pattern=r"^cli_[A-Za-z0-9_]{1,116}$")
    sequences: list[Annotated[int, Field(strict=True, ge=1)]] = Field(max_length=100)


class RuntimeEventsWrite(SandboxDeleteWrite):
    channel: Literal["CONVERSATION", "BASH"] = "CONVERSATION"
    conversation_id: str = Field(
        default="",
        min_length=0,
        max_length=200,
        pattern=r"^(?:[A-Za-z0-9][A-Za-z0-9_.:-]{0,199})?$",
    )
    timeout_seconds: float = Field(default=10.0, gt=0, le=25)
    after_seq: int | None = Field(default=None, ge=-1, le=9_007_199_254_740_991)
    replay_nonce: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")

    @model_validator(mode="after")
    def validate_channel_target(self) -> RuntimeEventsWrite:
        if self.channel == "CONVERSATION" and not self.conversation_id:
            raise ValueError("conversation_id is required for Conversation events")
        if (self.after_seq is None) != (self.replay_nonce is None):
            raise ValueError("replay_nonce is required only with after_seq")
        return self


class RuntimePluginValidationWrite(SandboxDeleteWrite):
    validation_id: UUID
    plugin_path: str = Field(
        min_length=1,
        max_length=1000,
        pattern=r"^/runtime/capabilities/nodes/plugin-probe-[A-Za-z0-9_.-]+/plugins/[A-Za-z0-9_.-]+$",
    )


@dataclass(slots=True)
class _TerminalAttachment:
    master: int
    process: subprocess.Popen[bytes]
    last_activity: float
    session_key: str | None = None


@dataclass(slots=True)
class _TerminalSession:
    container_id: str
    session_name: str
    created_at: float
    last_activity: float
    attachments: int = 0


class _TerminalManager:
    def __init__(self, *, idle_seconds: int, hard_ttl_seconds: int) -> None:
        self.idle_seconds = idle_seconds
        self.hard_ttl_seconds = hard_ttl_seconds
        self.attachments: dict[str, _TerminalAttachment] = {}
        self.sessions: dict[str, _TerminalSession] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _session_key(container_id: str, session_name: str) -> str:
        safe_session = _TERMINAL_SESSION_NAME.sub("-", session_name.lower()).strip("-.")[:64]
        return f"{container_id}:{safe_session}"

    def start(
        self,
        container_id: str,
        session_name: str | None,
        rows: int,
        columns: int,
        *,
        working_dir: str | None = None,
    ) -> str:
        master, process = environments_docker.open_terminal(
            container_id,
            session_name=session_name,
            working_dir=working_dir,
            rows=rows,
            columns=columns,
        )
        os.set_blocking(master, False)
        terminal_id = secrets.token_hex(24)
        now = time.monotonic()
        session_key = self._session_key(container_id, session_name) if session_name else None
        with self._lock:
            if session_key is not None:
                assert session_name is not None
                session = self.sessions.get(session_key)
                if session is None:
                    session = _TerminalSession(
                        container_id=container_id,
                        session_name=_TERMINAL_SESSION_NAME.sub("-", session_name.lower()).strip(
                            ".-"
                        )[:64],
                        created_at=now,
                        last_activity=now,
                    )
                    self.sessions[session_key] = session
                session.last_activity = now
                session.attachments += 1
            self.attachments[terminal_id] = _TerminalAttachment(master, process, now, session_key)
        return terminal_id

    def get(self, terminal_id: str) -> _TerminalAttachment:
        with self._lock:
            item = self.attachments.get(terminal_id)
            if item is None:
                raise DomainError("TERMINAL_NOT_FOUND", "Terminal attachment is unavailable", 404)
            item.last_activity = time.monotonic()
            if item.session_key is not None:
                session = self.sessions.get(item.session_key)
                if session is not None:
                    session.last_activity = item.last_activity
            return item

    def read(self, terminal_id: str) -> tuple[bytes, bool]:
        with self._lock:
            item = self.get(terminal_id)
            try:
                content = os.read(item.master, 65_536)
            except BlockingIOError:
                content = b""
            except OSError:
                content = b""
            return content, item.process.poll() is not None

    def write(self, terminal_id: str, content: bytes) -> None:
        with self._lock:
            item = self.get(terminal_id)
            os.write(item.master, content)

    def resize(self, terminal_id: str, rows: int, columns: int) -> None:
        with self._lock:
            item = self.get(terminal_id)
            environments_docker.resize_terminal(item.master, rows, columns, item.process)

    def close(self, terminal_id: str) -> None:
        with self._lock:
            item = self.attachments.pop(terminal_id, None)
            if item is not None and item.session_key is not None:
                session = self.sessions.get(item.session_key)
                if session is not None:
                    session.attachments = max(0, session.attachments - 1)
                    session.last_activity = time.monotonic()
        if item is None:
            return
        if item.process.poll() is None:
            item.process.terminate()
            try:
                item.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                item.process.kill()
                item.process.wait(timeout=2)
        os.close(item.master)

    def reap(self) -> None:
        now = time.monotonic()
        with self._lock:
            expired = [
                terminal_id
                for terminal_id, item in self.attachments.items()
                if item.process.poll() is not None or now - item.last_activity >= self.idle_seconds
            ]
            expired_sessions = [
                session
                for session in self.sessions.values()
                if session.attachments == 0
                and (
                    now - session.last_activity >= self.idle_seconds
                    or now - session.created_at >= self.hard_ttl_seconds
                )
            ]
        for terminal_id in expired:
            self.close(terminal_id)
        for session in expired_sessions:
            try:
                environments_docker.destroy_terminal_session(
                    session.container_id, session.session_name
                )
            except DomainError:
                # The Runtime may already be gone; the ledger can still be
                # retired because a later generation cannot own this session.
                pass
            finally:
                with self._lock:
                    self.sessions.pop(
                        self._session_key(session.container_id, session.session_name), None
                    )
        with self._lock:
            protected_sessions: dict[str, set[str]] = {}
            for session in self.sessions.values():
                if session.attachments:
                    protected_sessions.setdefault(session.container_id, set()).add(
                        session.session_name
                    )
        try:
            environments_docker.reap_managed_terminal_sessions(
                idle_seconds=self.idle_seconds,
                hard_ttl_seconds=self.hard_ttl_seconds,
                protected_sessions=protected_sessions,
            )
        except DomainError:
            logger.warning("Persistent terminal reaper could not inspect owned Runtime sessions")

    def close_all(self) -> None:
        with self._lock:
            terminal_ids = list(self.attachments)
        for terminal_id in terminal_ids:
            self.close(terminal_id)
        with self._lock:
            self.sessions.clear()

    def counts(self) -> tuple[int, int]:
        with self._lock:
            return len(self.attachments), len(self.sessions)

    def destroy_session(self, container_id: str, session_name: str) -> None:
        """Close attachments and destroy one exact ledger-owned tmux session."""

        session_key = self._session_key(container_id, session_name)
        with self._lock:
            terminal_ids = [
                terminal_id
                for terminal_id, attachment in self.attachments.items()
                if attachment.session_key == session_key
            ]
        for terminal_id in terminal_ids:
            self.close(terminal_id)
        environments_docker.destroy_terminal_session(container_id, session_name)
        with self._lock:
            self.sessions.pop(session_key, None)


_RUNTIME_EVENT_RELAY = r"""
import asyncio
import importlib.metadata
import json
import os
import signal
import sys
import time

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

MARKER = "FLOWWEAVE_EVENT_RELAY_V2"
CONTROL_KEY = "_flowweave_runtime_event_relay_v2"
# Live-only consumers share one relay. Durable replay consumers deliberately do
# not, so a reconnect cannot join after another browser's replay has passed.
# Provider hub capacity remains the global bound; this in-container ceiling
# only reaps leaked exec processes from a previous Provider lifecycle.
MAX_ACTIVE_PER_CHANNEL = 16
HEARTBEAT_SECONDS = 10.0
MAX_LIFETIME_SECONDS = 300.0


def process_identity(pid, channel, conversation_id):
    try:
        parts = [item for item in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0") if item]
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        return None
    try:
        script = parts[parts.index(b"-c") + 1].decode(errors="replace")
    except (ValueError, IndexError):
        return None
    channel_bytes = channel.encode()
    conversation_bytes = conversation_id.encode()
    if MARKER in script:
        if len(parts) < 4 or parts[-4] != channel_bytes or parts[-3] != conversation_bytes:
            return None
        kind = "v2"
    else:
        legacy_tokens = (
            "from websockets.asyncio.client import connect",
            "/sockets/bash-events",
            "session_api_key",
            "timeout_seconds = float(sys.argv[3])",
        )
        if (
            any(token not in script for token in legacy_tokens)
            or len(parts) < 3
            or parts[-3] != channel_bytes
            or parts[-2] != conversation_bytes
        ):
            return None
        kind = "legacy"
    try:
        # Field 22 in /proc/<pid>/stat is the kernel start time. Splitting
        # after the final ')' handles process names containing whitespace.
        suffix = open(f"/proc/{pid}/stat", encoding="utf-8").read().rsplit(")", 1)[1]
        started = int(suffix.split()[19])
    except (FileNotFoundError, PermissionError, ProcessLookupError, ValueError, IndexError):
        return None
    return started, pid, kind


def matching_relays(channel, conversation_id):
    matches = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        identity = process_identity(int(entry), channel, conversation_id)
        if identity is not None:
            matches.append(identity)
    return sorted(matches)


def prune_excess_relays(channel, conversation_id):
    current_pid = os.getpid()
    matches = matching_relays(channel, conversation_id)
    excess = max(0, len(matches) - MAX_ACTIVE_PER_CHANNEL)
    for _started, pid, _kind in [item for item in matches if item[1] != current_pid][:excess]:
        # Re-read the command line immediately before signaling to avoid PID
        # reuse terminating an unrelated process.
        if process_identity(pid, channel, conversation_id) is None:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    return max(1, len(matching_relays(channel, conversation_id)))


def emit(relay_id, kind, **values):
    print(json.dumps({CONTROL_KEY: {"relay_id": relay_id, "kind": kind, **values}}), flush=True)


async def main():
    after_seq = int(sys.argv[1]) if sys.argv[1] else None
    channel = sys.argv[2]
    conversation_id = sys.argv[3]
    timeout_seconds = float(sys.argv[4])
    relay_id = sys.argv[5]
    active_count = prune_excess_relays(channel, conversation_id)
    emit(
        relay_id,
        "started",
        pid=os.getpid(),
        active_count=active_count,
        max_lifetime_seconds=MAX_LIFETIME_SECONDS,
    )
    agent_server_version = importlib.metadata.version("openhands-agent-server")
    if channel != "CONVERSATION":
        path = "/sockets/bash-events"
    elif agent_server_version.startswith("1.44."):
        # A pre-upgrade Runtime is immutable for the life of its Conversation.
        # OpenHands 1.44 formally exposes only the live events socket, so do
        # not pretend it supports an ordered durable replay on reconnect.
        if after_seq is not None:
            raise RuntimeError("OpenHands 1.44 does not support after_seq replay")
        path = f"/sockets/events/{conversation_id}"
    else:
        path = f"/sockets/session/{conversation_id}" + (
            f"?after_seq={after_seq}" if after_seq is not None else ""
        )
    deadline = time.monotonic() + MAX_LIFETIME_SECONDS
    async with connect(
        f"ws://127.0.0.1:8000{path}",
        open_timeout=10,
        ping_interval=20,
        ping_timeout=20,
        max_size=2 * 1024 * 1024,
    ) as upstream:
        # OpenHands 1.47 parses OH_SESSION_API_KEYS_0 first.  Retain the
        # legacy variable as a fallback for a Runtime image that predates it.
        session_api_key = os.environ.get("OH_SESSION_API_KEYS_0") or os.environ["SESSION_API_KEY"]
        await upstream.send(json.dumps({
            "type": "auth",
            "session_api_key": session_api_key,
        }))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                emit(relay_id, "stopping", reason="max_lifetime")
                return
            try:
                frame = await asyncio.wait_for(
                    upstream.recv(),
                    timeout=max(0.1, min(timeout_seconds, HEARTBEAT_SECONDS, remaining)),
                )
            except TimeoutError:
                emit(relay_id, "heartbeat", pid=os.getpid())
                continue
            except ConnectionClosed:
                emit(relay_id, "stopping", reason="upstream_closed")
                return
            if isinstance(frame, str):
                print(frame, flush=True)


asyncio.run(main())
"""

_RUNTIME_EVENT_RELAY_TERMINATE = r"""
import json
import os
import signal
import sys

MARKER = "FLOWWEAVE_EVENT_RELAY_V2"
pid = int(sys.argv[1])
channel = sys.argv[2]
conversation_id = sys.argv[3]
relay_id = sys.argv[4]
terminated = False
active_count = 0
try:
    parts = [item for item in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0") if item]
    script = parts[parts.index(b"-c") + 1].decode(errors="replace")
    owned = (
        MARKER in script
        and len(parts) >= 4
        and parts[-4] == channel.encode()
        and parts[-3] == conversation_id.encode()
        and parts[-1] == relay_id.encode()
    )
    if owned:
        os.kill(pid, signal.SIGTERM)
        terminated = True
except (FileNotFoundError, PermissionError, ProcessLookupError, ValueError, IndexError):
    pass
for entry in os.listdir("/proc"):
    if not entry.isdigit():
        continue
    try:
        candidate = [
            item for item in open(f"/proc/{entry}/cmdline", "rb").read().split(b"\0") if item
        ]
        candidate_script = candidate[candidate.index(b"-c") + 1].decode(errors="replace")
        if (
            MARKER in candidate_script
            and len(candidate) >= 4
            and candidate[-4] == channel.encode()
            and candidate[-3] == conversation_id.encode()
        ):
            active_count += 1
    except (FileNotFoundError, PermissionError, ProcessLookupError, ValueError, IndexError):
        pass
if terminated:
    active_count = max(0, active_count - 1)
print(json.dumps({"terminated": terminated, "active_count": active_count}), flush=True)
"""


async def _terminate_runtime_event_relay(
    configured: Settings,
    container_id: str,
    channel: str,
    conversation_id: str,
    relay_id: str,
    remote_pid: int,
) -> tuple[bool, int | None]:
    cleanup = await asyncio.create_subprocess_exec(
        configured.docker_binary,
        "exec",
        container_id,
        "/runtime/.venv/bin/python",
        "-u",
        "-c",
        _RUNTIME_EVENT_RELAY_TERMINATE,
        str(remote_pid),
        channel,
        conversation_id,
        relay_id,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=64 * 1024,
        env={"PATH": os.defpath},
    )
    try:
        stdout, _stderr = await asyncio.wait_for(cleanup.communicate(), timeout=3)
    except TimeoutError:
        cleanup.kill()
        await cleanup.wait()
        return False, None
    try:
        raw_result = cast(object, json.loads(stdout))
    except ValueError:
        return False, None
    if not isinstance(raw_result, dict):
        return False, None
    result = cast(dict[str, Any], raw_result)
    count = result.get("active_count")
    active_count = count if isinstance(count, int) and count >= 0 else None
    return result.get("terminated") is True, active_count


async def _runtime_event_stream(
    configured: Settings,
    container_id: str,
    channel: str,
    conversation_id: str,
    timeout_seconds: float,
    after_seq: int | None = None,
) -> AsyncIterator[bytes]:
    """Run the fixed relay inside one ownership-verified Runtime container."""

    relay_id = secrets.token_hex(16)
    started_at = time.monotonic()
    remote_pid: int | None = None
    active_count: int | None = None
    stop_reason = "consumer_closed"
    process = await asyncio.create_subprocess_exec(
        configured.docker_binary,
        "exec",
        container_id,
        "/runtime/.venv/bin/python",
        "-u",
        "-c",
        _RUNTIME_EVENT_RELAY,
        "" if after_seq is None else str(after_seq),
        channel,
        conversation_id,
        str(timeout_seconds),
        relay_id,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        # asyncio's default StreamReader limit is 64 KiB. OpenHands permits
        # WebSocket frames up to 2 MiB, so a valid single-line NDJSON event
        # (for example a large tool result) must not tear down the relay merely
        # because docker exec writes it as one line. Keep the same fail-closed
        # ceiling as the upstream WebSocket and the provider request boundary.
        limit=_MAX_REQUEST_BYTES,
        env={"PATH": os.defpath},
    )
    logger.info(
        "Runtime event relay starting container=%s conversation=%s channel=%s",
        container_id,
        conversation_id,
        channel,
    )
    assert process.stdout is not None
    try:
        while line := await process.stdout.readline():
            # The Runtime owns the JSON schema. Preserve only valid JSON objects
            # and normalize framing so one upstream event is one NDJSON record.
            try:
                raw_value = cast(object, json.loads(line))
            except ValueError:
                continue
            if isinstance(raw_value, dict):
                value = cast(dict[str, Any], raw_value)
                raw_control = cast(object, value.get(_RELAY_CONTROL_KEY))
                if isinstance(raw_control, dict):
                    control = cast(dict[str, Any], raw_control)
                    if control.get("relay_id") != relay_id:
                        yield (
                            json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
                            + b"\n"
                        )
                        continue
                    kind = control.get("kind")
                    if kind == "started":
                        pid = control.get("pid")
                        count = control.get("active_count")
                        if isinstance(pid, int) and pid > 1:
                            remote_pid = pid
                        if isinstance(count, int) and count >= 0:
                            active_count = count
                        logger.info(
                            "Runtime event relay started container=%s conversation=%s "
                            "channel=%s remote_pid=%s active_count=%s",
                            container_id,
                            conversation_id,
                            channel,
                            remote_pid,
                            active_count,
                        )
                    elif kind == "stopping" and isinstance(control.get("reason"), str):
                        stop_reason = str(control["reason"])
                    # PID, heartbeat and lifecycle controls are internal and
                    # must never appear as product conversation events.
                    continue
                yield json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        return_code = await process.wait()
        if return_code:
            stop_reason = f"relay_exit_{return_code}"
            if process.stderr is not None:
                await process.stderr.read()
            raise RuntimeError(f"Runtime event relay exited with {return_code}")
        if stop_reason == "consumer_closed":
            stop_reason = "relay_completed"
    except asyncio.CancelledError:
        stop_reason = "consumer_cancelled"
        raise
    finally:
        # Starlette cancels StreamingResponse producers with an AnyIO cancel
        # scope when the HTTP consumer disconnects.  Shield the bounded cleanup
        # so that cancellation cannot interrupt the remote PID termination and
        # leave the in-container relay behind.
        with CancelScope(shield=True):
            remote_terminated = False
            remaining_active_count: int | None = None
            if remote_pid is not None:
                try:
                    (
                        remote_terminated,
                        remaining_active_count,
                    ) = await _terminate_runtime_event_relay(
                        configured,
                        container_id,
                        channel,
                        conversation_id,
                        relay_id,
                        remote_pid,
                    )
                except (OSError, RuntimeError):
                    logger.warning(
                        "Runtime event relay remote cleanup failed container=%s "
                        "conversation=%s channel=%s remote_pid=%s",
                        container_id,
                        conversation_id,
                        channel,
                        remote_pid,
                        exc_info=True,
                    )
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=2)
                except TimeoutError:
                    process.kill()
                    await process.wait()
            logger.info(
                "Runtime event relay stopped container=%s conversation=%s channel=%s "
                "remote_pid=%s start_active_count=%s remaining_active_count=%s "
                "remote_terminated=%s reason=%s duration_ms=%d",
                container_id,
                conversation_id,
                channel,
                remote_pid,
                active_count,
                remaining_active_count,
                remote_terminated,
                stop_reason,
                int((time.monotonic() - started_at) * 1000),
            )


@dataclass(frozen=True)
class _RuntimeEventRelayKey:
    """One physical Runtime generation plus one native OpenHands channel."""

    resource_name: str
    resource_id: str
    container_id: str
    conversation_id: str
    channel: Literal["CONVERSATION", "BASH"]
    after_seq: int | None = None
    replay_nonce: str | None = None


_RELAY_SUBSCRIPTION_CLOSED = object()


@dataclass(eq=False)
class _RuntimeEventRelaySubscription:
    queue: asyncio.Queue[dict[str, Any] | object]
    closed: bool = False

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        # A waiting consumer needs a wake-up. A full queue is already sufficient:
        # it will observe ``closed`` before attempting its next read.
        if not self.queue.full():
            self.queue.put_nowait(_RELAY_SUBSCRIPTION_CLOSED)

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            if self.closed:
                return
            item = await self.queue.get()
            if item is _RELAY_SUBSCRIPTION_CLOSED or self.closed:
                return
            if isinstance(item, dict):
                yield item


class _RuntimeEventRelay:
    """Fan one owned ``docker exec`` relay out to bounded local subscribers."""

    def __init__(
        self,
        registry: _RuntimeEventRelayHubs,
        key: _RuntimeEventRelayKey,
        *,
        timeout_seconds: float,
        idle_grace_seconds: float,
        max_subscribers: int,
        subscriber_queue_size: int,
    ) -> None:
        self._registry = registry
        self.key = key
        self._timeout_seconds = timeout_seconds
        self._idle_grace_seconds = idle_grace_seconds
        self._max_subscribers = max_subscribers
        self._subscriber_queue_size = subscriber_queue_size
        self._subscribers: set[_RuntimeEventRelaySubscription] = set()
        self._idle_handle: asyncio.TimerHandle | None = None
        self._task = asyncio.create_task(self._fan_out())

    @property
    def finished(self) -> bool:
        return self._task.done()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> _RuntimeEventRelaySubscription:
        if self.finished:
            raise RuntimeError("cannot subscribe to a stopped Runtime relay")
        if len(self._subscribers) >= self._max_subscribers:
            raise DomainError(
                "RUNTIME_EVENT_RELAY_SUBSCRIBERS_EXHAUSTED",
                "The Runtime event stream has reached its subscriber limit",
                503,
                {"max_subscribers": self._max_subscribers},
            )
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None
        subscription = _RuntimeEventRelaySubscription(
            queue=asyncio.Queue(maxsize=self._subscriber_queue_size)
        )
        self._subscribers.add(subscription)
        return subscription

    def unsubscribe(self, subscription: _RuntimeEventRelaySubscription) -> None:
        subscription.close()
        self._subscribers.discard(subscription)
        self._schedule_idle_stop()

    def _schedule_idle_stop(self) -> None:
        if self._subscribers or self.finished or self._idle_handle is not None:
            return
        self._idle_handle = asyncio.get_running_loop().call_later(
            self._idle_grace_seconds, self._stop_if_idle
        )

    def _stop_if_idle(self) -> None:
        self._idle_handle = None
        if not self._subscribers and not self.finished:
            self._task.cancel()

    def _publish(self, event: dict[str, Any]) -> None:
        for subscription in tuple(self._subscribers):
            if subscription.closed:
                self._subscribers.discard(subscription)
                continue
            try:
                subscription.queue.put_nowait(event)
            except asyncio.QueueFull:
                # A slow consumer must reconnect from its official cursor. It
                # may never hold the shared relay or every other browser hostage.
                subscription.close()
                self._subscribers.discard(subscription)
        self._schedule_idle_stop()

    async def _fan_out(self) -> None:
        try:
            async for raw_event in _runtime_event_stream(
                self._registry.settings,
                self.key.container_id,
                self.key.channel,
                self.key.conversation_id,
                self._timeout_seconds,
                self.key.after_seq,
            ):
                try:
                    value = cast(object, json.loads(raw_event))
                except ValueError:
                    continue
                if isinstance(value, dict):
                    self._publish(cast(dict[str, Any], value))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning(
                "Runtime event relay hub stopped after upstream failure resource=%s "
                "conversation=%s channel=%s",
                self.key.resource_id,
                self.key.conversation_id,
                self.key.channel,
                exc_info=True,
            )
        finally:
            if self._idle_handle is not None:
                self._idle_handle.cancel()
                self._idle_handle = None
            for subscription in tuple(self._subscribers):
                subscription.close()
            self._subscribers.clear()
            await self._registry.discard(self)

    async def close(self) -> None:
        self.cancel()
        await asyncio.gather(self._task, return_exceptions=True)

    def cancel(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None
        for subscription in tuple(self._subscribers):
            subscription.close()
        self._subscribers.clear()
        self._task.cancel()


class _RuntimeEventRelayHubs:
    """Provider-local, generation-keyed relay registry with hard capacity limits."""

    def __init__(
        self,
        settings: Settings,
        *,
        max_hubs: int | None = None,
        max_subscribers: int | None = None,
        subscriber_queue_size: int | None = None,
        idle_grace_seconds: float | None = None,
    ) -> None:
        self.settings = settings
        self._max_hubs = max_hubs if max_hubs is not None else settings.runtime_relay_max_hubs
        self._max_subscribers = (
            max_subscribers
            if max_subscribers is not None
            else settings.runtime_relay_max_subscribers
        )
        self._subscriber_queue_size = (
            subscriber_queue_size
            if subscriber_queue_size is not None
            else settings.runtime_relay_subscriber_queue_size
        )
        self._idle_grace_seconds = (
            idle_grace_seconds
            if idle_grace_seconds is not None
            else settings.runtime_relay_idle_grace_seconds
        )
        self._hubs: dict[_RuntimeEventRelayKey, _RuntimeEventRelay] = {}
        self._lock = asyncio.Lock()

    async def subscribe(
        self, key: _RuntimeEventRelayKey, *, timeout_seconds: float
    ) -> tuple[_RuntimeEventRelay, _RuntimeEventRelaySubscription]:
        async with self._lock:
            # A replacement generation must never retain a relay for the
            # previous container. The old subscriber sockets are closed and
            # recover through their official REST cursor against the new
            # generation; the cancelled task performs its shielded remote
            # process cleanup before disappearing from the registry.
            for existing_key, existing_relay in tuple(self._hubs.items()):
                if (
                    existing_key != key
                    and existing_key.resource_name == key.resource_name
                    and existing_key.resource_id == key.resource_id
                    and existing_key.conversation_id == key.conversation_id
                    and existing_key.channel == key.channel
                    and existing_key.container_id != key.container_id
                ):
                    self._hubs.pop(existing_key, None)
                    existing_relay.cancel()
            relay = self._hubs.get(key)
            if relay is not None and relay.finished:
                self._hubs.pop(key, None)
                relay = None
            if relay is None:
                if len(self._hubs) >= self._max_hubs:
                    raise DomainError(
                        "RUNTIME_EVENT_RELAY_CAPACITY_EXHAUSTED",
                        "The Runtime event relay capacity is exhausted",
                        503,
                        {"max_hubs": self._max_hubs},
                    )
                relay = _RuntimeEventRelay(
                    self,
                    key,
                    timeout_seconds=timeout_seconds,
                    idle_grace_seconds=self._idle_grace_seconds,
                    max_subscribers=self._max_subscribers,
                    subscriber_queue_size=self._subscriber_queue_size,
                )
                self._hubs[key] = relay
            return relay, relay.subscribe()

    async def stream(
        self, key: _RuntimeEventRelayKey, *, timeout_seconds: float
    ) -> AsyncIterator[bytes]:
        """Compatibility helper for internal callers without HTTP status semantics."""

        relay, subscription = await self.subscribe(key, timeout_seconds=timeout_seconds)
        async for chunk in self.stream_subscription(relay, subscription):
            yield chunk

    async def stream_subscription(
        self, relay: _RuntimeEventRelay, subscription: _RuntimeEventRelaySubscription
    ) -> AsyncIterator[bytes]:
        try:
            async for event in subscription.events():
                yield json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        finally:
            relay.unsubscribe(subscription)

    async def discard(self, relay: _RuntimeEventRelay) -> None:
        async with self._lock:
            if self._hubs.get(relay.key) is relay:
                self._hubs.pop(relay.key, None)

    async def counts(self) -> tuple[int, int]:
        async with self._lock:
            return len(self._hubs), sum(hub.subscriber_count for hub in self._hubs.values())

    async def close(self) -> None:
        async with self._lock:
            relays = tuple(self._hubs.values())
            self._hubs.clear()
        await asyncio.gather(*(relay.close() for relay in relays), return_exceptions=True)


def _observation_dict(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    observation = cast(Any, value)
    return {
        "resource_id": observation.resource_id,
        "resource_name": observation.resource_name,
        "resource_identifier": observation.resource_identifier,
        "state": observation.state,
        "labels": observation.labels,
        "resource_type": observation.resource_type,
    }


def _usage_dict(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    usage = cast(Any, value)
    return {
        "cpu_usage_percent": usage.cpu_usage_percent,
        "memory_usage_bytes": usage.memory_usage_bytes,
        "storage_usage_bytes": usage.storage_usage_bytes,
        "storage_limit": usage.storage_limit,
    }


def _admin_container_usage(
    provider: DockerSandboxProvider, container_id: str
) -> dict[str, Any] | None:
    try:
        stats_raw = provider._run(  # pyright: ignore[reportPrivateUsage]
            [
                provider.settings.docker_binary,
                "stats",
                "--no-stream",
                "--format",
                "{{json .}}",
                container_id,
            ],
            timeout=10,
        )
        inspect_raw = provider._run(  # pyright: ignore[reportPrivateUsage]
            [
                provider.settings.docker_binary,
                "inspect",
                container_id,
                "--size",
                "--format",
                "{{json .}}",
            ],
            timeout=10,
        )
        return _usage_dict(
            DockerSandboxProvider._usage_from_local(  # pyright: ignore[reportPrivateUsage]
                stats_raw, inspect_raw
            )
        )
    except DomainError:
        return None


def _admin_managed_resource_usage(
    provider: DockerSandboxProvider, resource_name: str, resource_id: str
) -> dict[str, Any] | None:
    try:
        return _usage_dict(provider.usage(resource_name, resource_id))
    except DomainError:
        return None


def _populate_admin_usage(
    samples: list[tuple[dict[str, Any], Callable[[], dict[str, Any] | None]]],
    *,
    executor: ThreadPoolExecutor,
    budget_seconds: float = _ADMIN_OBSERVABILITY_USAGE_BUDGET_SECONDS,
) -> None:
    """Collect best-effort Docker usage without delaying the control-plane snapshot.

    Docker ``stats`` needs one subprocess per container.  A serial pass can easily
    exceed the Admin API's request deadline, making the otherwise healthy service
    inventory disappear entirely.  Keep the inventory authoritative while giving
    usage samples a bounded, concurrent collection window.
    """

    if not samples:
        return
    futures: dict[Future[dict[str, Any] | None], dict[str, Any]] = {}
    for row, reader in samples:
        try:
            futures[executor.submit(reader)] = row
        except RuntimeError:
            # Exhausted process resources must degrade only the individual sample,
            # never turn an observability read into a 500 response.
            row["usage"] = None
    if not futures:
        return
    completed, pending = wait(futures, timeout=budget_seconds)
    for future in completed:
        row = futures[future]
        try:
            row["usage"] = future.result()
        except Exception:  # observability must not hide the Compose inventory
            row["usage"] = None
    for future in pending:
        futures[future]["usage"] = None
        future.cancel()
    # Running Docker subprocesses have their own bounded timeout.  The shared,
    # process-level executor caps sampling threads across concurrent requests;
    # do not wait for a slow sample here because the caller must return before
    # the Admin API deadline.


def _populate_admin_usage_groups(
    groups: list[
        tuple[
            list[tuple[dict[str, Any], Callable[[], dict[str, Any] | None]]],
            ThreadPoolExecutor,
        ]
    ],
    *,
    budget_seconds: float = _ADMIN_OBSERVABILITY_USAGE_BUDGET_SECONDS,
) -> None:
    """Collect lower-priority sample classes in a shared bounded window."""

    futures: dict[Future[dict[str, Any] | None], dict[str, Any]] = {}
    for samples, executor in groups:
        for row, reader in samples:
            try:
                futures[executor.submit(reader)] = row
            except RuntimeError:
                row["usage"] = None
    if not futures:
        return
    completed, pending = wait(futures, timeout=budget_seconds)
    for future in completed:
        row = futures[future]
        try:
            row["usage"] = future.result()
        except Exception:  # observability must not hide the Compose inventory
            row["usage"] = None
    for future in pending:
        futures[future]["usage"] = None
        future.cancel()


def _admin_observability_snapshot(configured: Settings) -> dict[str, Any]:
    provider = DockerSandboxProvider(configured)
    service_rows: list[dict[str, Any]] = []
    service_usage_samples: list[tuple[dict[str, Any], Callable[[], dict[str, Any] | None]]] = []
    try:
        raw_services = provider._run(  # pyright: ignore[reportPrivateUsage]
            [
                configured.docker_binary,
                "ps",
                "--all",
                "--filter",
                "label=com.docker.compose.project=flowweave",
                "--format",
                "{{json .}}",
            ],
            timeout=10,
        )
        for line in raw_services.splitlines():
            try:
                item = cast(object, json.loads(line))
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            item = cast(dict[str, object], item)
            container_id = str(item.get("ID") or "")
            if not container_id:
                continue
            service = {
                "service": str(item.get("Names") or "unknown"),
                "container_id": container_id,
                "image": str(item.get("Image") or ""),
                "state": str(item.get("State") or "unknown").upper(),
                "status": str(item.get("Status") or ""),
                "usage": None,
            }
            service_rows.append(service)
            if str(item.get("State") or "").lower() == "running":
                service_usage_samples.append(
                    (
                        service,
                        lambda container_id=container_id: _admin_container_usage(
                            provider, container_id
                        ),
                    )
                )
    except DomainError:
        service_rows = []

    managed_resources: list[dict[str, Any]] = []
    agent_workspace_usage_samples: list[
        tuple[dict[str, Any], Callable[[], dict[str, Any] | None]]
    ] = []
    flow_run_usage_samples: list[tuple[dict[str, Any], Callable[[], dict[str, Any] | None]]] = []
    try:
        for observation in provider.list_managed():
            resource = {
                "resource_id": observation.resource_id,
                "resource_name": observation.resource_name,
                "container_id": observation.resource_identifier[:12],
                "state": observation.state,
                "kind": observation.labels.get("flowweave.kind"),
                "owner_type": observation.labels.get("flowweave.owner-type"),
                "owner_id": observation.labels.get("flowweave.owner-id"),
                "usage": None,
            }
            managed_resources.append(resource)
            if observation.labels.get("flowweave.kind") == "agent-runtime":
                sample = (
                    resource,
                    lambda resource_name=observation.resource_name,
                    resource_id=observation.resource_id: _admin_managed_resource_usage(
                        provider, resource_name, resource_id
                    ),
                )
                if observation.labels.get("flowweave.owner-type") == "AGENT_WORKSPACE":
                    agent_workspace_usage_samples.append(sample)
                else:
                    flow_run_usage_samples.append(sample)
    except DomainError:
        managed_resources = []
    # Managed Agent Runtime containers can also appear in the Compose list.
    # Sample them through their ownership-checked managed path only, rather
    # than issuing a second stats+inspect pair for the same container.
    managed_container_ids = {
        str(item["container_id"])[:12]
        for item in managed_resources
        if isinstance(item.get("container_id"), str) and item["container_id"]
    }
    service_usage_samples = [
        sample
        for sample in service_usage_samples
        if str(sample[0].get("container_id") or "")[:12] not in managed_container_ids
    ]
    # Docker may serialize concurrent stats reads internally.  Collect the
    # independent Agent Workspace Runtime first so busy FlowRun and Compose
    # samples cannot consume its only observation window; then spend only the
    # remaining part of that same bounded window on lower-priority samples.
    usage_started_at = time.monotonic()
    _populate_admin_usage(
        agent_workspace_usage_samples,
        executor=_ADMIN_OBSERVABILITY_AGENT_WORKSPACE_USAGE_EXECUTOR,
    )
    remaining_budget_seconds = max(
        0.0,
        _ADMIN_OBSERVABILITY_USAGE_BUDGET_SECONDS - (time.monotonic() - usage_started_at),
    )
    if remaining_budget_seconds > 0:
        _populate_admin_usage_groups(
            [
                (flow_run_usage_samples, _ADMIN_OBSERVABILITY_FLOW_RUN_USAGE_EXECUTOR),
                (service_usage_samples, _ADMIN_OBSERVABILITY_SERVICE_USAGE_EXECUTOR),
            ],
            budget_seconds=remaining_budget_seconds,
        )
    return {
        "available": True,
        "services": service_rows,
        "managed_resources": managed_resources,
    }


def _resource(
    payload: SandboxResourceWrite | ResponseCollectorResourceWrite,
) -> ManagedSandbox:
    resource_id = str(payload.id)
    expected_name = backend_name(
        resource_id,
        owner_type=payload.owner_type,
        owner_id=str(payload.owner_id),
    )
    legacy_name = backend_name(resource_id)
    if payload.backend_resource_name not in {expected_name, legacy_name}:
        raise DomainError("SANDBOX_NAME_INVALID", "Sandbox name is not deterministic", 422)
    return ManagedSandbox(
        id=resource_id,
        kind=payload.kind,
        owner_type=payload.owner_type,
        owner_id=str(payload.owner_id),
        backend="docker",
        backend_resource_name=payload.backend_resource_name,
        image_reference=payload.image_reference,
        runtime_allocation_id=(
            str(payload.spec.runtime_allocation_id)
            if isinstance(payload, (RuntimeProviderResourceWrite, ResponseCollectorResourceWrite))
            and payload.owner_type in {"FLOW_RUN", "FLOW_NODE_ATTEMPT"}
            and payload.spec.runtime_allocation_id is not None
            else None
        ),
        agent_workspace_allocation_id=(
            str(payload.spec.runtime_allocation_id)
            if isinstance(payload, (RuntimeProviderResourceWrite, ResponseCollectorResourceWrite))
            and payload.owner_type == "AGENT_WORKSPACE"
            and payload.spec.runtime_allocation_id is not None
            else None
        ),
        spec_json=payload.spec.model_dump(mode="json"),
        created_at=payload.created_at,
        hard_expires_at=payload.created_at,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    configured = (settings or Settings()).model_copy(update={"docker_controller_mode": "local"})
    _configure_runtime_provider_logging(configured.log_level)
    if len(configured.docker_controller_api_key) < 32:
        raise ValueError("DOCKER_CONTROLLER_API_KEY must contain at least 32 characters")
    if len(configured.docker_controller_worker_api_key) < 32:
        raise ValueError("DOCKER_CONTROLLER_WORKER_API_KEY must contain at least 32 characters")
    if configured.docker_controller_worker_api_key == configured.docker_controller_api_key:
        raise ValueError("Docker controller API and Worker keys must be different")
    terminals = _TerminalManager(
        idle_seconds=configured.docker_controller_terminal_idle_seconds,
        hard_ttl_seconds=configured.docker_controller_terminal_hard_ttl_seconds,
    )
    relay_hubs = _RuntimeEventRelayHubs(configured)
    browser_pool = BrowserFetchPool(configured.docker_binary)
    metrics = Metrics()
    # Docker control, image/dependency builds and best-effort observation have
    # materially different latency and failure modes. Never run them through
    # asyncio's shared default executor.
    control_executor = ThreadPoolExecutor(
        max_workers=2, thread_name_prefix="flowweave-runtime-provider-control"
    )
    browser_executor = ThreadPoolExecutor(
        max_workers=4, thread_name_prefix="flowweave-runtime-provider-browser"
    )
    build_executor = ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="flowweave-runtime-provider-build"
    )
    observe_executor = ThreadPoolExecutor(
        max_workers=2, thread_name_prefix="flowweave-runtime-provider-observe"
    )

    async def run_in_lane(
        executor: ThreadPoolExecutor, call: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Any:
        # Controller routes bind Settings in a ContextVar. Executor threads do
        # not inherit ContextVars, so snapshot the request context before
        # submitting work; otherwise synchronous Docker helpers fail only when
        # they call the compatibility get_settings() boundary in a lane.
        context = copy_context()
        return await asyncio.get_running_loop().run_in_executor(
            executor, lambda: context.run(call, *args, **kwargs)
        )

    async def run_control(call: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return await run_in_lane(control_executor, call, *args, **kwargs)

    async def run_build(call: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return await run_in_lane(build_executor, call, *args, **kwargs)

    async def run_observe(call: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return await run_in_lane(observe_executor, call, *args, **kwargs)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async def reaper() -> None:
            while True:
                await asyncio.sleep(30)
                await run_control(terminals.reap)
                await run_in_lane(browser_executor, browser_pool.reap)

        async def restore_runtime_client_networks() -> None:
            while True:
                try:
                    attached = await run_control(
                        DockerSandboxProvider(configured).reconcile_runtime_client_networks
                    )
                    if attached:
                        logger.info("restored %d Runtime client network attachments", attached)
                except DomainError as exc:
                    logger.warning(
                        "Runtime client network attachment reconciliation failed: %s", exc.code
                    )
                await asyncio.sleep(10)

        reaper_task = asyncio.create_task(reaper())
        network_task = asyncio.create_task(restore_runtime_client_networks())
        try:
            yield
        finally:
            reaper_task.cancel()
            network_task.cancel()
            await asyncio.gather(reaper_task, network_task, return_exceptions=True)
            await relay_hubs.close()
            await asyncio.to_thread(terminals.close_all)
            await asyncio.to_thread(browser_executor.shutdown, wait=True, cancel_futures=True)
            await asyncio.to_thread(browser_pool.close)
            await asyncio.to_thread(control_executor.shutdown, wait=True, cancel_futures=True)
            await asyncio.to_thread(build_executor.shutdown, wait=True, cancel_futures=True)
            await asyncio.to_thread(observe_executor.shutdown, wait=True, cancel_futures=True)

    app = FastAPI(title="FlowWeave Runtime Provider", version="1.0.0", lifespan=lifespan)

    @app.middleware("http")
    async def context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        token = bind_settings(configured)
        try:
            role = authorize_controller_request(configured, request.headers.get("Authorization"))
            if request.url.path not in {"/health", "/metrics"} and role is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "error": {
                            "code": "CONTROLLER_UNAUTHORIZED",
                            "message": "Controller authentication failed",
                            "details": {},
                        }
                    },
                )
            # Docker socket access is fail-closed. Every high-level operation
            # must be assigned explicitly to a principal before it can reach a
            # route handler; a newly added endpoint therefore starts denied.
            allowed_roles_by_path: dict[str, frozenset[str]] = {
                "/v1/sandboxes/ensure": frozenset({"api", "worker"}),
                "/v1/sandboxes/inspect": frozenset({"worker"}),
                "/v1/sandboxes/usage": frozenset({"api", "worker"}),
                "/v1/sandboxes/drain": frozenset({"worker"}),
                # API performs the user-authorized, synchronous physical cleanup
                # required before a FlowRun row can be permanently deleted.
                # The handler still verifies resource id, scope, and labels.
                "/v1/sandboxes/delete": frozenset({"api", "worker"}),
                "/v1/runtime-networks/delete": frozenset({"api", "worker"}),
                "/v1/sandboxes/list": frozenset({"worker"}),
                "/v1/admin/observability": frozenset({"admin_observer"}),
                "/v1/runtimes/services/list": frozenset({"admin_observer", "admin_controller"}),
                "/v1/runtimes/services/stop": frozenset({"admin_controller"}),
                "/v1/environments/remove-image": frozenset({"worker"}),
                # Worker resolves the platform-owned Agent Workspace image at
                # bootstrap; both roles still receive only digest provenance.
                "/v1/environments/resolve-base-image": frozenset({"api", "worker"}),
                "/v1/environments/remove-credentials": frozenset({"worker"}),
                # Both principals can encounter pre-ledger setup resources
                # during the bounded migration compatibility period. The
                # handler independently verifies legacy ownership labels.
                "/v1/environments/remove-legacy": frozenset({"api", "worker"}),
                # Publication is accepted by the API but the durable image build
                # runs from the Worker queue. Both principals must therefore use
                # this narrowly scoped operation; the handler still verifies the
                # managed setup resource, environment and manager scope.
                "/v1/environments/publish": frozenset({"api", "worker"}),
                "/v1/gates/execute": frozenset({"worker"}),
                "/v1/dependencies/build": frozenset({"worker"}),
                "/v1/plugins/resolve": frozenset({"worker"}),
                "/v1/plugins/resolve-marketplace": frozenset({"worker"}),
                "/v1/plugins/list-marketplace": frozenset({"api"}),
                # Both API (browser-facing reads) and Worker (durable wake-up
                # subscriptions) consume the native OpenHands event stream.
                # The handler still verifies manager scope and immutable
                # Runtime ownership before it reaches a container.
                "/v1/runtimes/events": frozenset({"api", "worker"}),
                "/v1/response-collector/collect": frozenset({"worker"}),
                "/v1/response-collector/ack": frozenset({"worker"}),
                "/v1/runtimes/validate-plugin": frozenset({"api"}),
                "/v1/browser/fetch": frozenset({"api"}),
                "/v1/terminals/start": frozenset({"api"}),
                "/v1/terminals/read": frozenset({"api"}),
                "/v1/terminals/write": frozenset({"api"}),
                "/v1/terminals/resize": frozenset({"api"}),
                "/v1/terminals/close": frozenset({"api"}),
                "/v1/terminals/destroy-session": frozenset({"api"}),
                "/v1/terminals/kill-pane": frozenset({"api"}),
            }
            if request.url.path not in {
                "/health",
                "/metrics",
            } and role not in allowed_roles_by_path.get(request.url.path, frozenset()):
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "CONTROLLER_FORBIDDEN",
                            "message": "The controller principal cannot use this operation",
                            "details": {},
                        }
                    },
                )
            request.state.controller_role = role
            content_length = request.headers.get("content-length")
            try:
                declared_too_large = (
                    content_length is not None and int(content_length) > _MAX_REQUEST_BYTES
                )
            except ValueError:
                declared_too_large = True
            body = bytearray()
            if not declared_too_large:
                async for chunk in request.stream():
                    body.extend(chunk)
                    if len(body) > _MAX_REQUEST_BYTES:
                        break
            if declared_too_large or len(body) > _MAX_REQUEST_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={
                        "error": {
                            "code": "CONTROLLER_REQUEST_TOO_LARGE",
                            "message": "Controller request body is too large",
                            "details": {"max_bytes": _MAX_REQUEST_BYTES},
                        }
                    },
                )
            # The decorator middleware uses Starlette's cached request wrapper;
            # restoring the bounded body lets the route parse it without a
            # second socket read.
            request.__dict__["_body"] = bytes(body)
            return await call_next(request)
        finally:
            reset_settings(token)

    @app.exception_handler(DomainError)
    async def domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            },
        )

    def check_scope(scope: str) -> None:
        if scope != configured.sandbox_manager_scope:
            raise DomainError("CONTROLLER_SCOPE_MISMATCH", "Manager scope is not allowed", 403)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics")
    async def metrics_endpoint() -> PlainTextResponse:  # pyright: ignore[reportUnusedFunction]
        attachment_count, session_count = terminals.counts()
        hub_count, subscriber_count = await relay_hubs.counts()
        metrics.gauge("flowweave_terminal_attachments", attachment_count)
        metrics.gauge("flowweave_terminal_sessions", session_count)
        metrics.gauge("flowweave_runtime_relay_hubs", hub_count)
        metrics.gauge("flowweave_runtime_relay_subscribers", subscriber_count)
        metrics.gauge("flowweave_runtime_relay_hub_capacity", configured.runtime_relay_max_hubs)
        return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4")

    @app.get("/v1/admin/observability")
    async def admin_observability(request: Request) -> dict[str, Any]:
        if cast(str, request.state.controller_role) != "admin_observer":
            raise DomainError("CONTROLLER_FORBIDDEN", "Observer access is required", 403)
        return await run_observe(_admin_observability_snapshot, configured)

    @app.post("/v1/sandboxes/ensure")
    async def ensure(request: Request, payload: SandboxResourceWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        role = cast(str, request.state.controller_role)
        allowed = (role == "api" and payload.kind in {"ENVIRONMENT_SETUP", "AGENT_RUNTIME"}) or (
            role == "worker" and payload.kind == "AGENT_RUNTIME"
        )
        if not allowed:
            raise DomainError(
                "CONTROLLER_FORBIDDEN",
                "The controller principal cannot create this sandbox kind",
                403,
            )
        runtime_secret_key = (
            payload.runtime_secret_key.get_secret_value()
            if isinstance(payload, RuntimeProviderResourceWrite)
            and payload.runtime_secret_key is not None
            else None
        )
        # Every Docker SDK/subprocess operation is synchronous. Keeping it
        # off the ASGI loop is essential: a slow daemon operation for one
        # Runtime must not make this Provider fail its health check and take
        # unrelated Conversation or terminal requests down with it.
        observation = await run_control(
            DockerSandboxProvider(configured).ensure_running,
            _resource(payload),
            runtime_secret_key=runtime_secret_key,
        )
        return cast(dict[str, Any], _observation_dict(observation))

    @app.post("/v1/sandboxes/inspect")
    async def inspect(payload: SandboxNameWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        if not payload.resource_name.startswith("fw-sbx-"):
            raise DomainError("SANDBOX_NAME_INVALID", "Sandbox name is not allowed", 422)
        observation = await run_observe(
            DockerSandboxProvider(configured).inspect, payload.resource_name
        )
        return {"observation": _observation_dict(observation)}

    @app.post("/v1/sandboxes/usage")
    async def usage(payload: SandboxDeleteWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        usage = await run_observe(
            DockerSandboxProvider(configured).usage,
            payload.resource_name,
            str(payload.resource_id),
        )
        return {"usage": _usage_dict(usage)}

    @app.post("/v1/sandboxes/delete")
    async def delete(payload: SandboxDeleteWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        await run_control(
            DockerSandboxProvider(configured).delete_expected,
            payload.resource_name,
            str(payload.resource_id),
            network_owner_id=(
                str(payload.network_owner_id) if payload.network_owner_id is not None else None
            ),
            remove_network=payload.remove_network,
        )
        return {"deleted": True}

    @app.post("/v1/runtime-networks/delete")
    async def delete_runtime_network(payload: RuntimeNetworkDeleteWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        await run_control(
            DockerSandboxProvider(configured).delete_flow_run_runtime_network,
            str(payload.flow_run_id),
        )
        return {"deleted": True}

    @app.post("/v1/sandboxes/drain")
    async def _drain(payload: SandboxDeleteWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        result = await run_control(
            DockerSandboxProvider(configured).drain_expected,
            payload.resource_name,
            str(payload.resource_id),
        )
        return {"graceful": result.graceful, "stopped": result.stopped}

    @app.post("/v1/runtimes/services/list")
    async def list_runtime_services(payload: RuntimeServiceScanWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        provider = DockerSandboxProvider(configured)
        observation = await run_observe(provider.inspect, payload.resource_name)
        if observation is None:
            return {"services": []}
        provider._verify_owner(
            observation, str(payload.resource_id), configured.sandbox_manager_scope
        )
        raw = await run_observe(
            provider._run,
            [
                configured.docker_binary,
                "exec",
                observation.resource_identifier,
                "/runtime/.venv/bin/python",
                "-c",
                _LIST_LISTENING_PROCESSES,
            ],
            timeout=15,
        )
        try:
            services = json.loads(raw)
        except ValueError as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service scan data", 502
            ) from exc
        if not isinstance(services, list):
            raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service scan data", 502)
        return {"services": services}

    @app.post("/v1/runtimes/services/stop")
    async def stop_runtime_service(payload: RuntimeServiceStopWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        provider = DockerSandboxProvider(configured)
        observation = await run_observe(provider.inspect, payload.resource_name)
        if observation is None:
            return {"stopped": False}
        provider._verify_owner(
            observation, str(payload.resource_id), configured.sandbox_manager_scope
        )
        raw = await run_control(
            provider._run,
            [
                configured.docker_binary,
                "exec",
                observation.resource_identifier,
                "/runtime/.venv/bin/python",
                "-c",
                _STOP_LISTENING_PROCESS,
                str(payload.pid),
                payload.started_ticks,
                "" if payload.process_group_id is None else str(payload.process_group_id),
            ],
            timeout=20,
        )
        try:
            result = json.loads(raw)
        except ValueError as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service stop data", 502
            ) from exc
        if not isinstance(result, dict) or not isinstance(result.get("stopped"), bool):
            raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service stop data", 502)
        return {"stopped": result["stopped"]}

    @app.post("/v1/sandboxes/list")
    async def list_sandboxes(payload: ScopedRequest) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        return {
            "observations": [
                _observation_dict(item)
                for item in await run_observe(DockerSandboxProvider(configured).list_managed)
            ]
        }

    @app.post("/v1/environments/remove-image")
    async def remove_image(payload: RemoveImageWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        if not payload.reference.startswith("flowweave/environment-"):
            raise DomainError("ENVIRONMENT_IMAGE_INVALID", "Image tag is not managed", 422)
        await run_control(
            environments_docker.remove_image,
            payload.reference,
            expected_digest=payload.expected_digest,
            environment_id=str(payload.environment_id),
            version_id=str(payload.version_id),
            version_no=payload.version_no,
        )
        return {"deleted": True}

    @app.post("/v1/environments/resolve-base-image")
    async def _resolve_base_image(payload: ResolveBaseImageWrite) -> dict[str, str]:
        check_scope(payload.manager_scope)
        reference, digest = await run_observe(
            environments_docker.resolve_setup_image, payload.reference
        )
        return {"reference": reference, "digest": digest}

    @app.post("/v1/environments/remove-credentials")
    async def remove_credentials(payload: EnvironmentCredentialsWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        await run_control(
            DockerSandboxProvider(configured).delete_environment_credentials,
            str(payload.environment_id),
        )
        return {"deleted": True}

    @app.post("/v1/environments/remove-legacy")
    async def remove_legacy(payload: LegacyRemoveWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        await run_control(
            environments_docker.remove_legacy_setup_container,
            payload.resource_name,
            environment_id=str(payload.environment_id),
        )
        return {"deleted": True}

    @app.post("/v1/environments/publish")
    async def publish(payload: PublishImageWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)

        def publish_image() -> Any:
            container_id = environments_docker.resolve_setup_container(
                payload.resource_name,
                sandbox_id=str(payload.resource_id),
                environment_id=str(payload.environment_id),
            )
            return environments_docker.publish_container(
                container_id,
                environment_id=str(payload.environment_id),
                version_id=str(payload.version_id),
                version_no=payload.version_no,
                base_image_reference=payload.base_image_reference,
                base_image_digest=payload.base_image_digest,
                runtime_capabilities=tuple(payload.runtime_capabilities),
            )

        image = await run_build(publish_image)
        return {"reference": image.reference, "digest": image.digest, "manifest": image.manifest}

    @app.post("/v1/gates/execute")
    async def gate(payload: GateExecuteWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        sandbox = DockerSandbox(
            configured.sandbox_image_python,
            configured.sandbox_image_javascript,
            docker_binary=configured.docker_binary,
            manager_scope=configured.sandbox_manager_scope,
            cleanup_grace_seconds=configured.sandbox_orphan_grace_seconds,
            storage_size=configured.sandbox_storage_size,
        )
        result = await run_build(
            sandbox.execute,
            cast(Any, payload.language),
            payload.code,
            payload.context,
            payload.timeout_seconds,
        )
        return {
            "status": result.status,
            "result": result.result,
            "error": result.error,
            "log": result.log,
        }

    @app.post("/v1/dependencies/build")
    async def dependencies(payload: DependencyBuildWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        builder = DockerDependencyBuilder(
            configured.dependency_builder_image,
            docker_binary=configured.docker_binary,
            manager_scope=configured.sandbox_manager_scope,
            timeout_seconds=configured.dependency_builder_timeout_seconds,
            cleanup_grace_seconds=configured.sandbox_orphan_grace_seconds,
            storage_size=configured.sandbox_storage_size,
            network_pool=configured.flowweave_runtime_network_pool,
            network_prefix=configured.flowweave_runtime_network_prefix,
        )
        bundle = await run_build(builder.build, payload.dependencies)
        return {
            "content_base64": base64.b64encode(bundle.content).decode(),
            "manifest": bundle.manifest,
        }

    async def resolve_plugin(payload: PluginResolveWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        resolver = DockerPluginResolver(
            configured.plugin_resolver_image,
            allowed_hosts=configured_plugin_hosts(configured),
            docker_binary=configured.docker_binary,
            manager_scope=configured.sandbox_manager_scope,
            timeout_seconds=configured.plugin_resolver_timeout_seconds,
            cleanup_grace_seconds=configured.sandbox_orphan_grace_seconds,
            storage_size=configured.sandbox_storage_size,
            network_pool=configured.flowweave_runtime_network_pool,
            network_prefix=configured.flowweave_runtime_network_prefix,
        )
        bundle = await run_build(
            resolver.resolve,
            PluginResolveRequest(payload.source, payload.commit, payload.repo_path),
        )
        return {
            "content_base64": base64.b64encode(bundle.content).decode(),
            "resolved_commit": bundle.resolved_commit,
            "report": bundle.report,
        }

    app.add_api_route(
        "/v1/plugins/resolve",
        resolve_plugin,
        methods=["POST"],
    )

    async def resolve_marketplace_plugin(
        payload: MarketplacePluginResolveWrite,
    ) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        resolver = DockerPluginResolver(
            configured.plugin_resolver_image,
            allowed_hosts=configured_plugin_hosts(configured),
            docker_binary=configured.docker_binary,
            manager_scope=configured.sandbox_manager_scope,
            timeout_seconds=configured.plugin_resolver_timeout_seconds,
            cleanup_grace_seconds=configured.sandbox_orphan_grace_seconds,
            storage_size=configured.sandbox_storage_size,
            network_pool=configured.flowweave_runtime_network_pool,
            network_prefix=configured.flowweave_runtime_network_prefix,
        )
        bundle = await run_build(
            resolver.resolve_marketplace_plugin,
            MarketplacePluginResolveRequest(
                payload.source, payload.commit, payload.repo_path, payload.plugin_name
            ),
        )
        return {
            "content_base64": base64.b64encode(bundle.content).decode(),
            "resolved_source": bundle.resolved_source,
            "resolved_commit": bundle.resolved_commit,
            "resolved_repo_path": bundle.resolved_repo_path,
            "report": bundle.report,
        }

    app.add_api_route(
        "/v1/plugins/resolve-marketplace",
        resolve_marketplace_plugin,
        methods=["POST"],
    )

    async def list_marketplace(payload: MarketplaceCatalogWrite) -> dict[str, object]:
        check_scope(payload.manager_scope)
        resolver = DockerPluginResolver(
            configured.plugin_resolver_image,
            allowed_hosts=configured_plugin_hosts(configured),
            docker_binary=configured.docker_binary,
            manager_scope=configured.sandbox_manager_scope,
            timeout_seconds=configured.plugin_resolver_timeout_seconds,
            cleanup_grace_seconds=configured.sandbox_orphan_grace_seconds,
            storage_size=configured.sandbox_storage_size,
            network_pool=configured.flowweave_runtime_network_pool,
            network_prefix=configured.flowweave_runtime_network_prefix,
        )
        return await run_build(
            resolver.list_marketplace,
            MarketplaceCatalogRequest(payload.source, payload.commit, payload.repo_path),
        )

    app.add_api_route(
        "/v1/plugins/list-marketplace",
        list_marketplace,
        methods=["POST"],
    )

    @app.post("/v1/response-collector/ack")
    async def response_collector_ack(payload: ResponseCollectorAckWrite) -> dict[str, Any]:
        from flowweave.modules.response_spaces.infrastructure.provider_collector import (
            acknowledge_events,
        )

        check_scope(payload.manager_scope)
        return await asyncio.to_thread(
            acknowledge_events, DockerSandboxProvider(configured),
            app_id=payload.app_id, sequences=payload.sequences,
        )

    @app.post("/v1/response-collector/collect")
    async def response_collector_collect(payload: ResponseCollectorWrite) -> dict[str, Any]:
        from flowweave.modules.response_spaces.infrastructure.provider_collector import collect_cycle

        check_scope(payload.manager_scope)
        check_scope(payload.resource.manager_scope)
        return await asyncio.to_thread(
            collect_cycle,
            DockerSandboxProvider(configured),
            _resource(payload.resource),
            app_id=payload.app_id,
            timeout_seconds=payload.timeout_seconds,
        )

    @app.post("/v1/runtimes/events")
    async def runtime_events(payload: RuntimeEventsWrite) -> StreamingResponse:
        check_scope(payload.manager_scope)
        try:
            container_id = await run_observe(
                inspect_owned_container,
                configured.docker_binary,
                payload.resource_name,
                str(payload.resource_id),
                expected_manager_scope=configured.sandbox_manager_scope,
                expected_kind="agent-runtime",
                timeout=10,
            )
        except DockerOwnershipError as exc:
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "The Runtime container is owned by another sandbox",
                409,
            ) from exc
        except DockerControlError as exc:
            raise DomainError(
                "SANDBOX_BACKEND_UNAVAILABLE",
                "The Runtime container could not be verified",
                503,
            ) from exc
        if container_id is None:
            raise DomainError(
                "SANDBOX_RESOURCE_MISSING",
                "The Runtime container no longer exists",
                409,
            )
        relay_key = _RuntimeEventRelayKey(
            resource_name=payload.resource_name,
            resource_id=str(payload.resource_id),
            container_id=container_id,
            conversation_id=payload.conversation_id,
            channel=payload.channel,
            after_seq=payload.after_seq,
            replay_nonce=payload.replay_nonce,
        )
        relay, subscription = await relay_hubs.subscribe(
            relay_key, timeout_seconds=payload.timeout_seconds
        )
        return StreamingResponse(
            relay_hubs.stream_subscription(relay, subscription),
            media_type="application/x-ndjson",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/v1/runtimes/validate-plugin")
    async def validate_runtime_plugin(payload: RuntimePluginValidationWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        expected_prefix = (
            f"/runtime/capabilities/nodes/plugin-probe-{payload.validation_id}/plugins/"
        )
        if not payload.plugin_path.startswith(expected_prefix):
            raise DomainError(
                "PLUGIN_TARGET_PATH_INVALID",
                "The Plugin path does not belong to this validation",
                422,
            )
        return await run_observe(
            validate_owned_runtime_plugin,
            configured,
            resource_name=payload.resource_name,
            resource_id=str(payload.resource_id),
            validation_id=str(payload.validation_id),
            plugin_path=payload.plugin_path,
        )

    @app.post("/v1/browser/fetch")
    async def browser_fetch(payload: BrowserFetchWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)

        def fetch() -> dict[str, Any]:
            try:
                container_id = inspect_owned_container(
                    configured.docker_binary,
                    payload.resource_name,
                    str(payload.resource_id),
                    expected_manager_scope=configured.sandbox_manager_scope,
                    expected_kind="agent-runtime",
                    timeout=30,
                )
            except DockerOwnershipError as exc:
                raise DomainError(
                    "AGENT_BROWSER_OWNERSHIP_MISMATCH",
                    "The Agent Runtime container is owned by another resource",
                    409,
                ) from exc
            except DockerControlError as exc:
                raise DomainError(
                    "AGENT_BROWSER_BACKEND_UNAVAILABLE",
                    "The Agent Runtime container could not be verified",
                    503,
                ) from exc
            if container_id is None:
                raise DomainError(
                    "AGENT_BROWSER_UNAVAILABLE",
                    "The Agent Runtime container no longer exists",
                    409,
                )
            return browser_pool.fetch(
                container_id,
                scheme=payload.scheme,
                port=payload.port,
                path=payload.path,
                query=payload.query,
            )

        return await run_in_lane(browser_executor, fetch)

    @app.post("/v1/terminals/start")
    async def terminal_start(payload: TerminalStartWrite) -> dict[str, str]:
        check_scope(payload.manager_scope)

        def start() -> str:
            # Setup terminals and Agent Workspace terminals use different
            # managed container kinds. Resolve both through their ownership
            # ledger, never by container name alone. Docker and PTY operations
            # are synchronous and must not block the Provider event loop.
            if payload.environment_id is not None:
                container_id = environments_docker.resolve_setup_container(
                    payload.resource_name,
                    sandbox_id=str(payload.resource_id),
                    environment_id=str(payload.environment_id),
                )
            else:
                try:
                    container_id = inspect_owned_container(
                        configured.docker_binary,
                        payload.resource_name,
                        str(payload.resource_id),
                        expected_manager_scope=configured.sandbox_manager_scope,
                        expected_kind="agent-runtime",
                        timeout=30,
                    )
                except DockerOwnershipError as exc:
                    raise DomainError(
                        "AGENT_TERMINAL_OWNERSHIP_MISMATCH",
                        "The Agent Runtime container is owned by another resource",
                        409,
                    ) from exc
                except DockerControlError as exc:
                    raise DomainError(
                        "AGENT_TERMINAL_BACKEND_UNAVAILABLE",
                        "The Agent Runtime container could not be verified",
                        503,
                    ) from exc
                if container_id is None:
                    raise DomainError(
                        "AGENT_TERMINAL_UNAVAILABLE",
                        "The Agent Runtime container no longer exists",
                        409,
                    )
            return terminals.start(
                container_id,
                payload.session_name,
                payload.rows,
                payload.columns,
                working_dir=(None if payload.environment_id is not None else payload.working_dir),
            )

        return {"terminal_id": await asyncio.to_thread(start)}

    @app.post("/v1/terminals/read")
    async def terminal_read(payload: TerminalIdWrite) -> dict[str, Any]:
        check_scope(payload.manager_scope)
        content, eof = await asyncio.to_thread(terminals.read, payload.terminal_id)
        return {"content_base64": base64.b64encode(content).decode(), "eof": eof}

    @app.post("/v1/terminals/write")
    async def terminal_write(payload: TerminalWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        try:
            content = base64.b64decode(payload.content_base64, validate=True)
        except ValueError as exc:
            raise DomainError("TERMINAL_INPUT_INVALID", "Terminal input is invalid", 422) from exc
        if len(content) > 65_536:
            raise DomainError("TERMINAL_INPUT_TOO_LARGE", "Terminal input is too large", 422)
        await asyncio.to_thread(terminals.write, payload.terminal_id, content)
        return {"written": True}

    @app.post("/v1/terminals/resize")
    async def terminal_resize(payload: TerminalResizeWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        await asyncio.to_thread(
            terminals.resize, payload.terminal_id, payload.rows, payload.columns
        )
        return {"resized": True}

    @app.post("/v1/terminals/close")
    async def terminal_close(payload: TerminalIdWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)
        await asyncio.to_thread(terminals.close, payload.terminal_id)
        return {"closed": True}

    @app.post("/v1/terminals/destroy-session")
    async def terminal_destroy_session(payload: TerminalSessionWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)

        def destroy() -> None:
            try:
                container_id = inspect_owned_container(
                    configured.docker_binary,
                    payload.resource_name,
                    str(payload.resource_id),
                    expected_manager_scope=configured.sandbox_manager_scope,
                    expected_kind="agent-runtime",
                    timeout=30,
                )
            except DockerOwnershipError as exc:
                raise DomainError(
                    "AGENT_TERMINAL_OWNERSHIP_MISMATCH",
                    "The Agent Runtime container is owned by another resource",
                    409,
                ) from exc
            except DockerControlError as exc:
                raise DomainError(
                    "AGENT_TERMINAL_BACKEND_UNAVAILABLE",
                    "The Agent Runtime container could not be verified",
                    503,
                ) from exc
            if container_id is None:
                raise DomainError(
                    "AGENT_TERMINAL_UNAVAILABLE",
                    "The Agent Runtime container no longer exists",
                    409,
                )
            terminals.destroy_session(container_id, payload.session_name)

        await asyncio.to_thread(destroy)
        return {"destroyed": True}

    @app.post("/v1/terminals/kill-pane")
    async def terminal_kill_pane(payload: TerminalSessionWrite) -> dict[str, bool]:
        check_scope(payload.manager_scope)

        def kill_pane() -> None:
            try:
                container_id = inspect_owned_container(
                    configured.docker_binary,
                    payload.resource_name,
                    str(payload.resource_id),
                    expected_manager_scope=configured.sandbox_manager_scope,
                    expected_kind="agent-runtime",
                    timeout=30,
                )
            except DockerOwnershipError as exc:
                raise DomainError(
                    "AGENT_TERMINAL_OWNERSHIP_MISMATCH",
                    "The Agent Runtime container is owned by another resource",
                    409,
                ) from exc
            except DockerControlError as exc:
                raise DomainError(
                    "AGENT_TERMINAL_BACKEND_UNAVAILABLE",
                    "The Agent Runtime container could not be verified",
                    503,
                ) from exc
            if container_id is None:
                raise DomainError(
                    "AGENT_TERMINAL_UNAVAILABLE",
                    "The Agent Runtime container no longer exists",
                    409,
                )
            environments_docker.kill_terminal_pane(container_id, payload.session_name)

        await asyncio.to_thread(kill_pane)
        return {"closed": True}

    # FastAPI retains these callables through the registered routes/handlers.
    # Explicitly access them so strict static analysis recognizes that use.
    _registered = (
        context,
        domain_error,
        health,
        ensure,
        inspect,
        browser_fetch,
        delete,
        _drain,
        list_sandboxes,
        remove_image,
        _resolve_base_image,
        remove_credentials,
        remove_legacy,
        publish,
        gate,
        dependencies,
        runtime_events,
        validate_runtime_plugin,
        terminal_start,
        terminal_read,
        terminal_write,
        terminal_resize,
        terminal_close,
        terminal_destroy_session,
    )
    del _registered
    return app


__all__ = ("create_app",)

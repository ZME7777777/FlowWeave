from __future__ import annotations

import re
from ipaddress import IPv4Network
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process configuration; created once by a bootstrap entrypoint."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        populate_by_name=True,
    )

    app_env: str = "development"
    log_level: str = "INFO"
    public_base_url: str = "http://localhost:5173"
    # Explicitly pinned catalog version and trusted endpoint, configured together.
    agent_history_mcp_capability_version_id: str = ""
    agent_history_mcp_url: str = ""
    # Explicit opt-in for new direct sessions; existing bindings never inherit it.
    agent_workspace_runtime_protocol_profile: Literal[
        "OH_FW_V1", "OH_FW_V3", "OH_FW_V4", "OH_FW_V5"
    ] = "OH_FW_V1"
    agent_child_gateway_base_url: str = ""
    # Hindsight is an internal, Talos-owned memory service.  The browser
    # and OpenHands Runtime never receive this endpoint or its credential.
    # Leaving the URL empty keeps memory ingestion disabled until the service
    # has been explicitly deployed and configured.
    hindsight_api_url: str = ""
    hindsight_api_key: str = ""
    hindsight_sync_seconds: int = Field(default=60, ge=10, le=3_600)
    hindsight_sync_batch_size: int = Field(default=5, ge=1, le=50)
    # Runtime-reachable origin plus deployment prefix of this platform (for example
    # "http://platform.internal:3000/flowweave"). The platform-managed Case MCP
    # versions are installed from it, so no version id is configured by hand.
    platform_mcp_base_url: str = ""

    database_url: str = "postgresql+psycopg://flowweave:flowweave_dev@localhost:55432/flowweave"
    pool_size: int = Field(default=10, ge=1, le=100)
    pool_max_overflow: int = Field(default=0, ge=0, le=20)
    database_pool_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    blocking_pool_size: int = Field(default=4, ge=1, le=16)
    blocking_pool_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    # Whole API response budgets include admission and all sequential reads.
    hydration_read_timeout_seconds: float = Field(default=10.0, gt=0, le=14)
    runtime_event_read_timeout_seconds: float = Field(default=8.0, gt=0, le=14)
    # Older conversation pages are best-effort browser prefetch. Keep them on
    # a separate, deliberately tiny lane so they cannot consume the Runtime
    # state-read connections that restore a live conversation after reload.
    history_read_pool_size: int = Field(default=1, ge=1, le=4)
    # Terminal reads may block for the lifetime of a browser attachment. Keep
    # them out of the default asyncio executor and cap them independently from
    # interactive Runtime hydration and recovery controls.
    terminal_stream_pool_size: int = Field(default=4, ge=1, le=32)
    statement_timeout_ms: int = Field(default=30_000, ge=100)

    credentials_master_key: str = ""
    talos_admin_password: str = Field(
        default="",
        validation_alias=AliasChoices(
            "TALOS_ADMIN_PASSWORD",
            "FLOWWEAVE_ADMIN_PASSWORD",
            "talos_admin_password",
            "flowweave_admin_password",
        ),
    )
    talos_user_password: str = Field(
        default="",
        validation_alias=AliasChoices(
            "TALOS_USER_PASSWORD",
            "FLOWWEAVE_USER_PASSWORD",
            "talos_user_password",
            "flowweave_user_password",
        ),
    )
    auth_provider: str = "local"
    ldap_url: str = ""
    ldap_base_dn: str = ""
    ldap_search_bind_dn: str = ""
    ldap_search_bind_password: str = ""
    ldap_user_search_filter: str = "(uid={uid})"
    ldap_user_list_filter: str = "(uid=*)"
    ldap_start_tls: bool = True
    ldap_tls_ca_cert_file: str = ""
    ldap_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    ldap_receive_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    lark_api_base_url: str = "https://open.feishu.cn"

    runtime_adapter: str = "openhands"
    # Transitional switch used only until synchronous orchestration is removed.
    execution_mode: str = "worker"
    runtime_poll_seconds: float = Field(default=1.0, gt=0)
    # A single Agent Server generation can host many Conversations. Cap
    # formal state/event/readiness reads per generation before they consume
    # the process-wide HTTP pool or blocking read lanes.
    runtime_read_per_runtime_concurrency: int = Field(default=2, ge=1, le=16)
    runtime_read_slot_timeout_seconds: float = Field(default=1.0, gt=0, le=5)
    # Display reads keep their shorter wait when formal recovery waits longer.
    runtime_auxiliary_read_slot_timeout_seconds: float = Field(default=0.25, gt=0, le=5)
    # Full-text conversation searches are background work. Keep at most one
    # native scan active for one Runtime, yielding between pages whenever a
    # hydration read is active. Each queue/page wait is bounded at five minutes.
    runtime_background_search_per_runtime_concurrency: int = Field(default=1, ge=1, le=4)
    runtime_background_search_slot_timeout_seconds: float = Field(default=300.0, gt=0, le=300)
    runtime_background_search_page_timeout_seconds: float = Field(default=300.0, gt=0, le=300)
    # Conversation search intentionally has no page, hit, or workspace-wide
    # result cap. It progresses through the complete native EventLog at low
    # priority; the per-Runtime bulkhead keeps that exhaustive work from
    # competing with browser hydration.
    runtime_wakeup_timeout_seconds: float = Field(default=10.0, gt=0, le=25)
    runtime_wakeup_backoff_max_seconds: float = Field(default=30.0, gt=0, le=300)
    sse_event_batch_size: int = Field(default=100, ge=1, le=500)
    sse_heartbeat_seconds: float = Field(default=15.0, gt=0, le=120)
    sse_max_subscribers: int = Field(default=256, ge=1, le=4096)
    sse_subscriber_queue_size: int = Field(default=8, ge=1, le=128)
    runtime_relay_max_hubs: int = Field(default=128, ge=1, le=1024)
    runtime_relay_max_subscribers: int = Field(default=8, ge=1, le=64)
    runtime_relay_subscriber_queue_size: int = Field(default=32, ge=1, le=256)
    runtime_relay_idle_grace_seconds: float = Field(default=300.0, gt=0, le=3600)
    rate_limit_redis_url: str = ""
    rate_limit_read_requests_per_minute: int = Field(default=600, ge=1, le=50_000)
    rate_limit_user_requests_per_minute: int = Field(default=120, ge=1, le=10_000)
    rate_limit_conversation_messages_per_minute: int = Field(default=60, ge=1, le=1_000)
    openhands_session_api_key: str = "flowweave-internal"
    openhands_workspace_root: Path = Path("/workspaces")
    # Uploaded executable capability assets are mounted separately from the
    # writable node workspace. Keep this path outside openhands_workspace_root
    # so workspace-controlled symlinks cannot influence the mount target.
    openhands_managed_assets_root: Path = Path("/runtime/capabilities")
    # The Docker controller mounts the host workspace root read-only here so it
    # can validate FlowRun allocation ownership before asking the daemon to
    # bind the corresponding host paths.
    flow_run_runtime_validation_root: Path = Path("")
    # Absolute path as seen by the Docker daemon. Runtime Provider pairs this
    # with flow_run_runtime_validation_root instead of inspecting a shared
    # source container to discover host mounts.
    runtime_host_workspace_root: Path = Path("")
    # Optional immutable Maven root on the Docker host. When configured, the
    # Runtime Provider validates and bind-mounts this root read-only into each
    # dynamic Runtime at the same absolute path. It contains both Repository
    # and conf/settings.xml so Maven can retain the configured localRepository.
    maven_shared_host_root: Path = Path("")
    # Optional SSH endpoint used by JetBrains Gateway/IDEA to open the
    # persistent workspace on the Docker host. The endpoint is deliberately
    # separate from Runtime containers, which may be replaced at any time.
    ide_ssh_host: str = ""
    ide_ssh_user: str = ""
    ide_ssh_port: int = Field(default=22, ge=1, le=65_535)
    conversation_limit_per_flow_run: int = Field(default=20, ge=1, le=100)
    conversation_message_max_chars: int = Field(default=20_000, ge=1, le=100_000)
    # OpenHands Task is intentionally blocking and has no native wall-clock
    # timeout. Talos watches the formal TaskAction/AgentError identities
    # and replaces the owned Runtime generation if this deadline is exceeded.
    agent_task_timeout_seconds: int = Field(default=600, ge=30, le=3600)
    artifact_backend: str = "local"
    artifact_root: Path = Path("./var/artifacts")
    artifact_s3_bucket: str = ""
    artifact_s3_prefix: str = "flowweave"
    artifact_s3_region: str = "us-east-1"
    artifact_s3_endpoint_url: str = ""
    artifact_s3_access_key: str = ""
    artifact_s3_secret_key: str = ""
    workspace_root: Path = Path("./var/workspaces")
    inline_artifact_limit: int = Field(default=65_536, ge=0)
    # An automatic output repair may legitimately produce the initial output
    # plus three remediated revisions. More Runtime versions for one Attempt
    # field inside this bounded window indicate a projection loop, not new
    # user work, and must stop before growing the append-only Artifact log.
    runtime_output_version_window_seconds: int = Field(default=600, ge=60, le=86_400)
    runtime_output_version_limit: int = Field(default=4, ge=1, le=50)

    capability_import_ttl_seconds: int = Field(default=900, ge=60)
    seed_demo: bool = False
    worker_id: str = ""
    worker_concurrency: int = Field(default=8, ge=1, le=64)
    # Optional title, search and capability preparation work has its own small
    # executor and SQL connection lane in Worker processes. This preserves
    # Runtime progression and recovery capacity when helpers are backlogged.
    auxiliary_task_worker_concurrency: int = Field(default=1, ge=1, le=4)
    # Formal OpenHands polling can block on an unhealthy Runtime. Keep its
    # executor and database pool deliberately separate from Runtime control
    # work so one stalled read cannot consume provision/recovery capacity.
    runtime_poll_worker_concurrency: int = Field(default=2, ge=1, le=16)
    task_lease_seconds: int = Field(default=30, ge=5)
    task_heartbeat_seconds: int = Field(default=10, ge=1)
    # Lease renewals use short, independent connections. Bound their global
    # Worker concurrency so many stalled tasks cannot fan out into a database
    # connection surge merely to retain their leases.
    task_heartbeat_concurrency: int = Field(default=2, ge=1, le=16)
    # The task ledger is an execution/audit window, not an unbounded event
    # store. Keep terminal rows long enough for operational diagnosis, then
    # reclaim them in small maintenance batches. Active and leased work is
    # never eligible for this retention policy.
    task_terminal_retention_days: int = Field(default=30, ge=1, le=3_650)
    task_terminal_cleanup_batch_size: int = Field(default=500, ge=1, le=5_000)
    task_terminal_cleanup_seconds: int = Field(default=86_400, ge=60, le=604_800)
    task_terminal_cleanup_backlog_seconds: int = Field(default=60, ge=5, le=3_600)

    sandbox_backend: str = "process"
    sandbox_image_python: str = "flowweave-sandbox-python:1"
    sandbox_image_javascript: str = "flowweave-sandbox-javascript:1"

    dependency_builder_backend: str = "disabled"
    dependency_builder_image: str = "flowweave-dependency-builder:1"
    dependency_builder_timeout_seconds: int = Field(default=300, ge=30, le=1800)
    plugin_resolver_backend: str = "disabled"
    plugin_resolver_image: str = "flowweave-openhands-runtime:1"
    plugin_resolver_timeout_seconds: int = Field(default=300, ge=30, le=1800)
    plugin_resolver_allowed_hosts: str = "github.com,gitlab.com"

    terminal_environment_backend: str = "disabled"
    terminal_environment_setup_image: str = "flowweave-openhands-runtime:1"
    openhands_runtime_builder_image: str = "flowweave-openhands-runtime:1"
    # The independent Agent Workspace resolves this platform-owned reference
    # to a digest at bootstrap, then Runtime generations use only that digest.
    agent_workspace_runtime_image: str = "flowweave-openhands-runtime:1"
    response_workspace_runtime_image: str = ""
    response_workspace_environment_version_id: str = ""
    response_collector_cli_profile: str = Field(
        default="", max_length=100, pattern=r"^[A-Za-z0-9_.-]*$"
    )
    response_collector_app_secret: SecretStr = SecretStr("")
    response_collector_app_id: str = ""
    response_collector_spool_root: str = ""
    # Keep the interactive Agent Workspace capacity independent from generic
    # Environment/FlowRun defaults. Existing deployments retain their current
    # capacity unless these dedicated settings are explicitly raised.
    agent_workspace_runtime_memory: str = "4g"
    agent_workspace_runtime_cpus: float = Field(default=3.0, gt=0, le=16)
    terminal_environment_session_ttl_seconds: int = Field(default=14_400, ge=300, le=86_400)
    terminal_environment_cleanup_seconds: int = Field(default=30, ge=5, le=3600)
    # OpenHands usage is an absolute, conversation-owned counter.  Reconcile it
    # periodically rather than waiting for a user to reopen a session, but keep
    # the cadence deliberately low so inactive historical sessions do not turn
    # into a polling load on every worker maintenance pass.
    usage_reconciliation_seconds: int = Field(default=300, ge=60, le=3600)
    usage_reconciliation_retry_seconds: int = Field(default=30, ge=5, le=300)
    usage_reconciliation_batch_size: int = Field(default=5, ge=1, le=50)
    sandbox_manager_scope: str = "flowweave-local"
    sandbox_reconcile_seconds: int = Field(default=30, ge=5, le=3600)
    sandbox_reconcile_batch_size: int = Field(default=50, ge=1, le=500)
    sandbox_orphan_grace_seconds: int = Field(default=300, ge=30, le=86_400)
    sandbox_runtime_idle_ttl_seconds: int = Field(default=3_600, ge=300, le=86_400)
    sandbox_runtime_hard_ttl_seconds: int = Field(default=86_400, ge=300, le=604_800)
    sandbox_runtime_network_mode: str = "isolated"
    # Docker's implicit address pools are shared by every application on a
    # host and are both small and implementation-defined. Keep Talos's
    # persistent control-plane bridges and future per-FlowRun bridges in
    # explicit, separately audited private ranges instead.
    talos_control_network_subnet: IPv4Network = Field(
        default=IPv4Network("10.250.0.0/24"),
        validation_alias=AliasChoices(
            "TALOS_CONTROL_NETWORK_SUBNET",
            "FLOWWEAVE_CONTROL_NETWORK_SUBNET",
            "talos_control_network_subnet",
            "flowweave_control_network_subnet",
        ),
    )
    talos_docker_control_network_subnet: IPv4Network = Field(
        default=IPv4Network("10.250.1.0/24"),
        validation_alias=AliasChoices(
            "TALOS_DOCKER_CONTROL_NETWORK_SUBNET",
            "FLOWWEAVE_DOCKER_CONTROL_NETWORK_SUBNET",
            "talos_docker_control_network_subnet",
            "flowweave_docker_control_network_subnet",
        ),
    )
    talos_runtime_network_pool: IPv4Network = Field(
        default=IPv4Network("10.251.0.0/16"),
        validation_alias=AliasChoices(
            "TALOS_RUNTIME_NETWORK_POOL",
            "FLOWWEAVE_RUNTIME_NETWORK_POOL",
            "talos_runtime_network_pool",
            "flowweave_runtime_network_pool",
        ),
    )
    talos_runtime_network_prefix: int = Field(
        default=28,
        ge=8,
        le=28,
        validation_alias=AliasChoices(
            "TALOS_RUNTIME_NETWORK_PREFIX",
            "FLOWWEAVE_RUNTIME_NETWORK_PREFIX",
            "talos_runtime_network_prefix",
            "flowweave_runtime_network_prefix",
        ),
    )
    sandbox_storage_size: str = "4g"
    terminal_environment_memory: str = "2g"
    terminal_environment_cpus: float = Field(default=2.0, gt=0, le=16)
    terminal_environment_pids_limit: int = Field(default=512, ge=32, le=4096)
    terminal_environment_max_active_sessions: int = Field(default=4, ge=1, le=64)
    terminal_environment_start_timeout_seconds: int = Field(default=300, ge=10, le=1800)
    terminal_environment_publish_timeout_seconds: int = Field(default=600, ge=30, le=3600)
    docker_binary: str = "docker"
    docker_controller_mode: str = "local"
    docker_controller_url: str = "http://runtime-provider:8090"
    docker_controller_api_key: str = ""
    docker_controller_worker_api_key: str = ""
    admin_runtime_observer_key: str = ""
    admin_runtime_controller_key: str = ""
    admin_control_api_key: str = ""
    docker_controller_terminal_idle_seconds: int = Field(default=1800, ge=60, le=86_400)
    docker_controller_terminal_hard_ttl_seconds: int = Field(default=28_800, ge=300, le=604_800)

    @model_validator(mode="after")
    def validate_production_secrets(self) -> Settings:
        if self.task_heartbeat_seconds >= self.task_lease_seconds:
            raise ValueError("TASK_HEARTBEAT_SECONDS must be less than TASK_LEASE_SECONDS")
        if self.runtime_wakeup_timeout_seconds >= self.task_lease_seconds:
            raise ValueError("RUNTIME_WAKEUP_TIMEOUT_SECONDS must be less than TASK_LEASE_SECONDS")
        if self.runtime_poll_worker_concurrency > self.worker_concurrency:
            raise ValueError("RUNTIME_POLL_WORKER_CONCURRENCY must not exceed WORKER_CONCURRENCY")
        if self.sandbox_backend not in {"process", "docker"}:
            raise ValueError("SANDBOX_BACKEND must be process or docker")
        if self.dependency_builder_backend not in {"disabled", "docker"}:
            raise ValueError("DEPENDENCY_BUILDER_BACKEND must be disabled or docker")
        if self.plugin_resolver_backend not in {"disabled", "docker"}:
            raise ValueError("PLUGIN_RESOLVER_BACKEND must be disabled or docker")
        if self.terminal_environment_backend not in {"disabled", "docker"}:
            raise ValueError("TERMINAL_ENVIRONMENT_BACKEND must be disabled or docker")
        if self.docker_controller_mode not in {"local", "remote"}:
            raise ValueError("DOCKER_CONTROLLER_MODE must be local or remote")
        if self.sandbox_runtime_idle_ttl_seconds > self.sandbox_runtime_hard_ttl_seconds:
            raise ValueError(
                "SANDBOX_RUNTIME_IDLE_TTL_SECONDS must not exceed SANDBOX_RUNTIME_HARD_TTL_SECONDS"
            )
        if self.sandbox_runtime_network_mode not in {"isolated", "egress"}:
            raise ValueError("SANDBOX_RUNTIME_NETWORK_MODE must be isolated or egress")
        network_plan = (
            self.talos_control_network_subnet,
            self.talos_docker_control_network_subnet,
            self.talos_runtime_network_pool,
        )
        if any(
            left.overlaps(right)
            for index, left in enumerate(network_plan)
            for right in network_plan[index + 1 :]
        ):
            raise ValueError(
                "TALOS_CONTROL_NETWORK_SUBNET, "
                "TALOS_DOCKER_CONTROL_NETWORK_SUBNET, and "
                "TALOS_RUNTIME_NETWORK_POOL must not overlap"
            )
        if self.talos_runtime_network_prefix <= self.talos_runtime_network_pool.prefixlen:
            raise ValueError(
                "TALOS_RUNTIME_NETWORK_PREFIX must be more specific than "
                "TALOS_RUNTIME_NETWORK_POOL"
            )
        storage_match = re.fullmatch(r"([1-9][0-9]*)([mMgG])", self.sandbox_storage_size)
        if storage_match is None:
            raise ValueError("SANDBOX_STORAGE_SIZE must be an integer followed by m or g")
        storage_bytes = int(storage_match.group(1)) * (
            1024**3 if storage_match.group(2).lower() == "g" else 1024**2
        )
        if not 128 * 1024**2 <= storage_bytes <= 100 * 1024**3:
            raise ValueError("SANDBOX_STORAGE_SIZE must be between 128m and 100g")
        docker_control_enabled = (
            self.terminal_environment_backend == "docker"
            or self.sandbox_backend == "docker"
            or self.dependency_builder_backend == "docker"
            or self.plugin_resolver_backend == "docker"
        )
        if docker_control_enabled and not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", self.sandbox_manager_scope
        ):
            raise ValueError(
                "SANDBOX_MANAGER_SCOPE must be a non-empty Docker-label-safe identifier "
                "when a Docker backend is enabled"
            )
        if docker_control_enabled and self.docker_controller_mode == "remote":
            if not self.docker_controller_url.startswith(("http://", "https://")):
                raise ValueError("DOCKER_CONTROLLER_URL must be an HTTP(S) URL")
            if len(self.docker_controller_api_key) < 32:
                raise ValueError(
                    "DOCKER_CONTROLLER_API_KEY must contain at least 32 characters "
                    "when remote Docker control is enabled"
                )
        if self.admin_runtime_observer_key and len(self.admin_runtime_observer_key) < 32:
            raise ValueError("ADMIN_RUNTIME_OBSERVER_KEY must contain at least 32 characters")
        if self.admin_runtime_observer_key and self.admin_runtime_observer_key in {
            self.docker_controller_api_key,
            self.docker_controller_worker_api_key,
        }:
            raise ValueError("ADMIN_RUNTIME_OBSERVER_KEY must differ from Docker controller keys")
        if self.admin_runtime_controller_key and len(self.admin_runtime_controller_key) < 32:
            raise ValueError("ADMIN_RUNTIME_CONTROLLER_KEY must contain at least 32 characters")
        if self.admin_runtime_controller_key and self.admin_runtime_controller_key in {
            self.admin_runtime_observer_key,
            self.docker_controller_api_key,
            self.docker_controller_worker_api_key,
        }:
            raise ValueError(
                "ADMIN_RUNTIME_CONTROLLER_KEY must be dedicated to Admin Runtime controls"
            )
        if self.admin_control_api_key and len(self.admin_control_api_key) < 32:
            raise ValueError("ADMIN_CONTROL_API_KEY must contain at least 32 characters")
        if self.admin_control_api_key and self.admin_control_api_key in {
            self.admin_runtime_observer_key,
            self.admin_runtime_controller_key,
            self.docker_controller_api_key,
            self.docker_controller_worker_api_key,
        }:
            raise ValueError("ADMIN_CONTROL_API_KEY must be dedicated to the Admin API")
        if self.runtime_adapter not in {"openhands", "mock"}:
            raise ValueError("RUNTIME_ADAPTER must be openhands or mock")
        if self.auth_provider not in {"local", "ldap"}:
            raise ValueError("AUTH_PROVIDER must be local or ldap")
        if self.auth_provider == "ldap":
            if not self.ldap_url.startswith(("ldap://", "ldaps://")):
                raise ValueError("LDAP_URL must use ldap:// or ldaps://")
            if not self.ldap_base_dn or "{uid}" not in self.ldap_user_search_filter:
                raise ValueError("LDAP_BASE_DN and LDAP_USER_SEARCH_FILTER with {uid} are required")
            if not self.ldap_search_bind_dn or not self.ldap_search_bind_password:
                raise ValueError("LDAP search bind credentials are required when LDAP is enabled")
        if self.rate_limit_redis_url and not self.rate_limit_redis_url.startswith(
            ("redis://", "rediss://")
        ):
            raise ValueError("RATE_LIMIT_REDIS_URL must be a redis:// or rediss:// URL")
        if self.artifact_backend not in {"local", "s3"}:
            raise ValueError("ARTIFACT_BACKEND must be local or s3")
        if self.artifact_backend == "s3" and not self.artifact_s3_bucket:
            raise ValueError("ARTIFACT_S3_BUCKET is required for the s3 backend")
        if self.app_env == "production":
            if not self.credentials_master_key:
                raise ValueError("CREDENTIALS_MASTER_KEY is required in production")
            if len(self.talos_admin_password) < 12:
                raise ValueError(
                    "TALOS_ADMIN_PASSWORD must contain at least 12 characters in production"
                )
            if self.auth_provider == "local" and len(self.talos_user_password) < 12:
                raise ValueError(
                    "TALOS_USER_PASSWORD must contain at least 12 characters in local auth mode"
                )
        return self

from __future__ import annotations

import asyncio
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path, PurePosixPath
from threading import Event
from types import SimpleNamespace
from typing import cast

import httpx
import pytest

from flowweave.bootstrap.settings import Settings
from flowweave.modules.agent_sessions.application import runtime_config
from flowweave.modules.agent_sessions.application.event_branch import complete_active_branch
from flowweave.modules.agent_sessions.application.flow_node_conversations import (
    _accepts_queued_user_message,
)
from flowweave.modules.agent_workspaces.application import work_directories
from flowweave.modules.credentials.application import service as credential_service
from flowweave.modules.sandboxes.application.runtime_allocation import (
    flow_run_record_id,
    openhands_flow_run_record_path,
)
from flowweave.runtime import openhands as openhands_module
from flowweave.runtime.auth import derive_runtime_session_key
from flowweave.runtime.base import (
    RuntimeAgentContext,
    RuntimeAgentDefinition,
    RuntimeAgentProfile,
    RuntimeAgentSpec,
    RuntimeBudgets,
    RuntimeCondenser,
    RuntimeConversationActivity,
    RuntimeConversationRuntime,
    RuntimeCritic,
    RuntimeHandle,
    RuntimeInputReadiness,
    RuntimeLLMTimeoutPolicy,
    RuntimeMCP,
    RuntimeMCPOAuthCallbackRequest,
    RuntimeMCPOAuthJobRequest,
    RuntimeMCPOAuthStartRequest,
    RuntimeMCPProbeRequest,
    RuntimeMCPToolCall,
    RuntimePlugin,
    RuntimePluginValidationRequest,
    RuntimeProvider,
    RuntimeResult,
    RuntimeSkill,
    RuntimeSubagentPolicy,
    RuntimeTool,
    StartAttemptRequest,
)
from flowweave.runtime.openhands import OpenHandsRuntime
from flowweave.runtime.read_budget import hydration_read_budget
from flowweave.runtime.request import build_runtime_request
from flowweave.shared.errors import DomainError
from flowweave.shared.infrastructure import docker_controller as docker_controller_module
from flowweave.shared.infrastructure.docker_controller import DockerControllerClient
from flowweave.shared.infrastructure.http_transport import (
    HttpTransportPool,
    register_http_transport,
    unregister_http_transport,
)
from flowweave.shared.observability import Metrics, bind_metrics, reset_metrics
from flowweave.shared.schemas import WebsiteCredentialWrite


@pytest.fixture(autouse=True)
def database():
    """Override the suite-wide PostgreSQL fixture for adapter-only tests."""

    yield


@pytest.fixture(autouse=True)
def runtime_contract_negotiation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep legacy payload tests focused on their original protocol slice."""

    monkeypatch.setattr(
        OpenHandsRuntime, "_negotiate_runtime_contract", lambda *args, **kwargs: None
    )


@pytest.fixture
def openhands_settings(tmp_path) -> Settings:
    """OpenHands adapter tests do not require PostgreSQL or Docker."""

    return Settings(
        workspace_root=Path("./test-workspaces"),
        artifact_root=tmp_path / "artifacts",
        runtime_adapter="openhands",
        sandbox_manager_scope="flowweave-test",
    )


@pytest.fixture
def formal_user_event_windows(monkeypatch):
    """Keep payload/run tests independent of EventLog transport reconciliation."""
    windows = iter((frozenset({"previous-user"}), frozenset({"previous-user", "user-event-2"})))
    monkeypatch.setattr(OpenHandsRuntime, "_message_user_event_ids", lambda *_: next(windows))


def _request() -> StartAttemptRequest:
    return StartAttemptRequest(
        attempt_id="attempt-1",
        execution_key="attempt:attempt-1:start",
        node={
            "instance_key": "design",
            "asset": {
                "name": "方案生成",
                "inputs": [
                    {
                        "field_key": "prd",
                        "data_type": "URL",
                        "template_url": "https://example.feishu.cn/docx/prd-template",
                    }
                ],
                "executor": {
                    "startup_prompt": "生成技术方案",
                    "context_prompt": "保留证据",
                    "max_iterations": 20,
                },
                "outputs": [
                    {
                        "field_key": "design",
                        "data_type": "URL",
                        "description": "技术方案",
                        "template_url": "https://example.feishu.cn/docx/design-template",
                    }
                ],
            },
        },
        bindings=[
            {
                "field_key": "prd",
                "display_name": "需求文档",
                "description": "产品需求事实来源",
                "template_url": "https://example.feishu.cn/docx/prd-template",
                "artifact": {
                    "artifact_type": "URL",
                    "uri": "https://example.feishu.cn/docx/prd-input",
                },
            }
        ],
        output_targets={
            "design": {
                "root_url": "https://example.feishu.cn/drive/folder/root",
                "run_name": "Run 1",
                "template_url": "https://example.feishu.cn/docx/design-template",
                "title": "技术方案",
            }
        },
        workspace_ref="./test-workspaces/run-1/node-1/1",
        agent_spec=RuntimeAgentSpec(
            provider=RuntimeProvider(
                provider_id="provider-1",
                base_url="http://host.docker.internal:1234/v1",
                model="gpt-5.6-sol",
                api_key="configured-secret",
            ),
            tools=(
                RuntimeTool(name="terminal"),
                RuntimeTool(name="file_editor"),
                RuntimeTool(name="task_tracker"),
            ),
            agent_context=RuntimeAgentContext(
                system_message_suffix="Frozen organization policy",
                user_message_suffix="Use the governed capabilities only.",
                current_datetime="2026-12-15T14:26:05+08:00",
                disabled_skills=("unreviewed-skill",),
            ),
            skills=(
                RuntimeSkill(
                    name="requirements",
                    content="# Requirements\nAnalyze the requirement.",
                    description="Requirement analysis",
                    source="requirements/SKILL.md",
                    workspace_path="/workspaces/nodes/node-1/skills/requirements",
                    activation_keywords=("$requirements",),
                    disable_model_invocation=True,
                ),
            ),
            mcp_servers=(
                RuntimeMCP(
                    name="docs",
                    config={"url": "https://mcp.example.test", "transport": "http"},
                    workspace_path="/workspaces/nodes/node-1/mcp/docs",
                ),
            ),
            hook_config={
                "pre_tool_use": [
                    {
                        "matcher": "terminal",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "flowweave-policy-check",
                                "timeout": 30,
                            }
                        ],
                    }
                ]
            },
            budgets=RuntimeBudgets(max_iterations=20),
        ),
        node_workspace_ref="/workspaces/nodes/node-1",
        workspace_root="/runtime/workspace/10000000-0000-4000-8000-000000000001",
        environment_image="sha256:" + "2" * 64,
        environment_id="environment-1",
        environment_version_id="environment-version-1",
        environment_version_no=1,
        runtime_workspace_relative="workspace/project",
        runtime_working_dir_relative="",
        runtime_sandbox_id="runtime-1",
        runtime_resource_name="fw-sbx-flow-run-1",
        runtime_base_url="http://runtime.test:8000",
    )


def test_anthropic_api_provider_uses_litellm_anthropic_model(
    monkeypatch: pytest.MonkeyPatch, openhands_settings: Settings
) -> None:
    runtime = OpenHandsRuntime(openhands_settings)
    request = _request()
    request = replace(
        request,
        agent_spec=replace(
            request.agent_spec,
            provider=RuntimeProvider(
                provider_id="anthropic",
                base_url="https://anthropic-gateway.example.test/v1",
                model="claude-sonnet-4-5",
                api_key="anthropic-api-key",
                auth_type="ANTHROPIC_API_KEY",
            ),
        ),
    )
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        if method == "POST" and path == "/api/conversations":
            captured.update(cast(dict[str, object], kwargs["json"]))
            return {
                "id": "10000000-0000-4000-8000-000000000099",
                "agent": {"llm": cast(dict[str, object], captured["agent"])["llm"]},
            }
        raise AssertionError((method, path))

    monkeypatch.setattr(runtime, "_request", fake_request)

    runtime.start(request)

    agent = cast(dict[str, object], captured["agent"])
    llm = cast(dict[str, object], agent["llm"])
    assert llm["model"] == "anthropic/claude-sonnet-4-5"
    assert llm["base_url"] == "https://anthropic-gateway.example.test/v1"
    assert llm["api_key"] == "anthropic-api-key"


def test_collaboration_request_keeps_host_scoped_credentials_without_node_execution_context(
    monkeypatch: pytest.MonkeyPatch,
):
    shared_spec = RuntimeAgentSpec(tools=(RuntimeTool(name="terminal"),))
    monkeypatch.setattr(
        "flowweave.runtime.request.credentials_for_agent",
        lambda _db: (
            {"FLOWWEAVE_AUTH_ES_USERNAME": "secret-user"},
            '# 受控认证协议\n\n```json\n{"schema_version": 1, "credentials": []}\n```',
        ),
    )

    request = build_runtime_request(
        SimpleNamespace(get=lambda *_args: None),  # type: ignore[arg-type]
        flow_run_id="flow-run-1",
        runtime_manifest_hash="manifest-1",
        attempt_id="attempt-1",
        execution_key="conversation:create",
        node=_request().node,
        bindings=_request().bindings,
        workspace_ref="/runtime/workspace/project",
        interaction_mode="COLLABORATION",
        startup_prompt="must not leak",
        startup_capability_key="node-skill",
        semantic_history=({"role": "user", "content": "must not leak"},),
        output_targets=_request().output_targets,
        environment_image="sha256:" + "1" * 64,
        environment_id="environment-1",
        environment_version_id="environment-version-1",
        environment_version_no=1,
        agent_spec=shared_spec,
        conversation_id="10000000-0000-4000-8000-000000000004",
    )

    assert request.node == {}
    assert request.bindings == []
    assert request.workspace_ref == "/runtime/workspace/project"
    assert request.node_workspace_ref == ""
    assert request.startup_prompt is None
    assert request.startup_capability_key is None
    assert request.semantic_history == ()
    assert request.output_targets == {}
    assert request.agent_spec is not shared_spec
    assert request.agent_spec.agent_context.system_message_suffix == (
        '# 受控认证协议\n\n```json\n{"schema_version": 1, "credentials": []}\n```'
    )
    assert request.conversation_secrets == {"FLOWWEAVE_AUTH_ES_USERNAME": "secret-user"}
    assert request.memory_enabled is False


def test_credential_context_is_a_structured_host_scoped_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    username_password_credential = SimpleNamespace(
        id="10000000-0000-4000-8000-000000000001",
        auth_type="USERNAME_PASSWORD",
        encrypted_username=b"username",
        encrypted_secret=b"password",
        target_host="easysearch.example.com",
        target_path="/console",
        include_subdomains=False,
        name="EasySearch",
        secret_hint=None,
        row_version=1,
        created_at=SimpleNamespace(isoformat=lambda: "2026-01-01T00:00:00+00:00"),
        updated_at=SimpleNamespace(isoformat=lambda: "2026-01-01T00:00:00+00:00"),
    )
    token_credential = SimpleNamespace(
        id="20000000-0000-4000-8000-000000000002",
        auth_type="TOKEN",
        encrypted_username=None,
        encrypted_secret=b"token",
        target_host="api.example.test",
        target_path="/",
        include_subdomains=True,
        name="Example API",
        secret_hint=None,
        row_version=1,
        created_at=SimpleNamespace(isoformat=lambda: "2026-01-01T00:00:00+00:00"),
        updated_at=SimpleNamespace(isoformat=lambda: "2026-01-01T00:00:00+00:00"),
    )

    class CredentialDb:
        def scalars(self, _query: object):
            return iter((token_credential, username_password_credential))

    monkeypatch.setattr(
        credential_service,
        "decrypt_secret",
        lambda value: {
            b"username": "query-user",
            b"password": "query-password",
            b"token": "example-token",
        }[value],
    )

    values, context = credential_service.credentials_for_agent(CredentialDb())

    assert values == {
        "FLOWWEAVE_AUTH_10000000000040008000000000000001_USERNAME": "query-user",
        "FLOWWEAVE_AUTH_10000000000040008000000000000001_PASSWORD": "query-password",
        "FLOWWEAVE_AUTH_20000000000040008000000000000002_TOKEN": "example-token",
    }
    assert "# 受控认证协议" in context
    assert "凭据目录（仅元数据；不含凭据明文）" in context
    assert "不得全局 `export`" in context
    assert "target_path" in context
    assert "最长" in context
    assert "绝不自动添加 `Bearer `" in context
    directory = json.loads(context.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert directory == {
        "schema_version": 2,
        "credentials": [
            {
                "target_host": "api.example.test",
                "target_path": "/",
                "host_scope": "subdomains",
                "auth_type": "token",
                "source_env": {"token": "$FLOWWEAVE_AUTH_20000000000040008000000000000002_TOKEN"},
            },
            {
                "target_host": "easysearch.example.com",
                "target_path": "/console",
                "host_scope": "exact",
                "auth_type": "username_password",
                "source_env": {
                    "username": "$FLOWWEAVE_AUTH_10000000000040008000000000000001_USERNAME",
                    "password": "$FLOWWEAVE_AUTH_10000000000040008000000000000001_PASSWORD",
                },
            },
        ],
    }
    assert "ES_QUERY" not in context
    assert "example-token" not in context


def test_credential_path_matching_uses_directory_boundaries() -> None:
    credential = SimpleNamespace(target_path="/admin")

    assert credential_service.matches_path(credential, "/admin")
    assert credential_service.matches_path(credential, "/admin/users")
    assert not credential_service.matches_path(credential, "/administrator")


def test_password_only_credential_injects_only_a_password_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    credential = SimpleNamespace(
        id="30000000-0000-4000-8000-000000000003",
        auth_type="PASSWORD",
        encrypted_username=None,
        encrypted_secret=b"password",
        target_host="192.168.91.58:8888",
        target_path="/",
        include_subdomains=False,
        name="Internal Admin",
        secret_hint=None,
        row_version=1,
        created_at=SimpleNamespace(isoformat=lambda: "2026-01-01T00:00:00+00:00"),
        updated_at=SimpleNamespace(isoformat=lambda: "2026-01-01T00:00:00+00:00"),
    )

    class CredentialDb:
        def scalars(self, _query: object):
            return iter((credential,))

    monkeypatch.setattr(
        credential_service,
        "decrypt_secret",
        lambda value: {b"password": "secret"}[value],
    )

    values, context = credential_service.credentials_for_agent(CredentialDb())

    assert values == {"FLOWWEAVE_AUTH_30000000000040008000000000000003_PASSWORD": "secret"}
    directory = json.loads(context.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert directory["credentials"] == [
        {
            "target_host": "192.168.91.58:8888",
            "target_path": "/",
            "host_scope": "exact",
            "auth_type": "password",
            "source_env": {"password": "$FLOWWEAVE_AUTH_30000000000040008000000000000003_PASSWORD"},
        }
    ]
    assert "主机名、端口和路径" in context


def test_credential_target_host_accepts_ip_addresses_and_ports() -> None:
    ip_credential = WebsiteCredentialWrite(
        name="Internal Admin",
        target_host="192.168.91.58:08888",
        target_path="/",
        auth_type="PASSWORD",
        secret="secret",
    )
    ipv6_credential = WebsiteCredentialWrite(
        name="IPv6 Admin",
        target_host="[2001:0db8::1]:8443",
        target_path="/",
        auth_type="PASSWORD",
        secret="secret",
    )

    assert ip_credential.target_host == "192.168.91.58:8888"
    assert ipv6_credential.target_host == "[2001:db8::1]:8443"
    with pytest.raises(ValueError, match="include_subdomains"):
        WebsiteCredentialWrite(
            name="Invalid scope",
            target_host="192.168.91.58:8888",
            target_path="/",
            include_subdomains=True,
            auth_type="PASSWORD",
            secret="secret",
        )
    with pytest.raises(ValueError, match="port"):
        WebsiteCredentialWrite(
            name="Invalid port",
            target_host="192.168.91.58:65536",
            target_path="/",
            auth_type="PASSWORD",
            secret="secret",
        )


def test_credential_target_path_is_normalized_and_rejects_url_components() -> None:
    credential = WebsiteCredentialWrite(
        name="Admin",
        target_host="Example.COM.",
        target_path="/admin/",
        username="user",
        secret="secret",
    )

    assert credential.target_host == "example.com"
    assert credential.target_path == "/admin"
    with pytest.raises(ValueError, match="target_path"):
        WebsiteCredentialWrite(
            name="Admin",
            target_host="example.com",
            target_path="/admin?role=admin",
            username="user",
            secret="secret",
        )


def test_legacy_bearer_token_input_is_normalized_to_generic_token() -> None:
    credential = WebsiteCredentialWrite(
        name="GitHub PAT",
        target_host="api.github.com",
        target_path="/",
        auth_type="BEARER_TOKEN",
        secret="token",
    )

    assert credential.auth_type == "TOKEN"


def test_shared_flow_run_runtime_uses_attempt_record_workspace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new Attempt shares its Runtime without falling back to legacy nodes paths."""

    allocation_calls: list[str] = []
    workspace_calls: list[tuple[str, str]] = []
    materialization_calls: list[str] = []
    record_root = "/runtime/workspace/project/10000000-0000-4000-8000-000000000001"
    workspace = SimpleNamespace(
        attempt_owned=False,
        host_working_directory=Path(
            "/managed/.flow-run-runtimes/scope/run/workspace/project/10000000-0000-4000-8000-000000000001"
        ),
        runtime_mount_root="/runtime/workspace/project",
        runtime_working_directory=record_root,
    )
    monkeypatch.setattr(
        "flowweave.runtime.request.node_attempt_workspace_context",
        lambda _db, *, flow_run_id, node_attempt_id: (
            workspace_calls.append((flow_run_id, node_attempt_id)) or workspace
        ),
    )
    monkeypatch.setattr(
        "flowweave.runtime.request.runtime_allocation_for_flow_run",
        lambda _db, flow_run_id, **_kwargs: allocation_calls.append(flow_run_id) or object(),
    )
    monkeypatch.setattr(
        "flowweave.runtime.request.runtime_allocation_for_node_attempt",
        lambda *_args, **_kwargs: pytest.fail("shared Attempt must not allocate a private Runtime"),
    )
    monkeypatch.setattr(
        "flowweave.runtime.request.capability_materialization_lock",
        lambda _allocation: nullcontext(),
    )
    monkeypatch.setattr(
        "flowweave.runtime.request.materialize_node_workspace",
        lambda _asset, *, flow_run_id, **_kwargs: (
            materialization_calls.append(flow_run_id)
            or ((), (), (), "/runtime/workspace/nodes/asset-1")
        ),
    )
    monkeypatch.setattr(
        "flowweave.runtime.request.materialize_hook_config",
        lambda _asset, *, flow_run_id, **_kwargs: materialization_calls.append(flow_run_id) or {},
    )
    monkeypatch.setattr("flowweave.runtime.request.credentials_for_agent", lambda _db: ({}, ""))

    request = build_runtime_request(
        SimpleNamespace(get=lambda *_args: None),  # type: ignore[arg-type]
        flow_run_id="nested-flow-run",
        runtime_owner_flow_run_id="parent-flow-run",
        runtime_manifest_hash="manifest-1",
        attempt_id="attempt-1",
        execution_key="attempt:attempt-1:start",
        node={"asset": {"id": "asset-1"}},
        bindings=[],
        workspace_ref=str(workspace.host_working_directory),
        environment_image="sha256:" + "1" * 64,
        agent_spec=_request().agent_spec,
        node_attempt_id="attempt-1",
    )

    assert workspace_calls == [("nested-flow-run", "attempt-1")]
    assert allocation_calls == ["parent-flow-run"]
    assert materialization_calls == ["parent-flow-run", "parent-flow-run"]
    assert request.workspace_root == record_root
    assert request.runtime_working_directory == record_root
    assert request.runtime_workspace_relative == ""
    assert request.runtime_working_dir_relative == ""


@pytest.mark.parametrize(
    ("run_mode", "expected_record"),
    [("AUTOMATIC", "flow-run"), ("MANUAL", "node-run"), ("DIRECT", "node-run")],
)
def test_flow_run_record_workspace_uses_the_product_record_identity(
    run_mode: str, expected_record: str
) -> None:
    flow_run_id = "10000000-0000-4000-8000-000000000001"
    node_run_id = "20000000-0000-4000-8000-000000000002"
    attempt_id = "30000000-0000-4000-8000-000000000003"
    records = {
        "NodeAttempt": SimpleNamespace(node_run_id=node_run_id),
        "NodeRun": SimpleNamespace(id=node_run_id, flow_run_id=flow_run_id),
        "FlowRun": SimpleNamespace(id=flow_run_id, run_mode=run_mode),
    }

    class _Db:
        def get(self, model, _identity):
            return records[model.__name__]

    record_id = flow_run_record_id(_Db(), flow_run_id=flow_run_id, node_attempt_id=attempt_id)
    assert record_id == {"flow-run": flow_run_id, "node-run": node_run_id}[expected_record]
    assert openhands_flow_run_record_path(record_id).as_posix() == (
        f"/runtime/workspace/project/{record_id}"
    )


def test_flow_run_selected_directory_does_not_change_runtime_record_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = PurePosixPath("/runtime/workspace/project/10000000-0000-4000-8000-000000000001")
    version = SimpleNamespace(id="directory-version")
    monkeypatch.setattr(work_directories, "_flow_run_attempt", lambda *_args: None)
    monkeypatch.setattr(work_directories, "_flow_run_directory", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(work_directories, "_version", lambda *_args: version)
    monkeypatch.setattr(work_directories, "_path_values", lambda *_args: ("selected",))
    monkeypatch.setattr(work_directories, "_validate_flow_run_paths", lambda *_args: ())
    monkeypatch.setattr(work_directories, "_flow_run_runtime_root", lambda *_args: root)

    assert work_directories.flow_run_conversation_context(
        object(), "flow-run", "attempt", "selected-directory"
    ) == (version.id, root.as_posix())


def test_frozen_memory_is_materialized_before_enabling_native_loader(monkeypatch, tmp_path):
    policy = runtime_config.FrozenSessionCapability(
        version_id="policy-version",
        capability_type="MEMORY_POLICY",
        capability_key="governed-memory",
        digest="a" * 64,
        runtime_config={
            "name": "governed-memory",
            "description": "",
            "enabled": True,
            "scopes": ["ATTEMPT"],
            "source_refs": [
                {"reference_id": "00000000-0000-4000-8000-000000000001", "digest": "b" * 64}
            ],
            "retention_days": 30,
            "require_review": True,
            "sensitive_data_scan": True,
            "replay_mode": "FROZEN",
        },
    )
    config = runtime_config.FrozenSessionConfig(None, "provider", "model", None, (policy,))
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        runtime_config,
        "hold_session_memory_references",
        lambda _db, **kwargs: captured.update({"hold": kwargs}),
    )
    materials = (object(),)
    monkeypatch.setattr(
        runtime_config,
        "resolve_snapshot_memory",
        lambda _db, **kwargs: captured.update({"resolve": kwargs}) or materials,
    )
    monkeypatch.setattr(
        runtime_config,
        "materialize_runtime_memory",
        lambda **kwargs: captured.update({"materialize": kwargs}),
    )

    assert runtime_config.materialize_frozen_memory(
        object(),
        config,
        runtime_scope="ATTEMPT",
        snapshot_id="snapshot-1",
        flow_run_id="run-1",
        manifest_digest="c" * 64,
        workspace_ref=str(tmp_path / "project" / "node"),
        project_root=tmp_path / "project",
        capability_root=tmp_path / "capabilities",
    )
    assert captured["hold"] == {
        "snapshot_id": "snapshot-1",
        "source_refs": policy.runtime_config["source_refs"],
    }
    assert captured["resolve"] == {
        "snapshot_id": "snapshot-1",
        "source_refs": policy.runtime_config["source_refs"],
        "allowed_scopes": {"USER", "PROJECT"},
    }
    assert captured["materialize"] == {
        "flow_run_id": "run-1",
        "manifest_digest": "c" * 64,
        "workspace_ref": str(tmp_path / "project" / "node"),
        "materials": materials,
        "project_root": tmp_path / "project",
        "capability_root": tmp_path / "capabilities",
    }


def test_frozen_memory_policy_outside_its_scope_does_not_enable_loader(tmp_path):
    policy = runtime_config.FrozenSessionCapability(
        version_id="policy-version",
        capability_type="MEMORY_POLICY",
        capability_key="governed-memory",
        digest="a" * 64,
        runtime_config={
            "name": "governed-memory",
            "description": "",
            "enabled": True,
            "scopes": ["CONVERSATION"],
            "source_refs": [
                {"reference_id": "00000000-0000-4000-8000-000000000001", "digest": "b" * 64}
            ],
            "retention_days": 30,
            "require_review": True,
            "sensitive_data_scan": True,
            "replay_mode": "FROZEN",
        },
    )
    config = runtime_config.FrozenSessionConfig(None, "provider", "model", None, (policy,))

    assert not runtime_config.materialize_frozen_memory(
        object(),
        config,
        runtime_scope="ATTEMPT",
        snapshot_id="snapshot-1",
        flow_run_id="run-1",
        manifest_digest="c" * 64,
        workspace_ref=str(tmp_path / "project" / "node"),
        project_root=tmp_path / "project",
        capability_root=tmp_path / "capabilities",
    )


def _handle(
    cursor: str | None = None,
    output_contract: dict[str, dict[str, str]] | None = None,
    protocol_profile: str | None = None,
) -> RuntimeHandle:
    return RuntimeHandle(
        "env-exec:fw-sbx-flow-run-1",
        "10000000-0000-4000-8000-000000000002",
        cursor,
        "runtime-1",
        "fw-sbx-flow-run-1",
        output_contract or {},
        "/runtime/workspace/10000000-0000-4000-8000-000000000001",
        protocol_profile=protocol_profile,
    )


def test_openhands_uploads_attachment_to_frozen_working_directory(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    calls: list[dict[str, object]] = []

    class Response:
        def raise_for_status(self) -> None:
            return None

    class Client:
        def post(self, url: str, **kwargs: object) -> Response:
            calls.append({"url": url, **kwargs})
            return Response()

    monkeypatch.setattr(runtime, "_transport", lambda: SimpleNamespace(regular=Client()))
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime:8000")
    monkeypatch.setattr(runtime, "_session_key_for_handle", lambda _handle: "session-key")
    monkeypatch.setattr(openhands_module, "uuid4", lambda: SimpleNamespace(hex="a" * 32))

    content = b"PK\x03\x04" + b"pptx-content"
    handle = _handle()
    handle = replace(
        handle,
        working_directory=f"{handle.workspace_root}/materials",
    )
    path = runtime.upload_workspace_file(
        handle,
        filename="郑蒙恩-Java开发工程师职级晋升答辩.pptx",
        content_type=("application/vnd.openxmlformats-officedocument.presentationml.presentation"),
        content=content,
    )

    safe_filename = "Java" + "_" * len("开发工程师职级晋升答辩") + ".pptx"
    assert path == (
        "/runtime/workspace/10000000-0000-4000-8000-000000000001/materials/.uploads/"
        "10000000-0000-4000-8000-000000000002-"
        f"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa--{safe_filename}"
    )
    assert calls == [
        {
            "url": "http://runtime:8000/api/file/upload",
            "headers": {"X-Session-API-Key": "session-key"},
            "params": {"path": path},
            "files": {
                "file": (
                    safe_filename,
                    content,
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                )
            },
            "timeout": 120.0,
        }
    ]


@pytest.mark.parametrize(
    ("execution_status", "ready"),
    [("running", False), ("waiting_for_confirmation", False), ("paused", True), ("idle", True)],
)
def test_openhands_input_readiness_returns_atomic_native_execution_state(
    openhands_settings, monkeypatch, execution_status, ready
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda _handle, **_kwargs: {"execution_status": execution_status},
    )
    monkeypatch.setattr(runtime, "_supports_conversation_runtime_routes", lambda _handle: False)

    snapshot = runtime.input_readiness(_handle())

    assert snapshot.ready is ready
    assert snapshot.execution_status == execution_status


@pytest.mark.parametrize("status", ("starting", "missing", "ownership_lost", "error"))
def test_openhands_runtime_status_makes_only_writes_read_only(
    openhands_settings, monkeypatch, status
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(runtime, "_supports_conversation_runtime_routes", lambda _handle: True)
    monkeypatch.setattr(
        runtime,
        "conversation_runtime",
        lambda _handle: RuntimeConversationRuntime(status=status, can_resume=True),
    )
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda _handle, **_kwargs: (_ for _ in ()).throw(
            AssertionError("unavailable Runtime must not be interpreted from Conversation state")
        ),
    )

    snapshot = runtime.input_readiness(_handle())

    assert snapshot == RuntimeInputReadiness(ready=False, execution_status=f"runtime_{status}")


def test_openhands_available_runtime_continues_to_use_native_execution_state(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(runtime, "_supports_conversation_runtime_routes", lambda _handle: True)
    monkeypatch.setattr(
        runtime,
        "conversation_runtime",
        lambda _handle: RuntimeConversationRuntime(status="available", can_resume=True),
    )
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda _handle, **_kwargs: {"execution_status": "paused"},
    )

    assert runtime.input_readiness(_handle()) == RuntimeInputReadiness(
        ready=True, execution_status="paused"
    )


def test_openhands_runtime_status_routes_are_discovered_and_reprovision_is_explicit(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    calls: list[tuple[str, str]] = []

    def fake_request(method: str, path: str, **_kwargs: object) -> dict[str, object]:
        calls.append((method, path))
        if path == "/server_info":
            return {"capabilities": ["conversation_runtime_routes_v1"]}
        return {"runtime_status": "available", "can_resume": True}

    monkeypatch.setattr(runtime, "_request", fake_request)

    assert runtime._supports_conversation_runtime_routes(_handle()) is True  # pyright: ignore[reportPrivateUsage]
    assert runtime.conversation_runtime(_handle()) == RuntimeConversationRuntime(
        status="available", can_resume=True
    )
    assert runtime.reprovision_conversation_runtime(_handle()) == RuntimeConversationRuntime(
        status="available", can_resume=True
    )
    assert calls == [
        ("GET", "/server_info"),
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002/runtime"),
        (
            "POST",
            "/api/conversations/10000000-0000-4000-8000-000000000002/runtime/reprovision",
        ),
    ]


def test_openhands_activity_snapshot_paginates_and_normalizes_native_ids(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[dict[str, str | int]] = []
    pages = iter(
        (
            {
                "items": [
                    {
                        "id": "10000000000040008000000000000001",
                        "execution_status": "RUNNING",
                        "updated_at": "2026-09-28T00:00:00Z",
                    }
                ],
                "next_page_id": "next-activity-page",
            },
            {
                "items": [
                    {
                        "id": "invalid-native-id",
                        "execution_status": "RUNNING",
                        "updated_at": "2026-09-28T00:00:00Z",
                    },
                    {
                        "id": "10000000-0000-4000-8000-000000000002",
                        "execution_status": "ERROR",
                        "updated_at": "2026-09-28T00:01:00+00:00",
                    },
                ],
                "next_page_id": None,
            },
        )
    )

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        assert method == "GET"
        assert path == "/api/conversations/activity"
        params = kwargs.get("params")
        assert isinstance(params, dict)
        requests.append(params)
        return next(pages)

    monkeypatch.setattr(runtime, "_request", fake_request)

    assert runtime.conversation_activity_snapshot(_handle()) == {
        "10000000-0000-4000-8000-000000000001": RuntimeConversationActivity(
            conversation_id="10000000-0000-4000-8000-000000000001",
            execution_status="running",
            updated_at="2026-09-28T00:00:00Z",
        ),
        "10000000-0000-4000-8000-000000000002": RuntimeConversationActivity(
            conversation_id="10000000-0000-4000-8000-000000000002",
            execution_status="error",
            updated_at="2026-09-28T00:01:00+00:00",
        ),
    }
    assert requests == [
        {"limit": 100},
        {"limit": 100, "page_id": "next-activity-page"},
    ]


def test_openhands_lists_every_native_running_conversation(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[dict[str, str | int]] = []
    pages = iter(
        (
            {
                "items": [{"id": "conversation-running-1"}],
                "next_page_id": "next-running-page",
            },
            {
                "items": [
                    {"id": "conversation-running-2"},
                    {"id": "conversation-running-3"},
                ],
                "next_page_id": None,
            },
        )
    )

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        assert method == "GET"
        assert path == "/api/conversations/search"
        params = kwargs.get("params")
        assert isinstance(params, dict)
        requests.append(params)
        return next(pages)

    monkeypatch.setattr(runtime, "_request", fake_request)

    assert runtime.running_conversation_ids(_handle()) == {
        "conversation-running-1",
        "conversation-running-2",
        "conversation-running-3",
    }
    assert requests == [
        {"status": "running", "limit": 100},
        {"status": "running", "limit": 100, "page_id": "next-running-page"},
    ]


def test_runtime_provider_separates_control_build_and_observation_capacity() -> None:
    source = Path("src/flowweave/bootstrap/runtime_provider.py").read_text()

    for executor in ("control_executor", "build_executor", "observe_executor"):
        assert executor in source
    assert "context = copy_context()" in source
    assert "context.run(call, *args, **kwargs)" in source
    assert "return await run_observe(_admin_observability_snapshot, configured)" in source
    assert "DockerSandboxProvider(configured).ensure_running" in source
    assert "bundle = await run_build(builder.build, payload.dependencies)" in source
    assert "managed_container_ids" in source
    assert "[:12] not in managed_container_ids" in source
    provider_routes = source[
        source.index("async def ensure(") : source.index('@app.post("/v1/terminals/start")')
    ]
    assert "asyncio.to_thread" not in provider_routes


def test_openhands_preserves_agent_workspace_selected_subdirectory(openhands_settings):
    runtime = OpenHandsRuntime(openhands_settings)
    request = replace(
        _request(),
        workspace_ref=(
            "/runtime/workspace/project/users/6311561c-06e4-41ad-8afe-aac35cfa83ec/backend"
        ),
        workspace_root=("/runtime/workspace/project/users/6311561c-06e4-41ad-8afe-aac35cfa83ec"),
        runtime_sandbox_id="agent-runtime-1",
        runtime_resource_name="agent-workspace-runtime",
    )

    assert runtime._request_workspace_path(request) == request.workspace_ref


def test_openhands_requires_a_canonical_record_under_the_shared_project_mount(
    openhands_settings,
):
    runtime = OpenHandsRuntime(openhands_settings)
    record_root = "/runtime/workspace/project/6311561c-06e4-41ad-8afe-aac35cfa83ec"

    assert runtime._validated_workspace_root(record_root).as_posix() == record_root
    assert (
        runtime._request_workspace_path(
            replace(
                _request(),
                workspace_root=record_root,
                workspace_ref=f"{record_root}/gate-evidence",
                runtime_sandbox_id="flow-run-runtime-1",
                runtime_resource_name="flow-run-runtime",
            )
        )
        == f"{record_root}/gate-evidence"
    )
    with pytest.raises(DomainError, match="record workspace identity is invalid"):
        runtime._validated_workspace_root("/runtime/workspace/project")


@pytest.mark.asyncio
async def test_openhands_uses_the_container_owned_http_transport(openhands_settings):
    transport = HttpTransportPool.build()
    register_http_transport(openhands_settings, transport)
    try:
        runtime = OpenHandsRuntime(openhands_settings)
        assert runtime._transport() is transport
        await runtime.aclose()
        assert runtime._transport() is transport
    finally:
        unregister_http_transport(openhands_settings, transport)
        await transport.aclose()


@pytest.mark.asyncio
async def test_openhands_background_search_uses_an_isolated_five_minute_transport():
    transport = HttpTransportPool.build()
    try:
        assert transport.background is not transport.regular
        assert transport.background.timeout.read == 300
        assert transport.background.timeout.pool == 300
        assert transport.background._transport._pool._max_connections == 4  # pyright: ignore[reportPrivateUsage]
    finally:
        await transport.aclose()


def test_openhands_interrupt_uses_the_dedicated_control_transport(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    handle = RuntimeHandle(
        "agent-workspace:workspace-1",
        "conversation-1",
        runtime_resource_name="runtime-1",
    )
    captured: dict[str, object] = {}

    def request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update(method=method, path=path, **kwargs)
        return {}

    monkeypatch.setattr(runtime, "_request", request)

    runtime.interrupt(handle)

    assert captured["method"] == "POST"
    assert captured["path"] == "/api/conversations/conversation-1/interrupt"
    assert captured["control"] is True
    assert captured["base_url"] == "http://runtime-1:8000"
    assert captured["json"] == {}


@pytest.mark.parametrize(
    "working_directory",
    [
        "/runtime/workspace/10000000-0000-4000-8000-000000000001/nodes/asset/sessions/node-run/1",
    ],
)
def test_openhands_preserves_attempt_runtime_working_directory(
    openhands_settings, working_directory: str
):
    runtime = OpenHandsRuntime(openhands_settings)
    request = replace(
        _request(),
        runtime_working_directory=working_directory,
        runtime_sandbox_id="attempt-runtime-1",
        runtime_resource_name="attempt-runtime",
    )

    assert runtime._request_workspace_path(request) == working_directory


def _state(**values: object) -> dict[str, object]:
    return {
        "id": "10000000-0000-4000-8000-000000000002",
        "workspace": {
            "kind": "LocalWorkspace",
            "working_dir": "/runtime/workspace/10000000-0000-4000-8000-000000000001",
        },
        "persistence_dir": "/runtime/state/conversations/10000000000040008000000000000002",
        **values,
    }


@pytest.mark.parametrize(
    "working_dir",
    [
        "/runtime/workspace/10000000-0000-4000-8000-000000000001",
        "/runtime/workspace/10000000-0000-4000-8000-000000000001/backend",
    ],
)
def test_openhands_reload_accepts_formal_flow_run_workspace_roots(
    openhands_settings, monkeypatch, working_dir: str
):
    runtime = OpenHandsRuntime(openhands_settings)
    state = _state(workspace={"kind": "LocalWorkspace", "working_dir": working_dir})
    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: state)

    assert runtime._conversation_state(_handle())["workspace"] == state["workspace"]


def test_openhands_reload_rejects_workspace_outside_flow_run_roots(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    state = _state(
        workspace={"kind": "LocalWorkspace", "working_dir": "/runtime/workspace/capabilities"}
    )
    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: state)

    with pytest.raises(DomainError) as raised:
        runtime._conversation_state(_handle())

    assert raised.value.code == "RUNTIME_WORKSPACE_IDENTITY_DRIFT"


@pytest.mark.parametrize(
    ("workspace_root", "accepted"),
    [
        ("/runtime/workspace/10000000-0000-4000-8000-000000000001", True),
        (
            "/runtime/workspace/project/users/6311561c-06e4-41ad-8afe-aac35cfa83ec",
            True,
        ),
        ("/runtime/workspace/project/10000000-0000-4000-8000-000000000001", True),
        ("/runtime/workspace/project", False),
        ("/runtime/workspace/nodes", False),
    ],
)
def test_openhands_validates_only_canonical_record_or_user_workspace_roots(
    workspace_root: str, accepted: bool
):
    if accepted:
        validated = OpenHandsRuntime._validated_workspace_root(workspace_root)
        assert validated.as_posix() == workspace_root
    else:
        with pytest.raises(DomainError) as raised:
            OpenHandsRuntime._validated_workspace_root(workspace_root)
        assert raised.value.code == "RUNTIME_WORKSPACE_INVALID"


@pytest.mark.parametrize(
    ("max_iterations", "expected_refinement"),
    [
        (0, None),
        (2, {"success_threshold": 0.7, "max_iterations": 2}),
    ],
)
def test_openhands_serializes_native_critic_without_invalid_zero_iteration_refinement(
    openhands_settings,
    monkeypatch,
    max_iterations: int,
    expected_refinement: dict[str, object] | None,
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000001", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    request = replace(
        baseline,
        agent_spec=replace(
            baseline.agent_spec,
            critic=RuntimeCritic(
                mode="finish_and_message",
                success_threshold=0.7,
                max_iterations=max_iterations,
            ),
        ),
    )

    runtime.start(request)

    payload = captured["json"]
    assert isinstance(payload, dict)
    critic = payload["agent"]["critic"]
    assert critic["kind"] == "AgentFinishedCritic"
    assert critic["mode"] == "finish_and_message"
    if expected_refinement is None:
        assert "iterative_refinement" not in critic
    else:
        assert critic["iterative_refinement"] == expected_refinement


def test_openhands_starts_real_agent_with_selected_provider_and_skill(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}
    requests: list[tuple[str, str]] = []

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path))
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000002", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    handle = runtime.start(_request())

    assert handle == RuntimeHandle(
        "env-exec:fw-sbx-flow-run-1",
        "10000000-0000-4000-8000-000000000002",
        "event-1",
        "runtime-1",
        "fw-sbx-flow-run-1",
        {
            "design": {
                "field_key": "design",
                "artifact_type": "URL",
                "run_name": "Run 1",
                "title": "技术方案",
                "display_name": "design",
                "description": "",
                "workspace_root": "/runtime/workspace/10000000-0000-4000-8000-000000000001",
            }
        },
        "/runtime/workspace/10000000-0000-4000-8000-000000000001",
    )
    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["workspace"] == {
        "kind": "LocalWorkspace",
        "working_dir": "/workspaces/run-1/node-1/1",
    }
    assert payload["initial_message"]["run"] is True
    assert payload["confirmation_policy"] == {"kind": "NeverConfirm"}
    assert payload["agent"]["condenser"] == {"kind": "NoOpCondenser"}
    assert payload["agent"]["tool_concurrency_limit"] == 1
    assert "ask_oracle" not in [tool["name"] for tool in payload["agent"]["tools"]]
    assert "include_default_tools" not in payload["agent"]
    assert requests == [("POST", "/api/conversations")]
    initial_text = payload["initial_message"]["content"][0]["text"]
    assert initial_text.startswith("生成技术方案\n\n本次节点输入：")
    assert "https://example.feishu.cn/docx/prd-input" in initial_text
    system_context = payload["agent"]["agent_context"]["system_message_suffix"]
    assert system_context.startswith("Frozen organization policy\n\n")
    assert payload["agent"]["agent_context"] | {"skills": []} == {
        "skills": [],
        "system_message_suffix": system_context,
        "user_message_suffix": "Use the governed capabilities only.",
        "current_datetime": "2026-12-15T14:26:05+08:00",
        "load_user_skills": False,
        "load_public_skills": False,
        "marketplace_path": None,
        "registered_marketplaces": [],
        "load_project_skills": False,
        "load_memory": False,
        "disabled_skills": ["unreviewed-skill"],
    }
    assert "https://example.feishu.cn/docx/prd-input" in system_context
    assert "https://example.feishu.cn/docx/prd-template" not in system_context
    assert "流程输入" in system_context
    assert "URL 输出必须是安全 HTTP(S) uri" in system_context
    assert "平台会在服务端单独校验候选输出" in system_context
    assert "不得写入 token、cookie 或凭据" in system_context
    assert payload["agent"]["llm"] == {
        "model": "openai/gpt-5.6-sol",
        "base_url": "http://host.docker.internal:1234/v1",
        "api_key": "configured-secret",
        "usage_id": "flowweave:provider-1",
        "reasoning_effort": "high",
        "api_mode": "chat",
        "stream": True,
        "num_retries": 3,
        "retry_multiplier": 2.0,
        "retry_min_wait": 1,
        "retry_max_wait": 4,
        "timeout": 120,
        "max_input_tokens": 922000,
    }


def test_openhands_serializes_one_frozen_timeout_policy_for_primary_fallback_and_condenser(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: list[tuple[str, str, dict[str, object]]] = []
    request = _request()
    assert request.agent_spec.provider is not None
    primary = request.agent_spec.provider
    fallback = replace(primary, provider_id="fallback-provider", model="gpt-5.6-terra")
    timeout_policy = RuntimeLLMTimeoutPolicy(
        hard_timeout_seconds=12,
        stream_idle_timeout_seconds=4,
    )

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        payload = kwargs.get("json")
        assert isinstance(payload, dict)
        captured.append((method, path, payload))
        if path.startswith("/api/profiles/"):
            return {"name": path.rsplit("/", 1)[-1]}
        return {
            "id": "10000000-0000-4000-8000-000000000005",
            "leaf_event_id": "event-1",
        }

    monkeypatch.setattr(runtime, "_request", fake_request)
    handle = runtime.start(
        replace(
            request,
            agent_spec=replace(
                request.agent_spec,
                provider=replace(primary, fallback_providers=(fallback,)),
                condenser=RuntimeCondenser(
                    kind="LLM_SUMMARIZING",
                    max_size=80,
                    max_tokens=120_000,
                    keep_first=4,
                ),
                condenser_provider=primary,
                llm_timeout_policy=timeout_policy,
            ),
        )
    )

    profile_payload = next(
        payload for _, path, payload in captured if path.startswith("/api/profiles/")
    )
    assert profile_payload["llm"]["timeout"] == 12
    assert profile_payload["llm"]["stream_idle_timeout"] == 4
    create_payload = next(payload for _, path, payload in captured if path == "/api/conversations")
    assert create_payload["agent"]["llm"]["timeout"] == 12
    assert create_payload["agent"]["llm"]["stream_idle_timeout"] == 4
    assert create_payload["agent"]["condenser"]["llm"]["timeout"] == 12
    assert create_payload["agent"]["condenser"]["llm"]["stream_idle_timeout"] == 4
    assert handle.llm_timeout_policy == timeout_policy


@pytest.mark.parametrize("supports_vision", [True, False])
def test_openhands_initial_user_message_carries_file_and_image_inputs(
    openhands_settings, monkeypatch, supports_vision
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000002", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    base = _request()
    assert base.agent_spec.provider is not None
    request = replace(
        base,
        agent_spec=replace(
            base.agent_spec,
            provider=replace(base.agent_spec.provider, supports_vision=supports_vision),
        ),
        bindings=[
            {
                "field_key": "reference",
                "display_name": "参考图片",
                "artifact": {
                    "artifact_type": "FILE",
                    "runtime_path": "/runtime/workspace/project/uploads/input-image",
                    "mime_type": "image/png",
                    "metadata": {"filename": "reference.png"},
                },
            }
        ],
        input_attachments=(
            {
                "path": "/runtime/workspace/project/uploads/input-image",
                "filename": "reference.png",
                "mime_type": "image/png",
                "byte_size": 3,
                "image_data_url": "data:image/png;base64,UE5H",
            },
        ),
    )

    runtime.start(request)

    payload = captured["json"]
    assert isinstance(payload, dict)
    content = payload["initial_message"]["content"]
    system_context = payload["agent"]["agent_context"]["system_message_suffix"]
    assert "已附加文件：reference.png" in content[0]["text"]
    assert payload["agent"]["llm"]["capability_overrides"]["supports_vision"] is supports_vision
    path = "/runtime/workspace/project/uploads/input-image"
    if supports_vision:
        assert path not in content[0]["text"]
        assert content[1] == {"type": "image", "image_urls": ["data:image/png;base64,UE5H"]}
    else:
        assert path in content[0]["text"]
        assert len(content) == 1
    assert [tool["name"] for tool in payload["agent"]["tools"]] == [
        "terminal",
        "file_editor",
        "task_tracker",
    ]
    assert "tool_module_qualnames" not in payload
    assert payload["agent"]["agent_context"]["skills"][0]["content"].startswith("# Requirements")
    assert payload["agent"]["agent_context"]["skills"][0] | {"content": "<content>"} == {
        "name": "requirements",
        "content": "<content>",
        "description": "Requirement analysis",
        "source": "requirements/SKILL.md",
        "trigger": {"type": "keyword", "keywords": ["$requirements"]},
        "is_agentskills_format": True,
        "disable_model_invocation": True,
    }
    assert payload["agent"]["mcp_config"] == {
        "docs": {"url": "https://mcp.example.test", "transport": "http"}
    }
    assert payload["hook_config"] == {
        "pre_tool_use": [
            {
                "matcher": "terminal",
                "hooks": [
                    {
                        "type": "command",
                        "command": "flowweave-policy-check",
                        "timeout": 30,
                    }
                ],
            }
        ]
    }
    assert "/workspaces/nodes/node-1/skills/requirements" not in system_context
    assert "invoke_skill" in system_context
    assert "MCP Servers" in system_context


def test_openhands_probes_mcp_through_target_runtime_and_redacts_oauth_state(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {
            "ok": True,
            "tools": ["lookup", "lookup", "status"],
            "tool_result": {"is_error": False, "text": "private result"},
        }

    monkeypatch.setattr(runtime, "_request", fake_request)
    result = runtime.probe_mcp(
        RuntimeMCPProbeRequest(
            server=RuntimeMCP(
                name="docs",
                config={
                    "transport": "streamable-http",
                    "url": "https://mcp.example.test/mcp",
                },
            ),
            base_url="http://fw-sbx-probe:8000",
            runtime_resource_name="fw-sbx-probe",
            timeout=12,
            read_only_tool_call=RuntimeMCPToolCall(name="status", arguments={"scope": "current"}),
        )
    )

    assert result.ok is True
    assert result.tools == ("lookup", "status")
    assert result.tool_call_is_error is False
    assert result.tool_call_text == "private result"
    assert captured["method"] == "POST"
    assert captured["path"] == "/api/mcp/test"
    assert captured["base_url"] == "http://fw-sbx-probe:8000"
    assert captured["session_api_key"] != openhands_settings.openhands_session_api_key
    assert captured["json"] == {
        "name": "docs",
        "server": {
            "url": "https://mcp.example.test/mcp",
            "type": "streamable-http",
        },
        "timeout": 12,
        "tool_call": {"name": "status", "arguments": {"scope": "current"}},
    }

    oauth_state = {
        "tokens": {
            "access_token": "encrypted-access-token",
            "refresh_token": "encrypted-refresh-token",
        }
    }
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda method, path, **kwargs: (
            captured.update({"method": method, "path": path, **kwargs})
            or {"ok": True, "tools": ["lookup"], "oauth_state": oauth_state}
        ),
    )
    oauth_result = runtime.probe_mcp(
        RuntimeMCPProbeRequest(
            server=RuntimeMCP(
                name="oauth",
                config={
                    "transport": "http",
                    "url": "https://mcp.example.test/mcp",
                    "auth": {
                        "strategy": "oauth2",
                        "authentication": {"type": "oauth"},
                    },
                },
            ),
            base_url="http://fw-sbx-probe:8000",
            runtime_resource_name="fw-sbx-probe",
            oauth_secret_reference_id="secret-reference",
            oauth_secret_version=4,
            oauth_state=oauth_state,
        )
    )
    assert oauth_result.oauth_state == oauth_state
    assert captured["json"] == {
        "name": "oauth",
        "server": {
            "url": "https://mcp.example.test/mcp",
            "auth": {
                "strategy": "oauth2",
                "authentication": {"type": "oauth"},
                "state": oauth_state,
            },
            "type": "http",
        },
        "timeout": 15.0,
    }

    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: {"ok": True, "tools": [], "oauth_state": {}},
    )
    with pytest.raises(DomainError) as raised:
        runtime.probe_mcp(
            RuntimeMCPProbeRequest(
                server=RuntimeMCP(
                    name="oauth",
                    config={"transport": "http", "url": "https://mcp.test"},
                ),
                base_url="http://fw-sbx-probe:8000",
                runtime_resource_name="fw-sbx-probe",
            )
        )
    assert raised.value.code == "MCP_OAUTH_LIFECYCLE_REQUIRED"


def test_openhands_classifies_explicit_mcp_initialization_timeout(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    response = openhands_module.httpx.Response(
        500,
        text="MCPTimeoutError: MCP tool listing timed out after 30 seconds",
        request=openhands_module.httpx.Request("POST", "http://runtime:8000/api/conversations"),
    )

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def request(self, *_args, **_kwargs):
            return response

    monkeypatch.setattr(openhands_module.httpx, "Client", lambda **_kwargs: FakeClient())
    with pytest.raises(DomainError) as raised:
        runtime._request(
            "POST",
            "/api/conversations",
            base_url="http://runtime:8000",
            session_api_key="session-key",
            json={},
        )
    assert raised.value.code == "MCP_INITIALIZATION_UNAVAILABLE"
    assert raised.value.details == {"error_kind": "timeout"}


def test_openhands_rejects_invalid_llm_tool_name_with_safe_index_diagnostic(
    openhands_settings, monkeypatch, caplog
):
    runtime = OpenHandsRuntime(openhands_settings)
    response = openhands_module.httpx.Response(
        400,
        text=(
            '{"error":{"message":"Invalid \'tools[35].name\': string does not match '
            'pattern. Expected ^[a-zA-Z0-9_\\\\.-]+$.","param":"tools[35].name"}}'
        ),
        request=openhands_module.httpx.Request("POST", "http://runtime:8000/api/conversations"),
    )

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def request(self, *_args, **_kwargs):
            return response

    monkeypatch.setattr(openhands_module.httpx, "Client", lambda **_kwargs: FakeClient())
    with pytest.raises(DomainError) as raised:
        runtime._request(
            "POST",
            "/api/conversations",
            base_url="http://runtime:8000",
            session_api_key="session-key",
            json={"agent": {"llm": {"model": "gpt-5.6-terra"}}},
        )

    assert raised.value.code == "LLM_TOOL_NAME_INCOMPATIBLE"
    assert raised.value.details == {"tool_index": 35}
    assert "tool_index=35" in caplog.text
    assert "gpt-5.6-terra" in caplog.text
    assert "tools[35].name" not in caplog.text
    assert "pattern" not in caplog.text


def test_openhands_mcp_probe_reports_provider_invalid_tool_names(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: {
            "ok": True,
            "tools": ["query_option_gex", "查询行情", "bad tool", "valid-name.v1"],
        },
    )

    result = runtime.probe_mcp(
        RuntimeMCPProbeRequest(
            server=RuntimeMCP(name="market", config={"url": "https://mcp.example.test"}),
            base_url="http://fw-sbx-probe:8000",
            runtime_resource_name="fw-sbx-probe",
        )
    )

    assert result.tools == ("query_option_gex", "查询行情", "bad tool", "valid-name.v1")
    assert result.invalid_tool_names == ((1, "查询行情"), (2, "bad tool"))


def test_openhands_accepts_non_strict_control_characters_from_managed_event_history(
    openhands_settings, monkeypatch
):
    """A malformed upstream string must not make a recoverable event page 503."""

    runtime = OpenHandsRuntime(openhands_settings)
    response = openhands_module.httpx.Response(
        200,
        # A literal newline inside the JSON string reproduces the Agent Server
        # event serializer defect observed in persisted tool output.
        content=b'{"items":[{"id":"event-1","content":"first\nsecond"}],"next_page_id":null}',
        request=openhands_module.httpx.Request(
            "GET", "http://runtime:8000/api/conversations/conversation/events/search"
        ),
    )

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def request(self, *_args, **_kwargs):
            return response

    monkeypatch.setattr(openhands_module.httpx, "Client", lambda **_kwargs: FakeClient())

    assert runtime._request(
        "GET",
        "/api/conversations/conversation/events/search",
        base_url="http://runtime:8000",
        session_api_key="session-key",
    ) == {"items": [{"id": "event-1", "content": "first\nsecond"}], "next_page_id": None}


def test_openhands_reads_one_formal_event_by_id_without_history_search(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    calls: list[tuple[str, str]] = []

    def request(method, path, **_kwargs):
        calls.append((method, path))
        return {
            "kind": "MessageEvent",
            "id": "old-user-event",
            "parent_id": "old-parent",
            "source": "user",
            "llm_message": {"role": "user", "content": "old request"},
        }

    monkeypatch.setattr(runtime, "_request", request)

    event = runtime.read_event(_handle(), "old-user-event")

    assert event is not None
    assert event.cursor == "old-user-event"
    assert event.event_type == "MESSAGE"
    assert event.payload["source"] == "user"
    assert event.payload["parent_id"] == "old-parent"
    assert calls == [
        (
            "GET",
            "/api/conversations/10000000-0000-4000-8000-000000000002/events/old-user-event",
        )
    ]


def test_openhands_projects_initial_message_role_when_event_source_is_environment() -> None:
    payload = OpenHandsRuntime._event_payload(
        {
            "kind": "MessageEvent",
            "id": "initial-user-event",
            "parent_id": "__root__",
            "source": "environment",
            "llm_message": {
                "role": "user",
                "content": "执行节点：生成修复结果\n\n本次节点输入：\n- 需求文档 [prd · URL]: https://example.test/prd",
            },
        }
    )

    assert payload["source"] == "user"
    assert payload["content"] == (
        "执行节点：生成修复结果\n\n本次节点输入：\n- 需求文档 [prd · URL]: https://example.test/prd"
    )


def test_openhands_keeps_empty_response_nudge_as_environment_message() -> None:
    payload = OpenHandsRuntime._event_payload(
        {
            "kind": "MessageEvent",
            "id": "empty-response-nudge",
            "parent_id": "empty-agent-response",
            "source": "environment",
            "llm_message": {
                "role": "user",
                "content": (
                    "Your last response did not include a function call or a message. "
                    "Please use a tool to proceed with the task."
                ),
            },
        }
    )

    assert payload["source"] == "environment"


def test_openhands_projects_message_role_over_environment_source_for_assistant_reply() -> None:
    payload = OpenHandsRuntime._event_payload(
        {
            "kind": "MessageEvent",
            "id": "assistant-reply-event",
            "parent_id": "initial-user-event",
            "source": "environment",
            "llm_message": {"role": "assistant", "content": "已完成节点处理。"},
        }
    )

    assert payload["source"] == "assistant"
    assert payload["content"] == "已完成节点处理。"


def test_openhands_keeps_initial_message_and_process_events_on_active_branch(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    initial = {
        "kind": "MessageEvent",
        "id": "initial-user-event",
        "parent_id": "__root__",
        "source": "environment",
        "llm_message": {"role": "user", "content": "执行节点：生成修复结果"},
    }
    thought = {
        "kind": "ActionEvent",
        "id": "thought-event",
        "parent_id": "initial-user-event",
        "source": "agent",
        "action": {"kind": "ThinkAction", "thought": "先检查现有实现。"},
    }
    tool = {
        "kind": "ActionEvent",
        "id": "tool-event",
        "parent_id": "thought-event",
        "source": "agent",
        "action": {"kind": "TerminalAction", "command": "pwd"},
    }
    reply = {
        "kind": "MessageEvent",
        "id": "assistant-reply-event",
        "parent_id": "tool-event",
        "source": "environment",
        "llm_message": {"role": "assistant", "content": "已完成节点处理。"},
    }
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda *_args, **_kwargs: _state(leaf_event_id="assistant-reply-event"),
    )
    monkeypatch.setattr(
        runtime,
        "_active_event_window",
        lambda *_args, **_kwargs: ([initial, thought, tool, reply], None),
    )

    batch = runtime.read_active_events(_handle())

    assert [event.cursor for event in batch.events] == [
        "initial-user-event",
        "thought-event",
        "tool-event",
        "assistant-reply-event",
    ]
    assert [event.payload["source"] for event in batch.events] == [
        "user",
        "agent",
        "agent",
        "assistant",
    ]


@pytest.mark.parametrize("drift", [False, True])
def test_search_batch_event_identity_validation(openhands_settings, monkeypatch, drift):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *args, **kwargs: {
            "items": [
                {
                    "kind": "MessageEvent",
                    "id": "other" if drift else "event-1",
                    "source": "user",
                    "llm_message": {
                        "role": "user",
                        "content": [{"type": "text", "text": "needle"}],
                    },
                },
                None,
            ]
        },
    )
    if drift:
        with pytest.raises(DomainError):
            runtime.read_search_events(_handle(), ("event-1", "missing"))
    else:
        result = runtime.read_search_events(_handle(), ("event-1", "missing"))
        assert list(result) == ["event-1"]


def test_search_verification_waits_behind_formal_hydration(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(
            update={
                "runtime_read_per_runtime_concurrency": 1,
                "runtime_read_slot_timeout_seconds": 1,
            }
        )
    )
    handle = _handle()
    admitted = Event()
    release = Event()
    requests = []
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime")

    def request(method, path, **kwargs):
        requests.append((method, kwargs.get("background", False)))
        return {
            "items": [
                {
                    "kind": "MessageEvent",
                    "id": "event-1",
                    "source": "user",
                    "llm_message": {
                        "role": "user",
                        "content": [{"type": "text", "text": "needle"}],
                    },
                }
            ]
        }

    monkeypatch.setattr(runtime, "_request", request)

    def foreground():
        with runtime._formal_read_bulkhead(handle):
            admitted.set()
            assert release.wait(1)

    def search():
        return runtime.read_search_events(handle, ("event-1",))

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(foreground)
        assert admitted.wait(1)
        second = executor.submit(search)
        time.sleep(0.05)
        assert not requests
        release.set()
        first.result(timeout=1)
        assert "event-1" in second.result(timeout=1)
    assert requests == [("GET", True)]


@pytest.mark.parametrize("capability,foreign", [(False, False), (True, True)])
def test_native_search_rejects_unsupported_or_foreign_results(
    openhands_settings, monkeypatch, capability, foreign
):
    runtime = OpenHandsRuntime(openhands_settings)

    def request(method, path, **kwargs):
        if path == "/server_info":
            return {"capabilities": ["conversation_session_search_v1"] if capability else []}
        if method == "POST":
            return {"id": "00000000-0000-0000-0000-000000000001"}
        if method == "DELETE":
            return {}
        return {"items": [{"conversation_id": "foreign", "event_id": "event"}]}

    monkeypatch.setattr(runtime, "_request", request)
    with pytest.raises(DomainError) as error:
        runtime.search_conversations((_handle(),), "needle")
    assert error.value.code == (
        "RUNTIME_SEARCH_PROTOCOL_DRIFT" if foreign else "RUNTIME_CONVERSATION_SEARCH_UNSUPPORTED"
    )


def test_openhands_session_search_scope_and_native_pages(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    handle = _handle()
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path))
        if path == "/server_info":
            return {"capabilities": ["conversation_session_search_v1"]}
        if method == "POST":
            return {"id": "00000000-0000-0000-0000-000000000001"}
        if method == "DELETE":
            return {}
        return {
            "items": [
                {
                    "conversation_id": handle.conversation_id,
                    "event_id": "formal-event",
                    "timestamp": None,
                }
            ],
            "next_cursor": None,
            "completeness": "PARTIAL",
        }

    monkeypatch.setattr(runtime, "_request", request)
    result = runtime.search_conversations((handle,), "needle")
    assert result["is_partial"]
    assert result["hits"][0]["event_id"] == "formal-event"
    assert sum(method == "POST" for method, _ in calls) == 1


def test_openhands_searches_native_message_events_with_body_pagination(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    calls: list[dict[str, object]] = []
    pages = iter(
        [
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "assistant-hit",
                        "source": "agent",
                        "llm_message": {
                            "role": "assistant",
                            "content": "OpenSDK supports native event search.",
                        },
                    },
                    {
                        "kind": "ActionEvent",
                        "id": "tool-hit",
                        "source": "agent",
                        "action": {"kind": "ThinkAction", "thought": "opensdk"},
                    },
                ],
                "next_page_id": "older-page",
            },
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "user-hit",
                        "source": "user",
                        "llm_message": {
                            "role": "user",
                            "content": "Please use opensdk.",
                        },
                    }
                ],
                "next_page_id": None,
            },
        ]
    )

    def request(*_args, **kwargs):
        calls.append(kwargs)
        return next(pages)

    monkeypatch.setattr(runtime, "_request", request)

    result = runtime.search_message_events(_handle(), "opensdk")

    assert [event.cursor for event in result.events] == ["assistant-hit", "user-hit"]
    assert not result.truncated
    assert all(event.event_type == "MESSAGE" for event in result.events)
    assert calls[0]["params"] == {
        "body": "opensdk",
        "limit": 100,
        "sort_order": "TIMESTAMP_DESC",
    }
    assert calls[1]["params"] == {
        "body": "opensdk",
        "limit": 100,
        "sort_order": "TIMESTAMP_DESC",
        "page_id": "older-page",
    }
    assert [call["timeout"] for call in calls] == [
        openhands_settings.runtime_background_search_page_timeout_seconds,
        openhands_settings.runtime_background_search_page_timeout_seconds,
    ]


def test_openhands_rejects_event_by_id_identity_drift(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: {
            "kind": "MessageEvent",
            "id": "other-event",
            "source": "user",
            "llm_message": {"role": "user", "content": "wrong"},
        },
    )

    with pytest.raises(DomainError) as caught:
        runtime.read_event(_handle(), "old-user-event")

    assert caught.value.code == "RUNTIME_EVENT_IDENTITY_DRIFT"


def test_openhands_returns_none_for_missing_event_by_id(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    calls: list[dict[str, object]] = []

    def request(*_args, **kwargs):
        calls.append(kwargs)
        return {"_flowweave_missing": True}

    monkeypatch.setattr(runtime, "_request", request)

    assert runtime.read_event(_handle(), "evicted-browser-event") is None
    assert len(calls) == 1
    assert calls[0]["missing_ok"] is True


def test_openhands_reload_uses_latest_event_when_error_leaf_is_not_routable(
    openhands_settings, monkeypatch
):
    """A persisted non-tree error leaf does not make its Conversation missing."""
    runtime = OpenHandsRuntime(openhands_settings)
    handle = _handle()
    calls: list[str] = []
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda _handle: {
            "leaf_event_id": "error-leaf",
            "workspace": {"working_dir": handle.workspace_root},
            "persistence_dir": "/runtime/state/conversations/10000000000040008000000000000002",
        },
    )

    def request(method, path, **_kwargs):
        assert method == "GET"
        calls.append(path)
        if path.endswith("/events/error-leaf"):
            raise DomainError(
                "RUNTIME_CONVERSATION_MISSING",
                "The original OpenHands Conversation is unavailable and cannot be replaced",
                409,
            )
        assert path.endswith("/events/search")
        return {
            "items": [
                {
                    "id": "latest-formal-event",
                    "parent_id": "prior-event",
                }
            ]
        }

    monkeypatch.setattr(runtime, "_request", request)

    identity = runtime.reload_conversation(handle)

    assert identity.conversation_id == handle.conversation_id
    assert identity.event_id == "latest-formal-event"
    assert calls == [
        f"/api/conversations/{handle.conversation_id}/events/error-leaf",
        f"/api/conversations/{handle.conversation_id}/events/search",
    ]


def test_openhands_maps_missing_delete_conversation_400_to_idempotent_missing(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    path = "/api/conversations/10000000-0000-4000-8000-000000000020"
    response = openhands_module.httpx.Response(
        400,
        json={"detail": "Bad Request"},
        request=openhands_module.httpx.Request("DELETE", f"http://runtime:8000{path}"),
    )

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def request(self, *_args, **_kwargs):
            return response

    monkeypatch.setattr(openhands_module.httpx, "Client", lambda **_kwargs: FakeClient())
    with pytest.raises(DomainError) as raised:
        runtime._request(
            "DELETE", path, base_url="http://runtime:8000", session_api_key="session-key"
        )

    assert raised.value.code == "RUNTIME_CONVERSATION_MISSING"
    assert raised.value.status == 409
    assert raised.value.details == {"status_code": 400, "path": path}


def test_openhands_maps_formal_mcp_oauth_job_routes(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    calls: list[tuple[str, str, dict[str, object]]] = []
    responses = iter(
        [
            {
                "ok": True,
                "job_id": "native-oauth-job",
                "authorization_url": "https://identity.example.test/authorize",
            },
            {
                "ok": True,
                "status": "authorizing",
                "job_id": "native-oauth-job",
                "callback_ready": True,
            },
            {
                "ok": True,
                "status": "succeeded",
                "job_id": "native-oauth-job",
                "callback_ready": True,
                "tools": ["lookup", "lookup", "status"],
                "oauth_state": {"tokens": {"access_token": "runtime-secret"}},
            },
        ]
    )

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        calls.append((method, path, kwargs))
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)
    start = runtime.start_mcp_oauth(
        RuntimeMCPOAuthStartRequest(
            server=RuntimeMCP(
                name="oauth-docs",
                config={
                    "transport": "http",
                    "url": "https://mcp.example.test/mcp",
                    "auth": {
                        "strategy": "oauth2",
                        "authentication": {"type": "oauth"},
                    },
                },
            ),
            base_url="http://fw-sbx-oauth:8000",
            runtime_resource_name="fw-sbx-oauth",
            timeout=12,
        )
    )
    assert start.status == "authorizing"
    assert start.job_id == "native-oauth-job"
    assert calls[0][0:2] == ("POST", "/api/mcp/oauth/start")
    assert calls[0][2]["json"] == {
        "name": "oauth-docs",
        "server": {
            "url": "https://mcp.example.test/mcp",
            "auth": {
                "strategy": "oauth2",
                "authentication": {"type": "oauth"},
            },
            "type": "http",
        },
        "timeout": 12,
    }

    status = runtime.read_mcp_oauth(
        RuntimeMCPOAuthJobRequest(
            job_id="native-oauth-job",
            base_url="http://fw-sbx-oauth:8000",
            runtime_resource_name="fw-sbx-oauth",
        )
    )
    assert status.callback_ready is True
    assert calls[1][0:2] == (
        "GET",
        "/api/mcp/oauth/status/native-oauth-job",
    )

    callback_url = "http://localhost:54321/callback?code=private-code"
    completed = runtime.submit_mcp_oauth_callback(
        RuntimeMCPOAuthCallbackRequest(
            job_id="native-oauth-job",
            base_url="http://fw-sbx-oauth:8000",
            runtime_resource_name="fw-sbx-oauth",
            callback_url=callback_url,
        )
    )
    assert completed.status == "succeeded"
    assert completed.tools == ("lookup", "status")
    assert completed.oauth_state == {"tokens": {"access_token": "runtime-secret"}}
    assert calls[2][0:2] == (
        "POST",
        "/api/mcp/oauth/callback/native-oauth-job",
    )
    assert calls[2][2]["json"] == {"callback_url": callback_url}


def test_openhands_materializes_governed_profile_without_server_store_lookup(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000009", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    profile = RuntimeAgentProfile(
        capability_version_id="62904a11-70aa-4a53-a8cb-43bcaf9a85f0",
        capability_key="governed-profile",
        digest="a" * 64,
        content_hash="b" * 64,
    )
    runtime.start(replace(baseline, agent_spec=replace(baseline.agent_spec, agent_profile=profile)))

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert "agent" in payload
    assert "agent_profile_id" not in payload
    assert "agent_settings" not in payload
    assert payload["observability_metadata"] == {
        "flowweave.agent_profile_version_id": profile.capability_version_id,
        "flowweave.agent_profile_key": profile.capability_key,
        "flowweave.agent_profile_digest": profile.digest,
        "flowweave.agent_profile_schema_version": 2,
        "flowweave.agent_profile_source_id": None,
        "flowweave.agent_profile_source_revision": 0,
    }


def test_openhands_serializes_governed_agent_definitions(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000010", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    request = replace(
        baseline,
        agent_spec=replace(
            baseline.agent_spec,
            tools=(RuntimeTool(name="terminal"), RuntimeTool(name="task_tool_set")),
            agent_definitions=(
                RuntimeAgentDefinition(
                    name="reviewer",
                    description="Review a proposed change",
                    tools=("terminal",),
                    system_prompt="Review the change and report concrete findings.",
                    when_to_use_examples=("review a patch",),
                    permission_mode="never_confirm",
                    max_iteration_per_run=20,
                    max_budget_per_run=1.5,
                ),
            ),
        ),
    )

    runtime.start(request)

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["agent_definitions"] == [
        {
            "name": "reviewer",
            "description": "Review a proposed change",
            "model": "inherit",
            "tools": ["terminal"],
            "skills": [],
            "system_prompt": "Review the change and report concrete findings.",
            "when_to_use_examples": ["review a patch"],
            "permission_mode": "never_confirm",
            "max_iteration_per_run": 20,
            "max_budget_per_run": 1.5,
            "condenser": {"kind": "NoOpCondenser"},
            "metadata": {},
        }
    ]


def test_openhands_v2_scopes_native_subagents_to_the_frozen_parent_mcp_set(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000011", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    request = replace(
        baseline,
        agent_spec=replace(
            baseline.agent_spec,
            tools=(
                RuntimeTool(name="terminal"),
                RuntimeTool(name="task_tool_set"),
                RuntimeTool(name="workflow_tool_set"),
            ),
            agent_definitions=(
                RuntimeAgentDefinition(
                    name="reviewer",
                    description="Review a proposed change",
                    tools=("terminal", "task_tracker"),
                    system_prompt="Review the change and report concrete findings.",
                ),
            ),
            subagent_policy=RuntimeSubagentPolicy(),
        ),
    )

    runtime.start(request)

    payload = captured["json"]
    assert isinstance(payload, dict)
    agent = payload["agent"]
    assert isinstance(agent, dict)
    assert agent["mcp_config"] == {"docs": {"url": "https://mcp.example.test", "transport": "http"}}
    assert agent["tools"] == [
        {"name": "terminal", "params": {}},
        {"name": "task_tool_set", "params": {"sub_agent_scope": {"tools": True}}},
        {"name": "workflow_tool_set", "params": {"sub_agent_scope": {"tools": True}}},
    ]
    definitions = payload["agent_definitions"]
    assert isinstance(definitions, list)
    assert definitions[0]["tools"] == ["terminal", "task_tracker"]
    assert "mcp_config" not in definitions[0]


def test_openhands_v2_rejects_duplicate_frozen_parent_mcp_names(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: {
            "id": "10000000-0000-4000-8000-000000000012",
            "leaf_event_id": "event-1",
        },
    )
    baseline = _request()
    request = replace(
        baseline,
        agent_spec=replace(
            baseline.agent_spec,
            mcp_servers=(
                RuntimeMCP(name="docs", config={"command": "first"}),
                RuntimeMCP(name="docs", config={"command": "second"}),
            ),
            subagent_policy=RuntimeSubagentPolicy(),
        ),
    )

    with pytest.raises(DomainError) as caught:
        runtime.start(request)

    assert caught.value.code == "RUNTIME_SUBAGENT_MCP_BOUNDARY_INVALID"


def test_openhands_sends_frozen_plugins_and_leaves_ambient_discovery_native(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000008", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    request = replace(
        baseline,
        agent_spec=replace(
            baseline.agent_spec,
            plugins=(
                RuntimePlugin(
                    name="governed-review",
                    source=(
                        "/runtime/capabilities/nodes/node-1/plugins/governed-review-version-id"
                    ),
                    content_hash="a" * 64,
                ),
            ),
        ),
    )

    runtime.start(request)

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["plugins"] == [
        {"source": ("/runtime/capabilities/nodes/node-1/plugins/governed-review-version-id")}
    ]
    assert "load_ambient_plugins" not in payload
    assert "ref" not in payload["plugins"][0]
    assert "repo_path" not in payload["plugins"][0]


def test_openhands_configures_codex_oauth_for_responses(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000004", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    request = replace(
        baseline,
        agent_spec=replace(
            baseline.agent_spec,
            provider=RuntimeProvider(
                provider_id="codex-oauth",
                base_url="https://chatgpt.com/backend-api/codex",
                model="gpt-5.6-sol",
                api_key="short-lived-access-token",
                auth_type="CODEX_OAUTH",
                extra_headers={
                    "originator": "codex_cli_rs",
                    "OpenAI-Beta": "responses=experimental",
                    "chatgpt-account-id": "account-123",
                },
                reasoning_effort="high",
            ),
        ),
    )
    runtime.start(request)

    payload = captured["json"]
    assert isinstance(payload, dict)
    llm = payload["agent"]["llm"]
    assert llm["model"] == "openai/gpt-5.6-sol"
    assert llm["base_url"] == "https://chatgpt.com/backend-api/codex"
    assert llm["api_key"] == "short-lived-access-token"
    assert llm["api_mode"] == "responses"
    # Canonical name selects OpenHands prompt/capability lookup only.  The
    # actual model above is still the one selected by the user.
    assert llm["model_canonical_name"] == "openai/gpt-5.5-codex"
    assert llm["stream"] is True
    assert llm["temperature"] is None
    assert llm["max_output_tokens"] is None
    assert llm["capability_overrides"] == {
        "supports_responses_api": True,
        "supports_sampling_params": False,
        "supports_vision": True,
    }
    assert llm["num_retries"] == 3
    assert llm["retry_multiplier"] == 2.0
    assert llm["retry_min_wait"] == 1
    assert llm["retry_max_wait"] == 4
    assert llm["timeout"] == 120
    assert llm["litellm_extra_body"] == {
        "store": False,
        "reasoning": {"effort": "high"},
    }
    assert llm["extra_headers"]["chatgpt-account-id"] == "account-123"


@pytest.mark.parametrize(
    ("model", "canonical"),
    [
        ("gpt-5.4", "openai/gpt-5.5-codex"),
        ("openai/gpt-5.4-mini", "openai/gpt-5.5-codex"),
        ("gpt-5.6-terra", "openai/gpt-5.5-codex"),
        ("unverified-model", "openai/codex-auto-review"),
    ],
)
def test_codex_canonical_name_only_recognizes_fixed_catalog_models(model, canonical):
    assert openhands_module._codex_model_canonical_name(model) == canonical


def test_openhands_configures_api_key_provider_for_responses(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000004", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    runtime.start(
        replace(
            baseline,
            agent_spec=replace(
                baseline.agent_spec,
                provider=RuntimeProvider(
                    provider_id="responses-api-key",
                    base_url="https://api.example.test/v1",
                    model="gpt-responses",
                    api_key="configured-secret",
                    api_protocol="RESPONSES",
                    reasoning_effort="low",
                ),
            ),
        )
    )

    payload = captured["json"]
    assert isinstance(payload, dict)
    llm = payload["agent"]["llm"]
    assert llm["api_mode"] == "responses"
    assert llm["litellm_extra_body"] == {"store": False, "reasoning": {"effort": "low"}}
    assert "model_canonical_name" not in llm


def test_openhands_resolves_default_reasoning_for_responses_provider(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000004", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    runtime.start(
        replace(
            baseline,
            agent_spec=replace(
                baseline.agent_spec,
                provider=RuntimeProvider(
                    provider_id="responses-api-key",
                    base_url="https://api.example.test/v1",
                    model="gpt-5.6-terra",
                    api_key="configured-secret",
                    api_protocol="RESPONSES",
                    reasoning_effort=None,
                ),
            ),
        )
    )

    payload = captured["json"]
    assert isinstance(payload, dict)
    llm = payload["agent"]["llm"]
    assert llm["reasoning_effort"] == "high"
    assert llm["litellm_extra_body"] == {
        "store": False,
        "reasoning": {"effort": "high"},
    }


@pytest.mark.parametrize(("reasoning_effort", "expected"), [(None, "high"), ("medium", "medium")])
def test_openhands_configures_chat_provider_with_explicit_reasoning_contract(
    openhands_settings, monkeypatch, reasoning_effort, expected
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000004", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    runtime.start(
        replace(
            baseline,
            agent_spec=replace(
                baseline.agent_spec,
                provider=RuntimeProvider(
                    provider_id="chat-api-key",
                    base_url="https://api.example.test/v1",
                    model="gpt-5.6-sol",
                    api_key="configured-secret",
                    reasoning_effort=reasoning_effort,
                ),
            ),
        )
    )

    payload = captured["json"]
    assert isinstance(payload, dict)
    llm = payload["agent"]["llm"]
    assert llm["api_mode"] == "chat"
    assert "litellm_extra_body" not in llm
    assert llm["reasoning_effort"] == expected


def test_openhands_disables_native_autotitle_for_agent_workspace(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000004", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    request = replace(
        _request(),
        execution_key="agent-workspace:workspace-1:conversation:binding-1",
    )
    runtime.create_conversation(request)

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["autotitle"] is False


def test_openhands_disables_native_autotitle_for_collaboration(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000004", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    runtime.create_conversation(replace(_request(), interaction_mode="COLLABORATION"))

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["autotitle"] is False


def test_openhands_serializes_conversation_secrets_as_native_static_sources(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000004", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    runtime.create_conversation(
        replace(_request(), conversation_secrets={"WEBSITE_TOKEN": "secret-value"})
    )

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["secrets"] == {
        "WEBSITE_TOKEN": {"kind": "StaticSecret", "value": "secret-value"}
    }


def test_openhands_routes_control_plane_runtime_without_owning_cleanup(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(update={"sandbox_manager_scope": "test-scope"})
    )
    requests: list[tuple[str, str | None]] = []

    def fake_request(
        method: str, path: str, *, base_url: str | None = None, **kwargs: object
    ) -> dict[str, object]:
        del kwargs
        requests.append((path, base_url))
        if path == "/api/conversations":
            return {"id": "10000000-0000-4000-8000-000000000006", "leaf_event_id": "event-1"}
        if path == "/api/conversations/10000000-0000-4000-8000-000000000006":
            return {
                "id": "10000000-0000-4000-8000-000000000006",
                "leaf_event_id": "event-2",
                "workspace": {
                    "kind": "LocalWorkspace",
                    "working_dir": "/runtime/workspace/10000000-0000-4000-8000-000000000001",
                },
                "persistence_dir": "/runtime/state/conversations/10000000000040008000000000000006",
            }
        return {
            "items": [
                {
                    "kind": "MessageEvent",
                    "id": "event-1",
                    "source": "user",
                    "llm_message": {"content": [{"type": "text", "text": "start"}]},
                },
                {
                    "kind": "ActionEvent",
                    "id": "event-2",
                    "action": {"kind": "FinishAction", "message": "done"},
                },
            ]
        }

    monkeypatch.setattr(runtime, "_request", fake_request)
    handle = runtime.start(
        replace(
            _request(),
            environment_image="sha256:" + "a" * 64,
            runtime_sandbox_id="sandbox-1",
            runtime_resource_name="runtime-container-1",
            runtime_base_url="http://runtime-container-1:8000",
        )
    )

    assert handle.job_id == "env-exec:runtime-container-1"
    batch = runtime.read_events(handle)
    assert batch.result is not None and batch.result.status == "COMPLETED"
    assert requests == [
        ("/api/conversations", "http://runtime-container-1:8000"),
        (
            "/api/conversations/10000000-0000-4000-8000-000000000006/events/search",
            "http://runtime-container-1:8000",
        ),
        (
            "/api/conversations/10000000-0000-4000-8000-000000000006",
            "http://runtime-container-1:8000",
        ),
    ]


def test_openhands_rejects_environment_without_control_plane_allocation(openhands_settings):
    runtime = OpenHandsRuntime(openhands_settings)

    with pytest.raises(DomainError) as caught:
        runtime.start(
            replace(
                _request(),
                environment_image="sha256:" + "c" * 64,
                runtime_sandbox_id="",
                runtime_resource_name="",
                runtime_base_url="",
            )
        )

    assert caught.value.code == "RUNTIME_SANDBOX_REQUIRED"


def test_openhands_does_not_own_cleanup_when_create_response_has_no_conversation_id(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(update={"sandbox_manager_scope": "test-scope"})
    )
    monkeypatch.setattr(runtime, "_request", lambda *args, **kwargs: {})

    with pytest.raises(DomainError, match="Missing conversation id"):
        runtime.start(
            replace(
                _request(),
                environment_image="sha256:" + "c" * 64,
                runtime_sandbox_id="sandbox-invalid",
                runtime_resource_name="runtime-invalid-1",
                runtime_base_url="http://runtime-invalid-1:8000",
            )
        )


def test_openhands_environment_cancel_only_interrupts_agent(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(update={"sandbox_manager_scope": "test-scope"})
    )
    requests: list[str] = []

    def fake_request(
        method: str, path: str, *, base_url: str | None = None, **kwargs: object
    ) -> dict[str, object]:
        del method, base_url, kwargs
        requests.append(path)
        if path == "/api/conversations":
            return {"id": "10000000-0000-4000-8000-000000000003", "leaf_event_id": "event-1"}
        if path.endswith("/interrupt"):
            return {}
        return {"execution_status": "idle"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    handle = runtime.create_conversation(
        replace(
            _request(),
            environment_image="sha256:" + "b" * 64,
            runtime_sandbox_id="sandbox-chat",
            runtime_resource_name="runtime-chat-1",
            runtime_base_url="http://runtime-chat-1:8000",
        )
    )
    assert handle.job_id == "env-chat:runtime-chat-1"

    runtime.cancel(handle)
    assert requests == [
        "/api/conversations",
        "/api/conversations/10000000-0000-4000-8000-000000000003/interrupt",
        "/api/conversations/10000000-0000-4000-8000-000000000003",
    ]


def test_openhands_human_conversation_uses_dynamic_capability_selection(
    openhands_settings, monkeypatch, formal_user_event_windows
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[dict[str, object]] = []
    conversation_id = "10000000-0000-4000-8000-000000000011"

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append({"method": method, "path": path, **kwargs})
        return {"id": conversation_id if path == "/api/conversations" else "user-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    handle = runtime.create_conversation(replace(_request(), interaction_mode="COLLABORATION"))
    runtime.send_message(handle, "你好")

    payload = requests[0]["json"]
    assert isinstance(payload, dict)
    assert "initial_message" not in payload
    system_context = payload["agent"]["agent_context"]["system_message_suffix"]
    assert "节点预置说明（仅作协作背景" in system_context
    assert "生成技术方案" in system_context
    assert "完成任务后，请调用 finish" not in system_context
    assert "可用 Skill 与 MCP 均为候选能力" in system_context
    assert "先理解用户意图，再自行选择真正相关的能力" in system_context
    assert "https://example.feishu.cn/docx/prd-input" in system_context
    assert requests[1]["path"] == f"/api/conversations/{conversation_id}/events"
    assert requests[1]["json"] == {
        "role": "user",
        "content": [{"type": "text", "text": "你好"}],
        "run": True,
    }
    assert requests[1]["timeout"] == 3600
    assert runtime._contracts[conversation_id] == []


@pytest.mark.parametrize(
    ("uri", "accepted"),
    (
        ("https://example.feishu.cn/docx/output", True),
        ("https://example.larksuite.com/docx/output", True),
        ("https://example.larkoffice.com/docx/output", True),
        ("http://example.feishu.cn/docx/output", True),
        ("https://feishu.cn.attacker.example/docx/output", True),
        ("https://example.com/docx/output", True),
        ("https://user:secret@example.com/private", False),
        ("javascript:alert(1)", False),
    ),
)
def test_openhands_accepts_declared_safe_http_output_urls(openhands_settings, uri, accepted):
    runtime = OpenHandsRuntime(openhands_settings)

    outputs = runtime._outputs(
        _handle(output_contract={"design": {"artifact_type": "URL"}}),
        '{"outputs": {"design": {"uri": ' + repr(uri).replace("'", '"') + "}, "
        '"undeclared": "https://example.feishu.cn/docx/other"}}',
    )

    expected = {"design": ("URL", uri)} if accepted else {}
    assert outputs == expected


@pytest.mark.parametrize(
    ("path", "accepted"),
    (
        ("report.pdf", True),
        ("reports/report.pdf", True),
        ("/runtime/workspace/nodes/asset/attempt/report.pdf", False),
        ("../secret.txt", False),
        ("./report.pdf", False),
        ("reports/../report.pdf", False),
    ),
)
def test_openhands_resolves_relative_file_outputs_inside_declared_node_workspace(
    openhands_settings, path, accepted
):
    runtime = OpenHandsRuntime(openhands_settings)

    outputs = runtime._outputs(
        _handle(
            output_contract={
                "report": {
                    "artifact_type": "FILE",
                    "workspace_root": "/runtime/workspace/project",
                }
            }
        ),
        json.dumps({"outputs": {"report": {"artifact_type": "FILE", "path": path}}}),
    )

    expected = {"report": ("FILE", f"/runtime/workspace/project/{path}")} if accepted else {}
    assert outputs == expected


def test_openhands_hides_managed_workspace_root_from_execution_output_prompt(
    openhands_settings,
):
    runtime = OpenHandsRuntime(openhands_settings)
    request = StartAttemptRequest(
        attempt_id="attempt-1",
        execution_key="execution-1",
        node={"asset": {"name": "报告节点", "executor": {}}},
        bindings=[],
        workspace_ref="/tmp/workspace",
        node_workspace_ref="/runtime/workspace/nodes/asset/attempt",
        workspace_root="/runtime/workspace/10000000-0000-4000-8000-000000000001",
        output_workspace_root="/runtime/workspace/10000000-0000-4000-8000-000000000001",
        output_targets={
            "report": {
                "artifact_type": "FILE",
                "display_name": "报告",
                "description": "生成的报告",
            }
        },
    )

    context = runtime._context_text(request)

    assert "/runtime/workspace/nodes/asset/attempt" not in context
    assert "节点持久工作目录" not in context
    assert '"path":"report.pdf"' in context
    assert '"workspace_root"' not in context
    assert runtime._output_contract(request)[0]["workspace_root"] == request.workspace_root


def test_openhands_normalizes_incremental_events_and_terminal_result(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    runtime._contracts["10000000-0000-4000-8000-000000000002"] = [
        {
            "field_key": "design",
            "artifact_type": "URL",
            "url": "https://example.feishu.cn/docx/design-output",
            "title": "技术方案",
        }
    ]
    responses = iter(
        [
            {
                "items": [
                    {
                        "kind": "ActionEvent",
                        "id": "10",
                        "source": "agent",
                        "action": {"kind": "FinishAction", "message": "old result"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "11",
                        "timestamp": "2026-08-26T10:00:01+00:00",
                        "source": "agent",
                        "llm_message": {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "working"}],
                        },
                    },
                    {
                        "kind": "ActionEvent",
                        "id": "12",
                        "timestamp": "2026-08-26T10:00:02+00:00",
                        "source": "agent",
                        "llm_response_id": "provider/response?id=12&batch=primary",
                        "action": {
                            "kind": "ThinkAction",
                            "thought": "先定位现有实现，再决定最小改动范围。",
                        },
                    },
                    {"kind": "FutureEvent", "id": "13", "source": "environment"},
                ]
            },
            _state(leaf_event_id="13", stats={"usage_to_metrics": {}}),
            {
                "items": [
                    {
                        "kind": "FutureEvent",
                        "id": "13",
                        "source": "environment",
                    },
                    {
                        "kind": "ActionEvent",
                        "id": "14",
                        "source": "agent",
                        "action": {
                            "kind": "FinishAction",
                            "message": (
                                '{"outputs":{"design":{"artifact_type":"URL",'
                                '"uri":"https://example.feishu.cn/docx/design-output"}}}'
                            ),
                        },
                    },
                ]
            },
            _state(leaf_event_id="14", stats={"usage_to_metrics": {}}),
        ]
    )
    requests: list[tuple[str, str, object]] = []

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("params")))
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)
    handle = _handle("10", {"design": {"artifact_type": "URL"}})

    running = runtime.read_events(handle)
    terminal = runtime.read_events(_handle(running.cursor, handle.output_contract))

    assert [event.event_type for event in running.events] == ["MESSAGE", "THOUGHT", "STATE"]
    assert [event.cursor for event in running.events] == ["11", "12", "13"]
    assert running.events[2].payload["source_type"] == "FutureEvent"
    assert running.events[1].payload["event_name"] == "ThinkAction"
    assert running.events[1].payload["content"] == "先定位现有实现，再决定最小改动范围。"
    assert running.events[1].payload["thought"] == "先定位现有实现，再决定最小改动范围。"
    assert running.events[1].payload["llm_response_id"] == "provider/response?id=12&batch=primary"
    assert running.events[0].payload["timestamp"] == "2026-08-26T10:00:01+00:00"
    assert running.events[1].payload["timestamp"] == "2026-08-26T10:00:02+00:00"
    assert running.cursor == "13"
    assert running.result is None
    assert terminal.cursor == "14"
    assert terminal.events[0].event_type == "COMPLETED"
    assert terminal.result is not None
    assert terminal.result.status == "COMPLETED"
    assert terminal.result.outputs == {
        "design": ("URL", "https://example.feishu.cn/docx/design-output")
    }
    assert requests == [
        (
            "GET",
            "/api/conversations/10000000-0000-4000-8000-000000000002/events/search",
            {"limit": 100, "sort_order": "TIMESTAMP", "page_id": "10"},
        ),
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002", None),
        (
            "GET",
            "/api/conversations/10000000-0000-4000-8000-000000000002/events/search",
            {"limit": 100, "sort_order": "TIMESTAMP", "page_id": "13"},
        ),
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002", None),
    ]


def test_openhands_active_batch_reuses_one_native_state_for_context_and_readiness(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    state_reads = 0

    def state(_handle, **_kwargs):
        nonlocal state_reads
        state_reads += 1
        return _state(
            leaf_event_id="user-event",
            execution_status="running",
            agent={
                "llm": {
                    "usage_id": "flowweave:provider",
                    "model": "test-model",
                    "max_input_tokens": 8192,
                },
                "condenser": {"max_size": 10000},
            },
            stats={"usage_to_metrics": {}},
        )

    monkeypatch.setattr(runtime, "_conversation_state", state)
    monkeypatch.setattr(
        runtime,
        "_active_event_window",
        lambda *_args, **_kwargs: (
            [
                {
                    "kind": "MessageEvent",
                    "id": "user-event",
                    "parent_id": "__root__",
                    "source": "user",
                    "llm_message": {"role": "user", "content": "hello"},
                }
            ],
            None,
        ),
    )

    batch = runtime.read_active_events(_handle())

    assert state_reads == 1
    assert batch.cursor == "user-event"
    assert batch.context == {
        "used_tokens": None,
        "window_tokens": 8192,
        "cumulative_tokens": None,
        "usage_current": False,
        "provider_id": "provider",
        "model_name": "test-model",
        "reasoning_effort": None,
        "condenser_max_size": 10000,
        "condenser_max_tokens": None,
    }
    assert batch.readiness is not None
    assert batch.readiness.ready is False
    assert batch.readiness.execution_status == "running"


def test_openhands_complete_hydration_reuses_first_state_for_older_pages(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    state_reads = 0

    def state(_handle, **_kwargs):
        nonlocal state_reads
        state_reads += 1
        return _state(leaf_event_id="latest", stats={"usage_to_metrics": {}})

    def active_window(_conversation_id, _leaf_event_id, history_cursor, **_kwargs):
        if history_cursor == "older":
            return (
                [
                    {
                        "kind": "MessageEvent",
                        "id": "old-user",
                        "parent_id": "__root__",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "old"},
                    }
                ],
                None,
            )
        return (
            [
                {
                    "kind": "ActionEvent",
                    "id": "latest",
                    "parent_id": "old-user",
                    "source": "agent",
                    "action": {"kind": "ThinkAction"},
                }
            ],
            "older",
        )

    monkeypatch.setattr(runtime, "_conversation_state", state)
    monkeypatch.setattr(runtime, "_active_event_window", active_window)

    hydrated = complete_active_branch(runtime.read_active_events, _handle())

    # Initial state supplies HEAD/context/readiness; older pages reuse that
    # formal leaf, then one final state read detects concurrent HEAD drift.
    assert state_reads == 2
    assert [event.cursor for event in hydrated.events] == ["old-user", "latest"]


def test_openhands_reads_only_the_native_active_head_branch(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(leaf_event_id="new-answer"),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "user-1",
                        "parent_id": "__root__",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "first"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "old-answer",
                        "parent_id": "user-1",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "old"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "new-answer",
                        "parent_id": "user-1",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "new"},
                    },
                ]
            },
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: next(responses))

    batch = runtime.read_active_events(_handle())

    assert [event.cursor for event in batch.events] == ["user-1", "new-answer"]
    assert [event.payload["content"] for event in batch.events] == ["first", "new"]


def test_openhands_reads_a_bounded_active_window_and_explicit_older_history(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[dict[str, object] | None] = []
    responses = iter(
        [
            _state(leaf_event_id="event-3", stored_event_count=12345),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "event-3",
                        "parent_id": "event-2",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "latest"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "event-2",
                        "parent_id": "event-1",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "recent"},
                    },
                ],
                "next_page_id": "old-branch-event",
            },
            _state(leaf_event_id="event-3", stored_event_count=12345),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "event-1",
                        "parent_id": "__root__",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "first"},
                    }
                ],
                "next_page_id": None,
            },
        ]
    )

    def fake_request(_method: str, _path: str, **kwargs: object) -> dict[str, object]:
        requests.append(kwargs.get("params") if isinstance(kwargs.get("params"), dict) else None)
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)

    current = runtime.read_active_events(_handle())
    older = runtime.read_active_events(replace(_handle(), history_cursor="event-1"))

    assert [event.cursor for event in current.events] == ["event-2", "event-3"]
    assert current.stored_event_count == 12345
    assert older.stored_event_count == 12345
    assert current.cursor == "event-3"
    assert current.history_cursor == "event-1"
    assert [event.cursor for event in older.events] == ["event-1"]
    assert older.cursor == "event-3"
    assert older.history_cursor is None
    assert requests == [
        None,
        {"limit": 100, "sort_order": "TIMESTAMP_DESC", "page_id": "event-3"},
        None,
        {"limit": 100, "sort_order": "TIMESTAMP_DESC", "page_id": "event-1"},
    ]


def _goal_update(event_id: str, parent_id: str, *, status: str = "running") -> dict[str, object]:
    return {
        "kind": "ConversationStateUpdateEvent",
        "id": event_id,
        "parent_id": parent_id,
        "source": "environment",
        "timestamp": "2026-11-03T10:34:46",
        "key": "goal",
        "value": {
            "active": status == "running",
            "status": status,
            "iteration": 0,
            "max_iterations": 3,
            "objective": "找到测试分支",
            "verdict": None,
        },
    }


def test_openhands_active_window_keeps_goal_status_updates_off_the_parent_chain(
    openhands_settings, monkeypatch
):
    """Goal updates are state artifacts that never become HEAD, so the parent walk skips them."""

    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(leaf_event_id="user-1"),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "user-1",
                        "parent_id": "agent-1",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "继续"},
                    },
                    _goal_update("goal-1", "agent-1"),
                    # Hangs off an event that is not on the active branch.
                    _goal_update("goal-detached", "detached-event"),
                    {
                        "kind": "MessageEvent",
                        "id": "agent-1",
                        "parent_id": "__root__",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "好的"},
                    },
                ],
                "next_page_id": None,
            },
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_a, **_k: next(responses))

    batch = runtime.read_active_events(_handle())

    assert [event.cursor for event in batch.events] == ["agent-1", "goal-1", "user-1"]
    goal = batch.events[1]
    assert goal.payload["goal_status"]["status"] == "running"
    assert goal.payload["goal_status"]["active"] is True


def _goal_audit(
    event_id: str, parent_id: str, *, iteration: int, missing: str
) -> dict[str, object]:
    item = _goal_update(event_id, parent_id)
    cast_value = item["value"]
    assert isinstance(cast_value, dict)
    cast_value.update(
        {
            "iteration": iteration,
            "verdict": {"score": 0.88, "complete": False, "missing": missing},
        }
    )
    return item


def test_openhands_marks_the_goal_loop_followup_from_formal_structure(
    openhands_settings, monkeypatch
):
    """The Judge follow-up is a loop control input: identify it structurally, never by its text."""

    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(leaf_event_id="followup-1"),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "followup-1",
                        "parent_id": "agent-final",
                        "source": "user",
                        # Deliberately not the OpenHands template: text is not parsed.
                        "llm_message": {"role": "user", "content": "任意内容"},
                    },
                    _goal_audit(
                        "goal-audit", "agent-final", iteration=1, missing="hq-support 未验证"
                    ),
                    {
                        "kind": "MessageEvent",
                        "id": "agent-final",
                        "parent_id": "goal-start",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "完成一轮"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "goal-start",
                        "parent_id": "__root__",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "找到测试分支"},
                    },
                ],
                "next_page_id": None,
            },
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_a, **_k: next(responses))

    batch = runtime.read_active_events(_handle())
    by_id = {event.cursor: event for event in batch.events}

    assert [event.cursor for event in batch.events] == [
        "goal-start",
        "agent-final",
        "goal-audit",
        "followup-1",
    ]
    assert by_id["followup-1"].payload["goal_followup"] == {
        "iteration": 1,
        "max_iterations": 3,
        "missing": "hq-support 未验证",
    }
    # The message the person typed to start the goal is never marked.
    assert "goal_followup" not in by_id["goal-start"].payload


def test_openhands_does_not_mark_a_user_message_without_a_failed_audit(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    complete = _goal_update("goal-done", "agent-final", status="complete")
    value = complete["value"]
    assert isinstance(value, dict)
    value["verdict"] = {"score": 0.99, "complete": True, "missing": ""}
    responses = iter(
        [
            _state(leaf_event_id="typed-later"),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "typed-later",
                        "parent_id": "agent-final",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "好的，谢谢"},
                    },
                    complete,
                    {
                        "kind": "MessageEvent",
                        "id": "agent-final",
                        "parent_id": "__root__",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "目标完成"},
                    },
                ],
                "next_page_id": None,
            },
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_a, **_k: next(responses))

    batch = runtime.read_active_events(_handle())

    typed = next(event for event in batch.events if event.cursor == "typed-later")
    assert "goal_followup" not in typed.payload


def test_openhands_active_window_keeps_a_goal_update_written_after_the_leaf(
    openhands_settings, monkeypatch
):
    """The terminal goal update is appended after the last real event, so it sits past the leaf."""

    runtime = OpenHandsRuntime(openhands_settings)
    complete = _goal_update("goal-complete", "final-reply", status="complete")
    value = complete["value"]
    assert isinstance(value, dict)
    value.update({"iteration": 2, "verdict": {"score": 0.99, "complete": True, "missing": ""}})
    calls: list[dict[str, object] | None] = []
    responses = {
        # The window anchored at the leaf walks backwards and never sees the update.
        "leaf": {
            "items": [
                {
                    "kind": "MessageEvent",
                    "id": "final-reply",
                    "parent_id": "goal-start",
                    "source": "agent",
                    "llm_message": {"role": "assistant", "content": "完成"},
                },
                {
                    "kind": "MessageEvent",
                    "id": "goal-start",
                    "parent_id": "__root__",
                    "source": "user",
                    "llm_message": {"role": "user", "content": "目标"},
                },
            ],
            "next_page_id": None,
        },
        # The newest events of the log, newest first, include the update past the leaf.
        "tail": {"items": [complete], "next_page_id": "final-reply"},
    }

    def fake_request(_method: str, path: str, **kwargs: object) -> dict[str, object]:
        params = kwargs.get("params") if isinstance(kwargs.get("params"), dict) else None
        calls.append(params)
        if path.endswith("/events/search"):
            assert params is not None
            return responses["leaf" if params.get("page_id") == "final-reply" else "tail"]
        return _state(leaf_event_id="final-reply", execution_status="finished")

    monkeypatch.setattr(runtime, "_request", fake_request)

    batch = runtime.read_active_events(_handle())

    assert [event.cursor for event in batch.events] == [
        "goal-start",
        "final-reply",
        "goal-complete",
    ]
    assert batch.events[-1].payload["goal_status"]["status"] == "complete"
    assert batch.events[-1].payload["goal_status"]["active"] is False


def test_openhands_cursor_reconciliation_keeps_goal_status_updates(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(leaf_event_id="user-1"),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "user-1",
                        "parent_id": "anchor",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "继续"},
                    },
                    # Parented on the cursor itself: it must follow the anchor.
                    _goal_update("goal-after-anchor", "anchor", status="complete"),
                    {
                        "kind": "MessageEvent",
                        "id": "anchor",
                        "parent_id": "__root__",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "好的"},
                    },
                ],
                "next_page_id": None,
            },
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_a, **_k: next(responses))

    batch = runtime.read_active_events(replace(_handle(), cursor="anchor"))

    assert [event.cursor for event in batch.events] == ["goal-after-anchor", "user-1"]
    assert batch.events[0].payload["goal_status"]["status"] == "complete"


def test_openhands_active_cursor_reconciliation_excludes_detached_branch_events(
    openhands_settings, monkeypatch
):
    """A timestamp page may contain siblings, but HEAD decides the current turn."""

    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(leaf_event_id="active-2"),
            {
                "items": [
                    {
                        "kind": "ActionEvent",
                        "id": "active-2",
                        "parent_id": "active-1",
                        "source": "agent",
                        "action": {"kind": "ThinkAction"},
                    },
                    {
                        "kind": "ActionEvent",
                        "id": "detached-finish",
                        "parent_id": "anchor",
                        "source": "agent",
                        "action": {"kind": "FinishAction", "message": "stale"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "active-1",
                        "parent_id": "anchor",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "current"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "anchor",
                        "parent_id": "__root__",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "continue"},
                    },
                ]
            },
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: next(responses))

    batch = runtime.read_active_events(_handle("anchor"))

    assert [event.cursor for event in batch.events] == ["active-1", "active-2"]
    assert batch.cursor == "active-2"
    assert batch.result is None


def test_openhands_active_cursor_reconciliation_follows_native_history_pages(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[dict[str, object] | None] = []
    responses = iter(
        [
            _state(leaf_event_id="active-2"),
            {
                "items": [
                    {
                        "kind": "ActionEvent",
                        "id": "active-2",
                        "parent_id": "active-1",
                        "source": "agent",
                        "action": {"kind": "ThinkAction"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "active-1",
                        "parent_id": "older-1",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "current"},
                    },
                ],
                "next_page_id": "anchor",
            },
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "older-1",
                        "parent_id": "anchor",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "older"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "anchor",
                        "parent_id": "__root__",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "continue"},
                    },
                ],
                "next_page_id": None,
            },
        ]
    )

    def fake_request(_method: str, _path: str, **kwargs: object) -> dict[str, object]:
        requests.append(kwargs.get("params") if isinstance(kwargs.get("params"), dict) else None)
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)

    batch = runtime.read_active_events(_handle("anchor"))

    assert [event.cursor for event in batch.events] == ["older-1", "active-1", "active-2"]
    assert batch.cursor == "active-2"
    assert requests == [
        None,
        {"limit": 100, "sort_order": "TIMESTAMP_DESC", "page_id": "active-2"},
        {"limit": 100, "sort_order": "TIMESTAMP_DESC", "page_id": "anchor"},
    ]


def test_openhands_active_cursor_reconciliation_stops_at_history_page_budget(
    openhands_settings, monkeypatch
):
    """A long detached history cannot consume an unbounded interactive read."""

    runtime = OpenHandsRuntime(openhands_settings)
    requested_pages: list[str] = []
    page_ids = [f"page-{index}" for index in range(9, 0, -1)]

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        assert method == "GET"
        if path.endswith("/10000000-0000-4000-8000-000000000002"):
            return _state(leaf_event_id=page_ids[0])
        params = cast(dict[str, object], kwargs["params"])
        page_id = cast(str, params["page_id"])
        requested_pages.append(page_id)
        index = page_ids.index(page_id)
        parent_id = page_ids[index + 1] if index + 1 < len(page_ids) else "anchor"
        return {
            "items": [
                {
                    "kind": "MessageEvent",
                    "id": page_id,
                    "parent_id": parent_id,
                    "source": "agent",
                    "llm_message": {"role": "assistant", "content": page_id},
                }
            ],
            "next_page_id": parent_id,
        }

    monkeypatch.setattr(runtime, "_request", fake_request)

    with pytest.raises(DomainError) as caught:
        runtime.read_active_events(_handle("anchor"))

    assert caught.value.code == "RUNTIME_EVENT_HISTORY_BUDGET_EXHAUSTED"
    assert caught.value.status == 503
    assert caught.value.details == {
        "conversation_id": "10000000-0000-4000-8000-000000000002",
        "max_pages": 8,
        "page_size": 100,
    }
    assert requested_pages == page_ids[:8]


def test_openhands_fork_branch_recovery_stops_at_history_page_budget(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    requested_pages: list[str] = []
    page_ids = [f"branch-{index}" for index in range(9, 0, -1)]

    def fake_request(method: str, _path: str, **kwargs: object) -> dict[str, object]:
        assert method == "GET"
        params = cast(dict[str, object], kwargs["params"])
        page_id = cast(str, params["page_id"])
        requested_pages.append(page_id)
        index = page_ids.index(page_id)
        parent_id = page_ids[index + 1] if index + 1 < len(page_ids) else "finish"
        return {
            "items": [
                {
                    "kind": "MessageEvent",
                    "id": page_id,
                    "parent_id": parent_id,
                    "source": "user",
                    "llm_message": {"role": "user", "content": page_id},
                }
            ],
            "next_page_id": parent_id,
        }

    monkeypatch.setattr(runtime, "_request", fake_request)

    with pytest.raises(DomainError) as caught:
        runtime._active_branch_through(
            "10000000-0000-4000-8000-000000000002",
            leaf_event_id=page_ids[0],
            stop_event_id="finish",
            base_url="http://runtime:8000",
            session_api_key="session-key",
        )

    assert caught.value.code == "RUNTIME_EVENT_HISTORY_BUDGET_EXHAUSTED"
    assert requested_pages == page_ids[:8]


def test_openhands_active_cursor_reconciliation_rejects_detached_anchor(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(leaf_event_id="active"),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "active",
                        "parent_id": "__root__",
                        "source": "agent",
                        "llm_message": {"role": "assistant", "content": "new branch"},
                    }
                ]
            },
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: next(responses))

    with pytest.raises(DomainError) as caught:
        runtime.read_active_events(_handle("old-anchor"))

    assert caught.value.code == "RUNTIME_EVENT_IDENTITY_MISMATCH"


def test_openhands_does_not_replay_cursor_finish_as_next_turn_result(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            {
                "items": [
                    {
                        "kind": "ActionEvent",
                        "id": "old-finish",
                        "source": "agent",
                        "action": {"kind": "FinishAction", "message": "authorize again"},
                    }
                ]
            },
            _state(
                execution_status="finished",
                leaf_event_id="old-finish",
                last_user_message_id="new-user",
            ),
            _state(
                execution_status="finished",
                leaf_event_id="old-finish",
                last_user_message_id="new-user",
            ),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "new-user",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "hello"},
                    }
                ]
            },
        ]
    )

    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: next(responses))
    handle = _handle("old-finish")

    batch = runtime.read_events(handle)
    inspected = runtime.inspect(handle)

    assert batch.events == ()
    assert batch.result is None
    assert batch.cursor == "old-finish"
    assert inspected.status == "RUNNING"
    assert inspected.final_message is None


def test_openhands_active_head_does_not_replay_prior_error_after_new_user_turn(
    openhands_settings,
):
    runtime = OpenHandsRuntime(openhands_settings)
    result = runtime._result_from_events(
        _handle(),
        [
            {
                "kind": "MessageEvent",
                "id": "old-user",
                "parent_id": "__root__",
                "source": "user",
                "llm_message": {"role": "user", "content": "first"},
            },
            {
                "kind": "AgentErrorEvent",
                "id": "old-error",
                "parent_id": "old-user",
                "source": "agent",
                "error": "A prior turn failed",
            },
            {
                "kind": "MessageEvent",
                "id": "new-user",
                "parent_id": "old-error",
                "source": "user",
                "llm_message": {"role": "user", "content": "retry"},
            },
        ],
        "new-user",
    )

    assert result is None


def test_openhands_completion_uses_finish_action_identity_not_leaf_cursor(openhands_settings):
    runtime = OpenHandsRuntime(openhands_settings)
    result = runtime._result_from_events(
        _handle(),
        [
            {
                "kind": "ActionEvent",
                "id": "finish-action",
                "parent_id": "user-1",
                "action": {"kind": "FinishAction", "message": "done"},
            },
            {
                "kind": "ObservationEvent",
                "id": "finish-observation",
                "parent_id": "finish-action",
                "action_id": "finish-action",
                "observation": {"kind": "FinishObservation"},
            },
        ],
        "finish-observation",
    )

    assert result is not None
    assert result.status == "COMPLETED"
    assert result.completion_event_id == "finish-action"
    assert result.completion_event_kind == "FINISH_ACTION"
    assert result.cursor == "finish-observation"


def test_openhands_rejects_missing_persisted_event_anchor(openhands_settings, monkeypatch):
    """Event correlation must fail closed instead of guessing across missing anchors."""

    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            {
                "items": [
                    {
                        "kind": "ActionEvent",
                        "id": "old-finish",
                        "source": "agent",
                        "action": {"kind": "FinishAction", "message": "old"},
                    }
                ]
            },
            _state(leaf_event_id="old-finish", stats={"usage_to_metrics": {}}),
            {
                "items": [
                    {
                        "kind": "ActionEvent",
                        "id": "cursor-1",
                        "source": "agent",
                        "thought": [{"type": "text", "text": "anchor"}],
                        "action": {"kind": "ThinkAction"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "message-2",
                        "source": "agent",
                        "llm_message": {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "recovered"}],
                        },
                    },
                ]
            },
            _state(leaf_event_id="message-2", stats={"usage_to_metrics": {}}),
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: next(responses))
    handle = _handle("cursor-1")

    with pytest.raises(DomainError) as caught:
        runtime.read_events(handle)

    assert caught.value.code == "RUNTIME_EVENT_IDENTITY_MISMATCH"


def test_openhands_finished_turn_uses_assistant_message_after_latest_user(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(
                execution_status="finished",
                leaf_event_id="state-finished",
                last_user_message_id="user-current",
            ),
            {
                "items": [
                    {
                        "kind": "MessageEvent",
                        "id": "user-current",
                        "source": "user",
                        "llm_message": {"role": "user", "content": "你好"},
                    },
                    {
                        "kind": "MessageEvent",
                        "id": "assistant-current",
                        "source": "agent",
                        "llm_message": {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "你好！"}],
                        },
                    },
                    {
                        "kind": "ConversationStateUpdateEvent",
                        "id": "state-finished",
                        "source": "environment",
                        "key": "execution_status",
                        "value": "finished",
                    },
                ]
            },
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: next(responses))

    result = runtime.inspect(_handle("old-finish"))

    assert result.status == "COMPLETED"
    assert result.final_message == "你好！"
    assert result.completion_event_id == "assistant-current"
    assert result.completion_event_kind == "ASSISTANT_MESSAGE"
    assert result.cursor == "state-finished"


def test_openhands_active_finished_branch_uses_assistant_message_identity(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda _handle, **_kwargs: _state(
            execution_status="finished", leaf_event_id="assistant-current"
        ),
    )
    monkeypatch.setattr(
        runtime,
        "_active_event_window",
        lambda *_args, **_kwargs: (
            [
                {
                    "kind": "MessageEvent",
                    "id": "user-current",
                    "parent_id": "__root__",
                    "source": "user",
                    "llm_message": {"role": "user", "content": "你好"},
                },
                {
                    "kind": "MessageEvent",
                    "id": "assistant-current",
                    "parent_id": "user-current",
                    "source": "agent",
                    "llm_message": {"role": "assistant", "content": "完成"},
                },
            ],
            None,
        ),
    )

    batch = runtime.read_active_events(_handle())

    assert batch.result is not None
    assert batch.result.status == "COMPLETED"
    assert batch.result.completion_event_id == "assistant-current"
    assert batch.result.completion_event_kind == "ASSISTANT_MESSAGE"


def test_openhands_resume_interrupts_the_active_turn_before_steering(
    openhands_settings, monkeypatch, formal_user_event_windows
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str, object]] = []

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("json")))
        return (
            _state(execution_status="running", leaf_event_id="cursor-1") if method == "GET" else {}
        )

    monkeypatch.setattr(runtime, "_request", fake_request)
    result = runtime.resume(
        _handle("cursor-1"),
        "新的约束",
        ("data:image/png;base64,aW1hZ2U=",),
    )

    assert result.status == "RUNNING"
    assert requests == [
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/interrupt", {}),
        (
            "POST",
            "/api/conversations/10000000-0000-4000-8000-000000000002/events",
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "新的约束"},
                    {"type": "image", "image_urls": ["data:image/png;base64,aW1hZ2U="]},
                ],
                "run": True,
            },
        ),
    ]


def test_openhands_send_message_advances_cursor_to_user_event(
    openhands_settings, monkeypatch, caplog, formal_user_event_windows
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[dict[str, object]] = []

    def fake_request(_method: str, _path: str, **kwargs: object) -> dict[str, object]:
        requests.append(kwargs)
        return {"id": "user-event-2"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)
    result = runtime.send_message(
        _handle("initial-event-1"),
        "读取当前输入",
    )

    assert result.status == "RUNNING"
    assert result.cursor == "user-event-2"
    assert len(requests) == 1
    assert requests[0]["timeout"] == 3600
    assert requests[0]["json"] == {
        "role": "user",
        "content": [{"type": "text", "text": "读取当前输入"}],
        "run": True,
    }
    diagnostic = next(
        record.getMessage()
        for record in caplog.records
        if "native_user_event_append_accepted" in record.getMessage()
    )
    assert "cursor_source=id text_chars=6 image_count=0" in diagnostic
    assert "user-event-2" not in diagnostic
    assert "读取当前输入" not in diagnostic


@pytest.mark.parametrize("supports_vision", [True, False, None])
@pytest.mark.parametrize("child", [False, True])
def test_openhands_image_message_follows_active_model(
    openhands_settings, monkeypatch, formal_user_event_windows, supports_vision, child
):
    from uuid import uuid4

    from flowweave.modules.agent_sessions.application.conversations import _message_payload

    runtime = OpenHandsRuntime(openhands_settings)
    handle = _handle(protocol_profile="OH_FW_V5")
    path = f"/runtime/workspace/project/.uploads/{handle.conversation_id}-{uuid4().hex}--chart.png"
    data_url = "data:image/png;base64,UE5H"
    prompt, images = _message_payload(
        "看一下图表", ({"filename": "chart.png", "path": path, "image_data_url": data_url},)
    )
    requests = []

    def fake_request(method, path, **kwargs):
        requests.append((method, path, kwargs.get("json")))
        if method == "GET":
            overrides = {} if supports_vision is None else {"supports_vision": supports_vision}
            return _state(agent={"llm": {"capability_overrides": overrides}})
        return {"id": "user-event-2", "event_id": "user-event-2"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    if child:
        assert runtime.send_child_message(handle, uuid4(), prompt, images) == ("user-event-2")
    else:
        assert runtime.send_message(handle, prompt, images).cursor == "user-event-2"

    assert [method for method, _, _ in requests] == ["GET", "POST"]
    parts = requests[-1][2]["content"]
    assert parts[0] == {"type": "text", "text": prompt}
    assert path in parts[0]["text"]
    assert parts[1:] == (
        [] if supports_vision is False else [{"type": "image", "image_urls": [data_url]}]
    )


@pytest.mark.parametrize("stale_anchor", [None, "previous-user", "previous-assistant-event"])
def test_openhands_send_message_ignores_stale_snapshot_for_user_cursor(
    openhands_settings, monkeypatch, stale_anchor
):
    runtime = OpenHandsRuntime(openhands_settings)
    appended = False
    requests = []

    def fake_request(method, path, **kwargs):
        nonlocal appended
        requests.append((method, path, kwargs.get("params")))
        if method == "POST":
            appended = True
            return {"success": True}
        if path.endswith("/events/search"):
            ids = ["previous-user", *(["new-user-event"] if appended else [])]
            return {
                "items": [
                    {"id": identity, "kind": "MessageEvent", "source": "user"} for identity in ids
                ]
            }
        return _state(last_user_message_id=stale_anchor, leaf_event_id="previous-assistant-event")

    monkeypatch.setattr(runtime, "_request", fake_request)
    result = runtime.send_message(_handle("previous-assistant-event"), "附带图片的新消息")
    assert result == RuntimeResult(status="RUNNING", cursor="new-user-event")
    assert [method for method, _, _ in requests] == ["GET", "POST", "GET"]
    assert requests[0][2] == {
        "kind": "openhands.sdk.event.llm_convertible.message.MessageEvent",
        "source": "user",
        "sort_order": "TIMESTAMP_DESC",
        "limit": 100,
    }


def test_openhands_send_message_logs_redacted_ambiguous_failure(
    openhands_settings, monkeypatch, caplog, formal_user_event_windows
):
    runtime = OpenHandsRuntime(openhands_settings)

    def fail_request(*_args, **_kwargs):
        raise DomainError(
            "EXECUTOR_UNAVAILABLE",
            "Bearer secret-private",
            504,
            {"outcome_unknown": True, "endpoint": "https://private.example"},
        )

    monkeypatch.setattr(runtime, "_request", fail_request)
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)

    with pytest.raises(DomainError, match="Bearer secret-private"):
        runtime.send_message(_handle(), "prompt-private")

    diagnostic = next(
        record.getMessage()
        for record in caplog.records
        if "native_user_event_append_failed" in record.getMessage()
    )
    assert "error_code=EXECUTOR_UNAVAILABLE" in diagnostic
    assert "status=504 outcome_unknown=True" in diagnostic
    assert "text_chars=14 image_count=0" in diagnostic
    assert "secret-private" not in diagnostic
    assert "private.example" not in diagnostic
    assert "prompt-private" not in diagnostic


def test_openhands_v2_run_slot_retries_only_native_run_after_saved_user_event(
    openhands_settings, monkeypatch, formal_user_event_windows
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str, object]] = []
    states = iter(
        [
            _state(
                execution_status="idle",
                leaf_event_id="user-event-2",
                last_user_message_id="user-event-2",
            ),
            {"success": True},
        ]
    )

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("json")))
        if path.endswith("/events"):
            raise DomainError(
                "OPENHANDS_REQUEST_FAILED",
                "OpenHands Agent Server rejected the request",
                502,
                {"status_code": 429, "outcome_unknown": False},
            )
        return next(states)

    monkeypatch.setattr(runtime, "_request", fake_request)

    result = runtime.send_message(
        _handle("assistant-event-1", protocol_profile="OH_FW_V2"),
        "继续执行",
    )

    assert result == RuntimeResult(status="RUNNING", cursor="user-event-2")
    assert requests == [
        (
            "POST",
            "/api/conversations/10000000-0000-4000-8000-000000000002/events",
            {
                "role": "user",
                "content": [{"type": "text", "text": "继续执行"}],
                "run": True,
            },
        ),
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002", None),
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/run", {}),
    ]


def test_openhands_v2_run_slot_preserves_saved_cursor_when_run_remains_full(
    openhands_settings, monkeypatch, formal_user_event_windows
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str]] = []
    states = iter(
        [
            _state(
                execution_status="idle",
                leaf_event_id="user-event-2",
                last_user_message_id="user-event-2",
            ),
        ]
    )

    def fake_request(method: str, path: str, **_kwargs: object) -> dict[str, object]:
        requests.append((method, path))
        if path.endswith("/events") or path.endswith("/run"):
            raise DomainError(
                "OPENHANDS_REQUEST_FAILED",
                "OpenHands Agent Server rejected the request",
                502,
                {"status_code": 429, "outcome_unknown": False},
            )
        return next(states)

    monkeypatch.setattr(runtime, "_request", fake_request)

    with pytest.raises(DomainError) as raised:
        runtime.send_message(
            _handle("assistant-event-1", protocol_profile="OH_FW_V2"),
            "继续执行",
        )

    assert raised.value.code == "AGENT_RUN_CAPACITY_EXCEEDED"
    assert raised.value.status == 429
    assert raised.value.details == {
        "event_persisted": True,
        "cursor": "user-event-2",
        "retry_operation": "run",
        "outcome_unknown": False,
    }
    assert requests == [
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/events"),
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002"),
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/run"),
    ]


def test_openhands_v2_run_slot_accepts_a_concurrent_native_run(
    openhands_settings, monkeypatch, formal_user_event_windows
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str]] = []
    states = iter(
        [
            _state(
                execution_status="idle",
                leaf_event_id="user-event-2",
                last_user_message_id="user-event-2",
            ),
        ]
    )

    def fake_request(method: str, path: str, **_kwargs: object) -> dict[str, object]:
        requests.append((method, path))
        if path.endswith("/events"):
            raise DomainError(
                "OPENHANDS_REQUEST_FAILED",
                "OpenHands Agent Server rejected the request",
                502,
                {"status_code": 429, "outcome_unknown": False},
            )
        if path.endswith("/run"):
            raise DomainError(
                "OPENHANDS_REQUEST_FAILED",
                "OpenHands Agent Server rejected the request",
                502,
                {"status_code": 409, "outcome_unknown": False},
            )
        return next(states)

    monkeypatch.setattr(runtime, "_request", fake_request)

    result = runtime.send_message(
        _handle("assistant-event-1", protocol_profile="OH_FW_V2"),
        "继续执行",
    )

    assert result == RuntimeResult(status="RUNNING", cursor="user-event-2")
    assert requests == [
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/events"),
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002"),
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/run"),
    ]


def test_openhands_v1_run_slot_rejection_keeps_legacy_append_failure(
    openhands_settings, monkeypatch, formal_user_event_windows
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str]] = []

    def fail_request(method: str, path: str, **_kwargs: object) -> dict[str, object]:
        requests.append((method, path))
        raise DomainError(
            "OPENHANDS_REQUEST_FAILED",
            "OpenHands Agent Server rejected the request",
            502,
            {"status_code": 429, "outcome_unknown": False},
        )

    monkeypatch.setattr(runtime, "_request", fail_request)

    with pytest.raises(DomainError) as raised:
        runtime.send_message(_handle("assistant-event-1", protocol_profile="OH_FW_V1"), "继续执行")

    assert raised.value.code == "OPENHANDS_REQUEST_FAILED"
    assert requests == [("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/events")]


@pytest.mark.parametrize(
    ("readiness", "expected"),
    (
        (RuntimeInputReadiness(ready=False, execution_status="running"), True),
        (RuntimeInputReadiness(ready=False, execution_status=" EXECUTING "), True),
        (RuntimeInputReadiness(ready=False, execution_status="waiting_for_confirmation"), False),
        (RuntimeInputReadiness(ready=False, execution_status="stopping"), False),
        (RuntimeInputReadiness(ready=True, execution_status="idle"), False),
    ),
)
def test_openhands_running_turn_queue_gate_is_limited_to_native_async_states(
    readiness: RuntimeInputReadiness, expected: bool
):
    assert _accepts_queued_user_message(readiness.execution_status) is expected


def test_openhands_public_stream_exposes_text_but_not_reasoning():
    assert OpenHandsRuntime._visible_stream_event(
        {
            "kind": "StreamingDeltaEvent",
            "content": "可见正文",
            "reasoning_content": "不得外泄的推理",
        }
    ) == ({"type": "delta", "content": "可见正文"},)
    assert (
        OpenHandsRuntime._visible_stream_event(
            {"kind": "StreamingDeltaEvent", "reasoning_content": "不得外泄的推理"}
        )
        == ()
    )
    assert (
        OpenHandsRuntime._visible_stream_event(
            {
                "kind": "MessageEvent",
                "id": "user-1",
                "source": "user",
                "llm_message": {"role": "user"},
            }
        )
        == ()
    )
    assert OpenHandsRuntime._visible_stream_event(
        {
            "kind": "ActionEvent",
            "id": "tool-1",
            "timestamp": "2026-08-26T10:00:03+00:00",
            "thought": [{"type": "text", "text": "可见过程说明"}],
            "summary": "检查当前工作目录",
            "tool_name": "terminal",
            "tool_call_id": "call-tool-1",
            "reasoning_content": "不得外泄的顶层推理",
            "thinking_blocks": [{"thinking": "不得外泄的思考块"}],
            "responses_reasoning_item": {"encrypted_content": "must-not-leak"},
            "action": {
                "kind": "TerminalAction",
                "command": "pwd",
                "api_key": "must-not-leak",
            },
        }
    ) == (
        {
            "type": "event",
            "event": {
                "id": "tool-1",
                "event_type": "TOOL_CALL",
                "payload": {
                    "source_type": "ActionEvent",
                    "source": None,
                    "content": "可见过程说明",
                    "timestamp": "2026-08-26T10:00:03+00:00",
                    "thought": "可见过程说明",
                    "summary": "检查当前工作目录",
                    "action_id": "tool-1",
                    "tool_call_id": "call-tool-1",
                    "tool_name": "terminal",
                    "event_name": "TerminalAction",
                    "details": {"command": "pwd", "api_key": "[redacted]"},
                },
            },
        },
    )
    assert OpenHandsRuntime._visible_stream_event(
        {
            "kind": "ObservationEvent",
            "id": "result-1",
            "timestamp": "2026-08-26T10:00:03.500000+00:00",
            "source": "environment",
            "parent_id": "unrelated-sequential-event",
            "action_id": "tool-1",
            "tool_call_id": "call-tool-1",
            "tool_name": "terminal",
            "observation": {
                "kind": "TerminalObservation",
                "content": "workspace\n",
                "command": "pwd",
                "exit_code": 0,
                "is_error": False,
                "api_token": "must-not-leak",
            },
        }
    ) == (
        {
            "type": "event",
            "event": {
                "id": "result-1",
                "event_type": "TOOL_RESULT",
                "payload": {
                    "source_type": "ObservationEvent",
                    "source": "environment",
                    "content": "workspace\n",
                    "timestamp": "2026-08-26T10:00:03.500000+00:00",
                    "action_id": "tool-1",
                    "tool_call_id": "call-tool-1",
                    "tool_name": "terminal",
                    "parent_id": "unrelated-sequential-event",
                    "event_name": "TerminalObservation",
                    "details": {
                        "content": "workspace\n",
                        "command": "pwd",
                        "exit_code": 0,
                        "is_error": False,
                        "api_token": "[redacted]",
                    },
                },
            },
        },
    )
    assert OpenHandsRuntime._visible_stream_event(
        {
            "kind": "ActionEvent",
            "id": "finish-1",
            "timestamp": "2026-08-26T10:00:04+00:00",
            "source": "agent",
            "parent_id": "tool-1",
            "thought": [{"type": "text", "text": "我已完成核对，下面给出结论。"}],
            "summary": "汇总最终结论",
            "reasoning_content": "不得外泄的顶层推理",
            "action": {
                "kind": "FinishAction",
                "message": "正式最终回复",
            },
        }
    ) == (
        {
            "type": "event",
            "event": {
                "id": "finish-1",
                "event_type": "COMPLETED",
                "payload": {
                    "source_type": "ActionEvent",
                    "source": "agent",
                    "content": "正式最终回复",
                    "timestamp": "2026-08-26T10:00:04+00:00",
                    "thought": "我已完成核对，下面给出结论。",
                    "summary": "汇总最终结论",
                    "action_id": "finish-1",
                    "parent_id": "tool-1",
                    "event_name": "FinishAction",
                    "details": {},
                },
            },
        },
    )


def test_openhands_projects_structured_finish_annotation_ids() -> None:
    event = {
        "kind": "ActionEvent",
        "id": "finish-annotation-1",
        "source": "agent",
        "parent_id": "user-annotation-1",
        "tool_call": {
            "name": "FinishTool",
            "arguments": json.dumps(
                {
                    "message": "已逐条处理。",
                    "collaboration_annotation_ids": [
                        "annotation-1",
                        "annotation-1",
                        "annotation-2",
                    ],
                }
            ),
        },
        "action": {"kind": "FinishAction", "message": "已逐条处理。"},
    }

    payload = OpenHandsRuntime._event_payload(event)

    assert payload["event_name"] == "FinishAction"
    assert payload["collaboration_annotation_ids"] == ["annotation-1", "annotation-2"]


def test_openhands_ignores_invalid_structured_finish_annotation_ids() -> None:
    event = {
        "kind": "ActionEvent",
        "id": "finish-annotation-invalid",
        "source": "agent",
        "tool_call": {
            "name": "FinishTool",
            "arguments": {"collaboration_annotation_ids": ["annotation-1", 3]},
        },
        "action": {"kind": "FinishAction", "message": "已处理。"},
    }

    payload = OpenHandsRuntime._event_payload(event)

    assert "collaboration_annotation_ids" not in payload


def test_openhands_stream_projection_tracks_formal_attempts_orders_and_terminal_ids():
    projection = openhands_module._TransientStreamProjection()

    assert (
        projection.project(
            {"type": "item_started", "item_id": "stream-1", "attempt": 1},
            OpenHandsRuntime._visible_stream_event,
        )
        == ()
    )
    assert projection.project(
        {
            "type": "delta",
            "item_id": "stream-1",
            "attempt": 1,
            "order": 0,
            "kind": "text",
            "content": "first",
        },
        OpenHandsRuntime._visible_stream_event,
    ) == ({"type": "delta", "item_id": "stream-1", "content": "first"},)
    assert (
        projection.project(
            {
                "type": "delta",
                "item_id": "stream-1",
                "attempt": 1,
                "order": 0,
                "kind": "text",
                "content": "duplicate",
            },
            OpenHandsRuntime._visible_stream_event,
        )
        == ()
    )
    assert (
        projection.project(
            {
                "type": "delta",
                "item_id": "stream-1",
                "attempt": 1,
                "order": 1,
                "kind": "reasoning",
                "content": "never visible",
            },
            OpenHandsRuntime._visible_stream_event,
        )
        == ()
    )

    assert projection.project(
        {"type": "item_started", "item_id": "stream-1", "attempt": 2},
        OpenHandsRuntime._visible_stream_event,
    ) == ({"type": "stream_reset", "item_id": "stream-1"},)
    assert (
        projection.project(
            {
                "type": "delta",
                "item_id": "stream-1",
                "attempt": 1,
                "order": 2,
                "kind": "text",
                "content": "stale",
            },
            OpenHandsRuntime._visible_stream_event,
        )
        == ()
    )
    assert projection.project(
        {
            "type": "delta",
            "item_id": "stream-1",
            "attempt": 2,
            "order": 0,
            "kind": "text",
            "content": "retry",
        },
        OpenHandsRuntime._visible_stream_event,
    ) == ({"type": "delta", "item_id": "stream-1", "content": "retry"},)
    assert projection.project(
        {"type": "item_aborted", "item_id": "stream-1", "attempt": 2, "reason": "cancelled"},
        OpenHandsRuntime._visible_stream_event,
    ) == ({"type": "stream_closed", "item_id": "stream-1"},)

    assert (
        projection.project(
            {"type": "item_started", "item_id": "stream-2", "attempt": 1},
            OpenHandsRuntime._visible_stream_event,
        )
        == ()
    )
    assert projection.project(
        {
            "type": "durable",
            "seq": 4,
            "event": {
                "kind": "MessageEvent",
                "id": "stream-2",
                "source": "agent",
                "llm_message": {"role": "assistant", "content": "durable"},
            },
        },
        OpenHandsRuntime._visible_stream_event,
    ) == (
        {"type": "durable_cursor", "seq": 4},
        {
            "type": "event",
            "event": {
                "id": "stream-2",
                "event_type": "MESSAGE",
                "payload": {
                    "source_type": "MessageEvent",
                    "source": "agent",
                    "content": "durable",
                    "final_reply": False,
                },
            },
        },
        {"type": "stream_closed", "item_id": "stream-2"},
    )
    assert projection.close_all() == ()


def test_openhands_stream_projection_closes_open_slots_when_relay_ends():
    projection = openhands_module._TransientStreamProjection()
    projection.project(
        {"type": "item_started", "item_id": "stream-1", "attempt": 1},
        OpenHandsRuntime._visible_stream_event,
    )

    assert projection.close_all() == ({"type": "stream_closed", "item_id": "stream-1"},)


def test_openhands_stream_projection_forwards_only_valid_model_retry_progress():
    projection = openhands_module._TransientStreamProjection()

    assert projection.project(
        {
            "type": "retry",
            "attempt": 3,
            "max_attempts": 3,
            "failure_kind": "timeout",
            "final": False,
            "model_role": "primary",
        },
        OpenHandsRuntime._visible_stream_event,
    ) == (
        {
            "type": "model_retry",
            "attempt": 3,
            "max_attempts": 3,
            "failure_kind": "timeout",
            "final": False,
            "model_role": "primary",
        },
    )
    assert (
        projection.project(
            {
                "type": "retry",
                "attempt": 4,
                "max_attempts": 3,
                "failure_kind": "timeout",
                "final": False,
                "model_role": "primary",
            },
            OpenHandsRuntime._visible_stream_event,
        )
        == ()
    )


def test_bash_wakeup_identity_excludes_command_output_and_marks_direct_actor():
    identity = OpenHandsRuntime._bash_event_identity(
        {
            "id": "bash-event-1",
            "kind": "BashOutput",
            "timestamp": "2026-08-13T10:00:00Z",
            "command_id": "command-1",
            "order": 2,
            "exit_code": 0,
            "stdout": "secret output",
            "stderr": "secret error",
        }
    )

    assert identity == {
        "event_id": "bash-event-1",
        "kind": "BashOutput",
        "timestamp": "2026-08-13T10:00:00Z",
        "command_id": "command-1",
        "order": 2,
        "exit_code": 0,
        "actor": "HUMAN_OR_SYSTEM",
        "source": "DIRECT_BASH",
    }
    assert "stdout" not in identity
    assert "stderr" not in identity


@pytest.mark.asyncio
async def test_openhands_isolated_stream_uses_controller_and_filters_reasoning(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(
            update={
                "docker_controller_mode": "remote",
                "docker_controller_api_key": "a" * 32,
            }
        )
    )
    observed: dict[str, str] = {}

    async def stream(
        _client,
        *,
        resource_name: str,
        resource_id: str,
        conversation_id: str,
        after_seq: int | None = None,
    ):
        observed.update(
            resource_name=resource_name,
            resource_id=resource_id,
            conversation_id=conversation_id,
            after_seq=after_seq,
        )
        yield {
            "kind": "StreamingDeltaEvent",
            "content": "可见正文",
            "reasoning_content": "隐藏推理",
        }
        yield {
            "kind": "MessageEvent",
            "id": "assistant-1",
            "timestamp": "2026-08-26T10:00:04+00:00",
            "source": "agent",
            "llm_message": {"role": "assistant", "content": "已完成"},
        }

    monkeypatch.setattr(DockerControllerClient, "stream_runtime_events", stream)
    handle = RuntimeHandle(
        "env-chat:fw-sbx-runtime",
        "10000000-0000-4000-8000-000000000002",
        runtime_resource_id="sandbox-1",
        runtime_resource_name="fw-sbx-runtime",
    )

    events = [event async for event in runtime.stream_events(handle)]

    assert events == [
        {"type": "delta", "content": "可见正文"},
        {
            "type": "event",
            "event": {
                "id": "assistant-1",
                "event_type": "MESSAGE",
                "payload": {
                    "source_type": "MessageEvent",
                    "source": "agent",
                    "content": "已完成",
                    "timestamp": "2026-08-26T10:00:04+00:00",
                    "final_reply": False,
                },
            },
        },
    ]
    assert observed == {
        "resource_name": "fw-sbx-runtime",
        "resource_id": "sandbox-1",
        "conversation_id": "10000000-0000-4000-8000-000000000002",
        "after_seq": None,
    }


@pytest.mark.asyncio
async def test_openhands_isolated_session_socket_replays_durable_events_with_cursor(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(
            update={
                "docker_controller_mode": "remote",
                "docker_controller_api_key": "a" * 32,
            }
        )
    )
    observed: dict[str, object] = {}

    async def stream(_client, **kwargs):
        observed.update(kwargs)
        yield {"type": "sync", "from_seq": -1, "through_seq": 4}
        yield {
            "type": "durable",
            "seq": 4,
            "event": {
                "kind": "MessageEvent",
                "id": "assistant-4",
                "timestamp": "2026-09-12T10:00:04+00:00",
                "source": "agent",
                "llm_message": {"role": "assistant", "content": "已完成"},
            },
        }

    monkeypatch.setattr(DockerControllerClient, "stream_runtime_events", stream)
    handle = RuntimeHandle(
        "env-chat:fw-sbx-runtime",
        "10000000-0000-4000-8000-000000000002",
        runtime_resource_id="sandbox-1",
        runtime_resource_name="fw-sbx-runtime",
    )

    events = [event async for event in runtime.stream_events(handle, after_seq=-1)]

    assert observed["after_seq"] == -1
    assert events == [
        {"type": "durable_cursor", "seq": 4},
        {
            "type": "event",
            "event": {
                "id": "assistant-4",
                "event_type": "MESSAGE",
                "payload": {
                    "source_type": "MessageEvent",
                    "source": "agent",
                    "content": "已完成",
                    "timestamp": "2026-09-12T10:00:04+00:00",
                    "final_reply": False,
                },
            },
        },
    ]


@pytest.mark.asyncio
async def test_openhands_direct_session_socket_uses_exclusive_after_seq(
    openhands_settings, monkeypatch
):
    observed: dict[str, object] = {}

    class Socket:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def send(self, value):
            observed["auth"] = json.loads(value)

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    def fake_connect(url, **kwargs):
        observed["url"] = url
        observed["kwargs"] = kwargs
        return Socket()

    monkeypatch.setattr(openhands_module, "connect", fake_connect)
    runtime = OpenHandsRuntime(openhands_settings)
    handle = RuntimeHandle("env-chat:runtime-one", "conversation-1")

    assert [event async for event in runtime.stream_events(handle, after_seq=9)] == []
    assert observed["url"] == "ws://runtime-one:8000/sockets/session/conversation-1?after_seq=9"
    assert observed["auth"] == {
        "type": "auth",
        "session_api_key": derive_runtime_session_key(
            runtime.root_session_api_key, runtime.manager_scope, "runtime-one"
        ),
    }


@pytest.mark.asyncio
async def test_openhands_isolated_stream_closes_controller_stream(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(
            update={
                "docker_controller_mode": "remote",
                "docker_controller_api_key": "a" * 32,
            }
        )
    )
    controller_stream_closed = asyncio.Event()

    class ControllerStream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            return {"kind": "StreamingDeltaEvent", "content": "visible"}

        async def aclose(self) -> None:
            controller_stream_closed.set()

    monkeypatch.setattr(
        DockerControllerClient,
        "stream_runtime_events",
        lambda *_args, **_kwargs: ControllerStream(),
    )
    handle = RuntimeHandle(
        "env-chat:fw-sbx-runtime",
        "10000000-0000-4000-8000-000000000002",
        runtime_resource_id="sandbox-1",
        runtime_resource_name="fw-sbx-runtime",
    )
    stream = runtime.stream_events(handle)

    assert await anext(stream) == {"type": "delta", "content": "visible"}
    await stream.aclose()

    assert controller_stream_closed.is_set()


@pytest.mark.asyncio
async def test_controller_event_stream_closes_httpx_response(openhands_settings, monkeypatch):
    response_closed = asyncio.Event()
    hold_open = asyncio.Event()

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"kind":"StreamingDeltaEvent","content":"visible"}\n'
            await hold_open.wait()

        async def aclose(self) -> None:
            response_closed.set()

    body = Body()

    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed.update(json.loads(request.content))
        return httpx.Response(200, stream=body)

    async_client = httpx.AsyncClient
    monkeypatch.setattr(
        docker_controller_module.httpx,
        "AsyncClient",
        lambda **_kwargs: async_client(transport=httpx.MockTransport(handler)),
    )
    client = DockerControllerClient(
        openhands_settings.model_copy(
            update={
                "docker_controller_mode": "remote",
                "docker_controller_api_key": "a" * 32,
            }
        )
    )
    stream = client.stream_runtime_events(
        resource_name="fw-sbx-runtime",
        resource_id="sandbox-1",
        conversation_id="10000000-0000-4000-8000-000000000002",
        after_seq=-1,
    )

    assert await anext(stream) == {"kind": "StreamingDeltaEvent", "content": "visible"}
    await stream.aclose()
    await client.aclose()

    assert response_closed.is_set()
    assert observed["after_seq"] == -1
    assert isinstance(observed["replay_nonce"], str)


@pytest.mark.asyncio
async def test_openhands_isolated_stream_rejects_missing_sandbox_binding(openhands_settings):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(
            update={
                "docker_controller_mode": "remote",
                "docker_controller_api_key": "a" * 32,
            }
        )
    )

    with pytest.raises(DomainError, match="verified sandbox binding"):
        await anext(
            runtime.stream_events(
                RuntimeHandle("env-chat:fw-sbx-runtime", "10000000-0000-4000-8000-000000000002")
            )
        )


def test_openhands_switches_llm_in_place_with_reasoning(openhands_settings, monkeypatch, caplog):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        if method == "POST":
            captured.update({"method": method, "path": path, **kwargs})
            return {"success": True}
        payload = captured["json"]
        assert isinstance(payload, dict)
        return _state(
            agent={
                "llm": {
                    "usage_id": payload["llm"]["usage_id"],
                    "model": "openai/gpt-5.6-sol",
                    "base_url": "https://chatgpt.com/backend-api/codex",
                    "api_mode": "responses",
                    "litellm_extra_body": {"reasoning": {"effort": "high"}},
                }
            }
        )

    monkeypatch.setattr(runtime, "_request", fake_request)
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)
    runtime.switch_model(
        _handle("cursor-1"),
        RuntimeProvider(
            provider_id="codex-oauth",
            base_url="https://chatgpt.com/backend-api/codex",
            model="gpt-5.6-sol",
            api_key="short-lived-access-token",
            auth_type="CODEX_OAUTH",
            extra_headers={"chatgpt-account-id": "account-123"},
            reasoning_effort="high",
        ),
    )

    assert captured["method"] == "POST"
    assert captured["path"] == "/api/conversations/10000000-0000-4000-8000-000000000002/switch_llm"
    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["llm"]["model"] == "openai/gpt-5.6-sol"
    assert payload["llm"]["usage_id"].startswith("flowweave:codex-oauth:binding:")
    assert payload["llm"]["model_canonical_name"] == "openai/gpt-5.5-codex"
    assert payload["llm"]["stream"] is True
    assert payload["llm"]["temperature"] is None
    assert payload["llm"]["max_output_tokens"] is None
    assert payload["llm"]["num_retries"] == 3
    assert payload["llm"]["retry_multiplier"] == 2.0
    assert payload["llm"]["retry_min_wait"] == 1
    assert payload["llm"]["retry_max_wait"] == 4
    assert payload["llm"]["timeout"] == 120
    assert payload["llm"]["litellm_extra_body"] == {
        "store": False,
        "reasoning": {"effort": "high"},
    }
    assert payload["llm"]["extra_headers"] == {"chatgpt-account-id": "account-123"}
    diagnostics = [
        record.getMessage()
        for record in caplog.records
        if "native_llm_binding_diagnostic" in record.getMessage()
    ]
    assert len(diagnostics) == 1
    message = diagnostics[0]
    assert "operation=switch" in message
    assert "matches=True" in message
    assert "expected_model=openai/gpt-5.6-sol" in message
    assert "actual_model=openai/gpt-5.6-sol" in message
    assert "reasoning_matches=True" in message
    assert "https://chatgpt.com" not in message
    assert "short-lived-access-token" not in message


def test_openhands_v2_switch_keeps_the_frozen_stream_idle_timeout(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        if method == "POST":
            captured.update({"path": path, **kwargs})
            return {"success": True}
        payload = captured["json"]
        assert isinstance(payload, dict)
        return _state(
            agent={
                "llm": {
                    "usage_id": payload["llm"]["usage_id"],
                    "model": payload["llm"]["model"],
                    "base_url": payload["llm"]["base_url"],
                    "api_mode": payload["llm"]["api_mode"],
                    "litellm_extra_body": {"reasoning": {"effort": "high"}},
                }
            }
        )

    monkeypatch.setattr(runtime, "_request", fake_request)
    runtime.switch_model(
        _handle("cursor-1", protocol_profile="OH_FW_V2"),
        RuntimeProvider(
            provider_id="chat-api-key",
            base_url="https://api.example.test/v1",
            model="gpt-5.6-sol",
            api_key="configured-secret",
        ),
    )

    assert captured["path"] == "/api/conversations/10000000-0000-4000-8000-000000000002/switch_llm"
    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["llm"]["timeout"] == 120
    assert payload["llm"]["stream_idle_timeout"] == 30


def test_openhands_switch_usage_id_is_stable_and_scoped_to_effective_config(
    openhands_settings,
):
    runtime = OpenHandsRuntime(openhands_settings)
    baseline = RuntimeProvider(
        provider_id="provider-1",
        base_url="https://api.example.test/v1",
        model="gpt-5.6-sol",
        api_key="configured-secret",
        reasoning_effort="high",
    )

    first = runtime._switch_llm_payload(baseline, registry_salt="runtime-session-key")
    assert (
        runtime._switch_llm_payload(baseline, registry_salt="runtime-session-key")["usage_id"]
        == first["usage_id"]
    )
    assert str(first["usage_id"]).startswith("flowweave:provider-1:binding:")
    assert "configured-secret" not in str(first["usage_id"])
    assert (
        runtime._switch_llm_payload(
            replace(baseline, model="gpt-5.6-terra"), registry_salt="runtime-session-key"
        )["usage_id"]
        != first["usage_id"]
    )
    assert (
        runtime._switch_llm_payload(
            replace(baseline, reasoning_effort="medium"),
            registry_salt="runtime-session-key",
        )["usage_id"]
        != first["usage_id"]
    )
    assert (
        runtime._switch_llm_payload(
            replace(baseline, api_key="rotated-secret"), registry_salt="runtime-session-key"
        )["usage_id"]
        != first["usage_id"]
    )
    assert (
        runtime._switch_llm_payload(baseline, registry_salt="replacement-session-key")["usage_id"]
        != first["usage_id"]
    )


def test_openhands_switches_from_responses_to_chat_with_persistable_default_reasoning(
    openhands_settings, monkeypatch, caplog
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        if method == "POST":
            captured.update({"method": method, "path": path, **kwargs})
            return {"success": True}
        payload = captured["json"]
        assert isinstance(payload, dict)
        return _state(
            agent={
                "llm": {
                    "usage_id": payload["llm"]["usage_id"],
                    "model": "openai/gpt-5.6-sol",
                    "base_url": "https://api.example.test/v1",
                    "api_mode": "chat",
                    "reasoning_effort": "high",
                }
            }
        )

    monkeypatch.setattr(runtime, "_request", fake_request)
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)
    runtime.switch_model(
        _handle("cursor-1"),
        RuntimeProvider(
            provider_id="chat-api-key",
            base_url="https://api.example.test/v1",
            model="gpt-5.6-sol",
            api_key="configured-secret",
            reasoning_effort=None,
        ),
    )

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["llm"]["api_mode"] == "chat"
    assert payload["llm"]["reasoning_effort"] == "high"
    assert "litellm_extra_body" not in payload["llm"]
    diagnostic = next(
        record.getMessage()
        for record in caplog.records
        if "native_llm_binding_diagnostic" in record.getMessage()
    )
    assert "matches=True" in diagnostic
    assert "api_mode_matches=True" in diagnostic
    assert "reasoning_matches=True" in diagnostic


def test_openhands_rejects_switch_when_conversation_info_omits_reasoning_effort(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        if method == "POST":
            captured.update({"method": method, "path": path, **kwargs})
            return {"success": True}
        payload = captured["json"]
        assert isinstance(payload, dict)
        # Even with the new config-scoped identity, fail closed if a malformed
        # ConversationInfo omits both supported representations of the
        # requested reasoning choice.
        return _state(
            agent={
                "llm": {
                    "usage_id": payload["llm"]["usage_id"],
                    "model": "openai/gpt-5.6-terra",
                    "base_url": "http://models.example.test:8888/v1",
                    "api_mode": "responses",
                    "model_canonical_name": None,
                }
            }
        )

    monkeypatch.setattr(runtime, "_request", fake_request)
    with pytest.raises(DomainError) as raised:
        runtime.switch_model(
            _handle("cursor-1"),
            RuntimeProvider(
                provider_id="619532ed-66da-4e0f-a29f-2d3d1916f3e7",
                base_url="http://models.example.test:8888/v1",
                model="gpt-5.6-terra",
                api_key="configured-secret",
                api_protocol="RESPONSES",
                reasoning_effort="high",
            ),
        )

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["llm"]["usage_id"].startswith(
        "flowweave:619532ed-66da-4e0f-a29f-2d3d1916f3e7:binding:"
    )
    assert payload["llm"]["reasoning_effort"] == "high"
    assert raised.value.code == "RUNTIME_LLM_BINDING_DRIFT"


def test_openhands_rejects_switch_that_changes_explicit_reasoning_effort(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, _path: str, **kwargs: object) -> dict[str, object]:
        if method == "POST":
            captured.update(kwargs)
            return {"success": True}
        payload = captured["json"]
        assert isinstance(payload, dict)
        return _state(
            agent={
                "llm": {
                    "usage_id": payload["llm"]["usage_id"],
                    "model": "openai/gpt-5.6-sol",
                    "base_url": "https://api.example.test/v1",
                    "api_mode": "chat",
                    "reasoning_effort": "high",
                }
            }
        )

    monkeypatch.setattr(runtime, "_request", fake_request)

    with pytest.raises(DomainError) as raised:
        runtime.switch_model(
            _handle("cursor-1"),
            RuntimeProvider(
                provider_id="chat-api-key",
                base_url="https://api.example.test/v1",
                model="gpt-5.6-sol",
                api_key="configured-secret",
                reasoning_effort="medium",
            ),
        )

    assert raised.value.code == "RUNTIME_LLM_BINDING_DRIFT"


def test_openhands_rejects_stale_codex_llm_after_api_key_switch(
    openhands_settings, monkeypatch, caplog
):
    runtime = OpenHandsRuntime(openhands_settings)

    def fake_request(method: str, _path: str, **_kwargs: object) -> dict[str, object]:
        if method == "POST":
            return {"success": True}
        return _state(
            agent={
                "llm": {
                    "usage_id": "flowweave:unexpected-provider",
                    "model": "openai/gpt-5.6-terra",
                    "base_url": "https://chatgpt.com/backend-api/codex",
                    "api_mode": "responses",
                    "model_canonical_name": "openai/codex-auto-review",
                }
            }
        )

    monkeypatch.setattr(runtime, "_request", fake_request)
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)

    with pytest.raises(DomainError) as raised:
        runtime.switch_model(
            _handle("cursor-1"),
            RuntimeProvider(
                provider_id="api-key-provider",
                base_url="https://provider.example/v1",
                model="gpt-5.6-sol",
                api_key="configured-secret",
            ),
        )

    assert raised.value.code == "RUNTIME_LLM_BINDING_DRIFT"
    assert raised.value.details["expected"] == {
        "provider_id": "api-key-provider",
        "model": "openai/gpt-5.6-sol",
        "base_url": "https://provider.example/v1",
        "auth_type": "API_KEY",
    }
    assert raised.value.details["actual"]["base_url"] == "https://chatgpt.com/backend-api/codex"
    diagnostics = [
        record.getMessage()
        for record in caplog.records
        if "native_llm_binding_diagnostic" in record.getMessage()
    ]
    assert len(diagnostics) == 1
    message = diagnostics[0]
    assert "operation=switch" in message
    assert "matches=False" in message
    assert "provider_matches=False" in message
    assert "model_matches=False" in message
    assert "base_url_matches=False" in message
    assert "configured-secret" not in message
    assert "https://provider.example" not in message
    assert "https://chatgpt.com" not in message


@pytest.mark.parametrize("added_ids", [[], ["request-a", "request-b"]])
def test_openhands_send_message_keeps_uncertain_native_identity_without_resending(
    openhands_settings, monkeypatch, added_ids
):
    runtime = OpenHandsRuntime(openhands_settings)
    appended = False
    post_count = 0

    def fake_request(method, path, **_kwargs):
        nonlocal appended, post_count
        if method == "POST":
            appended = True
            post_count += 1
            return {"success": True}
        if path.endswith("/events/search"):
            ids = ["old-user", *(added_ids if appended else [])]
            return {
                "items": [
                    {"id": identity, "kind": "MessageEvent", "source": "user"} for identity in ids
                ]
            }
        return _state(last_user_message_id="old-user")

    monkeypatch.setattr(runtime, "_request", fake_request)
    with pytest.raises(DomainError) as raised:
        runtime.send_message(_handle("old-finish"), "你好")
    assert raised.value.code == "AGENT_MESSAGE_DELIVERY_AMBIGUOUS"
    assert raised.value.details["outcome_unknown"] is True
    assert post_count == 1


@pytest.mark.parametrize("fail_after_append", [False, True])
def test_openhands_user_identity_read_failure_never_replays_message(
    openhands_settings, monkeypatch, fail_after_append
):
    runtime = OpenHandsRuntime(openhands_settings)
    post_count = 0

    def fake_request(method, path, **_kwargs):
        nonlocal post_count
        if method == "POST":
            post_count += 1
            return {"success": True}
        if fail_after_append and not post_count:
            return {"items": []}
        return {"items": [{"kind": "MessageEvent", "source": "agent", "id": "wrong-role"}]}

    monkeypatch.setattr(runtime, "_request", fake_request)
    with pytest.raises(DomainError) as raised:
        runtime.send_message(_handle("previous-reply"), "new message")
    assert post_count == int(fail_after_append)
    assert raised.value.code == (
        "AGENT_MESSAGE_DELIVERY_AMBIGUOUS" if fail_after_append else "RUNTIME_MESSAGE_NOT_SUBMITTED"
    )
    if not fail_after_append:
        assert raised.value.details == {"native_append_started": False}


@pytest.mark.parametrize(
    ("scenario", "expected_pages"),
    [("latest", 1), ("older", 2), ("answered", 2), ("inactive", 3)],
)
def test_openhands_pending_question_reads_only_the_active_head_branch(
    openhands_settings, monkeypatch, scenario, expected_pages
):
    runtime = OpenHandsRuntime(openhands_settings)
    events = [
        {
            "id": f"event-{index}",
            "parent_id": f"event-{index - 1}" if index else "__root__",
            "kind": "ActionEvent" if index else "MessageEvent",
            "source": "agent" if index else "user",
            "tool_name": "terminal",
        }
        for index in range(241)
    ]
    question_index = {"latest": 240, "older": 120, "answered": 20, "inactive": 239}[scenario]
    events[question_index].update(
        tool_name="ask_user",
        tool_call_id="question-call",
        action={
            "question": "Which environment?",
            "options": ["Test", "Production"],
            "recommendation": "Test",
            "questions": [{"question": "Which branch?", "options": ["main"]}],
        },
    )
    if scenario == "answered":
        events[120].update(kind="MessageEvent", source="user")
    if scenario == "inactive":
        events[240]["parent_id"] = "event-238"
        events[239]["parent_id"] = "event-0"
    pages = []

    def fake_request(method, path, **kwargs):
        assert method == "GET"
        if not path.endswith("/events/search"):
            return _state(execution_status="finished", leaf_event_id="event-240")
        params = kwargs["params"]
        pages.append(params)
        start = 0
        if params.get("page_id"):
            start = next(
                index for index, event in enumerate(events) if event["id"] == params["page_id"]
            )
        if params["sort_order"] == "TIMESTAMP_DESC":
            items = list(reversed(events[: start + 1]))[:100]
        else:
            items = events[start : start + 100]
        return {"items": items}

    monkeypatch.setattr(runtime, "_request", fake_request)
    question = runtime.get_pending_question(_handle())

    if scenario in {"answered", "inactive"}:
        assert question is None
    else:
        assert question is not None
        assert question.action_id == f"event-{question_index}"
        assert question.tool_call_id == "question-call"
        assert question.question == "Which environment?"
        assert question.options == ("Test", "Production")
        assert question.recommendation == "Test"
        assert question.follow_ups == (("Which branch?", ("main",), None),)
        assert question.cursor == "event-240"
    assert len(pages) == expected_pages
    assert all(page["sort_order"] == "TIMESTAMP_DESC" for page in pages)
    assert pages[0]["page_id"] == "event-240"


@pytest.mark.parametrize("status", ["finished", "deleting"])
def test_openhands_pending_question_skips_empty_or_deleting_conversations(
    openhands_settings, monkeypatch, status
):
    runtime = OpenHandsRuntime(openhands_settings)
    calls = []

    def fake_request(method, path, **kwargs):
        calls.append(path)
        return _state(execution_status=status, leaf_event_id=None)

    monkeypatch.setattr(runtime, "_request", fake_request)
    assert runtime.get_pending_question(_handle()) is None
    assert len(calls) == 1


@pytest.mark.parametrize("cycle", [False, True])
def test_openhands_pending_question_bounds_history_and_rejects_cycles(
    openhands_settings, monkeypatch, cycle
):
    runtime = OpenHandsRuntime(openhands_settings)
    pages = []

    def fake_request(method, path, **kwargs):
        if not path.endswith("/events/search"):
            return _state(execution_status="finished", leaf_event_id="event-1000")
        anchor = kwargs["params"]["page_id"]
        pages.append(anchor)
        parent = "event-1000" if cycle else f"event-{1000 - len(pages)}"
        return {"items": [{"id": anchor, "parent_id": parent, "kind": "ActionEvent"}]}

    monkeypatch.setattr(runtime, "_request", fake_request)
    with pytest.raises(DomainError) as caught:
        runtime.get_pending_question(_handle())
    if cycle:
        assert caught.value.code == "RUNTIME_EVENT_IDENTITY_INVALID"
        assert len(pages) == 1
    else:
        assert caught.value.code == "RUNTIME_EVENT_HISTORY_BUDGET_EXHAUSTED"
        assert caught.value.status == 503
        assert len(pages) == 8


def test_openhands_pending_question_shares_one_deadline_across_reads(
    openhands_settings, monkeypatch
):
    from flowweave.runtime import read_budget

    runtime = OpenHandsRuntime(openhands_settings)
    clock = [0.0]
    monkeypatch.setattr(read_budget, "monotonic", lambda: clock[0])
    calls = []

    def fake_request(method, path, **kwargs):
        calls.append(path)
        clock[0] = 9.0
        return _state(execution_status="finished", leaf_event_id="event-1")

    monkeypatch.setattr(runtime, "_request", fake_request)
    with pytest.raises(DomainError) as caught:
        runtime.get_pending_question(_handle())
    assert caught.value.code == "RUNTIME_BUSINESS_READ_TIMEOUT"
    assert len(calls) == 1


def test_openhands_projects_and_decides_native_confirmation_batch(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    action = {
        "kind": "ActionEvent",
        "id": "action-1",
        "parent_id": "user-1",
        "tool_name": "terminal",
        "tool_call_id": "call-1",
        "security_risk": "HIGH",
        "summary": "install package",
        "action": {"kind": "TerminalAction", "command": "uv add package", "token": "secret"},
    }
    responses = iter(
        [
            _state(execution_status="waiting_for_confirmation", leaf_event_id="action-1"),
            {"items": [{"kind": "MessageEvent", "id": "user-1"}, action]},
            _state(execution_status="waiting_for_confirmation", leaf_event_id="action-1"),
            {"items": [{"kind": "MessageEvent", "id": "user-1"}, action]},
            {"success": True},
        ]
    )
    requests: list[tuple[str, str, object]] = []

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("json")))
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)
    handle = _handle("user-1")
    pending = runtime.get_pending_confirmation(handle)

    assert pending is not None
    assert len(pending.actions) == 1
    assert pending.actions[0].action_id == "action-1"
    assert pending.actions[0].tool_name == "terminal"
    assert pending.actions[0].arguments == {"command": "uv add package", "token": "[redacted]"}
    result = runtime.respond_to_confirmation(
        handle, pending.pending_actions_digest, True, "approved"
    )
    assert result.status == "RUNNING"
    assert requests[-1] == (
        "POST",
        "/api/conversations/10000000-0000-4000-8000-000000000002/events/respond_to_confirmation",
        {"accept": True, "reason": "approved"},
    )


def test_openhands_confirmation_rejects_drifted_batch(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(execution_status="waiting_for_confirmation", leaf_event_id="action-2"),
            {
                "items": [
                    {
                        "kind": "ActionEvent",
                        "id": "action-2",
                        "tool_name": "terminal",
                        "tool_call_id": "call-2",
                        "action": {"kind": "TerminalAction", "command": "changed"},
                    }
                ]
            },
        ]
    )

    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: next(responses))
    with pytest.raises(DomainError) as raised:
        runtime.respond_to_confirmation(
            _handle(),
            "stale-digest",
            False,
            "no",
        )
    assert raised.value.code == "RUNTIME_CONFIRMATION_DRIFTED"


def test_openhands_run_uses_native_endpoint_without_user_message(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(execution_status="idle", leaf_event_id="reject-1"),
            {"success": True},
        ]
    )
    requests: list[tuple[str, str, object]] = []

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("json")))
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)
    result = runtime.run(_handle("action-1"))

    assert result == RuntimeResult(status="RUNNING", cursor="reject-1")
    assert requests == [
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002", None),
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/run", {}),
    ]


def test_openhands_run_does_not_retrigger_running_conversation(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str]] = []

    def fake_request(method: str, path: str, **_kwargs: object) -> dict[str, object]:
        requests.append((method, path))
        return _state(execution_status="running", leaf_event_id="running-1")

    monkeypatch.setattr(runtime, "_request", fake_request)
    result = runtime.run(_handle())

    assert result.cursor == "running-1"
    assert requests == [("GET", "/api/conversations/10000000-0000-4000-8000-000000000002")]


def test_openhands_run_continues_error_conversation(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str, object]] = []
    responses = iter(
        [
            _state(execution_status="error", leaf_event_id="gateway-error"),
            {"success": True},
        ]
    )

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("json")))
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)

    assert runtime.run(_handle("gateway-error")) == RuntimeResult(
        status="RUNNING", cursor="gateway-error"
    )
    assert requests == [
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002", None),
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/run", {}),
    ]


@pytest.mark.parametrize(
    "status",
    ["finished", "stuck", "waiting_for_confirmation"],
)
def test_openhands_run_does_not_retrigger_non_resumable_conversation(
    openhands_settings, monkeypatch, status
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str]] = []

    def fake_request(method: str, path: str, **_kwargs: object) -> dict[str, object]:
        requests.append((method, path))
        return _state(execution_status=status, leaf_event_id="after-confirmation")

    monkeypatch.setattr(runtime, "_request", fake_request)
    result = runtime.run(_handle("action-1"))

    assert result.cursor == "after-confirmation"
    assert requests == [("GET", "/api/conversations/10000000-0000-4000-8000-000000000002")]


def test_openhands_maps_disabled_confirmation_policy(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000007", "leaf_event_id": "event-never"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    request = _request()
    runtime.start(
        replace(
            request,
            agent_spec=replace(request.agent_spec, confirmation_policy="NEVER"),
        )
    )

    payload = captured["json"]
    assert isinstance(payload, dict)
    assert payload["confirmation_policy"] == {"kind": "NeverConfirm"}


def test_openhands_serializes_frozen_summarizing_condenser(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000005", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    request = _request()
    runtime.start(
        replace(
            request,
            agent_spec=replace(
                request.agent_spec,
                condenser=RuntimeCondenser(
                    kind="LLM_SUMMARIZING", max_size=80, max_tokens=120_000, keep_first=4
                ),
                condenser_provider=request.agent_spec.provider,
            ),
        )
    )

    payload = captured["json"]
    assert isinstance(payload, dict)
    condenser = payload["agent"]["condenser"]
    assert condenser == {
        "kind": "LLMSummarizingCondenser",
        "llm": {
            "model": "openai/gpt-5.6-sol",
            "base_url": "http://host.docker.internal:1234/v1",
            "api_key": "configured-secret",
            "usage_id": "condenser",
            "reasoning_effort": "high",
            "api_mode": "chat",
            "stream": True,
            "num_retries": 3,
            "retry_multiplier": 2.0,
            "retry_min_wait": 1,
            "retry_max_wait": 4,
            "timeout": 120,
            "max_input_tokens": 922000,
        },
        "max_size": 80,
        "max_tokens": 120_000,
        "keep_first": 4,
        "minimum_progress": 0.1,
        "hard_context_reset_max_retries": 5,
        "hard_context_reset_context_scaling": 0.8,
    }


def test_openhands_derives_native_condenser_token_limit_from_declared_window(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000005", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    request = _request()
    runtime.start(
        replace(
            request,
            agent_spec=replace(
                request.agent_spec,
                condenser=RuntimeCondenser(
                    kind="LLM_SUMMARIZING",
                    max_size=10_000,
                    max_tokens_ratio=0.9,
                    keep_first=4,
                ),
                condenser_provider=request.agent_spec.provider,
            ),
        )
    )

    payload = captured["json"]
    assert isinstance(payload, dict)
    condenser = payload["agent"]["condenser"]
    assert condenser["max_tokens"] == 829_800
    assert condenser["max_size"] == 10_000
    assert condenser["keep_first"] == 4


def test_openhands_condense_uses_native_endpoint_and_waits_for_event(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str, object, object]] = []

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("json"), kwargs.get("timeout")))
        return {"success": True}

    monkeypatch.setattr(runtime, "_request", fake_request)
    result = runtime.condense(_handle("event-4"))

    assert result == RuntimeResult(status="RUNNING", cursor="event-4")
    assert requests == [
        (
            "POST",
            "/api/conversations/10000000-0000-4000-8000-000000000002/condense",
            None,
            180,
        )
    ]


def test_openhands_fork_preserves_the_native_source_configuration(
    openhands_settings, monkeypatch, caplog
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str, object]] = []
    active_llm = {
        "usage_id": "flowweave:provider-1",
        "model": "openai/gpt-5.6-sol",
        "base_url": "http://host.docker.internal:1234/v1",
        "reasoning_effort": "high",
    }
    responses = iter(
        [
            _state(
                execution_status="idle",
                leaf_event_id="event-4",
                agent={"llm": active_llm},
            ),
            {
                "id": "10000000-0000-4000-8000-000000000003",
                "forked_from_conversation_id": ("10000000-0000-4000-8000-000000000002"),
                "forked_from_event_id": "event-4",
                "leaf_event_id": "event-4",
                "agent": {"llm": active_llm},
            },
        ]
    )

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("json")))
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)
    monkeypatch.setattr(
        runtime,
        "_active_event_window",
        lambda *_args, **_kwargs: (
            [{"kind": "MessageEvent", "id": "fork-private", "source": "agent"}],
            None,
        ),
    )
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)
    result = runtime.fork_conversation(
        _handle("event-4"),
        target_conversation_id="10000000-0000-4000-8000-000000000003",
        title="Fork",
        from_event_id="event-4",
        expected_source_leaf_event_id="event-4",
        reset_metrics=True,
    )

    assert result.handle.conversation_id == "10000000-0000-4000-8000-000000000003"
    assert requests[0][:2] == (
        "GET",
        "/api/conversations/10000000-0000-4000-8000-000000000002",
    )
    method, path, payload = requests[1]
    assert method == "POST"
    assert path == "/api/conversations/10000000-0000-4000-8000-000000000002/fork"
    assert isinstance(payload, dict)
    assert "condenser" not in payload
    assert payload["from_event_id"] == "event-4"
    assert payload["reset_metrics"] is True
    diagnostics = [
        record.getMessage()
        for record in caplog.records
        if "native_llm_binding_diagnostic" in record.getMessage()
    ]
    assert len(diagnostics) == 1
    assert "operation=fork_inheritance" in diagnostics[0]
    assert "matches=True" in diagnostics[0]
    assert "host.docker.internal" not in "\n".join(diagnostics)
    assert "configured-secret" not in "\n".join(diagnostics)
    fork_diagnostic = next(
        record.getMessage()
        for record in caplog.records
        if "native_fork_diagnostic source_conversation=" in record.getMessage()
    )
    assert "reset_metrics=True llm_matches=True" in fork_diagnostic
    assert "source_window_events=1" in fork_diagnostic
    assert "target_window_events=1" in fork_diagnostic
    assert "source_context_window=922000" in fork_diagnostic
    assert "target_context_window=922000" in fork_diagnostic
    assert "fork-private" not in fork_diagnostic


@pytest.mark.parametrize("source", [None, "f" * 40])
def test_governed_fork_refuses_a_runtime_without_the_native_contract(
    openhands_settings, monkeypatch, source
):
    from uuid import UUID

    from flowweave.runtime.child_creation import NativeChildPolicy, NativeForkChildAuthority

    runtime = OpenHandsRuntime(openhands_settings)
    target = UUID("10000000-0000-4000-8000-000000000003")
    authority = NativeForkChildAuthority(
        policy=NativeChildPolicy(
            parent_conversation_id=target,
            scope_id=target,
            runtime_session_id=target,
            generation=1,
            manifest_digest="a" * 64,
            max_active_children=3,
        ),
        launch_url="https://gateway.example/start",
        query_url="https://gateway.example/queries",
        command_url="https://gateway.example/commands",
    )

    def old_server(method, path, **_kwargs):
        assert (method, path) == ("GET", "/server_info")
        return {
            "capabilities": ["governed_conversation_fork_v1"] if source else [],
            "build_git_sha": source,
            "build_git_ref": source,
        }

    monkeypatch.setattr(runtime, "_request", old_server)
    with pytest.raises(DomainError) as caught:
        runtime.fork_conversation(
            _handle("event-4"),
            target_conversation_id=str(target),
            title="Fork",
            from_event_id="event-4",
            expected_source_leaf_event_id="event-4",
            reset_metrics=True,
            child_authority=authority,
        )
    assert caught.value.code == "AGENT_CHILD_PARENT_FORK_UNSUPPORTED"


def test_governed_fork_accepts_current_locked_source(openhands_settings, monkeypatch):
    from unittest.mock import Mock

    from flowweave.runtime.child_creation import NativeForkChildAuthority

    runtime = OpenHandsRuntime(openhands_settings)
    source = "c281b6b0088fa4c33a4e9707f5b1ac5b8e0a06c5"
    monkeypatch.setattr(runtime, "_request", lambda *args, **kwargs: {
        "capabilities": ["governed_conversation_fork_v1"],
        "build_git_sha": source,
        "build_git_ref": source,
    })
    state = Mock(side_effect=RuntimeError("validated native fork contract"))
    monkeypatch.setattr(runtime, "_conversation_state", state)
    with pytest.raises(RuntimeError, match="validated native fork contract"):
        runtime.fork_conversation(
            _handle("event-4"),
            target_conversation_id="10000000-0000-4000-8000-000000000003",
            title="Fork",
            from_event_id="event-4",
            expected_source_leaf_event_id="event-4",
            reset_metrics=True,
            child_authority=Mock(spec=NativeForkChildAuthority),
        )
    state.assert_called_once()


def test_openhands_forks_completed_history_while_a_later_turn_is_running(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str, object | None]] = []
    responses = iter(
        [
            _state(execution_status="running", leaf_event_id="active-action"),
            {
                "id": "10000000-0000-4000-8000-000000000003",
                "forked_from_conversation_id": "10000000-0000-4000-8000-000000000002",
                "forked_from_event_id": "completed-reply",
                "leaf_event_id": "completed-reply",
                "agent": {},
            },
        ]
    )

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("json")))
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)
    monkeypatch.setattr(
        runtime,
        "_active_branch_through",
        lambda *_args, **_kwargs: [
            {"id": "completed-reply", "kind": "ObservationEvent", "source": "environment"},
            {
                "id": "active-user",
                "kind": "MessageEvent",
                "source": "user",
                "parent_id": "completed-reply",
            },
            {"id": "active-action", "kind": "ActionEvent", "parent_id": "active-user"},
        ],
    )
    monkeypatch.setattr(runtime, "_active_event_window", lambda *_args, **_kwargs: ([], None))

    result = runtime.fork_conversation(
        _handle("completed-reply"),
        target_conversation_id="10000000-0000-4000-8000-000000000003",
        title="Fork",
        from_event_id="completed-reply",
        expected_source_leaf_event_id="completed-reply",
        reset_metrics=True,
    )

    assert result.source_event_id == "completed-reply"
    assert requests[1] == (
        "POST",
        "/api/conversations/10000000-0000-4000-8000-000000000002/fork",
        {
            "id": "10000000-0000-4000-8000-000000000003",
            "title": "Fork",
            "reset_metrics": True,
            "from_event_id": "completed-reply",
        },
    )


def test_openhands_rejects_fork_within_the_running_turn(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: _state(execution_status="running", leaf_event_id="active-action"),
    )
    monkeypatch.setattr(
        runtime,
        "_active_branch_through",
        lambda *_args, **_kwargs: [
            {"id": "current-reply", "kind": "ActionEvent"},
            {"id": "active-action", "kind": "ActionEvent", "parent_id": "current-reply"},
        ],
    )

    with pytest.raises(DomainError) as raised:
        runtime.fork_conversation(
            _handle("active-action"),
            target_conversation_id="10000000-0000-4000-8000-000000000003",
            title="Fork",
            from_event_id="current-reply",
            expected_source_leaf_event_id="active-action",
            reset_metrics=True,
        )

    assert raised.value.code == "RUNTIME_FORK_SOURCE_BUSY"


def test_openhands_resolves_visible_finish_to_executed_fork_boundary(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    requests: list[tuple[str, str, object | None]] = []
    finish_action = {
        "kind": "ActionEvent",
        "id": "finish-action",
        "parent_id": "user-1",
        "source": "agent",
        "tool_call_id": "finish-call",
        "action": {"kind": "FinishAction", "message": "done"},
    }
    finish_observation = {
        "kind": "ObservationEvent",
        "id": "finish-observation",
        "parent_id": "finish-action",
        "source": "environment",
        "action_id": "finish-action",
        "tool_call_id": "finish-call",
        "observation": {"kind": "FinishObservation", "content": "done"},
    }

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, kwargs.get("params")))
        if path.endswith("/events/finish-action"):
            return finish_action
        return {"items": [finish_action, finish_observation]}

    monkeypatch.setattr(runtime, "_request", fake_request)

    boundary = runtime.resolve_fork_boundary(_handle("finish-observation"), "finish-action")

    assert boundary == "finish-observation"
    assert OpenHandsRuntime._event_type(finish_action) == "COMPLETED"
    assert OpenHandsRuntime._event_type(finish_observation) == "TOOL_RESULT"
    assert OpenHandsRuntime._event_payload(finish_observation)["content"] == ""
    assert requests == [
        (
            "GET",
            "/api/conversations/10000000-0000-4000-8000-000000000002/events/finish-action",
            None,
        ),
        (
            "GET",
            "/api/conversations/10000000-0000-4000-8000-000000000002/events/search",
            {
                "limit": 100,
                "sort_order": "TIMESTAMP",
                "page_id": "finish-action",
            },
        ),
    ]


def test_openhands_read_events_projects_only_native_task_cumulative_usage(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            {"items": [], "next_page_id": None},
            _state(
                leaf_event_id="task-observation-1",
                stored_event_count=7654,
                stats={
                    "usage_to_metrics": {
                        "flowweave:provider-1": {"accumulated_cost": 9.0},
                        "task:task_00000001": {
                            "model_name": "openai/test-model",
                            "accumulated_cost": 0.125,
                            "accumulated_token_usage": {
                                "prompt_tokens": 120,
                                "completion_tokens": 30,
                                "cache_read_tokens": 40,
                                "cache_write_tokens": 5,
                                "reasoning_tokens": 7,
                                "context_window": 4096,
                                "per_turn_token": 150,
                            },
                        },
                    }
                },
            ),
        ]
    )
    monkeypatch.setattr(runtime, "_request", lambda *_args, **_kwargs: next(responses))

    batch = runtime.read_events(_handle())

    assert batch.stored_event_count == 7654
    assert len(batch.task_usage) == 1
    usage = batch.task_usage[0]
    assert usage.task_id == "task_00000001"
    assert usage.source_cursor == "task-observation-1"
    assert usage.accumulated_cost == 0.125
    assert usage.prompt_tokens == 120
    assert usage.completion_tokens == 30
    assert len(usage.digest) == 64


def test_openhands_conversation_context_reads_exact_current_view_tokens(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(
                agent={
                    "llm": {
                        "model": "openai/gpt-5.6-luna",
                        "usage_id": "flowweave:provider-1",
                    }
                },
                stats={
                    "usage_to_metrics": {
                        "condenser": {
                            "model_name": "openai/gpt-5.6-luna",
                            "accumulated_cost": 0.0,
                            "accumulated_token_usage": {
                                "prompt_tokens": 999,
                                "completion_tokens": 0,
                                "cache_read_tokens": 0,
                                "cache_write_tokens": 0,
                                "reasoning_tokens": 0,
                                "context_window": 20_000,
                                "per_turn_token": 999,
                            },
                        },
                        "flowweave:provider-1": {
                            "model_name": "openai/gpt-5.6-luna",
                            "accumulated_cost": 0.1,
                            "accumulated_token_usage": {
                                "prompt_tokens": 12_654,
                                "completion_tokens": 62,
                                "cache_read_tokens": 0,
                                "cache_write_tokens": 0,
                                "reasoning_tokens": 0,
                                "context_window": 922_000,
                                "per_turn_token": 6_380,
                            },
                        },
                    }
                },
            ),
            {"total_tokens": 42_000, "event_count": 87},
        ]
    )
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: next(responses),
    )

    assert runtime.conversation_context(_handle()) == {
        "used_tokens": 42_000,
        "view_event_count": 87,
        "window_tokens": 922_000,
        "cumulative_tokens": 13_715,
        "usage_current": True,
        "provider_id": "provider-1",
        "model_name": "openai/gpt-5.6-luna",
        "reasoning_effort": None,
        "condenser_max_size": None,
        "condenser_max_tokens": None,
    }


def test_openhands_conversation_context_exposes_zero_token_baseline_for_pinned_codex_model(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter(
        [
            _state(
                agent={
                    "llm": {
                        "model": "openai/gpt-5.4",
                        "usage_id": "flowweave:provider-1",
                        "max_input_tokens": 1_050_000,
                    }
                },
                stats={"usage_to_metrics": {}},
            ),
            {"total_tokens": 0, "event_count": 0},
        ]
    )
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: next(responses),
    )

    context = runtime.conversation_context(_handle())

    assert context["used_tokens"] == 0
    assert context["view_event_count"] == 0
    assert context["window_tokens"] == 1_050_000
    assert context["cumulative_tokens"] is None
    assert context["usage_current"] is True


def test_openhands_conversation_context_ignores_per_turn_token_from_unambiguous_bucket(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda _method, path, **_kwargs: (
            {"total_tokens": 21_000, "event_count": 41}
            if path.endswith("/context")
            else _state(
                agent={
                    "llm": {
                        "model": "openai/gpt-5.6-luna",
                        "usage_id": "flowweave:provider-current",
                        "max_input_tokens": 922_000,
                    }
                },
                stats={
                    "usage_to_metrics": {
                        "flowweave:provider-historical": {
                            "model_name": "openai/gpt-5.6-luna",
                            "accumulated_token_usage": {
                                "prompt_tokens": 6_320,
                                "completion_tokens": 60,
                                "cache_read_tokens": 0,
                                "cache_write_tokens": 0,
                                "reasoning_tokens": 0,
                                "context_window": 922_000,
                                "per_turn_token": 6_380,
                            },
                        }
                    }
                },
            )
        ),
    )

    context = runtime.conversation_context(_handle())

    assert context["used_tokens"] == 21_000
    assert context["view_event_count"] == 41
    assert context["usage_current"] is True


def test_openhands_conversation_context_uses_exact_view_despite_ambiguous_usage_buckets(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda _method, path, **_kwargs: (
            {"total_tokens": 30_000, "event_count": 52}
            if path.endswith("/context")
            else _state(
                agent={
                    "llm": {
                        "model": "openai/gpt-5.6-luna",
                        "usage_id": "flowweave:provider-current",
                        "max_input_tokens": 922_000,
                    }
                },
                stats={
                    "usage_to_metrics": {
                        "flowweave:provider-old-a": {
                            "model_name": "openai/gpt-5.6-luna",
                            "accumulated_token_usage": {"per_turn_token": 100},
                        },
                        "flowweave:provider-old-b": {
                            "model_name": "openai/gpt-5.6-luna",
                            "accumulated_token_usage": {"per_turn_token": 200},
                        },
                    }
                },
            )
        ),
    )

    context = runtime.conversation_context(_handle())

    assert context["used_tokens"] == 30_000
    assert context["view_event_count"] == 52
    assert context["usage_current"] is True


def test_openhands_conversation_context_keeps_endpoint_less_runtime_usage_unknown(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda _method, path, **_kwargs: (
            {"_flowweave_missing": True}
            if path.endswith("/context")
            else _state(
                agent={
                    "llm": {
                        "model": "openai/gpt-5.6-luna",
                        "usage_id": "flowweave:provider-1",
                        "max_input_tokens": 922_000,
                    }
                },
                stats={
                    "usage_to_metrics": {
                        "flowweave:provider-1": {
                            "model_name": "openai/gpt-5.6-luna",
                            "accumulated_token_usage": {"per_turn_token": 6_380},
                        }
                    }
                },
            )
        ),
    )

    context = runtime.conversation_context(_handle())

    assert context["used_tokens"] is None
    assert context["view_event_count"] is None
    assert context["usage_current"] is False


def test_openhands_conversation_context_keeps_legacy_view_event_count_unknown(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda _method, path, **_kwargs: (
            {"total_tokens": 21_000}
            if path.endswith("/context")
            else _state(
                agent={
                    "llm": {
                        "model": "openai/gpt-5.6-luna",
                        "usage_id": "flowweave:provider-1",
                        "max_input_tokens": 922_000,
                    }
                },
                stats={"usage_to_metrics": {}},
            )
        ),
    )

    context = runtime.conversation_context(_handle())

    assert context["used_tokens"] == 21_000
    assert context["view_event_count"] is None
    assert context["usage_current"] is True


@pytest.mark.parametrize("field", ["total_tokens", "event_count"])
@pytest.mark.parametrize("invalid_value", [None, True, -1, 1.5, "1234"])
def test_openhands_conversation_context_rejects_invalid_exact_view_metrics(
    openhands_settings, monkeypatch, field, invalid_value
):
    runtime = OpenHandsRuntime(openhands_settings)

    context_payload = {"total_tokens": 1_234, "event_count": 42}
    context_payload[field] = invalid_value
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda _method, path, **_kwargs: (
            context_payload
            if path.endswith("/context")
            else _state(
                agent={"llm": {"model": "openai/gpt-5.6-luna"}},
                stats={"usage_to_metrics": {}},
            )
        ),
    )

    with pytest.raises(DomainError) as raised:
        runtime.conversation_context(_handle())

    assert raised.value.code == "RUNTIME_USAGE_PROTOCOL_DRIFT"
    assert raised.value.status == 502
    assert raised.value.details == {"field": field}


@pytest.mark.parametrize(
    "metrics",
    [
        {"accumulated_cost": -0.1},
        {"accumulated_cost": 0.1, "accumulated_token_usage": {"prompt_tokens": -1}},
    ],
)
def test_openhands_rejects_invalid_native_task_usage(metrics):
    with pytest.raises(DomainError) as raised:
        OpenHandsRuntime._task_usage_snapshots(
            {"stats": {"usage_to_metrics": {"task:task_1": metrics}}},
            source_cursor="cursor-1",
        )
    assert raised.value.code == "RUNTIME_TASK_USAGE_PROTOCOL_DRIFT"


def test_openhands_normalizes_condensation_request_and_completion():
    request = {"kind": "CondensationRequest", "id": "condense-request-1"}
    completed = {
        "kind": "Condensation",
        "id": "condensation-1",
        "forgotten_event_ids": ["event-3", "event-2"],
        "summary": "Earlier work was summarized.",
        "summary_offset": 2,
        "llm_response_id": "response-1",
    }

    assert OpenHandsRuntime._event_type(request) == "CONDENSATION_REQUESTED"
    assert OpenHandsRuntime._event_payload(request)["event_name"] == "CondensationRequest"
    assert OpenHandsRuntime._event_type(completed) == "CONDENSATION_COMPLETED"
    assert OpenHandsRuntime._event_payload(completed) == {
        "source_type": "Condensation",
        "source": None,
        "content": "",
        "event_name": "Condensation",
        "forgotten_event_ids": ["event-2", "event-3"],
        "summary": "Earlier work was summarized.",
        "summary_offset": 2,
        "llm_response_id": "response-1",
    }


def test_openhands_projects_formal_security_analysis_without_analyzer_details():
    event = {
        "kind": "SecurityAnalysisEvent",
        "id": "security-analysis-1",
        "timestamp": "2026-10-16T10:00:00+00:00",
        "source": "environment",
        "parent_id": "tool-action-1",
        "analyzer": "PolicyAnalyzer",
        "policy": "NeverConfirm",
        "risks": {
            "tool-action-2": "HIGH",
            "tool-action-1": "LOW",
        },
        "details": {
            "tool-action-1": {
                "rationale": "Contains Bearer sk-should-not-appear",
                "endpoint": "https://private.example.test/analyze",
            }
        },
    }

    assert OpenHandsRuntime._event_type(event) == "SECURITY_ANALYSIS"
    payload = OpenHandsRuntime._event_payload(event)

    assert payload == {
        "source_type": "SecurityAnalysisEvent",
        "source": "environment",
        "content": "",
        "timestamp": "2026-10-16T10:00:00+00:00",
        "parent_id": "tool-action-1",
        "event_name": "SecurityAnalysisEvent",
        "security_analysis": {
            "analyzer": "PolicyAnalyzer",
            "policy": "NeverConfirm",
            "risks": [
                {"action_id": "tool-action-1", "security_risk": "LOW"},
                {"action_id": "tool-action-2", "security_risk": "HIGH"},
            ],
        },
    }
    serialized = json.dumps(payload)
    assert "rationale" not in serialized
    assert "private.example.test" not in serialized
    assert "sk-should-not-appear" not in serialized


@pytest.mark.parametrize(
    "event",
    (
        {
            "kind": "SecurityAnalysisEvent",
            "id": "security-analysis-invalid-risk",
            "source": "environment",
            "analyzer": "PolicyAnalyzer",
            "policy": "NeverConfirm",
            "risks": {"tool-action-1": "CRITICAL"},
        },
        {
            "kind": "SecurityAnalysisEvent",
            "id": "security-analysis-invalid-action",
            "source": "environment",
            "analyzer": "PolicyAnalyzer",
            "policy": "NeverConfirm",
            "risks": {"https://private.example.test/action": "HIGH"},
        },
        {
            "kind": "SecurityAnalysisEvent",
            "id": "security-analysis-invalid-policy",
            "source": "environment",
            "analyzer": "PolicyAnalyzer",
            "policy": "Never Confirm",
            "risks": {},
        },
    ),
)
def test_openhands_rejects_invalid_formal_security_analysis(event):
    with pytest.raises(DomainError) as raised:
        OpenHandsRuntime._event_payload(event)

    assert raised.value.code == "RUNTIME_SECURITY_ANALYSIS_PROTOCOL_DRIFT"


def test_openhands_projects_native_conversation_error_details():
    event = {
        "kind": "ConversationErrorEvent",
        "id": "error-1",
        "timestamp": "2026-08-26T10:00:05+00:00",
        "source": "environment",
        "parent_id": "user-1",
        "code": "LLMRateLimitError",
        "detail": "The usage limit has been reached",
        "classification": {"kind": "rate_limit", "retryable": True, "user_action": "retry"},
    }

    assert OpenHandsRuntime._event_type(event) == "ERROR"
    assert OpenHandsRuntime._event_payload(event) == {
        "source_type": "ConversationErrorEvent",
        "source": "environment",
        "content": "The usage limit has been reached",
        "timestamp": "2026-08-26T10:00:05+00:00",
        "parent_id": "user-1",
        "event_name": "ConversationErrorEvent",
        "error_code": "LLMRateLimitError",
        "classification": {"kind": "rate_limit", "retryable": True, "user_action": "retry"},
    }


@pytest.mark.parametrize(
    ("detail", "reason"),
    (
        (
            "Cannot condense 0 events. This typically occurs when a tool loop spans the view.",
            "no_eligible_events",
        ),
        (
            "Cannot apply condensation: events forgotten below minimum progress threshold.",
            "insufficient_progress",
        ),
        (
            "Summarization LLM call failed: https://private.example/v1 Bearer sk-secret",
            "summary_model_failed",
        ),
        ("A future native condenser detail with untrusted text", "unknown"),
    ),
)
def test_openhands_projects_condensation_failure_as_safe_structured_diagnostic(detail, reason):
    payload = OpenHandsRuntime._event_payload(
        {
            "kind": "ConversationErrorEvent",
            "id": "condensation-error",
            "source": "environment",
            "code": "NoCondensationAvailableException",
            "detail": detail,
        }
    )

    assert payload["error_code"] == "NoCondensationAvailableException"
    assert payload["classification"] == {
        "kind": "condensation",
        "reason": reason,
        "retryable": False,
    }
    assert payload["content"] == "Context condensation did not complete."
    assert "private.example" not in json.dumps(payload)
    assert "sk-secret" not in json.dumps(payload)


def test_openhands_redacts_unstructured_native_error_code():
    event = {
        "kind": "ConversationErrorEvent",
        "id": "error-private-code",
        "source": "environment",
        "code": "https://private.example/v1?token=secret",
        "detail": "safe detail",
    }

    payload = OpenHandsRuntime._event_payload(event)

    assert "error_code" not in payload


def test_openhands_logs_one_redacted_native_terminal_error_diagnostic(
    openhands_settings, monkeypatch, caplog
):
    runtime = OpenHandsRuntime(openhands_settings)
    error = {
        "kind": "ConversationErrorEvent",
        "id": "error-event-private",
        "source": "environment",
        "parent_id": "user-event-private",
        "code": "LLMNoResponseError",
        "detail": (
            "Unexpected completed event: <class 'litellm.types.llms.openai."
            "ResponseIncompleteEvent'> "
            "Bearer sk-should-not-appear"
        ),
        "llm_response_id": "response-private",
        "classification": {
            "kind": "transient",
            "retryable": True,
            "user_action": "retry",
        },
    }
    state = {
        "execution_status": "error",
        "leaf_event_id": "leaf-private",
        "agent": {
            "llm": {
                "usage_id": "flowweave:provider-private",
                "model": "openai/gpt-5.6-terra",
                "base_url": "https://private.example/v1",
                "api_mode": "responses",
                "litellm_extra_body": {"reasoning": {"effort": "high"}},
            }
        },
    }
    monkeypatch.setattr(runtime, "_conversation_state", lambda *_args, **_kwargs: state)
    monkeypatch.setattr(
        runtime,
        "_active_event_window",
        lambda *_args, **_kwargs: ([error], None),
    )
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)

    runtime.read_active_events(_handle())
    runtime.read_active_events(_handle())

    diagnostics = [
        record.getMessage()
        for record in caplog.records
        if "native_terminal_error_diagnostic" in record.getMessage()
    ]
    assert len(diagnostics) == 1
    message = diagnostics[0]
    assert "signature=responses_incomplete_event" in message
    assert "incomplete_reason=not_exposed" in message
    assert "error_code=LLMNoResponseError" in message
    assert "classification_retryable=True" in message
    assert "active_model=openai/gpt-5.6-terra" in message
    assert "active_api_mode=responses" in message
    assert "active_reasoning=high" in message
    for private_value in (
        "error-event-private",
        "user-event-private",
        "response-private",
        "leaf-private",
        "provider-private",
        "https://private.example",
        "sk-should-not-appear",
    ):
        assert private_value not in message


def test_openhands_terminal_diagnostic_extracts_tool_name_rejection_index():
    item = {
        "kind": "ConversationErrorEvent",
        "detail": "Azure rejected Invalid 'tools[35].name': private provider details",
    }

    assert OpenHandsRuntime._terminal_error_signature(item) == "llm_tool_name_rejected_35"


@pytest.mark.parametrize(
    ("detail_suffix", "expected"),
    [
        ("incomplete_details.reason=max_output_tokens", "max_output_tokens"),
        ("incomplete_details.reason=content_filter", "content_filter"),
        ("incomplete_details.reason=refusal", "refusal"),
        ("gateway connection terminated", "gateway_termination"),
        ("provider-private-detail", "not_exposed"),
    ],
)
def test_openhands_allowlists_incomplete_response_reason(detail_suffix, expected):
    event = {
        "kind": "ConversationErrorEvent",
        "detail": f"Unexpected completed event: ResponseIncompleteEvent {detail_suffix}",
    }

    assert OpenHandsRuntime._incomplete_response_reason(event) == expected


def test_openhands_logs_redacted_delivery_state_without_message_content(
    openhands_settings, monkeypatch, caplog
):
    runtime = OpenHandsRuntime(openhands_settings)
    state = _state(
        execution_status="running",
        leaf_event_id="assistant-private",
        agent={
            "llm": {
                "usage_id": "flowweave:provider-private",
                "model": "openai/gpt-5.6-terra",
                "base_url": "https://private.example/v1",
                "api_mode": "responses",
                "max_input_tokens": 922000,
            },
            "condenser": {"max_size": 10_000},
        },
        stats={"usage_to_metrics": {}},
    )
    events = [
        {
            "kind": "MessageEvent",
            "id": "user-private",
            "source": "user",
            "llm_message": {"role": "user", "content": "prompt-private"},
        },
        {
            "kind": "MessageEvent",
            "id": "assistant-private",
            "source": "agent",
            "llm_message": {"role": "assistant", "content": "answer-private"},
        },
    ]
    monkeypatch.setattr(runtime, "_conversation_state", lambda *_args, **_kwargs: state)
    monkeypatch.setattr(
        runtime,
        "_active_event_window",
        lambda *_args, **_kwargs: (events, "older-private"),
    )
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)

    runtime.log_delivery_diagnostic(
        _handle(),
        operation="agent_running_direct",
        readiness=RuntimeInputReadiness(ready=False, execution_status="running"),
    )

    message = next(
        record.getMessage()
        for record in caplog.records
        if "native_delivery_diagnostic operation=" in record.getMessage()
    )
    assert "operation=agent_running_direct" in message
    assert "ready=False execution_status=running" in message
    assert "window_events=2 window_truncated=True" in message
    assert "user_events=1 assistant_events=1 error_events=0" in message
    assert "active_model=openai/gpt-5.6-terra" in message
    assert "context_used=None context_window=922000" in message
    assert "condenser_max_size=10000" in message
    for private_value in (
        "user-private",
        "assistant-private",
        "older-private",
        "prompt-private",
        "answer-private",
        "provider-private",
        "https://private.example",
    ):
        assert private_value not in message


def test_openhands_delivery_diagnostic_failure_does_not_escape(
    openhands_settings, monkeypatch, caplog
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("secret-detail")),
    )
    caplog.set_level(logging.WARNING, logger=openhands_module.__name__)

    runtime.log_delivery_diagnostic(_handle(), operation="agent_idle_send")

    message = next(
        record.getMessage()
        for record in caplog.records
        if "native_delivery_diagnostic_failed" in record.getMessage()
    )
    assert "failure_type=RuntimeError" in message
    assert "secret-detail" not in message


def test_openhands_projects_interrupted_agent_error_details():
    event = {
        "kind": "AgentErrorEvent",
        "id": "agent-error-1",
        "timestamp": "2026-08-26T10:00:05+00:00",
        "source": "agent",
        "parent_id": "tool-action-1",
        "tool_call_id": "tool-call-1",
        "tool_name": "terminal",
        "error": "Tool call interrupted before completion. The conversation was paused.",
        "classification": {"kind": "agent_action", "retryable": True, "user_action": "retry"},
    }

    assert OpenHandsRuntime._event_type(event) == "ERROR"
    assert OpenHandsRuntime._event_payload(event) == {
        "source_type": "AgentErrorEvent",
        "source": "agent",
        "content": "Tool call interrupted before completion. The conversation was paused.",
        "timestamp": "2026-08-26T10:00:05+00:00",
        "parent_id": "tool-action-1",
        "event_name": "AgentErrorEvent",
        "classification": {"kind": "agent_action", "retryable": True, "user_action": "retry"},
    }


def test_openhands_does_not_turn_an_explicit_pause_into_a_runtime_failure(openhands_settings):
    runtime = OpenHandsRuntime(openhands_settings)
    result = runtime._result_from_events(
        _handle(),
        [
            {
                "kind": "AgentErrorEvent",
                "id": "pause-observation-1",
                "parent_id": "tool-action-1",
                "tool_call_id": "tool-call-1",
                "error": "Tool call interrupted before completion. The conversation was paused.",
            }
        ],
        "pause-observation-1",
    )

    assert result is None


def test_openhands_keeps_retryable_agent_tool_error_non_terminal(openhands_settings):
    runtime = OpenHandsRuntime(openhands_settings)
    result = runtime._result_from_events(
        _handle(),
        [
            {
                "kind": "AgentErrorEvent",
                "id": "tool-validation-1",
                "parent_id": "tool-action-1",
                "tool_call_id": "tool-call-1",
                "tool_name": "read_referenced_conversation",
                "error": "Error validating tool arguments",
                "classification": {
                    "kind": "agent_action",
                    "retryable": True,
                    "user_action": "retry",
                },
            }
        ],
        "tool-validation-1",
    )

    assert result is None


def test_openhands_keeps_a_restart_interruption_as_a_runtime_failure(openhands_settings):
    runtime = OpenHandsRuntime(openhands_settings)
    error = (
        "A restart occurred while this tool was in progress. This may indicate a fatal memory "
        "error or system crash. The tool execution was interrupted and did not complete."
    )
    result = runtime._result_from_events(
        _handle(),
        [
            {
                "kind": "AgentErrorEvent",
                "id": "restart-observation-1",
                "parent_id": "tool-action-1",
                "tool_call_id": "tool-call-1",
                "error": error,
            }
        ],
        "restart-observation-1",
    )

    assert result is not None
    assert result.status == "FAILED"
    assert result.error == error


def test_openhands_does_not_fail_a_completed_reply_for_late_autotitle_error(
    openhands_settings,
):
    runtime = OpenHandsRuntime(openhands_settings)
    result = runtime._result_from_events(
        _handle(),
        [
            {
                "kind": "MessageEvent",
                "id": "assistant-1",
                "source": "agent",
                "parent_id": "user-1",
                "llm_message": {"role": "assistant", "content": "已完成"},
            },
            {
                "kind": "ConversationErrorEvent",
                "id": "title-error",
                "source": "environment",
                "parent_id": "user-1",
                "code": "NotFoundError",
                "detail": "title provider returned 404",
            },
        ],
        "title-error",
        assistant_message_is_final=True,
    )

    assert result is not None
    assert result.status == "COMPLETED"
    assert result.final_message == "已完成"


def test_openhands_keeps_an_error_from_a_different_turn_after_an_assistant_reply(
    openhands_settings,
):
    runtime = OpenHandsRuntime(openhands_settings)
    result = runtime._result_from_events(
        _handle(),
        [
            {
                "kind": "MessageEvent",
                "id": "assistant-1",
                "source": "agent",
                "parent_id": "old-user",
                "llm_message": {"role": "assistant", "content": "较早回复"},
            },
            {
                "kind": "ConversationErrorEvent",
                "id": "current-error",
                "source": "environment",
                "parent_id": "current-user",
                "code": "LLMRateLimitError",
                "detail": "当前回合失败",
            },
        ],
        "current-error",
    )

    assert result is not None
    assert result.status == "FAILED"
    assert result.error == "当前回合失败"


def test_openhands_projects_native_task_tool_lifecycle_without_fabricating_child_api():
    requested = {
        "kind": "ActionEvent",
        "id": "task-action-1",
        "tool_call_id": "task-call-1",
        "llm_response_id": "task-response-1",
        "action": {
            "kind": "TaskAction",
            "description": "review change",
            "prompt": "Review token=private without leaking it into the summary.",
            "subagent_type": "reviewer",
            "resume": None,
        },
    }
    completed = {
        "kind": "ObservationEvent",
        "id": "task-observation-1",
        "action_id": "task-action-1",
        "tool_call_id": "task-call-1",
        "observation": {
            "kind": "TaskObservation",
            "content": [{"type": "text", "text": "Looks good."}],
            "is_error": False,
            "task_id": "task_00000001",
            "subagent": "reviewer",
            "status": "completed",
        },
    }

    requested_payload = OpenHandsRuntime._event_payload(requested)
    completed_payload = OpenHandsRuntime._event_payload(completed)

    assert OpenHandsRuntime._event_type(requested) == "TOOL_CALL"
    assert requested_payload["runtime_task"] == {
        "phase": "REQUESTED",
        "action_event_id": "task-action-1",
        "tool_call_id": "task-call-1",
        "llm_response_id": "task-response-1",
        "subagent_type": "reviewer",
        "description": "review change",
        "resume_task_id": None,
    }
    assert "prompt" not in requested_payload["runtime_task"]
    assert "prompt" not in requested_payload["details"]
    assert OpenHandsRuntime._event_type(completed) == "TOOL_RESULT"
    assert completed_payload["runtime_task"] == {
        "phase": "COMPLETED",
        "action_event_id": "task-action-1",
        "observation_event_id": "task-observation-1",
        "tool_call_id": "task-call-1",
        "task_id": "task_00000001",
        "subagent_type": "reviewer",
        "status": "completed",
        "outcome": {
            "is_error": False,
            "content": [{"type": "text", "text": "Looks good."}],
        },
    }


def test_openhands_projects_native_skill_activation_and_invocation_events():
    activated = {
        "kind": "MessageEvent",
        "id": "message-1",
        "activated_skills": ["requirements"],
        "llm_message": {"content": [{"type": "text", "text": "$requirements"}]},
    }
    invoked = {
        "kind": "ActionEvent",
        "id": "skill-action-1",
        "tool_call_id": "skill-call-1",
        "llm_response_id": "response-1",
        "action": {"kind": "InvokeSkillAction", "name": "requirements"},
    }
    loaded = {
        "kind": "ObservationEvent",
        "id": "skill-observation-1",
        "action_id": "skill-action-1",
        "tool_call_id": "skill-call-1",
        "observation": {
            "kind": "InvokeSkillObservation",
            "skill_name": "requirements",
            "is_error": False,
            "content": [{"type": "text", "text": "governed skill body"}],
        },
    }

    assert OpenHandsRuntime._event_payload(activated)["activated_skills"] == ["requirements"]
    assert OpenHandsRuntime._event_payload(invoked)["runtime_skill"] == {
        "phase": "INVOKED",
        "skill_name": "requirements",
        "action_event_id": "skill-action-1",
        "tool_call_id": "skill-call-1",
        "llm_response_id": "response-1",
    }
    assert OpenHandsRuntime._event_payload(loaded)["runtime_skill"] == {
        "phase": "LOADED",
        "skill_name": "requirements",
        "action_event_id": "skill-action-1",
        "observation_event_id": "skill-observation-1",
        "tool_call_id": "skill-call-1",
    }


def test_openhands_projects_native_task_error_as_terminal_task_error():
    failed = {
        "kind": "ObservationEvent",
        "id": "task-observation-2",
        "action_id": "task-action-2",
        "tool_call_id": "task-call-2",
        "observation": {
            "kind": "TaskObservation",
            "content": [{"type": "text", "text": "Budget exceeded."}],
            "is_error": True,
            "task_id": "task_00000002",
            "subagent": "reviewer",
            "status": "error",
        },
    }

    assert OpenHandsRuntime._event_payload(failed)["runtime_task"] == {
        "phase": "ERROR",
        "action_event_id": "task-action-2",
        "observation_event_id": "task-observation-2",
        "tool_call_id": "task-call-2",
        "task_id": "task_00000002",
        "subagent_type": "reviewer",
        "status": "error",
        "outcome": {
            "is_error": True,
            "content": [{"type": "text", "text": "Budget exceeded."}],
        },
    }


def test_openhands_pending_actions_only_use_active_branch():
    actions = OpenHandsRuntime._pending_actions(
        [
            {"kind": "MessageEvent", "id": "root"},
            {
                "kind": "ActionEvent",
                "id": "abandoned",
                "parent_id": "root",
                "tool_name": "terminal",
                "tool_call_id": "old",
                "action": {"kind": "TerminalAction", "command": "old"},
            },
            {
                "kind": "ActionEvent",
                "id": "active",
                "parent_id": "root",
                "tool_name": "file_editor",
                "tool_call_id": "new",
                "action": {"kind": "FileEditorAction", "path": "README.md"},
            },
        ],
        "active",
    )
    assert [item.action_id for item in actions] == ["active"]


def test_openhands_cancel_waits_until_agent_is_no_longer_running(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    responses = iter([{"ok": True}, {"execution_status": "running"}, {"execution_status": "idle"}])
    requests: list[tuple[str, str, bool]] = []

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, bool(kwargs.get("missing_ok"))))
        return next(responses)

    monkeypatch.setattr(runtime, "_request", fake_request)
    runtime.cancel(_handle("cursor-1"))

    assert requests == [
        ("POST", "/api/conversations/10000000-0000-4000-8000-000000000002/interrupt", True),
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002", True),
        ("GET", "/api/conversations/10000000-0000-4000-8000-000000000002", True),
    ]


def test_openhands_cancel_treats_missing_conversation_as_already_stopped(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)

    def fake_request(_method: str, _path: str, **_kwargs: object) -> dict[str, object]:
        return {"_flowweave_missing": True}

    monkeypatch.setattr(runtime, "_request", fake_request)
    runtime.cancel(
        RuntimeHandle(
            "env-exec:fw-sbx-flow-run-1",
            "missing-conversation",
            None,
            "runtime-1",
            "fw-sbx-flow-run-1",
        )
    )


def _plugin_validation_request() -> RuntimePluginValidationRequest:
    validation_id = "33333333-3333-4333-8333-333333333333"
    return RuntimePluginValidationRequest(
        plugin=RuntimePlugin(
            name="governed-review",
            source=(
                f"/runtime/capabilities/nodes/plugin-probe-{validation_id}/plugins/governed-review"
            ),
            content_hash="a" * 64,
        ),
        validation_id=validation_id,
        runtime_resource_id="11111111-1111-4111-8111-111111111111",
        runtime_resource_name="fw-sbx-plugin-probe",
    )


def _plugin_loader_report() -> dict[str, object]:
    return {
        "plugin_name": "governed-review",
        "plugin_version": "1.0.0",
        "skill_count": 0,
        "command_count": 1,
        "agent_count": 0,
        "mcp_server_count": 0,
        "has_hooks": False,
    }


def test_openhands_validates_plugin_locally_with_fixed_owned_operation(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def validate(_settings, **kwargs):
        captured.update(kwargs)
        return _plugin_loader_report()

    monkeypatch.setattr(openhands_module, "validate_owned_runtime_plugin", validate)
    result = runtime.validate_plugin(_plugin_validation_request())

    assert result.plugin_name == "governed-review"
    assert result.command_count == 1
    assert captured == {
        "resource_name": "fw-sbx-plugin-probe",
        "resource_id": "11111111-1111-4111-8111-111111111111",
        "validation_id": "33333333-3333-4333-8333-333333333333",
        "plugin_path": (
            "/runtime/capabilities/nodes/plugin-probe-"
            "33333333-3333-4333-8333-333333333333/plugins/governed-review"
        ),
    }


def test_openhands_validates_plugin_remotely_with_fixed_controller_payload(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(
            update={
                "docker_controller_mode": "remote",
                "docker_controller_api_key": "a" * 32,
            }
        )
    )
    captured: dict[str, object] = {}

    def post(_client, path, payload, *, timeout):
        captured.update(path=path, payload=payload, timeout=timeout)
        return _plugin_loader_report()

    monkeypatch.setattr(DockerControllerClient, "post", post)
    result = runtime.validate_plugin(_plugin_validation_request())

    assert result.plugin_version == "1.0.0"
    assert captured == {
        "path": "/v1/runtimes/validate-plugin",
        "payload": {
            "resource_name": "fw-sbx-plugin-probe",
            "resource_id": "11111111-1111-4111-8111-111111111111",
            "validation_id": "33333333-3333-4333-8333-333333333333",
            "plugin_path": (
                "/runtime/capabilities/nodes/plugin-probe-"
                "33333333-3333-4333-8333-333333333333/plugins/governed-review"
            ),
        },
        "timeout": 30,
    }


def test_openhands_plugin_validation_rejects_loader_protocol_drift(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    invalid = {**_plugin_loader_report(), "command_count": -1}
    monkeypatch.setattr(
        openhands_module,
        "validate_owned_runtime_plugin",
        lambda *_args, **_kwargs: invalid,
    )

    with pytest.raises(DomainError) as raised:
        runtime.validate_plugin(_plugin_validation_request())

    assert raised.value.code == "RUNTIME_PROTOCOL_ERROR"


def test_openhands_routes_agent_workspace_rename_and_delete(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    handle = RuntimeHandle(
        job_id="agent-workspace:workspace-1",
        conversation_id="10000000-0000-4000-8000-000000000020",
        runtime_resource_name="fw-sbx-agent-workspace-1",
    )
    requests: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        requests.append((method, path, dict(kwargs)))
        return {"success": True}

    monkeypatch.setattr(runtime, "_request", request)
    runtime.rename_conversation(handle, "Renamed")
    runtime.delete_conversation(handle)

    assert [(method, path) for method, path, _ in requests] == [
        ("PATCH", "/api/conversations/10000000-0000-4000-8000-000000000020"),
        ("DELETE", "/api/conversations/10000000-0000-4000-8000-000000000020"),
    ]
    assert requests[0][2]["json"] == {"title": "Renamed"}
    for _method, _path, request_kwargs in requests:
        assert request_kwargs["base_url"] == "http://fw-sbx-agent-workspace-1:8000"
        assert request_kwargs["session_api_key"] == derive_runtime_session_key(
            openhands_settings.openhands_session_api_key,
            openhands_settings.sandbox_manager_scope,
            "fw-sbx-agent-workspace-1",
        )


def test_formal_reads_are_isolated_by_generation_and_preserve_one_peer_slot(
    openhands_settings, monkeypatch
):
    configured = openhands_settings.model_copy(
        update={
            "runtime_read_per_runtime_concurrency": 2,
            "runtime_read_slot_timeout_seconds": 0.05,
        }
    )
    runtime = OpenHandsRuntime(configured)
    handle_a = _handle()
    handle_b = replace(handle_a, conversation_id="20000000-0000-4000-8000-000000000001")
    handle_other_runtime = replace(handle_a, job_id="env-exec:fw-sbx-flow-run-2")
    started_a = Event()
    started_b = Event()
    release = Event()
    metrics = Metrics()

    def runtime_url(handle: RuntimeHandle) -> str:
        return f"http://{handle.job_id.removeprefix('env-exec:')}:8000"

    monkeypatch.setattr(runtime, "_base_url_for_handle", runtime_url)

    def blocked_read(handle: RuntimeHandle, started: Event) -> None:
        token = bind_metrics(metrics)
        try:
            with runtime._formal_read_bulkhead(handle):  # pyright: ignore[reportPrivateUsage]
                started.set()
                assert release.wait(timeout=1)
        finally:
            reset_metrics(token)

    token = bind_metrics(metrics)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            blocked_a = executor.submit(blocked_read, handle_a, started_a)
            blocked_b = executor.submit(blocked_read, handle_b, started_b)
            assert started_a.wait(timeout=1)
            assert started_b.wait(timeout=1)
            # A and B occupy the two slots of one Runtime generation. A third
            # read is rejected locally rather than queueing behind their stall.
            with pytest.raises(DomainError) as caught:
                with runtime._formal_read_bulkhead(handle_b):  # pyright: ignore[reportPrivateUsage]
                    raise AssertionError("the Runtime bulkhead should reject the third read")
            assert caught.value.code == "RUNTIME_READ_PER_RUNTIME_SATURATED"
            # A different Runtime generation remains available despite A/B.
            with runtime._formal_read_bulkhead(handle_other_runtime):  # pyright: ignore[reportPrivateUsage]
                pass
            release.set()
            blocked_a.result(timeout=1)
            blocked_b.result(timeout=1)
    finally:
        reset_metrics(token)

    rendered = metrics.render()
    assert "flowweave_runtime_formal_read_active 0" in rendered
    assert "flowweave_runtime_formal_read_capacity 4" in rendered
    assert "flowweave_runtime_formal_read_generations 2" in rendered


def test_reload_reserves_same_generation_formal_read_slot(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(
            update={
                "runtime_read_per_runtime_concurrency": 1,
                "runtime_read_slot_timeout_seconds": 0.02,
            }
        )
    )
    handle = _handle()
    started = Event()
    release = Event()
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime:8000")

    def blocked_reload(_handle, *, expected=None):
        started.set()
        assert release.wait(timeout=1)
        return None

    monkeypatch.setattr(runtime, "_reload_conversation", blocked_reload)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(runtime.reload_conversation, handle)
        assert started.wait(timeout=1)
        try:
            with pytest.raises(DomainError) as caught:
                with runtime._formal_read_bulkhead(handle):  # pyright: ignore[reportPrivateUsage]
                    pass
            assert caught.value.code == "RUNTIME_READ_PER_RUNTIME_SATURATED"
        finally:
            release.set()
        future.result(timeout=1)


def test_hydration_deadline_is_shared_by_successive_native_requests(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    timeouts: list[float] = []

    class SlowClient:
        def request(self, method, url, **kwargs):
            timeouts.append(kwargs["timeout"])
            time.sleep(0.05 if len(timeouts) == 1 else 0.12)
            return httpx.Response(200, json={}, request=httpx.Request(method, url))

    monkeypatch.setattr(runtime, "_transport", lambda: SimpleNamespace(regular=SlowClient()))
    with hydration_read_budget(0.15):
        runtime._request(  # pyright: ignore[reportPrivateUsage]
            "GET", "/first", base_url="http://runtime:8000", session_api_key="test"
        )
        with pytest.raises(DomainError) as caught:
            runtime._request(  # pyright: ignore[reportPrivateUsage]
                "GET", "/second", base_url="http://runtime:8000", session_api_key="test"
            )
    assert caught.value.code == "RUNTIME_BUSINESS_READ_TIMEOUT"
    assert len(timeouts) == 2
    assert 0 < timeouts[1] < timeouts[0] <= 0.15


def test_auxiliary_reads_do_not_consume_formal_runtime_capacity(openhands_settings, monkeypatch):
    configured = openhands_settings.model_copy(
        update={
            "runtime_read_per_runtime_concurrency": 1,
            "runtime_read_slot_timeout_seconds": 0.05,
        }
    )
    runtime = OpenHandsRuntime(configured)
    handle = _handle()
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime:8000")
    started = Event()
    release = Event()

    def blocked_auxiliary_read() -> None:
        with runtime._auxiliary_read_bulkhead(handle):  # pyright: ignore[reportPrivateUsage]
            started.set()
            assert release.wait(timeout=1)

    with ThreadPoolExecutor(max_workers=1) as executor:
        blocked = executor.submit(blocked_auxiliary_read)
        assert started.wait(timeout=1)
        # Auxiliary display refreshes have their own lane and must not consume
        # the formal event-recovery capacity for this Runtime generation.
        with runtime._formal_read_bulkhead(handle):  # pyright: ignore[reportPrivateUsage]
            pass
        with pytest.raises(DomainError) as caught:
            with runtime._auxiliary_read_bulkhead(handle):  # pyright: ignore[reportPrivateUsage]
                raise AssertionError("the auxiliary lane should reject this read")
        assert caught.value.code == "RUNTIME_AUXILIARY_READ_SATURATED"
        release.set()
        blocked.result(timeout=1)


def test_formal_reads_are_bounded_per_runtime_generation(openhands_settings, monkeypatch):
    configured = openhands_settings.model_copy(
        update={
            "runtime_read_per_runtime_concurrency": 1,
            "runtime_read_slot_timeout_seconds": 0.05,
        }
    )
    runtime = OpenHandsRuntime(configured)
    handle_a = _handle()
    handle_b = replace(handle_a, job_id="env-exec:fw-sbx-flow-run-2")
    started = Event()
    release = Event()

    def runtime_url(handle: RuntimeHandle) -> str:
        return f"http://{handle.job_id.removeprefix('env-exec:')}:8000"

    monkeypatch.setattr(runtime, "_base_url_for_handle", runtime_url)

    def blocked_read() -> None:
        with runtime._formal_read_bulkhead(handle_a):  # pyright: ignore[reportPrivateUsage]
            started.set()
            assert release.wait(timeout=1)

    with ThreadPoolExecutor(max_workers=1) as executor:
        blocked = executor.submit(blocked_read)
        assert started.wait(timeout=1)
        with pytest.raises(DomainError) as caught:
            with runtime._formal_read_bulkhead(handle_a):  # pyright: ignore[reportPrivateUsage]
                raise AssertionError("the Runtime bulkhead should reject this read")
        assert caught.value.code == "RUNTIME_READ_PER_RUNTIME_SATURATED"
        # A different Runtime generation retains its own formal-read capacity.
        with runtime._formal_read_bulkhead(handle_b):  # pyright: ignore[reportPrivateUsage]
            pass
        release.set()
        blocked.result(timeout=1)


def test_background_search_yields_to_active_formal_reads(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    handle = _handle()
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime:8000")
    formal_started = Event()
    release_formal = Event()
    background_finished = Event()

    def formal_read() -> None:
        with runtime._formal_read_bulkhead(handle):  # pyright: ignore[reportPrivateUsage]
            formal_started.set()
            assert release_formal.wait(timeout=1)

    def background_wait() -> None:
        runtime._yield_background_search_to_formal_reads(handle)  # pyright: ignore[reportPrivateUsage]
        background_finished.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        formal = executor.submit(formal_read)
        assert formal_started.wait(timeout=1)
        background = executor.submit(background_wait)
        assert not background_finished.wait(timeout=0.1)
        release_formal.set()
        formal.result(timeout=1)
        background.result(timeout=1)
        assert background_finished.is_set()


def test_formal_read_timeout_has_a_stable_business_code(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    handle = _handle()
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime:8000")
    monkeypatch.setattr(runtime, "_session_key_for_handle", lambda _handle: "session-key")

    class Client:
        def request(self, *_args, **_kwargs):
            raise httpx.ReadTimeout("formal read timed out")

    monkeypatch.setattr(runtime, "_transport", lambda: SimpleNamespace(regular=Client()))
    with pytest.raises(DomainError) as caught:
        runtime.conversation_runtime(handle)
    assert caught.value.code == "RUNTIME_BUSINESS_READ_TIMEOUT"


def test_openhands_background_search_reads_all_native_pages(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    calls: list[dict[str, object]] = []

    def request(*_args, **kwargs):
        calls.append(kwargs)
        return {
            "items": [],
            "next_page_id": f"page-{len(calls)}" if len(calls) < 9 else None,
        }

    monkeypatch.setattr(runtime, "_request", request)
    result = runtime.search_message_events(_handle(), "needle")

    assert result.events == ()
    assert not result.truncated
    assert len(calls) == 9


def test_openhands_background_search_returns_all_native_matches(openhands_settings, monkeypatch):
    runtime = OpenHandsRuntime(openhands_settings)
    items = [
        {
            "kind": "MessageEvent",
            "id": f"event-{index}",
            "source": "user",
            "llm_message": {"role": "user", "content": f"needle {index}"},
        }
        for index in range(101)
    ]
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: {
            "items": items,
            "next_page_id": None,
        },
    )

    result = runtime.search_message_events(_handle(), "needle")

    assert [event.cursor for event in result.events] == [f"event-{index}" for index in range(101)]
    assert not result.truncated


def test_openhands_background_search_finishes_when_native_pagination_ends(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime, "_request", lambda *_args, **_kwargs: {"items": [], "next_page_id": None}
    )

    result = runtime.search_message_events(_handle(), "needle")

    assert result.events == ()
    assert not result.truncated


def test_nested_formal_read_budget_never_renews_parent(monkeypatch):
    from flowweave.runtime import read_budget

    now = [100.0]
    monkeypatch.setattr(read_budget, "monotonic", lambda: now[0])
    with read_budget.hydration_read_budget(10):
        now[0] += 3
        with read_budget.formal_read_budget(8):
            assert read_budget.hydration_time_left() == 7
            now[0] += 6
            with read_budget.formal_read_budget(8):
                assert read_budget.hydration_time_left() == 1
                now[0] += 2
                with pytest.raises(DomainError, match="exceeded its deadline"):
                    read_budget.hydration_time_left()
            with pytest.raises(DomainError):
                read_budget.hydration_time_left()
    assert read_budget.hydration_time_left() is None


def test_native_formal_operation_bounds_serial_default_http_calls(openhands_settings, monkeypatch):
    from flowweave.runtime import read_budget

    runtime = OpenHandsRuntime(openhands_settings)
    now = [100.0]
    timeouts: list[float] = []
    monkeypatch.setattr(read_budget, "monotonic", lambda: now[0])
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime:8000")

    class Client:
        def request(self, method, url, **kwargs):
            timeouts.append(kwargs["timeout"])
            now[0] += 3
            return httpx.Response(200, json={}, request=httpx.Request(method, url))

    monkeypatch.setattr(runtime, "_transport", lambda: SimpleNamespace(regular=Client()))

    def reload(_handle, *, expected=None):
        for _ in range(4):
            # Readiness/availability may re-enter; none may renew the deadline.
            with runtime._formal_read_bulkhead(_handle):
                runtime._request(
                    "GET", "/events/test", base_url="http://runtime:8000", session_api_key="test"
                )

    monkeypatch.setattr(runtime, "_reload_conversation", reload)
    with pytest.raises(DomainError) as caught:
        runtime.reload_conversation(_handle())
    assert caught.value.code == "RUNTIME_BUSINESS_READ_TIMEOUT"
    assert timeouts == [8, 5, 2]
    with read_budget.formal_read_budget(1):
        now[0] += 2
        with pytest.raises(DomainError):
            runtime._request(
                "GET", "/events/test", base_url="http://runtime:8000", session_api_key="test"
            )
    assert timeouts == [8, 5, 2]
    assert runtime._formal_read_active == {}
    assert read_budget.hydration_time_left() is None


def test_formal_slot_wait_consumes_http_budget_and_records_pressure(
    openhands_settings, monkeypatch
):
    runtime = OpenHandsRuntime(
        openhands_settings.model_copy(update={"runtime_read_per_runtime_concurrency": 1})
    )
    handle = _handle()
    started = Event()
    release = Event()
    timeouts: list[float] = []
    metrics = Metrics()
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime:8000")

    class Client:
        def request(self, method, url, **kwargs):
            timeouts.append(kwargs["timeout"])
            return httpx.Response(200, json={}, request=httpx.Request(method, url))

    monkeypatch.setattr(runtime, "_transport", lambda: SimpleNamespace(regular=Client()))

    def occupy():
        with runtime._formal_read_bulkhead(handle):
            started.set()
            assert release.wait(2)

    token = bind_metrics(metrics)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            occupied = executor.submit(occupy)
            assert started.wait(1)

            def unblock():
                time.sleep(0.05)
                release.set()

            unblocker = executor.submit(unblock)
            with hydration_read_budget(0.3):
                with runtime._formal_read_bulkhead(handle):
                    runtime._request(
                        "GET",
                        "/events/test",
                        base_url="http://runtime:8000",
                        session_api_key="test",
                    )
            occupied.result(1)
            unblocker.result(1)
        assert len(timeouts) == 1
        assert 0 < timeouts[0] < 0.27
        rendered = metrics.render()
        assert 'operation="runtime.formal_read.admission_wait"' in rendered
        assert 'operation="runtime.formal_read.slot_duration"' in rendered
        assert "http://runtime" not in rendered
    finally:
        release.set()
        reset_metrics(token)


def test_git_identity_uses_native_bash_without_conversation_or_user_message(
    openhands_settings, monkeypatch
):
    import shlex

    from flowweave.runtime.git_identity import GIT_IDENTITY_SCRIPT

    runtime = OpenHandsRuntime(openhands_settings)
    calls = []
    expected = {"author": "User Name", "email": "user@example.test", "configured": True}

    def fake_request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return {"exit_code": 0, "stdout": json.dumps(expected)}

    monkeypatch.setattr(runtime, "_request", fake_request)
    handle = RuntimeHandle(
        job_id="env-exec:owned-runtime",
        conversation_id="",
        runtime_resource_name="owned-runtime",
        workspace_root="/runtime/workspace/project/users/user-a",
    )
    assert (
        runtime.workspace_git_identity(handle, identity=(expected["author"], expected["email"]))
        == expected
    )
    method, path, kwargs = calls[0]
    assert (method, path) == ("POST", "/api/bash/execute_bash_command")
    arguments = shlex.split(kwargs["json"]["command"])
    assert arguments[:3] == ["python3", "-c", GIT_IDENTITY_SCRIPT]
    assert json.loads(arguments[3]) == {
        "root": handle.workspace_root,
        "author": expected["author"],
        "email": expected["email"],
    }
    assert kwargs["base_url"] == "http://owned-runtime:8000"
    assert "cwd" not in kwargs["json"]
    assert runtime.workspace_git_identity(handle) == expected
    assert json.loads(shlex.split(calls[-1][2]["json"]["command"])[3]) == {
        "root": handle.workspace_root
    }
    assert (
        runtime.workspace_git_identity(handle, profile=("Profile Name", "profile@example.test"))
        == expected
    )
    assert json.loads(shlex.split(calls[-1][2]["json"]["command"])[3]) == {
        "root": handle.workspace_root,
        "profile": ["Profile Name", "profile@example.test"],
    }


def test_git_credential_registration_accepts_unconfigured_identity(openhands_settings, monkeypatch):
    import base64
    import os
    import subprocess
    import tempfile

    from flowweave.runtime.git_identity import GIT_IDENTITY_SCRIPT

    with tempfile.TemporaryDirectory() as runtime_home, tempfile.TemporaryDirectory() as wrong_home:
        runtime_root = Path(runtime_home) / "runtime" / "workspace" / "project" / "users" / "user-a"
        runtime_root.mkdir(parents=True)
        (Path(runtime_home) / "runtime" / "workspace").mkdir(parents=True, exist_ok=True)
        runtime_root = runtime_root.resolve()
        (Path(runtime_home) / ".gitconfig").write_text("")
        credential_file = runtime_root / ".flowweave-git-credentials"
        credential_file.write_text("http://git:masked@gitlab.example.test\n")
        identity_config = runtime_root / ".flowweave-gitconfig"
        identity_config.write_text("")
        request_payload = {
            "root": str(runtime_root),
            "credential_file": str(credential_file),
        }
        encoded = base64.b64encode(json.dumps(request_payload).encode()).decode()
        source = GIT_IDENTITY_SCRIPT.replace(
            "request = json.loads(sys.argv[1])",
            'request = json.loads(__import__("base64").b64decode(sys.argv[1]))',
        )
        script_path = Path(runtime_root) / "probe.py"
        script_path.write_text(source)
        environment = dict(os.environ, HOME=runtime_home)
        monkeypatch.setenv("HOME", wrong_home)

        result = subprocess.run(
            ["python3", str(script_path), encoded],
            cwd=runtime_root,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )

        git_config = Path(runtime_home) / ".gitconfig"
        include_key = "includeIf.gitdir:" + str(runtime_root) + "/.path"
        assert (
            str(identity_config)
            in subprocess.run(
                ["git", "config", "--file", str(git_config), "--get-all", include_key],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
        response = json.loads(result.stdout)
        assert response["credential_configured"] is True
        assert response["credential_registration_requested"] is True
        configured_identity = (runtime_root / ".flowweave-gitconfig").read_text()
        assert f"store --file={credential_file}" in configured_identity
        assert not (Path(wrong_home) / ".gitconfig").exists()

    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_request",
        lambda *_args, **_kwargs: {
            "exit_code": 0,
            "stdout": json.dumps(
                {
                    "author": "",
                    "email": "",
                    "configured": False,
                    "credential_configured": True,
                }
            ),
        },
    )
    handle = RuntimeHandle(
        job_id="env-exec:owned-runtime",
        conversation_id="",
        runtime_resource_name="owned-runtime",
        workspace_root="/runtime/workspace/project/users/user-a",
    )

    assert runtime.workspace_git_identity(
        handle, credential_file=f"{handle.workspace_root}/.flowweave-git-credentials"
    ) == {"author": "", "email": "", "configured": False}


@pytest.mark.parametrize("response", [{"exit_code": 1}, {"exit_code": 0, "stdout": "not JSON"}])
def test_git_identity_does_not_claim_success_after_native_failure(
    openhands_settings, monkeypatch, response
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(runtime, "_request", lambda *args, **kwargs: response)
    with pytest.raises(DomainError, match="无法确认工作区 Git 配置"):
        runtime.workspace_git_identity(
            RuntimeHandle("env-exec:owned", "", runtime_resource_name="owned")
        )


@pytest.mark.parametrize("execute", [True, False])
def test_record_git_identity_is_confirmed_before_native_conversation_start(
    openhands_settings, monkeypatch, execute
):
    runtime = OpenHandsRuntime(openhands_settings)
    request = replace(_request(), git_identity=("Record Author", "record@example.test"))
    calls = []

    def native(method, path, **kwargs):
        calls.append((method, path))
        if path == "/api/bash/execute_bash_command":
            return {
                "exit_code": 0,
                "stdout": json.dumps(
                    {
                        "author": "Record Author",
                        "email": "record@example.test",
                        "configured": True,
                    }
                ),
            }
        return {"id": "10000000-0000-4000-8000-000000000002"}

    monkeypatch.setattr(runtime, "_request", native)
    (runtime.start if execute else runtime.create_conversation)(request)
    assert calls == [("POST", "/api/bash/execute_bash_command"), ("POST", "/api/conversations")]
    calls.clear()
    monkeypatch.setattr(runtime, "_request", lambda *args, **kwargs: {"exit_code": 1})
    with pytest.raises(DomainError, match="无法确认工作区 Git 配置"):
        (runtime.start if execute else runtime.create_conversation)(request)


@pytest.mark.parametrize("supported", [False, True])
def test_credential_metadata_sync_requires_native_dynamic_context(
    openhands_settings, monkeypatch, supported
):
    runtime = OpenHandsRuntime(openhands_settings)
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs.get("json")))
        return {"capabilities": ["conversation_dynamic_context_v1"] if supported else []}

    monkeypatch.setattr(runtime, "_request", request)
    handle = RuntimeHandle(
        job_id="agent-workspace:test",
        conversation_id="native",
        runtime_resource_name="test-runtime",
    )
    if supported:
        runtime.update_conversation_secrets(
            handle, {"TOKEN": "private-token"}, descriptions={"TOKEN": "Only for example.test"}
        )
        assert calls[-1] == (
            "POST",
            "/api/conversations/native/secrets",
            {
                "secrets": {
                    "TOKEN": {
                        "kind": "StaticSecret",
                        "value": "private-token",
                        "description": "Only for example.test",
                    }
                }
            },
        )
    else:
        with pytest.raises(DomainError) as raised:
            runtime.update_conversation_secrets(
                handle, {"TOKEN": "private-token"}, descriptions={"TOKEN": "Only for example.test"}
            )
        assert raised.value.code == "AGENT_CREDENTIAL_CONTEXT_UNSUPPORTED"
        assert len(calls) == 1


def test_case_append_uses_formal_run_false_and_exact_user_identity(
    openhands_settings,
    monkeypatch,
    formal_user_event_windows,
):
    runtime = OpenHandsRuntime(openhands_settings)
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return {"id": "case-user-event"}

    monkeypatch.setattr(runtime, "_request", request)
    result = runtime.append_message(_handle("previous"), "case facts")
    assert result.status == "IDLE" and result.cursor == "case-user-event"
    assert calls[0][2]["json"]["run"] is False
    assert calls[0][2]["timeout"] == 30
    assert len(calls) == 1


@pytest.mark.parametrize(
    "status,leaf,expected_posts,expected_status",
    [
        ("idle", "case-user", 1, "RUNNING"),
        ("running", "case-tool", 0, "RUNNING"),
        ("finished", "case-answer", 0, "COMPLETED"),
        ("paused", "case-user", 0, "WAITING"),
        ("paused", "case-tool", 0, "WAITING"),
        ("waiting_for_confirmation", "case-tool", 0, "WAITING"),
        ("idle", "case-tool", 0, "WAITING"),
    ],
)
def test_case_run_acknowledged_message_uses_formal_ancestry_and_preserves_pauses(
    openhands_settings,
    monkeypatch,
    status,
    leaf,
    expected_posts,
    expected_status,
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda _, **kwargs: {
            "execution_status": status,
            "leaf_event_id": leaf,
        },
    )
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path))
        event_id = path.rsplit("/", 1)[-1]
        if method == "POST":
            return {"success": True}
        return {
            "id": event_id,
            "parent_id": "case-user" if event_id != "case-user" else None,
            "kind": "MessageEvent" if event_id == "case-user" else "OtherEvent",
            "source": "user" if event_id == "case-user" else "agent",
        }

    monkeypatch.setattr(runtime, "_request", request)
    result = runtime.run_pending_message(_handle("unused"), "case-user")
    assert result.status == expected_status and result.cursor == "case-user"
    assert len([c for c in calls if c[0] == "POST"]) == expected_posts
    assert all(not path.endswith("/events") for _, path in calls)


def test_case_run_rejects_other_branch_without_text_or_order_matching(
    openhands_settings,
    monkeypatch,
):
    runtime = OpenHandsRuntime(openhands_settings)
    monkeypatch.setattr(
        runtime,
        "_conversation_state",
        lambda _, **kwargs: {
            "execution_status": "idle",
            "leaf_event_id": "different-user",
        },
    )
    calls = []

    def request(method, path, **kwargs):
        calls.append(method)
        return {"id": "different-user", "parent_id": None, "source": "user", "kind": "MessageEvent"}

    monkeypatch.setattr(runtime, "_request", request)
    with pytest.raises(DomainError, match="bounded current native branch"):
        runtime.run_pending_message(_handle("unused"), "case-user")
    assert calls == ["GET"]


@pytest.mark.parametrize("operation", ["append_message", "send_message"])
def test_message_preflight_timeout_is_known_not_submitted(
    openhands_settings, monkeypatch, operation
):
    runtime = OpenHandsRuntime(openhands_settings)
    calls = []

    def unavailable(method, path, **kwargs):
        calls.append(method)
        raise DomainError("READ_TIMEOUT", "read failed", 504, {"outcome_unknown": True})

    monkeypatch.setattr(runtime, "_request", unavailable)
    with pytest.raises(DomainError) as failure:
        getattr(runtime, operation)(_handle("unused"), "facts")
    assert failure.value.code == "RUNTIME_MESSAGE_NOT_SUBMITTED"
    assert failure.value.details == {"native_append_started": False}
    assert calls == ["GET"]


@pytest.mark.parametrize(
    "workspace_root",
    [
        "/runtime/workspace/10000000-0000-4000-8000-000000000001",
        "/runtime/workspace/project/10000000-0000-4000-8000-000000000001",
        "/runtime/workspace/project/users/10000000-0000-4000-8000-000000000001",
    ],
)
def test_openhands_uploads_flow_input_to_record_root_without_working_directory(
    openhands_settings, monkeypatch, workspace_root
):
    runtime = OpenHandsRuntime(openhands_settings)
    calls: list[dict[str, object]] = []

    class Response:
        def raise_for_status(self) -> None:
            return None

    class Client:
        def post(self, url: str, **kwargs: object) -> Response:
            calls.append({"url": url, **kwargs})
            return Response()

    monkeypatch.setattr(runtime, "_transport", lambda: SimpleNamespace(regular=Client()))
    monkeypatch.setattr(runtime, "_base_url_for_handle", lambda _handle: "http://runtime:8000")
    monkeypatch.setattr(runtime, "_session_key_for_handle", lambda _handle: "session-key")
    handle = replace(_handle(), workspace_root=workspace_root, working_directory="")
    path = runtime.upload_workspace_file(
        handle,
        filename="input.md",
        content_type="text/markdown",
        content=b"x",
        attachment_owner_id="10000000-0000-4000-8000-000000000003",
    )
    assert path.startswith(f"{workspace_root}/.uploads/10000000-0000-4000-8000-000000000003-")
    assert len(calls) == 1


@pytest.mark.parametrize("supported,present", [(False, False), (True, False), (True, True)])
def test_openhands_restores_condenser_with_native_confirmation(
    openhands_settings, monkeypatch, supported, present
):
    runtime = OpenHandsRuntime(openhands_settings)
    posts = []

    def request(method, path, **kwargs):
        if path == "/server_info":
            return {
                "capabilities": ["conversation_condenser_credentials_restore_v1"]
                if supported
                else []
            }
        if method == "POST":
            posts.append(kwargs["json"])
            return {"success": True, "condenser_credentials_present": present}
        return _state(
            agent={
                "condenser": {
                    "llm": {
                        "model": "openai/gpt-4o-mini",
                        "base_url": "https://model.invalid",
                        "reasoning_effort": "high",
                    }
                }
            }
        )

    monkeypatch.setattr(runtime, "_request", request)
    provider = RuntimeProvider(
        provider_id="provider-1",
        model="gpt-4o-mini",
        base_url="https://model.invalid",
        api_key="only-at-call-boundary",
        auth_type="OPENAI_API_KEY",
    )
    if supported and present:
        runtime.restore_condenser_credentials(_handle("cursor-1"), provider)
    else:
        with pytest.raises(DomainError) as error:
            runtime.restore_condenser_credentials(_handle("cursor-1"), provider)
        assert error.value.code == (
            "RUNTIME_CONDENSER_RESTORE_FAILED"
            if supported
            else "RUNTIME_CONDENSER_RESTORE_UNSUPPORTED"
        )
    assert len(posts) == int(supported)
    if posts:
        assert posts[0]["restore_missing_condenser_credentials"] is True
        assert posts[0]["llm"]["api_key"] == provider.api_key


def _payload_with_tools(openhands_settings, monkeypatch, tools, runtime_contract=None):
    runtime = OpenHandsRuntime(openhands_settings)
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        captured.update({"method": method, "path": path, **kwargs})
        return {"id": "10000000-0000-4000-8000-000000000060", "leaf_event_id": "event-1"}

    monkeypatch.setattr(runtime, "_request", fake_request)
    baseline = _request()
    spec = replace(baseline.agent_spec, tools=tools)
    if runtime_contract is not None:
        spec = replace(spec, runtime_contract=runtime_contract)
    runtime.start(replace(baseline, agent_spec=spec))
    payload = captured["json"]
    assert isinstance(payload, dict)
    return payload["agent"]["agent_context"]["system_message_suffix"]


def test_openhands_appends_v6_child_policy_for_governed_parents(openhands_settings, monkeypatch):
    from flowweave.runtime.child_contract import (
        CHILD_POLICY_PROMPT_V6,
        CHILD_TOOL_NAMES,
        V3_SOURCE_COMMIT,
    )
    from flowweave.runtime.protocol_profiles import runtime_contract_for_protocol_profile
    from flowweave.shared.domain.openhands import OpenHandsServerIdentity

    identity = OpenHandsServerIdentity("1.58.2", V3_SOURCE_COMMIT, V3_SOURCE_COMMIT)
    tools = (RuntimeTool(name="terminal"), *(RuntimeTool(name=n) for n in CHILD_TOOL_NAMES))
    suffix = _payload_with_tools(
        openhands_settings,
        monkeypatch,
        tools,
        runtime_contract_for_protocol_profile("OH_FW_V3", ("terminal",), identity),
    )
    assert suffix.startswith("Frozen organization policy\n\n")
    assert suffix.endswith("\n\n" + CHILD_POLICY_PROMPT_V6)
    assert "<TASK_DELEGATION_POLICY>" not in suffix


def test_openhands_appends_v6_task_policy_for_task_only_parents(openhands_settings, monkeypatch):
    from flowweave.runtime.child_contract import TASK_POLICY_PROMPT_V6

    tools = (RuntimeTool(name="terminal"), RuntimeTool(name="task_tool_set"))
    suffix = _payload_with_tools(openhands_settings, monkeypatch, tools)
    assert suffix.startswith("Frozen organization policy\n\n")
    assert suffix.endswith("\n\n" + TASK_POLICY_PROMPT_V6)
    assert "<CHILD_CONVERSATION_POLICY>" not in suffix


def test_openhands_omits_delegation_policy_without_delegation_tools(
    openhands_settings, monkeypatch
):
    suffix = _payload_with_tools(openhands_settings, monkeypatch, (RuntimeTool(name="terminal"),))
    assert "<CHILD_CONVERSATION_POLICY>" not in suffix
    assert "<TASK_DELEGATION_POLICY>" not in suffix

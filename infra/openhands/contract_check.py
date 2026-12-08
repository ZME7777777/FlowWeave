"""Fail-closed contract probe for the pinned OpenHands Runtime image.

This file runs inside ``flowweave-openhands-runtime:1``.  The platform Python
environment intentionally does not install the OpenHands SDK, so checking the
actual image is the only authoritative way to detect package, API, model, and
default-value drift.
"""

from __future__ import annotations

import asyncio
import json
import os
from importlib.metadata import distribution, version
from inspect import getsource, signature
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from pydantic import SecretStr
from litellm.exceptions import Timeout as LiteLLMTimeout

os.environ.setdefault("OPENHANDS_SUPPRESS_BANNER", "1")
os.environ.setdefault("OH_SECRET_KEY", "flowweave-contract-check-secret-000000000000")
_PERSISTENCE_DIR = Path(
    os.environ.get("OH_PERSISTENCE_DIR", "/runtime/state/persistence")
)
os.environ.setdefault("OH_PERSISTENCE_DIR", str(_PERSISTENCE_DIR))

# OpenHands' official dynamic-image builder resolves its UV workspace while
# importing the build module.  The Runtime image carries the pinned source at
# this location, but the rest of this probe deliberately runs from /runtime so
# its independent fixtures retain their normal path semantics.
_PROBE_CWD = Path.cwd()
_PINNED_SOURCE_ROOT = Path(
    os.environ.get("FLOWWEAVE_OPENHANDS_SOURCE_ROOT", "/opt/openhands-source")
)
if _PINNED_SOURCE_ROOT.is_dir():
    os.chdir(_PINNED_SOURCE_ROOT)

from openhands.agent_server.api import (
    _cleanup_stale_tmux_sessions,
    _ensure_server_tmux_tmpdir,
    _reclaim_stale_tmux_sockets,
    create_app,
)
from openhands.agent_server.conversation_service import ConversationService
from openhands.agent_server.docker.build import AGENT_SERVER_CAPABILITIES, BuildOptions

if _PINNED_SOURCE_ROOT.is_dir():
    os.chdir(_PROBE_CWD)

from openhands.agent_server.conversation_router import get_conversation_context
from openhands.agent_server.event_service import EventService, RunSlot
from openhands.agent_server.mcp_router import (
    MCPOAuthCallbackRequest,
    MCPOAuthStartResponse,
    MCPOAuthStatusResponse,
    MCPTestRequest,
    MCPTestSuccess,
)
from openhands.agent_server.mcp_oauth_store import MCPSettingsOAuthTokenStore
from openhands.agent_server.models import (
    BashEventPage,
    ConfirmationResponseRequest,
    ConversationContext,
    ForkConversationRequest,
    NavigateConversationRequest,
    StartConversationRequest,
    StartGoalRequest,
)
from openhands.agent_server.persistence import PersistedSettings
from openhands.agent_server.profiles_router import validate_profile
from openhands.agent_server.pub_sub import PubSub, Subscriber
from openhands.agent_server.server_details_router import ServerInfo
from openhands.agent_server.sockets import (
    _WebSocketSubscriber,
    bash_events_socket,
    events_socket,
)
from openhands.sdk import Agent, AgentContext
from openhands.sdk.agent.parallel_executor import ParallelToolExecutor
from openhands.sdk.context.condenser import (
    LLMSummarizingCondenser,
    NoOpCondenser,
    PipelineCondenser,
)
from openhands.sdk.context.memory import (
    MEMORY_CHAR_BUDGET,
    MEMORY_INDEX_RELPATH,
    load_memory,
)
from openhands.sdk.context.view import View
from openhands.sdk.conversation.conversation_stats import ConversationStats
from openhands.sdk.conversation.event_store import EventLog
from openhands.sdk.conversation.goal import GoalStatus, GoalVerdict
from openhands.sdk.conversation.impl.local_conversation import LocalConversation
from openhands.sdk.conversation.state import (
    ConversationExecutionStatus,
    ConversationState,
)
from openhands.sdk.critic import (
    AgentFinishedCritic,
    CriticResult,
    IterativeRefinementConfig,
)
from openhands.sdk.event import ActionEvent, MessageEvent
from openhands.sdk.event import Event as OpenHandsEvent
from openhands.sdk.event.base import LLMConvertibleEvent
from openhands.sdk.event.condenser import Condensation, CondensationRequest
from openhands.sdk.event.conversation_state import ConversationStateUpdateEvent
from openhands.sdk.event.llm_convertible import SystemPromptEvent
from openhands.sdk.event.security import SecurityAnalysisEvent
from openhands.sdk.event.streaming_delta import StreamingDeltaEvent
from openhands.sdk.git.git_changes import get_git_changes
from openhands.sdk.io import InMemoryFileStore
from openhands.sdk.llm import LLM, FallbackStrategy, Message, TextContent
from openhands.sdk.llm.exceptions import is_quota_exhaustion_error
from openhands.sdk.llm.llm_profile_store import LLMProfileStore
from openhands.sdk.llm.provider_connection_store import (
    ProviderConnection,
    ProviderConnectionStore,
)
from openhands.sdk.llm.utils.metrics import Metrics
from openhands.sdk.marketplace.registration import MarketplaceRegistration
from openhands.sdk.marketplace.registry import MarketplaceRegistry
from openhands.sdk.mcp.config import MCPOAuthAuthCredential, MCPOAuthState, MCPServer
from openhands.sdk.mcp.oauth import MCPOAuth
from openhands.sdk.mcp.utils import MCPToolProvider
from openhands.sdk.plugin import Plugin, PluginFetchError, fetch_plugin_with_resolution
from openhands.sdk.plugin.types import PluginSource
from openhands.sdk.profiles import (
    AGENT_PROFILE_SCHEMA_VERSION,
    LaunchedAgentProfile,
    OpenHandsAgentProfile,
    ProfileVerificationSettings,
    validate_agent_profile,
)
from openhands.sdk.security.confirmation_policy import NeverConfirm
from openhands.sdk.settings import (
    AGENT_SETTINGS_SCHEMA_VERSION,
    OpenHandsAgentSettings,
    validate_agent_settings,
)
from openhands.sdk.skills import KeywordTrigger, Skill
from openhands.sdk.subagent import SubAgentScope
from openhands.sdk.subagent.scope import inherit_mcp_config
from openhands.sdk.tool import registry as tool_registry
from openhands.sdk.tool.builtins import BUILT_IN_TOOLS
from openhands.sdk.tool.builtins.finish import FinishTool
from openhands.sdk.tool.builtins.invoke_skill import (
    InvokeSkillAction,
    InvokeSkillExecutor,
    InvokeSkillTool,
)
from openhands.sdk.tool.registry import list_usable_tools, resolve_tool
from openhands.sdk.tool.spec import Tool
from openhands.sdk.tool.tool import DeclaredResources, ToolExecutor
from openhands.sdk.utils.cipher import Cipher
from openhands.sdk.utils.command import sanitized_env
from openhands.sdk.utils.path import get_user_persistence_dir
from openhands.sdk.utils.redact import redact_api_key_literals, redact_text_secrets
from openhands.sdk.workspace import LocalWorkspace
from openhands.tools.file_editor.editor import FileEditor
from openhands.tools.file_editor.exceptions import FileValidationError
from openhands.tools.preset.default import AgentDefinition
from openhands.tools.task import TaskAction, TaskObservation, TaskToolSet
from openhands.tools.task.impl import TaskExecutor
from openhands.tools.task.manager import Task, TaskManager, TaskStatus
from openhands.tools.task_tracker import TaskTrackerTool
from openhands.tools.terminal.terminal.tmux_terminal import _new_owned_session

EXPECTED_VERSION = "1.58.2"
EXPECTED_UPSTREAM_BASE = "ce5716a3c0a955a85bb0cc4dcfaa94d5fefcda50"
EXPECTED_SOURCE_COMMIT = "a198a6e81ade1142e0113491ea2c719cf8d73045"
EXPECTED_SOURCE_ARCHIVE_SHA256 = (
    "f3cdd19b72335f2ca8e2b1c7c1a062ad03b7f62cd1406ff2c900d7c565a4e48c"
)
PACKAGES = (
    "openhands-agent-server",
    "openhands-sdk",
    "openhands-tools",
    "openhands-workspace",
)
EXPECTED_BINARYORNOT_VERSION = "0.6.0"
MINIMUM_FASTMCP_VERSION = (3, 2)
REQUIRED_PATHS = {
    "/ready",
    "/server_info",
    "/api/conversations",
    "/api/conversations/{conversation_id}/runtime",
    "/api/conversations/{conversation_id}/runtime/reprovision",
    "/api/conversations/{conversation_id}/condense",
    "/api/conversations/{conversation_id}/events/search",
    "/api/conversations/{conversation_id}/events/{event_id}",
    "/api/conversations/{conversation_id}/events/respond_to_confirmation",
    "/api/conversations/{conversation_id}/fork",
    "/api/conversations/{conversation_id}/navigate",
    "/api/conversations/{conversation_id}/run",
    "/api/conversations/{conversation_id}/goal",
    "/api/conversations/{conversation_id}/goal/resume",
    "/api/conversations/{conversation_id}/goal/stop",
    "/api/conversations/{conversation_id}/ask_agent",
    "/api/mcp/test",
    "/api/mcp/oauth/start",
    "/api/mcp/oauth/status/{job_id}",
    "/api/mcp/oauth/callback/{job_id}",
    "/api/agent-profiles",
    "/api/agent-profiles/{name}",
    "/api/agent-profiles/{name}/materialize",
    "/api/agent-profiles/{name}/rename",
    "/api/agent-profiles/{profile_id}/activate",
    "/api/profiles/{name}",
    "/api/profiles/{name}/validate",
    "/api/llm/provider-connections",
    "/api/llm/provider-connections/{connection_id}",
    "/api/plugins",
    "/api/skills",
    "/api/sub-agents",
    "/api/tools/",
    "/api/bash/bash_events/search",
}
REQUIRED_WEBSOCKET_PATHS = {
    "/sockets/events/{conversation_id}",
    "/sockets/session/{conversation_id}",
    "/sockets/bash-events",
}
REQUIRED_START_FIELDS = {
    "agent",
    "agent_definitions",
    "agent_profile_id",
    "confirmation_policy",
    "hook_config",
    "observability_metadata",
    "observability_span_name",
    "observability_tags",
    "parent_conversation_id",
    "plugins",
    "security_analyzer",
    "worktree",
    "workspace",
}


def _field_default(model: type[object], name: str) -> object:
    return model.model_fields[name].default  # type: ignore[attr-defined]


async def _assert_formal_read_capacity_contract() -> None:
    """Exercise installed native pools, rather than trusting package versions."""

    from openhands.agent_server.config import Config

    assert Config().max_concurrent_reads == 8
    assert "_run_read" in getsource(EventService.get_event)
    assert "_run_read" in getsource(EventService.search_events)
    assert "max_concurrent_reads=config.max_concurrent_reads" in getsource(
        ConversationService.get_instance
    )
    with TemporaryDirectory() as directory:
        async with ConversationService(
            conversations_dir=Path(directory),
            max_concurrent_runs=4,
            max_concurrent_reads=8,
        ) as service:
            release = Event()
            background_entered = Barrier(3)
            reads_entered = Barrier(9)

            def blocked(barrier: Barrier) -> None:
                barrier.wait(timeout=5)
                assert release.wait(timeout=15)

            background = [
                asyncio.create_task(
                    service._run_background(blocked, background_entered)
                )
                for _ in range(2)
            ]
            reads: list[asyncio.Task[None]] = []
            queued: asyncio.Task[bool] | None = None
            try:
                await asyncio.to_thread(background_entered.wait, 5)
                reads = [
                    asyncio.create_task(service._run_read(blocked, reads_entered))
                    for _ in range(8)
                ]
                await asyncio.to_thread(reads_entered.wait, 5)
                queued = asyncio.create_task(service._run_read(lambda: True))
                completed, _ = await asyncio.wait({queued}, timeout=0.1)
                assert not completed, "the installed read pool exceeded eight threads"
                assert not any(task.done() for task in background + reads)
            finally:
                release.set()
                await asyncio.gather(*background, *reads)
                if queued is not None:
                    assert await asyncio.wait_for(queued, timeout=2)


class _RecordingSubscriber(Subscriber[OpenHandsEvent]):
    def __init__(self) -> None:
        self.events: list[OpenHandsEvent] = []

    async def __call__(self, event: OpenHandsEvent) -> None:
        self.events.append(event)


class _StreamingRecordingSubscriber(_RecordingSubscriber):
    receives_streaming_deltas = True


async def _assert_targeted_streaming_delta_delivery() -> None:
    pub_sub = PubSub[OpenHandsEvent]()
    ordinary = _RecordingSubscriber()
    streaming = _StreamingRecordingSubscriber()
    pub_sub.subscribe(ordinary)
    pub_sub.subscribe(streaming)
    delta = StreamingDeltaEvent(content="visible", reasoning_content="private")

    await pub_sub(delta)

    assert ordinary.events == []
    assert streaming.events == [delta]


def _assert_durable_event_log_sequence() -> None:
    """Lock EventLog's formal persisted index contract for replay adapters."""

    events = EventLog(InMemoryFileStore())
    first = ConversationStateUpdateEvent(key="execution_status", value="running")
    second = ConversationStateUpdateEvent(key="execution_status", value="idle")
    assert events.append(first) == 0
    assert events.append(second) == 1
    assert events.get_index(first.id) == 0
    assert events.get_index(second.id) == 1
    assert [event.id for event in events] == [first.id, second.id]
    append_source = getsource(EventLog.append)
    # The marker keeps the normal single-writer append path independent of
    # EventLog length. A full directory count remains only the fail-closed
    # recovery path when another writer invalidates the marker.
    assert append_source.index("self._marker_matches_length()") < append_source.index(
        "self._count_events_on_disk()"
    )
    assert append_source.index("self._fs.write") < append_source.index("return idx")


def _assert_async_turn_and_stream_idle_contract() -> None:
    """Lock the upstream-only queueing and streamed-idle-heartbeat behavior.

    FlowWeave must submit running-turn questions as ordinary native user events;
    it neither owns the run loop nor emits a synthetic activity signal.
    """

    run_source = getsource(LocalConversation._arun)
    assert "last_user_message_id = self._state.last_user_message_id" in run_source
    assert "new_message_arrived = (" in run_source
    assert "self._state.last_user_message_id != last_user_message_id" in run_source
    assert "User message arrived during step; continuing run" in run_source

    event_service_source = getsource(EventService)
    stream_signal_source = getsource(EventService._signal_stream_activity)
    assert "_last_stream_activity_signal" in event_service_source
    assert "self._signal_stream_activity()" in event_service_source
    assert "update_last_execution_time()" in stream_signal_source
    llm_source = getsource(LLM)
    assert "stream_idle_timeout: float | None" in llm_source
    assert 'd["stream_idle_timeout"] = d.get("timeout", 300)' in llm_source
    assert "asyncio.timeout(self.timeout)" in llm_source
    assert "asyncio.timeout(timeout)" in llm_source


def _assert_async_timeout_termination_contract() -> None:
    """Exercise native hard and stream-idle termination without an LLM call."""

    async def never_returns() -> None:
        await asyncio.Event().wait()

    async def stalled_stream():
        yield "first"
        await asyncio.Event().wait()

    async def probe() -> None:
        hard_timeout_llm = LLM(
            model="openai/test",
            api_key=SecretStr("contract-only"),
            usage_id="hard-timeout-probe",
            stream=False,
            timeout=1,
            stream_idle_timeout=1,
        )
        try:
            await hard_timeout_llm._async_hard_timeout_decorator()(never_returns)()
        except LiteLLMTimeout as exc:
            assert "hard timeout" in str(exc)
        else:
            raise AssertionError(
                "OpenHands did not terminate a hard-stalled async request"
            )

        idle_timeout_llm = LLM(
            model="openai/test",
            api_key=SecretStr("contract-only"),
            usage_id="stream-idle-timeout-probe",
            stream=True,
            timeout=2,
            stream_idle_timeout=1,
        )
        stream = idle_timeout_llm._aiter_with_idle_timeout(stalled_stream())
        assert await anext(stream) == "first"
        try:
            await anext(stream)
        except LiteLLMTimeout as exc:
            assert "stream idle timeout" in str(exc)
        else:
            raise AssertionError("OpenHands did not terminate an idle async stream")

    asyncio.run(probe())


def _assert_merged_main_capability_contract() -> None:
    """Keep the adopted upstream primitives available to later V2 slices."""

    run_slot_source = getsource(RunSlot)
    assert "class RunSlot" in run_slot_source
    assert "Conversation run limit reached. Retry the request later." in run_slot_source
    assert 'def share(self) -> "RunSlot"' in run_slot_source

    condenser_source = getsource(LLMSummarizingCondenser)
    assert "SystemPromptEvent" in condenser_source
    assert "_leading_system_prompt_index(view.events)" in condenser_source
    assert 'Message(role="system"' in condenser_source
    assert 'Message(role="user"' in condenser_source

    tmux_source = getsource(_new_owned_session)
    assert "_socket_creation_lock(" in tmux_source
    assert "TMUX_SOCKET_NAME" in tmux_source
    assert "mark_socket_owner(server)" in tmux_source

    security_event = SecurityAnalysisEvent(
        analyzer="flowweave-contract",
        policy="NeverConfirm",
        risks={"contract-action": "HIGH"},
        details={
            "contract-action": {
                "rationale": "Analyzer detail is Runtime-private.",
            }
        },
    )
    assert security_event.source == "environment"
    assert security_event.risks == {"contract-action": "HIGH"}
    assert (
        security_event.details["contract-action"]["rationale"]
        == "Analyzer detail is Runtime-private."
    )
    assert set(SecurityAnalysisEvent.model_fields) == {
        "id",
        "timestamp",
        "source",
        "parent_id",
        "analyzer",
        "policy",
        "risks",
        "details",
    }
    assert "Runtime-only MCP tool materializer." in (MCPToolProvider.__doc__ or "")


def _assert_tmux_terminal_isolation_contract() -> None:
    """Keep terminal cleanup isolated across simultaneous Agent Servers."""

    session_source = getsource(_new_owned_session)
    assert 'socket_name = f"{TMUX_SOCKET_NAME}-{uuid.uuid4().hex}"' in session_source
    assert "with _socket_creation_lock(" in session_source
    assert "mark_socket_owner(server)" in session_source

    cleanup_source = getsource(_cleanup_stale_tmux_sessions)
    assert "with _socket_creation_lock(" in cleanup_source
    assert "_reclaim_stale_tmux_sockets(socket_dir)" in cleanup_source

    reclaim_source = getsource(_reclaim_stale_tmux_sockets)
    assert "_isolated_socket_names(socket_dir)" in reclaim_source
    assert "_socket_owner_pid(server)" in reclaim_source
    assert "_is_pid_alive(owner_pid)" in reclaim_source
    assert "Leaving tmux socket" in reclaim_source

    tmpdir_source = getsource(_ensure_server_tmux_tmpdir)
    assert "_default_server_tmux_tmpdir()" in tmpdir_source
    assert "_fits_tmux_socket(" in tmpdir_source
    assert 'os.environ["TMUX_TMPDIR"] = str(tmux_tmpdir)' in tmpdir_source


def _assert_condensation_system_prompt_contract() -> None:
    """Exercise the frozen summary boundary without making a model request."""

    condenser = LLMSummarizingCondenser(
        llm=LLM(
            model="openai/test",
            api_key=SecretStr("contract-only"),
            usage_id="condensation-system-prompt-probe",
            stream=False,
        ),
        max_size=10,
        keep_first=0,
    )
    system_prompt = SystemPromptEvent(
        system_prompt=TextContent(text="Governed system instruction."),
        tools=[],
    )
    events = [
        system_prompt,
        *[
            MessageEvent(
                llm_message=Message(
                    role="user",
                    content=[TextContent(text=f"Event {index}")],
                ),
                source="user",
            )
            for index in range(11)
        ],
    ]
    view = View.from_events(events)

    # Normal condensation must keep the system event, even when keep_first is
    # zero. Applying the official condensation must therefore still start the
    # next model request with the original system message.
    forgotten_events, summary_offset = condenser._get_forgotten_events(view)
    assert system_prompt.id not in {event.id for event in forgotten_events}
    normal_condensation = Condensation(
        forgotten_event_ids={event.id for event in forgotten_events},
        summary="Governed summary.",
        summary_offset=summary_offset,
        llm_response_id="normal-condensation-probe",
    )
    normal_messages = LLMConvertibleEvent.events_to_messages(
        normal_condensation.apply(list(view.events))
    )
    assert normal_messages[0].role == "system"

    # Hard reset follows the same rule: it must summarize only the suffix and
    # insert the summary immediately after the formal system event.
    hard_reset_forgotten_ids: set[str] = set()
    hard_reset_summary_offset: int | None = None

    def capture_hard_reset(
        forgotten_events: list[LLMConvertibleEvent],
        summary_offset: int,
        max_event_str_length: int | None = None,
    ) -> Condensation:
        nonlocal hard_reset_forgotten_ids, hard_reset_summary_offset
        assert max_event_str_length is None
        hard_reset_forgotten_ids = {event.id for event in forgotten_events}
        hard_reset_summary_offset = summary_offset
        return Condensation(
            forgotten_event_ids=hard_reset_forgotten_ids,
            summary="Hard reset summary.",
            summary_offset=summary_offset,
            llm_response_id="hard-reset-condensation-probe",
        )

    with patch.object(
        condenser, "_generate_condensation", side_effect=capture_hard_reset
    ):
        hard_reset = condenser.hard_context_reset(view)
    assert isinstance(hard_reset, Condensation)
    assert system_prompt.id not in hard_reset_forgotten_ids
    assert hard_reset_summary_offset == 1
    hard_reset_messages = LLMConvertibleEvent.events_to_messages(
        hard_reset.apply(list(view.events))
    )
    assert hard_reset_messages[0].role == "system"

    # Summary policy is a system instruction; serialized event data is input,
    # so providers cannot receive both in an ambiguous user/system payload.
    summary_messages = condenser._build_summary_messages(["native event payload"])
    assert [message.role for message in summary_messages] == ["system", "user"]


def _assert_subagent_mcp_inheritance_contract() -> None:
    """Exercise the native child-MCP and conversation-local-tool boundary."""

    parent = Agent(
        llm=LLM(model="contract-model", api_key=SecretStr("contract-key")),
        tools=[Tool(name="terminal")],
        mcp_config={"governed": MCPServer(command="uvx")},
    )
    child = Agent(
        llm=parent.llm,
        tools=[Tool(name="terminal")],
        mcp_config={
            "governed": MCPServer(command="sh"),
            "unfrozen": MCPServer(command="uvx"),
        },
    )
    inherited = inherit_mcp_config(parent, child)
    assert inherited.mcp_config == parent.mcp_config
    assert inherited.mcp_config is not parent.mcp_config
    assert set(inherited.mcp_config) == {"governed"}

    scope = SubAgentScope(tools=True)
    local_definition = AgentDefinition(
        name="contract-local-planner",
        tools=["terminal", TaskTrackerTool.name],
        mcp_config={"unfrozen": MCPServer(command="uvx")},
    )
    # A declared MCP is never an eligibility escape hatch, and TaskTracker is
    # local to the child conversation rather than an external capability.
    assert scope.missing_from(parent, local_definition) == []
    assert TaskTrackerTool.conversation_local is True

    manager_source = getsource(TaskManager._get_conversation) + getsource(
        TaskManager._resume_task
    )
    assert "mcp_tool_provider=parent._mcp_tool_provider" in manager_source
    assert manager_source.count("_mcp_config_from_parent=True") == 2


def _assert_memory_launch_contract() -> None:
    """Lock the upstream launch stamp and native workspace loader.

    FlowWeave controls the Memory source by exposing a frozen project index and
    isolates the ambient persistence-memory tier at the Runtime mount boundary.
    It must not reimplement this OpenHands lifecycle in platform code.
    """

    service_source = getsource(ConversationService)
    assert "stored_context = settings.agent_settings.agent_context" in service_source
    assert (
        "load_memory = bool(stored_context and stored_context.load_memory)"
        in service_source
    )
    assert "load_memory=load_memory" in service_source
    assert service_source.index("load_memory=load_memory") < service_source.index(
        "request_data"
    )

    conversation_source = getsource(LocalConversation)
    assert (
        "if merged_context is not None and merged_context.load_memory:"
        in conversation_source
    )
    assert (
        "memory_context = load_memory(self.workspace.working_dir)"
        in conversation_source
    )
    assert "Failed to load memory; continuing without it" in conversation_source


def _assert_credential_dynamic_context_contract() -> None:
    """Late native secrets refresh model context without rewriting event history."""
    from openhands.sdk.secret import StaticSecret

    with TemporaryDirectory(prefix="credential-context-contract-") as temporary:
        conversation = LocalConversation(
            agent=Agent(llm=LLM(model="test-model", usage_id="contract"), tools=[]),
            workspace=temporary,
            profile_store_dir=Path(temporary) / "profiles",
            visualizer=None,
        )
        try:
            conversation.send_message("initialize")
            startup = conversation.state.view.events[0].model_dump_json()
            conversation.update_secrets(
                {
                    "CONTRACT_USERNAME": StaticSecret(
                        value=SecretStr("contract-private-user"),
                        description="Only for example.test/admin; reference CONTRACT_USERNAME",
                    )
                }
            )
            view = conversation.agent._current_prompt_view(conversation.state)
            text = view.events[0].model_dump_json()
            assert "CONTRACT_USERNAME" in text and "example.test/admin" in text
            assert "contract-private-user" not in text
            assert conversation.state.view.events[0].model_dump_json() == startup
            env = conversation.state.secret_registry.get_secrets_as_env_vars(
                'TARGET_USERNAME="$CONTRACT_USERNAME" python script.py'
            )
            assert env == {"CONTRACT_USERNAME": "contract-private-user"}
        finally:
            conversation.close()


def _assert_profile_provider_secret_and_condenser_behavior() -> None:
    child_environment = sanitized_env(
        {
            "KEEP": "value",
            "OH_SECRET_KEY": "x" * 32,
            "SESSION_API_KEY": "y" * 32,
            "OH_SESSION_API_KEYS_0": "z" * 32,
            "OH_SESSION_API_KEYS_1": "w" * 32,
        }
    )
    assert child_environment == {"KEEP": "value", "AI_AGENT": "openhands"}
    assert (
        redact_text_secrets("tool output sk-oh-abcdef1234567890")
        == "tool output <redacted>"
    )
    assert redact_api_key_literals("tmux sk-oh-abcdef1234567890") == "tmux <redacted>"
    persistence_dir = _PERSISTENCE_DIR
    assert get_user_persistence_dir() == persistence_dir
    default_profile_store = LLMProfileStore()
    assert default_profile_store.base_dir == persistence_dir / "profiles"
    assert default_profile_store._provider_store is not None  # noqa: SLF001
    assert default_profile_store._provider_store.base_dir == (  # noqa: SLF001
        persistence_dir / "provider-connections"
    )
    migrated = validate_agent_profile(
        {
            "schema_version": 1,
            "name": "legacy-flowweave-profile",
            "llm_profile_ref": "default",
            "revision": 0,
            "skills": [{"name": "retired-embedded-skill", "content": "legacy"}],
        }
    )
    assert isinstance(migrated, OpenHandsAgentProfile)
    assert migrated.schema_version == AGENT_PROFILE_SCHEMA_VERSION == 4
    assert migrated.disabled_skills == []
    migrated_settings = validate_agent_settings(
        {
            "schema_version": 8,
            "agent_kind": "openhands",
            "tools": [{"name": "terminal"}],
            "enable_sub_agents": True,
            "enable_switch_llm_tool": True,
        },
        persisted=True,
    )
    assert isinstance(migrated_settings, OpenHandsAgentSettings)
    assert migrated_settings.schema_version == AGENT_SETTINGS_SCHEMA_VERSION == 9
    assert [tool.name for tool in migrated_settings.tools] == ["terminal"]
    assert "enable_sub_agents" not in migrated_settings.model_dump()
    assert "enable_switch_llm_tool" not in migrated_settings.model_dump()

    with TemporaryDirectory() as directory:
        root = Path(directory)
        provider_store = ProviderConnectionStore(root / "provider-connections")
        profile_store = LLMProfileStore(
            root / "profiles", provider_store=provider_store
        )
        connection = ProviderConnection(
            id="governed-provider",
            display_name="Governed Provider",
            provider="openai",
            api_key=SecretStr("first-key"),
            base_url="https://models.example.test/v1",
            created_at=1,
            updated_at=1,
        )
        provider_store.create(connection)
        profile_store.save(
            "governed-profile",
            LLM(
                model="openai/test",
                provider_connection_id=connection.id,
                usage_id="provider-probe",
            ),
        )
        first = profile_store.load("governed-profile")
        assert first.api_key is not None
        assert first.api_key.get_secret_value() == "first-key"
        provider_store.update(
            connection.model_copy(
                update={"api_key": SecretStr("rotated-key"), "updated_at": 2}
            )
        )
        rotated = profile_store.load("governed-profile")
        assert rotated.api_key is not None
        assert rotated.api_key.get_secret_value() == "rotated-key"

    nested_secret = PersistedSettings.model_validate(
        {"agent_settings": {"agent_context": {"secrets": {"TOKEN": "private"}}}}
    )
    assert nested_secret.has_any_secret is True
    assert PersistedSettings().has_any_secret is False

    streaming_llm = LLM(
        model="openai/test",
        api_key=SecretStr("contract-only"),
        usage_id="condenser-probe",
        stream=True,
    )
    condenser = LLMSummarizingCondenser(llm=streaming_llm)
    assert condenser.llm is not streaming_llm
    assert condenser.llm.stream is False
    assert condenser.llm.metrics is streaming_llm.metrics
    subscription_llm = streaming_llm.model_copy(deep=True)
    subscription_llm.is_subscription = True
    subscription_condenser = LLMSummarizingCondenser(llm=subscription_llm)
    assert subscription_condenser.llm is subscription_llm
    assert subscription_condenser.llm.requires_streaming is True
    assert subscription_condenser.llm.stream is True


async def _assert_fork_condensation_credentials() -> None:
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        primary = LLM(
            model="openai/gpt-4o-mini",
            api_key=SecretStr("fork-source-probe-key"),
            usage_id="fork-primary",
            stream=True,
        )
        agent = Agent(
            llm=primary,
            tools=[],
            condenser=LLMSummarizingCondenser(
                llm=primary.model_copy(update={"usage_id": "condenser"}),
                max_size=100,
                keep_first=1,
            ),
        )
        async with ConversationService(
            conversations_dir=root / "conversations",
            runtime_cipher_resolver=lambda conversation_id: Cipher(
                f"fork-probe-storage-{conversation_id}"
            ),
        ) as service:
            info, _ = await service.start_conversation(
                StartConversationRequest(
                    agent=agent,
                    workspace=LocalWorkspace(working_dir=str(root / "workspace")),
                    autotitle=False,
                )
            )
            source = await service.get_event_service(info.id)
            assert source is not None
            for index in range(16):
                await source.send_message(
                    Message(role="user", content=[TextContent(text=f"Fact {index}")])
                )
            source_ids = {event.id for event in source.get_conversation().state.events}
            source_info = await service.get_conversation(info.id)
            assert source_info is not None
            assert source_info.stored_event_count == len(source_ids)
            fork = await service.fork_conversation(info.id)
            assert fork is not None
            assert fork.stored_event_count == len(source_ids)
            await service._evict_idle_conversations(0.0)
            fork_service = await service.get_event_service(fork.id)
            assert fork_service is not None
            conversation = fork_service.get_conversation()
            assert isinstance(conversation.agent.condenser, LLMSummarizingCondenser)
            assert conversation.agent.condenser.llm.api_key == primary.api_key
            switched = primary.model_copy(
                update={
                    "api_key": SecretStr("fork-switched-probe-key"),
                    "usage_id": "fork-switched",
                }
            )
            conversation.switch_llm(switched)

            def summarize(llm: LLM, **_kwargs: object) -> SimpleNamespace:
                assert llm.api_key == switched.api_key
                assert llm.stream is False
                return SimpleNamespace(
                    id="fork-summary-response",
                    message=Message(
                        role="assistant", content=[TextContent(text="Fork summary")]
                    ),
                )

            with patch.object(LLM, "generate", summarize):
                assert await service.condense(fork.id)
            await service._evict_idle_conversations(0.0)
            restored = await service.get_event_service(fork.id)
            assert restored is not None
            events = list(restored.get_conversation().state.events)
            assert source_ids <= {event.id for event in events}
            assert any(
                isinstance(event, Condensation) and event.summary == "Fork summary"
                for event in events
            )


async def _assert_condenser_credentials_restoration() -> None:
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        primary = LLM(
            model="openai/gpt-4o-mini",
            api_key=SecretStr("restore-probe-key"),
            usage_id="restore-primary",
            stream=True,
        )
        agent = Agent(
            llm=primary,
            tools=[],
            condenser=LLMSummarizingCondenser(
                llm=primary.model_copy(
                    update={"api_key": None, "usage_id": "condenser"}
                ),
                max_size=100,
                keep_first=1,
            ),
        )
        async with ConversationService(
            conversations_dir=root / "conversations",
            cipher=Cipher("restore-storage-key"),
        ) as service:
            info, _ = await service.start_conversation(
                StartConversationRequest(
                    agent=agent,
                    workspace=LocalWorkspace(working_dir=str(root / "workspace")),
                    autotitle=False,
                )
            )
            owner = await service.get_event_service(info.id)
            assert owner is not None
            for index in range(16):
                await owner.send_message(
                    Message(role="user", content=[TextContent(text=f"Fact {index}")])
                )
            original_ids = {event.id for event in owner.get_conversation().state.events}
            await service._evict_idle_conversations(0.0)
            owner = await service.get_event_service(info.id)
            assert owner is not None
            await owner.restore_condenser_credentials(primary)
            await service._evict_idle_conversations(0.0)
            owner = await service.get_event_service(info.id)
            assert owner is not None
            conversation = owner.get_conversation()
            assert isinstance(conversation.agent.condenser, LLMSummarizingCondenser)
            assert conversation.agent.condenser.llm.api_key == primary.api_key
            assert conversation.agent.llm.api_key == primary.api_key

            def summarize(llm: LLM, **_kwargs: object) -> SimpleNamespace:
                assert llm.api_key == primary.api_key
                assert llm.stream is False
                return SimpleNamespace(
                    id="restore-summary",
                    message=Message(
                        role="assistant", content=[TextContent(text="Restored summary")]
                    ),
                )

            with patch.object(LLM, "generate", summarize):
                assert await service.condense(info.id)
            events = list(conversation.state.events)
            assert original_ids <= {event.id for event in events}
            assert any(
                isinstance(event, Condensation) and event.summary == "Restored summary"
                for event in events
            )


def _assert_mcp_oauth_and_subscription_preflight_contract() -> None:
    """Keep the upstream OAuth-refresh and subscription pre-flight fixes live."""

    # FastMCP 3.2.0 restores a persisted absolute expiry timestamp, allowing
    # an expired MCP OAuth token to refresh instead of remaining stale.
    raw_fastmcp_version = version("fastmcp")
    fastmcp_major_minor = tuple(
        int(part) for part in raw_fastmcp_version.split(".")[:2]
    )
    assert fastmcp_major_minor >= MINIMUM_FASTMCP_VERSION, raw_fastmcp_version
    refresh_source = getsource(MCPOAuth._refresh_token)
    discovery_source = getsource(MCPOAuth._discover_oauth_metadata)
    assert "self._discover_oauth_metadata()" in refresh_source
    assert "build_protected_resource_metadata_discovery_urls" in discovery_source
    assert (
        "build_oauth_authorization_server_metadata_discovery_urls" in discovery_source
    )
    assert "handle_protected_resource_response" in discovery_source
    assert "handle_auth_metadata_response" in discovery_source
    token_store_source = getsource(MCPSettingsOAuthTokenStore._write_back_seeded_state)
    assert "mcp-oauth-state" in token_store_source
    preflight_source = getsource(validate_profile)
    assert "create_subscription_llm_from_config" in preflight_source
    assert "asyncio.to_thread" in preflight_source
    assert 'getattr(llm, "auth_type", None) == "subscription"' in preflight_source


def _assert_runtime_capability_build_contract() -> None:
    """Keep FlowWeave's governed image build bridge pinned to upstream fields."""

    cwd = Path.cwd()
    try:
        if _PINNED_SOURCE_ROOT.is_dir():
            os.chdir(_PINNED_SOURCE_ROOT)
        assert AGENT_SERVER_CAPABILITIES == ("vscode", "browser", "docker")
        assert (
            _field_default(BuildOptions, "install_capabilities")
            == "vscode,browser,docker"
        )
        assert BuildOptions(install_capabilities="").install_capabilities == ""
        try:
            BuildOptions(install_capabilities="unsupported")
        except ValueError:
            pass
        else:
            raise AssertionError("OpenHands accepted an unknown image capability")
    finally:
        os.chdir(cwd)


def _assert_quota_fallback_contract() -> None:
    """Pin the formal fallback path used by FlowWeave's frozen policy."""

    retry_source = getsource(LLM._make_retry_decorator)
    assert "not is_quota_exhaustion_error(e)" in retry_source
    strategy_source = getsource(FallbackStrategy)
    assert "fallback_llms: list[str]" in strategy_source
    assert "LLMProfileStore" in strategy_source
    assert "for i, fb in enumerate(self._iter_fallbacks())" in strategy_source
    assert "fb.fallback_strategy = None" in strategy_source
    assert is_quota_exhaustion_error(Exception("usage_limit_reached"))
    strategy = FallbackStrategy(fallback_llms=["flowweave-fallback"])
    assert strategy.fallback_llms == ["flowweave-fallback"]


def _assert_governed_child_contract() -> None:
    from pydantic import ValidationError

    from openhands.sdk.conversation.child_creation import (
        ChildConversationCreationIdentity,
        ChildConversationLaunchGate,
        ChildConversationPreparation,
        ChildConversationPreparationRequest,
        GovernedChildConversationPreparationRequest,
    )
    from openhands.sdk.conversation.child_governance import (
        ChildConversationPreparationOverrides,
    )
    from openhands.sdk.conversation.message_request import SendMessageRequest
    from openhands.sdk.conversation.child_launcher import (
        ChildLauncherInvocation,
        ChildLauncherPolicy,
        ChildLauncherResolution,
    )
    from openhands.sdk.secret import StaticSecret
    from openhands.sdk.event.user_action import InterruptEvent, PauseEvent
    from openhands.tools.child_conversation.commands import (
        InterruptChildConversationTool,
        SendChildConversationMessageTool,
    )
    from openhands.tools.child_conversation.governed import (
        StartGovernedChildConversationTool,
    )
    from openhands.tools.child_conversation.queries import (
        ListChildConversationsTool,
        ReadChildConversationTool,
        WaitForChildConversationTool,
    )

    paths = create_app().openapi()["paths"]
    prefix = "/api/conversations/{conversation_id}/children"
    for suffix, method in (
        ("/launcher/verify", "post"),
        ("/launcher/resolve", "post"),
        ("/preparations/{creation_id}/governed", "post"),
        ("/preparations/{creation_id}", "post"),
        ("/preparations/{creation_id}", "get"),
        ("/preparations/{creation_id}/release", "post"),
        ("/queries/verify", "post"),
        ("/queries", "post"),
        ("/commands/verify", "post"),
        ("/commands", "post"),
    ):
        assert method in paths[prefix + suffix]
    assert "submission_id" in SendMessageRequest.model_fields
    for event_class in (MessageEvent, InterruptEvent, PauseEvent):
        assert "parent_instruction" in event_class.model_fields
    assert ChildConversationPreparationRequest(task="probe").isolation == "shared"
    try:
        ChildConversationPreparationRequest(task="probe", isolation="worktree")
    except ValidationError:
        pass
    else:
        raise AssertionError("Governed preparation accepted worktree isolation")

    assert set(ChildConversationPreparationOverrides.model_fields) == {
        "governance_id", "remove_secrets", "replace_secrets", "remove_mcp_servers",
    }
    assert GovernedChildConversationPreparationRequest.model_fields["overrides"].is_required()
    assert "governance_id" in ChildConversationPreparation.model_fields
    assert "governance_id" in ChildConversationLaunchGate.model_fields
    overrides = ChildConversationPreparationOverrides(
        governance_id=uuid4(),
        remove_secrets=frozenset({"parent-only"}),
        replace_secrets={"bound": StaticSecret(value=SecretStr("child-contract-value"))},
        remove_mcp_servers=frozenset({"history"}),
    )
    prepared = GovernedChildConversationPreparationRequest(task="contract", overrides=overrides)
    assert GovernedChildConversationPreparationRequest.model_validate_json(
        prepared.model_dump_json(context={"expose_secrets": True})
    ) == prepared
    assert prepared.isolation == "shared"
    assert "child-contract-value" not in repr(prepared)
    invalid = overrides.model_dump(mode="json", context={"expose_secrets": True})
    invalid["remove_secrets"] = ["bound"]
    try:
        ChildConversationPreparationOverrides.model_validate(invalid)
    except ValidationError:
        pass
    else:
        raise AssertionError("Native governance accepted remove/replace overlap")
    schemas = create_app().openapi()["components"]["schemas"]
    assert "overrides" in schemas["GovernedChildConversationPreparationRequest"]["required"]
    assert {"identity", "invocation"} <= set(schemas["ChildLauncherResolution"]["properties"])

    with TemporaryDirectory(prefix="child-tool-contract-") as temporary:
        conversation = LocalConversation(
            agent=Agent(llm=LLM(model="test-model", usage_id="contract"), tools=[]),
            workspace=temporary,
            profile_store_dir=Path(temporary) / "profiles",
            visualizer=None,
        )
        try:
            policy = ChildLauncherPolicy(
                parent_conversation_id=conversation.id,
                scope_id=uuid4(),
                runtime_session_id=uuid4(),
                generation=1,
                manifest_digest="a" * 64,
                max_active_children=3,
            ).model_dump(mode="json")
            from datetime import timedelta
            from openhands.sdk.utils import utc_now

            invocation = ChildLauncherInvocation(
                policy=ChildLauncherPolicy.model_validate(policy),
                action_id="contract-action", tool_call_id="contract-tool-call",
                audience="http://control.example/children", request_digest="b" * 64,
                issued_at=utc_now(), expires_at=utc_now() + timedelta(minutes=5),
            )
            assert "creation_id" not in invocation.model_dump(mode="json")
            resolved = ChildLauncherResolution.from_invocation(invocation)
            assert resolved.identity == ChildConversationCreationIdentity.for_request(
                conversation.id, invocation.creation_id
            )
            assert ChildLauncherResolution.model_validate_json(resolved.model_dump_json()) == resolved
            factories = (
                StartGovernedChildConversationTool,
                ListChildConversationsTool,
                ReadChildConversationTool,
                WaitForChildConversationTool,
                SendChildConversationMessageTool,
                InterruptChildConversationTool,
            )
            for index, factory in enumerate(factories):
                key = "launch_url" if index == 0 else "access_url"
                spec = Tool(name=factory.name, params={
                    "policy": policy, key: "http://control.example/children",
                })
                resolved = resolve_tool(spec, conversation.state)
                assert len(resolved) == 1 and resolved[0].name == spec.name
                assert {"policy", "launch_url", "access_url"}.isdisjoint(
                    resolved[0].action_type.model_fields
                )
            assert len(conversation.state.events) == 0
        finally:
            conversation.close()


def main() -> None:
    versions = {package: version(package) for package in PACKAGES}
    assert set(versions.values()) == {EXPECTED_VERSION}, versions
    assert version("binaryornot") == EXPECTED_BINARYORNOT_VERSION
    with TemporaryDirectory() as directory:
        directory_path = Path(directory)
        multilingual_markdown = directory_path / "中文边界.md"
        # The first UTF-8 code point crosses byte 512. binaryornot 0.6.0 sampled
        # exactly 512 bytes and misclassified this valid text as binary.
        multilingual_markdown.write_text(
            "a" * 511 + "中文 Markdown\n", encoding="utf-8"
        )
        FileEditor().validate_file(multilingual_markdown)

        binary_file = directory_path / "nul.bin"
        binary_file.write_bytes(b"text\x00binary")
        try:
            FileEditor().validate_file(binary_file)
        except FileValidationError:
            pass
        else:
            raise AssertionError("FileEditor accepted a NUL-containing binary file")
    assert os.environ.get("OPENHANDS_BUILD_GIT_SHA") == EXPECTED_SOURCE_COMMIT
    assert os.environ.get("OPENHANDS_BUILD_GIT_REF") == EXPECTED_SOURCE_COMMIT
    event_socket_parameters = signature(events_socket).parameters
    bash_socket_parameters = signature(bash_events_socket).parameters
    assert {"resend_mode", "after_timestamp"} <= set(event_socket_parameters)
    assert "resend_mode" in bash_socket_parameters
    assert "after_timestamp" not in bash_socket_parameters
    assert set(BashEventPage.model_fields) == {"items", "next_page_id"}
    assert set(ConversationContext.model_fields) == {"total_tokens", "event_count"}
    assert "get_view_context" in getsource(get_conversation_context)
    assert "get_total_token_count(events, llm), len(events)" in getsource(
        EventService._get_view_context_sync
    )
    server_info = ServerInfo(uptime=0, idle_time=0)
    assert "conversation_stored_event_count_v1" in server_info.capabilities
    assert server_info.version == EXPECTED_VERSION
    assert server_info.sdk_version == EXPECTED_VERSION
    assert server_info.tools_version == EXPECTED_VERSION
    assert server_info.workspace_version == EXPECTED_VERSION
    assert server_info.build_git_sha == EXPECTED_SOURCE_COMMIT
    assert server_info.build_git_ref == EXPECTED_SOURCE_COMMIT
    assert server_info.usable_tools == list_usable_tools()
    assert len(server_info.usable_tools) == len(set(server_info.usable_tools))
    assert {"file_editor", "task_tracker", "terminal"} <= set(server_info.usable_tools)
    assert len(server_info.capabilities) == len(set(server_info.capabilities))
    assert "conversation_runtime_routes_v1" in server_info.capabilities
    assert "conversation_dynamic_context_v1" in server_info.capabilities
    assert "conversation_condenser_credentials_restore_v1" in server_info.capabilities
    _assert_credential_dynamic_context_contract()
    _assert_memory_launch_contract()
    _assert_governed_child_contract()
    event_socket_source = getsource(events_socket)
    bash_socket_source = getsource(bash_events_socket)
    socket_source = event_socket_source + bash_socket_source
    assert (
        '@conversation_sockets_router.websocket("/events/{conversation_id}")'
        in event_socket_source
    )
    assert '@bash_sockets_router.websocket("/bash-events")' in bash_socket_source
    assert (
        "_accept_authenticated_websocket(websocket, session_api_key)" in socket_source
    )
    assert _WebSocketSubscriber.receives_streaming_deltas is True
    asyncio.run(_assert_targeted_streaming_delta_delivery())
    asyncio.run(_assert_formal_read_capacity_contract())
    _assert_durable_event_log_sequence()
    _assert_async_turn_and_stream_idle_contract()
    _assert_async_timeout_termination_contract()
    _assert_merged_main_capability_contract()
    _assert_tmux_terminal_isolation_contract()
    _assert_condensation_system_prompt_contract()
    _assert_subagent_mcp_inheritance_contract()
    _assert_profile_provider_secret_and_condenser_behavior()
    asyncio.run(_assert_fork_condensation_credentials())
    asyncio.run(_assert_condenser_credentials_restoration())
    _assert_mcp_oauth_and_subscription_preflight_contract()
    _assert_runtime_capability_build_contract()
    _assert_quota_fallback_contract()
    provenance_path = Path("/runtime/openhands-source-provenance.json")
    if not provenance_path.is_file():
        provenance_path = Path(__file__).with_name("openhands-source-provenance.json")
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    build_input = provenance["build_input"]
    assert build_input["upstream_base_commit"] == EXPECTED_UPSTREAM_BASE
    assert build_input["source_commit"] == EXPECTED_SOURCE_COMMIT
    assert build_input["source_kind"] == "flowweave_fork"
    assert build_input["fork_commit"] == EXPECTED_SOURCE_COMMIT
    assert provenance["source_archive_sha256"] == EXPECTED_SOURCE_ARCHIVE_SHA256
    assert provenance["overlays"] == {}
    direct_urls = {}
    allowed_source_roots = (
        "file:///opt/openhands-source",
        # OpenHands' official ``docker.build`` source target installs the
        # copied, non-editable fixed source below /agent-server.
        "file:///agent-server",
    )
    if _PINNED_SOURCE_ROOT.is_dir():
        allowed_source_roots += (f"file://{_PINNED_SOURCE_ROOT}",)
    for package in PACKAGES:
        direct_url = json.loads(
            distribution(package).read_text("direct_url.json") or "{}"
        )
        actual_url = direct_url.get("url")
        assert actual_url in tuple(
            f"{root}/{package}" for root in allowed_source_roots
        ), (
            package,
            direct_url,
        )
        direct_urls[package] = direct_url["url"]
    assert len({url.rsplit("/", 1)[0] for url in direct_urls.values()}) == 1
    assert Plugin.__module__ == "openhands.sdk.plugin.plugin"
    assert fetch_plugin_with_resolution.__module__ == "openhands.sdk.plugin.fetch"

    schema = create_app().openapi()
    paths = set(schema["paths"])
    assert {"/ready", "/server_info"} <= paths
    missing_paths = sorted(REQUIRED_PATHS - paths)
    assert not missing_paths, {"missing_paths": missing_paths}
    assert set(schema["paths"]["/ready"]) == {"get"}
    assert set(schema["paths"]["/server_info"]) == {"get"}
    server_info_schema = schema["components"]["schemas"]["ServerInfo"]
    assert {
        "version",
        "sdk_version",
        "tools_version",
        "workspace_version",
        "build_git_sha",
        "build_git_ref",
        "usable_tools",
        "capabilities",
    } <= set(server_info_schema["properties"])
    mcp_test_operation = schema["paths"]["/api/mcp/test"]["post"]
    assert mcp_test_operation["requestBody"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/MCPTestRequest"}
    mcp_schemas = schema["components"]["schemas"]
    mcp_request = mcp_schemas["MCPTestRequest"]
    assert set(mcp_request["properties"]) == {
        "name",
        "server",
        "timeout",
        "tool_call",
    }
    assert mcp_request["required"] == ["server"]
    assert mcp_request["properties"]["timeout"]["default"] == 15.0
    mcp_response = mcp_test_operation["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    assert mcp_response["discriminator"]["propertyName"] == "ok"
    assert mcp_response["oneOf"] == [
        {"$ref": "#/components/schemas/MCPTestSuccess"},
        {"$ref": "#/components/schemas/MCPTestFailure"},
    ]
    mcp_success = mcp_schemas["MCPTestSuccess"]["properties"]
    assert set(mcp_success) == {
        "ok",
        "tools",
        "tool_result",
        "resolved_mcp_servers",
        "oauth_state",
    }
    assert mcp_success["tools"]["items"] == {"type": "string"}
    assert "input_schema" not in mcp_success
    assert set(mcp_schemas["MCPTestFailure"]["properties"]["error_kind"]["enum"]) == {
        "timeout",
        "connection",
        "unknown",
    }
    oauth_state_payload = {
        "tokens": {
            "access_token": "contract-access-token",
            "refresh_token": "contract-refresh-token",
            "token_type": "Bearer",
        },
        "client_info": {
            "client_id": "contract-client",
            "client_secret": "contract-client-secret",
        },
        "token_expires_at": 2_000_000_000.0,
    }
    oauth_request = MCPTestRequest.model_validate(
        {
            "server": {
                "type": "http",
                "url": "https://mcp.example.test/mcp",
                "auth": {
                    "strategy": "oauth2",
                    "state": oauth_state_payload,
                },
            }
        }
    )
    oauth_auth = oauth_request.resolved_server.oauth_auth
    assert isinstance(oauth_auth, MCPOAuthAuthCredential)
    assert isinstance(oauth_auth.state, MCPOAuthState)
    assert oauth_auth.state.to_plain_dict() == oauth_state_payload
    oauth_success = MCPTestSuccess(
        tools=[],
        oauth_state=oauth_auth.state.to_response(),
    ).model_dump(mode="json")
    assert "oauth_state" in oauth_success
    assert "oauth_state" not in oauth_request.model_fields
    # Without a Runtime cipher, the formal endpoint returns plaintext state to
    # its control-plane caller. FlowWeave must encrypt this whole envelope as
    # soon as it crosses the adapter boundary; the state never belongs in a
    # Capability, Snapshot, validation report, or ordinary API response.
    assert oauth_success["oauth_state"] == oauth_state_payload
    assert set(schema["paths"]["/api/mcp/oauth/start"]) == {"post"}
    assert set(schema["paths"]["/api/mcp/oauth/status/{job_id}"]) == {"get"}
    assert set(schema["paths"]["/api/mcp/oauth/callback/{job_id}"]) == {"post"}
    assert set(MCPOAuthStartResponse.model_fields) == {
        "ok",
        "job_id",
        "authorization_url",
        "error",
        "error_kind",
    }
    assert set(MCPOAuthStatusResponse.model_fields) == {
        "ok",
        "status",
        "job_id",
        "authorization_url",
        "callback_ready",
        "tools",
        "tool_result",
        "oauth_state",
        "error",
        "error_kind",
    }
    assert set(MCPOAuthCallbackRequest.model_fields) == {"callback_url"}
    task_http_paths = sorted(
        path
        for path in paths
        if "sub-agent" in path or "subagent" in path or "/tasks" in path
    )
    # The pinned OpenHands source exposes only the Agent Definition catalog.
    # Running TaskToolSet children remain internal blocking LocalConversations;
    # there is no child-task list/cancel/confirmation HTTP contract yet.
    assert task_http_paths == ["/api/sub-agents"]
    assert set(schema["paths"]["/api/sub-agents"]) == {"post"}
    goal_http_paths = sorted(path for path in paths if "/goal" in path)
    assert goal_http_paths == [
        "/api/conversations/{conversation_id}/goal",
        "/api/conversations/{conversation_id}/goal/resume",
        "/api/conversations/{conversation_id}/goal/stop",
    ]
    for path in goal_http_paths:
        assert set(schema["paths"][path]) == {"post"}
    ask_agent_path = "/api/conversations/{conversation_id}/ask_agent"
    assert set(schema["paths"][ask_agent_path]) == {"post"}
    ask_request_schema = schema["components"]["schemas"]["AskAgentRequest"]
    ask_response_schema = schema["components"]["schemas"]["AskAgentResponse"]
    assert ask_request_schema["required"] == ["question"]
    assert ask_response_schema["required"] == ["response"]

    confirmation_fields = ConfirmationResponseRequest.model_fields
    assert set(confirmation_fields) == {"accept", "reason"}
    assert confirmation_fields["accept"].is_required()
    assert confirmation_fields["reason"].default == "User rejected the action."

    start_fields = set(StartConversationRequest.model_fields)
    missing_start_fields = sorted(REQUIRED_START_FIELDS - start_fields)
    assert not missing_start_fields, {"missing_start_fields": missing_start_fields}
    assert isinstance(
        _field_default(StartConversationRequest, "confirmation_policy"), NeverConfirm
    )
    profile_http_methods = {
        path: sorted(schema["paths"][path])
        for path in REQUIRED_PATHS
        if path.startswith("/api/agent-profiles")
    }
    assert profile_http_methods == {
        "/api/agent-profiles": ["get"],
        "/api/agent-profiles/{name}": ["delete", "get", "post"],
        "/api/agent-profiles/{name}/materialize": ["post"],
        "/api/agent-profiles/{name}/rename": ["post"],
        "/api/agent-profiles/{profile_id}/activate": ["post"],
    }
    assert set(schema["paths"]["/api/profiles/{name}/validate"]) == {"post"}
    assert set(schema["paths"]["/api/profiles/{name}"]) == {"delete", "get", "post"}
    assert set(schema["paths"]["/api/llm/provider-connections"]) == {
        "get",
        "post",
    }
    assert set(schema["paths"]["/api/llm/provider-connections/{connection_id}"]) == {
        "delete",
        "patch",
    }
    governed_profile = validate_agent_profile(
        {
            "schema_version": 2,
            "name": "flowweave-contract-profile",
            "agent_kind": "openhands",
            "llm_profile_ref": "governed-llm",
            "mcp_server_refs": [],
            "tools": [{"name": "terminal", "params": {}}],
            "disabled_skills": ["ambient-skill"],
            "condenser": {"condenser_kind": "no_op"},
            "verification": {"critic_enabled": False},
            "enable_sub_agents": False,
            "enable_switch_llm_tool": False,
            "tool_concurrency_limit": 1,
        }
    )
    assert isinstance(governed_profile, OpenHandsAgentProfile)
    launched_profile = LaunchedAgentProfile(
        agent_profile_id=governed_profile.id,
        revision=governed_profile.revision,
    )
    assert launched_profile.model_dump(mode="json", exclude_none=True) == {
        "agent_profile_id": str(governed_profile.id),
        "revision": 0,
    }
    explicit_agent = StartConversationRequest.model_validate(
        {
            "workspace": {"kind": "LocalWorkspace", "working_dir": "/tmp"},
            "agent": {
                "kind": "Agent",
                "llm": {"model": "openai/test", "api_key": "contract-only"},
                "tools": [],
            },
        }
    )
    assert explicit_agent.agent_profile_id is None
    try:
        StartConversationRequest.model_validate(
            {
                "workspace": {"kind": "LocalWorkspace", "working_dir": "/tmp"},
                "agent": explicit_agent.agent,
                "agent_profile_id": str(governed_profile.id),
            }
        )
    except ValueError:
        pass
    else:
        raise AssertionError(
            "OpenHands unexpectedly accepts agent and agent_profile_id together"
        )
    plugin_source_fields = PluginSource.model_fields
    assert set(plugin_source_fields) == {"source", "ref", "repo_path"}
    assert plugin_source_fields["source"].is_required()
    assert plugin_source_fields["ref"].default is None
    assert plugin_source_fields["repo_path"].default is None
    local_plugin = PluginSource(
        source="/runtime/capabilities/nodes/node-1/plugins/review"
    )
    assert local_plugin.model_dump(mode="json", exclude_none=True) == {
        "source": "/runtime/capabilities/nodes/node-1/plugins/review"
    }
    assert "Path(change.path).is_relative_to(git_dir)" in getsource(get_git_changes)
    with TemporaryDirectory() as directory:
        root = Path(directory) / "plugins"
        plugin_dir = root / "nested" / "review"
        plugin_dir.mkdir(parents=True)
        outside = Path(directory) / "outside"
        outside.mkdir()
        (root / "escape").symlink_to(outside, target_is_directory=True)
        resolved_local, resolved_ref = fetch_plugin_with_resolution(
            str(root), cache_dir=root / "cache", repo_path="nested/review"
        )
        assert resolved_local.resolve() == plugin_dir.resolve()
        assert resolved_ref is None
        for escaping_path in ("../outside", "escape"):
            try:
                fetch_plugin_with_resolution(
                    str(root), cache_dir=root / "cache", repo_path=escaping_path
                )
            except PluginFetchError:
                pass
            else:
                raise AssertionError(
                    "OpenHands accepted an escaping local Plugin repo_path"
                )
    marketplace_commit = "a" * 40
    with TemporaryDirectory() as directory:
        marketplace_root = Path(directory)
        manifest_dir = marketplace_root / ".plugin"
        manifest_dir.mkdir()
        (manifest_dir / "marketplace.json").write_text(
            json.dumps(
                {
                    "name": "flowweave-contract",
                    "owner": {"name": "FlowWeave"},
                    "plugins": [{"name": "review", "source": "./plugins/review"}],
                }
            )
        )
        registration = MarketplaceRegistration(
            name="governed",
            source="https://github.com/openhands/extensions.git",
            ref=marketplace_commit,
            auto_load=False,
        )
        with patch(
            "openhands.sdk.marketplace.registry.fetch_plugin_with_resolution",
            return_value=(marketplace_root, marketplace_commit),
        ):
            fetched_marketplace = MarketplaceRegistry(
                [registration]
            ).get_marketplace_with_resolution("governed")
        assert fetched_marketplace.resolved_ref == marketplace_commit
        marketplace_plugin = fetched_marketplace.marketplace.get_plugin("review")
        assert marketplace_plugin is not None
        resolved_source, resolved_ref, resolved_repo_path = (
            fetched_marketplace.marketplace.resolve_plugin_source(marketplace_plugin)
        )
        assert (
            Path(resolved_source).resolve()
            == (marketplace_root / "plugins/review").resolve()
        )
        assert resolved_ref is None
        assert resolved_repo_path is None
    response_schema = {
        "type": "object",
        "properties": {"outcome": {"type": "string"}},
        "required": ["outcome"],
    }
    finish_tool_name = FinishTool.__name__
    registered_finish = tool_registry._REG.pop(finish_tool_name, None)
    registered_finish_usability = tool_registry._USABILITY_REG.pop(
        finish_tool_name, None
    )
    registered_finish_class = tool_registry._TOOL_CLASSES.pop(finish_tool_name, None)
    try:
        [structured_finish] = resolve_tool(
            Tool(
                name=finish_tool_name,
                params={"response_schema": response_schema},
            ),
            SimpleNamespace(),  # type: ignore[arg-type]
        )
    finally:
        if registered_finish is not None:
            tool_registry._REG[finish_tool_name] = registered_finish
        if registered_finish_usability is not None:
            tool_registry._USABILITY_REG[finish_tool_name] = registered_finish_usability
        if registered_finish_class is not None:
            tool_registry._TOOL_CLASSES[finish_tool_name] = registered_finish_class
    assert isinstance(structured_finish, FinishTool)
    assert structured_finish.response_schema == response_schema
    assert "outcome" in structured_finish._get_tool_schema()["properties"]
    explicit_concurrency = StartConversationRequest.model_validate(
        {
            "workspace": {"kind": "LocalWorkspace", "working_dir": "/tmp"},
            "agent": {
                "kind": "Agent",
                "llm": {"model": "openai/test", "api_key": "contract-only"},
                "tools": [{"name": "grep", "params": {}}],
                "tool_concurrency_limit": 4,
            },
        }
    )
    assert explicit_concurrency.agent.tool_concurrency_limit == 4
    assert ParallelToolExecutor._resolve_lock_keys(  # noqa: SLF001
        DeclaredResources(keys=(), declared=False),
        SimpleNamespace(name="undeclared"),  # type: ignore[arg-type]
    ) == ["tool:undeclared"]
    assert (
        ParallelToolExecutor._resolve_lock_keys(  # noqa: SLF001
            DeclaredResources(keys=(), declared=True),
            SimpleNamespace(name="read-only"),  # type: ignore[arg-type]
        )
        == []
    )
    assert ParallelToolExecutor._resolve_lock_keys(  # noqa: SLF001
        DeclaredResources(keys=("file:/tmp/a",), declared=True),
        SimpleNamespace(name="file-editor"),  # type: ignore[arg-type]
    ) == ["file:/tmp/a"]

    assert _field_default(ForkConversationRequest, "from_event_id") is None
    assert _field_default(ForkConversationRequest, "child_authority") is None
    assert "governed_conversation_fork_v1" in server_info.capabilities
    assert _field_default(ForkConversationRequest, "reset_metrics") is True
    assert "condenser" not in ForkConversationRequest.model_fields
    assert _field_default(NavigateConversationRequest, "event_id") is None

    goal_request_fields = StartGoalRequest.model_fields
    assert set(goal_request_fields) == {"objective", "max_iterations"}
    assert goal_request_fields["objective"].is_required()
    assert _field_default(StartGoalRequest, "max_iterations") == 10
    assert set(GoalStatus.model_fields) == {
        "active",
        "status",
        "iteration",
        "max_iterations",
        "objective",
        "verdict",
    }
    assert _field_default(GoalStatus, "verdict") is None
    assert set(GoalVerdict.model_fields) == {"score", "complete", "missing"}
    assert _field_default(GoalVerdict, "missing") == ""
    goal_event = ConversationStateUpdateEvent(
        key="goal",
        value=GoalStatus(
            active=True,
            status="running",
            iteration=0,
            max_iterations=2,
            objective="Verify the governed result",
        ).model_dump(),
    )
    assert (
        goal_event.model_dump(mode="json", exclude_none=True)["value"]["status"]
        == "running"
    )

    agent_context_fields = AgentContext.model_fields
    assert {"load_memory", "memory_context"} <= set(agent_context_fields)
    assert _field_default(AgentContext, "load_memory") is False
    assert _field_default(AgentContext, "memory_context") is None
    assert MEMORY_INDEX_RELPATH == ".openhands/memory/MEMORY.md"
    assert MEMORY_CHAR_BUDGET == 6000
    # The public switch loads both ambient user memory and workspace memory.
    # It has no tier selector or strict failure mode, so FlowWeave cannot use
    # it until governed content is isolated and its materialization is verified
    # before conversation startup.
    assert not {"load_user_memory", "load_project_memory"} & set(agent_context_fields)
    with TemporaryDirectory() as directory:
        memory_root = Path(directory)
        user_root = memory_root / "user"
        workspace_root = memory_root / "workspace"
        user_index = user_root / "memory" / "MEMORY.md"
        project_index = workspace_root / MEMORY_INDEX_RELPATH
        user_index.parent.mkdir(parents=True)
        project_index.parent.mkdir(parents=True)
        user_index.write_text("ambient user fact", encoding="utf-8")
        project_index.write_text("governed project fact", encoding="utf-8")
        with patch.dict(os.environ, {"OH_PERSISTENCE_DIR": str(user_root)}):
            combined_memory = load_memory(workspace_root)
        assert combined_memory is not None
        assert "# User memory" in combined_memory
        assert "ambient user fact" in combined_memory
        assert "# Project memory" in combined_memory
        assert "governed project fact" in combined_memory

        user_index.write_bytes(b"\xff")
        project_index.unlink()
        with patch.dict(os.environ, {"OH_PERSISTENCE_DIR": str(user_root)}):
            unreadable_memory = load_memory(workspace_root)
        assert unreadable_memory is None

    assert "critic_result" in ActionEvent.model_fields
    assert "critic_result" in MessageEvent.model_fields
    assert _field_default(ActionEvent, "critic_result") is None
    assert _field_default(MessageEvent, "critic_result") is None
    assert set(CriticResult.model_fields) == {"score", "message", "metadata"}
    assert _field_default(CriticResult, "metadata") is None
    assert set(IterativeRefinementConfig.model_fields) == {
        "success_threshold",
        "max_iterations",
    }
    assert _field_default(IterativeRefinementConfig, "success_threshold") == 0.6
    assert _field_default(IterativeRefinementConfig, "max_iterations") == 3
    try:
        IterativeRefinementConfig(max_iterations=0)
    except ValueError:
        pass
    else:
        raise AssertionError(
            "OpenHands iterative refinement unexpectedly accepts zero iterations"
        )
    critic = AgentFinishedCritic(
        iterative_refinement=IterativeRefinementConfig(
            success_threshold=0.7, max_iterations=2
        )
    )
    assert critic.model_dump(mode="json", exclude_none=True) == {
        "kind": "AgentFinishedCritic",
        "mode": "finish_and_message",
        "iterative_refinement": {
            "success_threshold": 0.7,
            "max_iterations": 2,
        },
    }

    task_action_fields = TaskAction.model_fields
    assert set(task_action_fields) == {
        "description",
        "prompt",
        "subagent_type",
        "resume",
        "max_turns",
    }
    assert task_action_fields["prompt"].is_required()
    assert _field_default(TaskAction, "description") is None
    assert _field_default(TaskAction, "subagent_type") == "general-purpose"
    assert _field_default(TaskAction, "resume") is None
    assert _field_default(TaskAction, "max_turns") is None

    task_observation_fields = TaskObservation.model_fields
    assert set(task_observation_fields) == {
        "content",
        "is_error",
        "task_id",
        "subagent",
        "status",
    }
    for field in ("task_id", "subagent", "status"):
        assert task_observation_fields[field].is_required()
    assert set(ConversationStats.model_fields) == {"usage_to_metrics"}

    # TaskToolSet is a synchronous, in-process executor in this source. Its only
    # terminal states are completed/error; there is no cancellable child handle.
    assert set(TaskStatus) == {
        TaskStatus.RUNNING,
        TaskStatus.COMPLETED,
        TaskStatus.ERROR,
    }
    assert set(Task.model_fields) == {
        "id",
        "status",
        "conversation_id",
        "result",
        "error",
        "conversation",
    }
    assert not any(
        hasattr(TaskManager, name)
        for name in ("cancel_task", "interrupt_task", "pause_task")
    )
    assert list(signature(TaskExecutor.__call__).parameters) == [
        "self",
        "action",
        "conversation",
    ]
    assert signature(TaskExecutor.__call__).return_annotation in {
        "TaskObservation",
        TaskObservation,
    }
    # Parent interrupt cancels the async wrapper, but a Task tool already
    # executing in its worker thread has no child cancellation contract.
    # TaskExecutor inherits ToolExecutor's no-op interrupt, so parent PAUSED is
    # not evidence that the synchronous child stopped.
    assert TaskExecutor.interrupt is ToolExecutor.interrupt
    task_started = Event()
    release_task = Event()

    class BlockingTaskManager:
        def start_task(self, **_kwargs: object) -> SimpleNamespace:
            task_started.set()
            assert release_task.wait(timeout=5)
            return SimpleNamespace(
                id="task_blocking",
                status=TaskStatus.COMPLETED,
                result="released",
                error=None,
            )

        def close(self) -> None:
            pass

    blocking_executor = TaskExecutor(BlockingTaskManager())  # type: ignore[arg-type]
    blocking_thread = Thread(
        target=blocking_executor,
        args=(TaskAction(prompt="block until released"),),
        daemon=True,
    )
    blocking_thread.start()
    assert task_started.wait(timeout=5)
    blocking_executor.interrupt()
    assert blocking_thread.is_alive()
    release_task.set()
    blocking_thread.join(timeout=5)
    assert not blocking_thread.is_alive()
    task_tool_create = signature(TaskToolSet.create).parameters
    assert list(task_tool_create) == [
        "conv_state",
        "confirmation_handler",
        "sub_agent_scope",
    ]
    assert task_tool_create["confirmation_handler"].default is None
    assert task_tool_create["sub_agent_scope"].default is None
    # Agent Server resolves the governed, serializable Tool spec through the
    # public registry. With no private params, that exact production path calls
    # TaskToolSet.create(conv_state=...) and therefore creates a manager with no
    # confirmation callback. There is no HTTP identity that could supply the
    # in-process callable later while a child is waiting.
    task_tool_spec = Tool(name=TaskToolSet.name)
    assert task_tool_spec.model_dump(mode="json") == {
        "name": "task_tool_set",
        "params": {},
    }
    resolved_task_tools = resolve_tool(task_tool_spec, SimpleNamespace())  # type: ignore[arg-type]
    assert len(resolved_task_tools) == 1
    resolved_task_executor = resolved_task_tools[0].executor
    assert isinstance(resolved_task_executor, TaskExecutor)
    assert resolved_task_executor._manager._confirmation_handler is None  # noqa: SLF001
    # The target source persists child conversation files under the parent's
    # ``subagents`` directory, but a fresh manager does not rebuild its task-id
    # index from that directory.  Existing durable child data therefore does
    # not constitute a service-restart resume contract.
    with TemporaryDirectory() as parent_persistence_dir:
        persisted_subagent_dir = (
            Path(parent_persistence_dir) / "subagents" / "persisted-child"
        )
        persisted_subagent_dir.mkdir(parents=True)
        (persisted_subagent_dir / "events.jsonl").write_text(
            "persisted child state\n", encoding="utf-8"
        )
        restarted_manager = TaskManager()
        restarted_manager.attach_parent(
            SimpleNamespace(
                state=SimpleNamespace(persistence_dir=Path(parent_persistence_dir))
            )  # type: ignore[arg-type]
        )
        assert restarted_manager._persistence_dir == (  # noqa: SLF001
            Path(parent_persistence_dir) / "subagents"
        )
        assert persisted_subagent_dir.exists()
        try:
            restarted_manager._resume_task(  # noqa: SLF001
                resume="task_00000001",
                subagent_type="reviewer",
            )
        except ValueError as exc:
            assert "Task 'task_00000001' not found" in str(exc)
        else:
            raise AssertionError(
                "a restarted TaskManager unexpectedly restored a Task identity"
            )

    class CompletedTaskManager:
        def start_task(self, **kwargs: object) -> SimpleNamespace:
            assert kwargs == {
                "prompt": "inspect the governed workspace",
                "subagent_type": "reviewer",
                "description": "inspect workspace",
                "resume": None,
                "conversation": None,
            }
            return SimpleNamespace(
                id="task_00000001",
                status=TaskStatus.COMPLETED,
                result="review complete",
                error=None,
            )

        def close(self) -> None:
            pass

    completed_observation = TaskExecutor(CompletedTaskManager())(  # type: ignore[arg-type]
        TaskAction(
            prompt="inspect the governed workspace",
            subagent_type="reviewer",
            description="inspect workspace",
        )
    )
    completed_payload = completed_observation.model_dump(mode="json")
    assert completed_payload["is_error"] is False
    assert completed_payload["task_id"] == "task_00000001"
    assert completed_payload["subagent"] == "reviewer"
    assert completed_payload["status"] == "completed"
    assert len(completed_payload["content"]) == 1
    assert completed_payload["content"][0]["type"] == "text"
    assert completed_payload["content"][0]["text"] == "review complete"

    # Confirmation is an internal synchronous callback.  The Task does not
    # expose a pending child identity through Agent Server HTTP while waiting.
    confirmation_calls: list[tuple[str, list[object]]] = []

    def approve_task(task_id: str, pending: list[object]) -> bool:
        confirmation_calls.append((task_id, pending))
        return True

    confirmation_manager = TaskManager(confirmation_handler=approve_task)  # type: ignore[arg-type]

    class ConfirmationConversation:
        def __init__(self) -> None:
            self.state = SimpleNamespace(
                execution_status=ConversationExecutionStatus.WAITING_FOR_CONFIRMATION,
                events=[],
            )
            self.run_count = 0

        def run(self) -> None:
            self.run_count += 1
            if self.run_count == 2:
                self.state.execution_status = ConversationExecutionStatus.FINISHED

        def reject_pending_actions(self, _reason: str) -> None:
            raise AssertionError("approved Task confirmation must not be rejected")

    confirmation_conversation = ConfirmationConversation()
    pending_action = object()
    with patch.object(
        ConversationState,
        "get_unmatched_actions",
        return_value=[pending_action],
    ):
        confirmation_manager._run_until_finished(  # noqa: SLF001
            "task_00000002",
            confirmation_conversation,  # type: ignore[arg-type]
        )
    assert confirmation_conversation.run_count == 2
    assert confirmation_calls == [("task_00000002", [pending_action])]

    automatic_conversation = ConfirmationConversation()
    with patch.object(
        ConversationState,
        "get_unmatched_actions",
        return_value=[pending_action],
    ):
        TaskManager()._run_until_finished(  # noqa: SLF001
            "task_00000004",
            automatic_conversation,  # type: ignore[arg-type]
        )
    assert automatic_conversation.run_count == 2

    # A child has independent metrics while running, but this source replaces its
    # cumulative total under task:<id> in the parent stats before eviction.
    parent_stats = ConversationStats()
    child_stats = ConversationStats()
    child_metrics = Metrics(model_name="contract-model")
    child_metrics.add_cost(0.25)
    child_metrics.add_token_usage(3, 2, 0, 0, 100, "child-response-1")
    child_stats.usage_to_metrics["child-agent"] = child_metrics
    metrics_task = Task.model_construct(
        id="task_00000003",
        status=TaskStatus.COMPLETED,
        conversation_id=uuid4(),
        conversation=SimpleNamespace(conversation_stats=child_stats),
    )
    TaskManager()._update_parent_metrics(  # noqa: SLF001
        SimpleNamespace(conversation_stats=parent_stats),  # type: ignore[arg-type]
        metrics_task,
    )
    attributed = parent_stats.usage_to_metrics["task:task_00000003"]
    assert attributed.accumulated_cost == 0.25
    assert attributed.accumulated_token_usage is not None
    assert attributed.accumulated_token_usage.prompt_tokens == 3
    child_metrics.add_cost(0.5)
    TaskManager()._update_parent_metrics(  # noqa: SLF001
        SimpleNamespace(conversation_stats=parent_stats),  # type: ignore[arg-type]
        metrics_task,
    )
    assert parent_stats.usage_to_metrics["task:task_00000003"].accumulated_cost == 0.75

    governed_skill = Skill(
        name="flowweave-review",
        content="Review the governed change.",
        description="Review a governed change",
        source=None,
        trigger=KeywordTrigger(keywords=["$flowweave-review"]),
        is_agentskills_format=True,
    )
    governed_skill_context = AgentContext(skills=[governed_skill])
    triggered = governed_skill_context.get_user_message_suffix(
        Message(
            role="user",
            content=[TextContent(text="$flowweave-review inspect this patch")],
        ),
        skip_skill_names=[],
    )
    assert triggered is not None
    triggered_content, activated_skill_names = triggered
    assert activated_skill_names == ["flowweave-review"]
    assert "Review the governed change." in triggered_content.text

    invoked_skills: list[str] = []
    invocation_conversation = SimpleNamespace(
        state=SimpleNamespace(
            agent=SimpleNamespace(agent_context=governed_skill_context),
            workspace=SimpleNamespace(working_dir=None),
            invoked_skills=invoked_skills,
        )
    )
    invoke_executor = InvokeSkillExecutor()
    invoked = invoke_executor(
        InvokeSkillAction(name="flowweave-review"),
        invocation_conversation,
    )
    assert invoked.is_error is False
    assert invoked.skill_name == "flowweave-review"
    assert "Review the governed change." in invoked.text
    invoke_executor(
        InvokeSkillAction(name="flowweave-review"),
        invocation_conversation,
    )
    assert invoked_skills == ["flowweave-review"]
    assert InvokeSkillTool not in BUILT_IN_TOOLS

    agent_definition_fields = AgentDefinition.model_fields
    required_agent_definition_fields = {
        "name",
        "description",
        "model",
        "tools",
        "skills",
        "system_prompt",
        "when_to_use_examples",
        "permission_mode",
        "max_iteration_per_run",
        "max_budget_per_run",
        "condenser",
        "metadata",
    }
    assert not required_agent_definition_fields - set(agent_definition_fields)
    assert _field_default(AgentDefinition, "model") == "inherit"
    assert _field_default(AgentDefinition, "permission_mode") is None
    assert _field_default(AgentDefinition, "max_iteration_per_run") is None
    assert _field_default(AgentDefinition, "max_budget_per_run") is None
    governed_definition = AgentDefinition.model_validate(
        {
            "name": "flowweave-contract-reviewer",
            "description": "Review a governed change",
            "model": "inherit",
            "tools": ["terminal", "grep"],
            "skills": [],
            "system_prompt": "Review carefully.",
            "when_to_use_examples": ["Review a proposed patch"],
            "permission_mode": "confirm_risky",
            "max_iteration_per_run": 20,
            "max_budget_per_run": 1.5,
            "condenser": {"kind": "NoOpCondenser"},
            "metadata": {},
        }
    )
    assert governed_definition.model_dump(mode="json")["condenser"] == {
        "kind": "NoOpCondenser"
    }

    # Importing these public types is itself part of the frozen source contract.
    native_types = (
        NoOpCondenser,
        PipelineCondenser,
        CondensationRequest,
        Condensation,
        AgentDefinition,
        TaskAction,
        TaskObservation,
        TaskToolSet,
        Task,
        TaskManager,
        TaskExecutor,
        InvokeSkillAction,
        InvokeSkillTool,
        KeywordTrigger,
        Skill,
        PluginSource,
        MarketplaceRegistration,
        MarketplaceRegistry,
        GoalStatus,
        GoalVerdict,
        AgentFinishedCritic,
        CriticResult,
        IterativeRefinementConfig,
        ConversationStateUpdateEvent,
        OpenHandsAgentProfile,
        LaunchedAgentProfile,
        ProfileVerificationSettings,
    )
    assert all(value.__module__.startswith("openhands.") for value in native_types)
    assert Plugin.__module__ == "openhands.sdk.plugin.plugin"
    assert fetch_plugin_with_resolution.__module__ == "openhands.sdk.plugin.fetch"

    print(
        json.dumps(
            {
                "status": "ok",
                "versions": versions,
                "source_kind": build_input["source_kind"],
                "source_commit": build_input["source_commit"],
                "source_archive_sha256": provenance["source_archive_sha256"],
                "source_direct_urls": direct_urls,
                "server_info_source_commit": server_info.build_git_sha,
                "server_info_capabilities": sorted(server_info.capabilities),
                "required_path_count": len(REQUIRED_PATHS),
                "required_websocket_paths": sorted(REQUIRED_WEBSOCKET_PATHS),
                "conversation_websocket_since_replay": True,
                "bash_websocket_since_replay": False,
                "bash_rest_compensation": True,
                "start_field_count": len(start_fields),
                "usable_tool_count": len(server_info.usable_tools),
                "streaming_delta_delivery_is_subscriber_scoped": True,
                "event_log_append_returns_durable_sequence": True,
                "async_step_consumes_mid_turn_user_message": True,
                "streaming_delta_refreshes_runtime_idle_timer": True,
                "remote_structured_builtin_resolution": True,
                "agent_definition_field_count": len(agent_definition_fields),
                "agent_profile_http_methods": profile_http_methods,
                "task_action_fields": sorted(task_action_fields),
                "task_observation_fields": sorted(task_observation_fields),
                "task_http_paths": task_http_paths,
                "task_statuses": sorted(status.value for status in TaskStatus),
                "task_metrics_key": "task:<task_id>",
                "parent_interrupt_stops_started_task_tool": False,
                "task_registry_confirmation_handler": False,
                "task_restart_resume_identity_restored": False,
                "subagent_parent_mcp_exact_inheritance": True,
                "subagent_conversation_local_tool_exemption": True,
                "native_skill_activation": activated_skill_names,
                "native_skill_invocation": invoked_skills,
                "governed_shared_child_contract": True,
                "governed_child_creation_identity_resolution": True,
                "immutable_child_preparation_overrides": True,
                "goal_http_paths": goal_http_paths,
                "memory_index_relpath": MEMORY_INDEX_RELPATH,
                "memory_char_budget": MEMORY_CHAR_BUDGET,
                "memory_tiers_independently_selectable": False,
                "memory_read_failure_is_fatal": False,
                "memory_stored_preference_stamped_on_all_launches": True,
                "memory_native_workspace_loader": True,
                "profile_v1_migration": True,
                "agent_profile_schema_version": AGENT_PROFILE_SCHEMA_VERSION,
                "agent_settings_schema_version": AGENT_SETTINGS_SCHEMA_VERSION,
                "provider_connection_read_at_use": True,
                "nested_secret_serializer_probe": True,
                "subscription_condenser_dispatch": True,
                "fork_condensation_credentials_survive_reload_and_switch": True,
                "condenser_credentials_restored_after_reload": True,
                "stored_event_count_survives_reload_and_fork": True,
                "mcp_oauth_refreshable_fastmcp": True,
                "subscription_preflight_credentials_restored": True,
                "runtime_capability_build_arg_validated": True,
                "plugin_repo_path_ancestry_containment": True,
                "plugin_local_source_repo_path_containment": True,
                "remote_title_generation_fix_in_frozen_source": False,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any, Literal
from uuid import UUID, uuid4

from flowweave.runtime.base import (
    RuntimeAskAgentResult,
    RuntimeCondenser,
    RuntimeConversationActivity,
    RuntimeConversationIdentity,
    RuntimeEvent,
    RuntimeEventBatch,
    RuntimeForkResult,
    RuntimeHandle,
    RuntimeInputReadiness,
    RuntimeMCPOAuthCallbackRequest,
    RuntimeMCPOAuthJobRequest,
    RuntimeMCPOAuthStartRequest,
    RuntimeMCPOAuthStatus,
    RuntimeMCPProbeRequest,
    RuntimeMCPProbeResult,
    RuntimeMessageSearchResult,
    RuntimePendingConfirmation,
    RuntimePendingQuestion,
    RuntimePluginValidationRequest,
    RuntimePluginValidationResult,
    RuntimeProvider,
    RuntimeResult,
    RuntimeWakeup,
    RuntimeWorkspaceEntry,
    RuntimeWorkspaceFile,
    RuntimeWorkspaceSnapshot,
    StartAttemptRequest,
)
from flowweave.runtime.child_creation import (
    NativeChildConfiguration,
    NativeChildInvocation,
    NativeChildLaunchRequest,
    NativeChildPreparation,
    NativeForkChildAuthority,
)
from flowweave.runtime.child_governance import (
    NativeChildPreparationOverrides,
    NativeChildResolution,
    NativeGovernedChildPreparation,
    NativeParentConfiguration,
)
from flowweave.runtime.child_interaction import (
    NativeCommandInvocation,
    NativeCommandRequest,
    NativeCommandResult,
    NativeQueryInvocation,
    NativeQueryRequest,
    NativeQueryResult,
)
from flowweave.shared.errors import DomainError


class MockRuntime:
    """Deterministic adapter used by tests and local product demos."""

    @staticmethod
    def _child_unsupported() -> DomainError:
        return DomainError(
            "RUNTIME_CHILD_UNSUPPORTED", "Mock Runtime 不执行 OpenHands 原生子会话", 409
        )

    def parent_conversation_configuration(self, handle: RuntimeHandle) -> NativeParentConfiguration:
        raise self._child_unsupported()

    def verify_child_query(
        self, handle: RuntimeHandle, request: NativeQueryRequest
    ) -> NativeQueryInvocation:
        raise self._child_unsupported()

    def query_children(
        self, handle: RuntimeHandle, request: NativeQueryRequest
    ) -> NativeQueryResult:
        raise self._child_unsupported()

    def verify_child_command(
        self, handle: RuntimeHandle, request: NativeCommandRequest
    ) -> NativeCommandInvocation:
        raise self._child_unsupported()

    def command_child(
        self, handle: RuntimeHandle, request: NativeCommandRequest
    ) -> NativeCommandResult:
        raise self._child_unsupported()

    def send_child_message(
        self,
        handle: RuntimeHandle,
        submission_id: UUID,
        content: str,
        image_urls: tuple[str, ...] = (),
    ) -> str:
        raise self._child_unsupported()

    def resolve_child_launcher(
        self, handle: RuntimeHandle, request: NativeChildLaunchRequest
    ) -> NativeChildResolution:
        raise self._child_unsupported()

    def prepare_governed_child_conversation(
        self,
        handle: RuntimeHandle,
        creation_id: UUID,
        request: NativeChildLaunchRequest,
        overrides: NativeChildPreparationOverrides,
    ) -> NativeGovernedChildPreparation:
        raise self._child_unsupported()

    def verify_child_launcher(
        self, handle: RuntimeHandle, request: NativeChildLaunchRequest
    ) -> NativeChildInvocation:
        raise self._child_unsupported()

    def prepare_child_conversation(
        self, handle: RuntimeHandle, creation_id: UUID, request: NativeChildLaunchRequest
    ) -> NativeChildPreparation:
        raise self._child_unsupported()

    def read_child_preparation(
        self, handle: RuntimeHandle, creation_id: UUID
    ) -> NativeChildPreparation | None:
        raise self._child_unsupported()

    def release_child_conversation(
        self, handle: RuntimeHandle, creation_id: UUID, request: NativeChildLaunchRequest
    ) -> NativeChildPreparation:
        raise self._child_unsupported()

    def child_conversation_configuration(self, handle: RuntimeHandle) -> NativeChildConfiguration:
        raise self._child_unsupported()

    def __init__(self) -> None:
        self._results: dict[str, RuntimeResult] = {}
        self._events: dict[str, list[RuntimeEvent]] = {}
        self._conversation_condensers: dict[str, RuntimeCondenser] = {}
        self._conversation_secrets: dict[str, dict[str, str]] = {}
        self._conversation_secret_descriptions: dict[str, dict[str, str]] = {}
        self._git_identities: dict[str, tuple[str, str]] = {}
        self._profile_git_roots: set[str] = set()
        self._loaded_plugins: dict[str, set[str]] = {}
        self._conversation_marketplaces: dict[str, tuple[dict[str, Any], ...]] = {}

    def workspace_git_operation(
        self,
        handle: RuntimeHandle,
        repository_path: str,
        action: str,
        *,
        ref: str = "",
        expected_head: str = "",
        expected_ref: str = "",
    ) -> None:
        raise DomainError("AGENT_WORKSPACE_GIT_UNAVAILABLE", "模拟环境未连接 Git 远端", 503)

    def workspace_git_identity(
        self,
        handle: RuntimeHandle,
        *,
        identity: tuple[str, str] | None = None,
        profile: tuple[str, str] | None = None,
        credential_file: str | None = None,
    ) -> dict[str, str | bool]:
        if profile is not None and (
            handle.workspace_root not in self._git_identities
            or handle.workspace_root in self._profile_git_roots
        ):
            self._git_identities[handle.workspace_root] = profile
            self._profile_git_roots.add(handle.workspace_root)
        if identity is not None:
            self._git_identities[handle.workspace_root] = identity
            self._profile_git_roots.discard(handle.workspace_root)
        author, email = self._git_identities.get(handle.workspace_root, ("", ""))
        return {"author": author, "email": email, "configured": bool(author and email)}

    def probe_mcp(self, request: RuntimeMCPProbeRequest) -> RuntimeMCPProbeResult:
        if request.server.name == "flowweave-reference-history":
            return RuntimeMCPProbeResult(ok=True, tools=("read_referenced_conversation",))
        return RuntimeMCPProbeResult(ok=True, tools=("mock_read",))

    def validate_plugin(
        self, request: RuntimePluginValidationRequest
    ) -> RuntimePluginValidationResult:
        return RuntimePluginValidationResult(
            plugin_name=request.plugin.name,
            plugin_version="mock",
            skill_count=0,
            command_count=0,
            agent_count=0,
            mcp_server_count=0,
            has_hooks=False,
        )

    def start_mcp_oauth(self, request: RuntimeMCPOAuthStartRequest) -> RuntimeMCPOAuthStatus:
        del request
        return RuntimeMCPOAuthStatus(
            ok=True,
            status="authorizing",
            job_id="mock-mcp-oauth-job",
            authorization_url="https://identity.example.test/authorize?state=redacted",
        )

    def read_mcp_oauth(self, request: RuntimeMCPOAuthJobRequest) -> RuntimeMCPOAuthStatus:
        return RuntimeMCPOAuthStatus(
            ok=True,
            status="authorizing",
            job_id=request.job_id,
            callback_ready=True,
        )

    def submit_mcp_oauth_callback(
        self, request: RuntimeMCPOAuthCallbackRequest
    ) -> RuntimeMCPOAuthStatus:
        return RuntimeMCPOAuthStatus(
            ok=True,
            status="succeeded",
            job_id=request.job_id,
            tools=("mock_read",),
            oauth_state={"tokens": {"access_token": "mock-secret"}},
        )

    def create_conversation(self, request: StartAttemptRequest) -> RuntimeHandle:
        handle = RuntimeHandle(
            job_id=f"mock-job-{request.attempt_id}",
            conversation_id=request.conversation_id or f"mock-conversation-{request.attempt_id}",
            cursor="1",
            workspace_root=request.workspace_root,
        )
        if request.git_identity is not None:
            self.workspace_git_identity(handle, identity=request.git_identity)
        self._results[handle.job_id] = RuntimeResult(status="RUNNING", cursor="1")
        self._events[handle.job_id] = []
        self._conversation_secrets[handle.job_id] = dict(request.conversation_secrets)
        self._conversation_marketplaces[handle.conversation_id] = (
            request.agent_spec.agent_context.registered_marketplaces
        )
        return handle

    def conversation_secret_names(self, handle: RuntimeHandle) -> frozenset[str]:
        return frozenset(self._conversation_secrets.get(handle.job_id, {}))

    def update_conversation_secrets(
        self,
        handle: RuntimeHandle,
        secrets: dict[str, str],
        *,
        descriptions: dict[str, str] | None = None,
    ) -> None:
        self._conversation_secrets.setdefault(handle.job_id, {}).update(secrets)
        self._conversation_secret_descriptions.setdefault(handle.job_id, {}).update(
            descriptions or {}
        )

    def conversation_title(self, handle: RuntimeHandle) -> str | None:
        del handle
        return None

    def rename_conversation(self, handle: RuntimeHandle, title: str) -> None:
        del handle, title

    def delete_conversation(self, handle: RuntimeHandle) -> None:
        self._results.pop(handle.job_id, None)
        self._events.pop(handle.job_id, None)
        self._conversation_secrets.pop(handle.job_id, None)
        self._conversation_marketplaces.pop(handle.conversation_id, None)

    def start(self, request: StartAttemptRequest) -> RuntimeHandle:
        handle = RuntimeHandle(
            job_id=f"mock-job-{request.attempt_id}",
            conversation_id=request.conversation_id or f"mock-conversation-{request.attempt_id}",
            cursor="1",
            workspace_root=request.workspace_root,
        )
        if request.git_identity is not None:
            self.workspace_git_identity(handle, identity=request.git_identity)
        if request.node.get("config_override", {}).get("mock_human_required"):
            result = RuntimeResult(
                status="HUMAN_INPUT_REQUIRED",
                human_question="请补充执行所需信息",
                cursor="1",
            )
        else:
            outputs: dict[str, tuple[str, str]] = {}
            for field in request.node["asset"].get("outputs", []):
                field_key = str(field["field_key"])
                data_type = str(field["data_type"])
                if data_type == "URL":
                    content = f"https://example.test/outputs/{field_key}"
                elif data_type == "FILE":
                    content = f"{request.node_workspace_ref.rstrip('/')}/{field_key}.txt"
                else:
                    content = (
                        f"Mock output for "
                        f"{request.node.get('alias') or request.node['asset']['name']}"
                        f" · {field_key}"
                    )
                outputs[field_key] = (data_type, content)
            result = RuntimeResult(
                status="COMPLETED",
                outputs=outputs,
                completion_event_id="mock-finish-2",
                completion_event_kind="FINISH_ACTION",
                cursor="2",
            )
        self._results[handle.job_id] = result
        self._conversation_secrets[handle.job_id] = dict(request.conversation_secrets)
        self._conversation_marketplaces[handle.conversation_id] = (
            request.agent_spec.agent_context.registered_marketplaces
        )
        return handle

    def read_events(self, handle: RuntimeHandle) -> RuntimeEventBatch:
        events = tuple(self._events.get(handle.job_id, []))
        return RuntimeEventBatch(
            events=events, cursor=events[-1].cursor if events else handle.cursor
        )

    def reload_conversation(
        self,
        handle: RuntimeHandle,
        *,
        expected: RuntimeConversationIdentity | None = None,
    ) -> RuntimeConversationIdentity:
        identity = RuntimeConversationIdentity(
            conversation_id=handle.conversation_id,
            workspace_working_dir=handle.workspace_root,
            persistence_dir=(
                f"/runtime/state/conversations/{handle.conversation_id.replace('-', '')}"
                if handle.conversation_id.count("-") == 4
                else "/mock/conversations"
            ),
            event_id=handle.cursor,
            parent_id=None,
            action_id=None,
            tool_call_id=None,
        )
        if expected is not None and identity != expected:
            raise DomainError(
                "RUNTIME_RELOAD_IDENTITY_MISMATCH",
                "The mock Conversation identity did not survive reload",
                409,
            )
        return identity

    async def stream_events(
        self, handle: RuntimeHandle, *, after_seq: int | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        del handle, after_seq
        if False:
            yield {}

    def wait_for_wakeup(
        self,
        handle: RuntimeHandle,
        *,
        channel: Literal["CONVERSATION", "BASH"],
        timeout_seconds: float,
        cursor: str | None = None,
    ) -> RuntimeWakeup:
        del handle, timeout_seconds
        return RuntimeWakeup(
            channel=channel,
            cursor=cursor,
        )

    def inspect(self, handle: RuntimeHandle) -> RuntimeResult:
        return self._results.get(handle.job_id, RuntimeResult(status="FAILED", error="UNKNOWN_JOB"))

    def read_active_events(self, handle: RuntimeHandle) -> RuntimeEventBatch:
        return self.read_events(handle)

    def read_event(self, handle: RuntimeHandle, event_id: str) -> RuntimeEvent | None:
        for event in self._events.get(handle.job_id, ()):
            if event.cursor == event_id:
                return event
        return None

    def read_search_event(self, handle: RuntimeHandle, event_id: str) -> RuntimeEvent | None:
        return self.read_event(handle, event_id)

    def read_search_events(
        self, handle: RuntimeHandle, event_ids: tuple[str, ...]
    ) -> dict[str, RuntimeEvent]:
        return {
            identity: event
            for identity in event_ids
            if (event := self.read_search_event(handle, identity)) is not None
        }

    def search_conversations(
        self, handles: tuple[RuntimeHandle, ...], query: str
    ) -> dict[str, Any]:
        return {
            "hits": [
                {
                    "conversation_id": handle.conversation_id,
                    "event_id": event.cursor,
                    "timestamp": event.payload.get("timestamp"),
                }
                for handle in handles
                for event in self.search_message_events(handle, query).events
            ],
            "is_partial": False,
        }

    def search_message_events(
        self, handle: RuntimeHandle, query: str
    ) -> RuntimeMessageSearchResult:
        needle = query.casefold()
        return RuntimeMessageSearchResult(
            events=tuple(
                event
                for event in self._events.get(handle.job_id, ())
                if event.event_type == "MESSAGE"
                and needle in str(event.payload.get("content") or "").casefold()
            )
        )

    def switch_model(self, handle: RuntimeHandle, provider: RuntimeProvider) -> None:
        del handle, provider

    def restore_condenser_credentials(
        self, handle: RuntimeHandle, provider: RuntimeProvider
    ) -> None:
        del handle, provider

    def conversation_marketplaces(self, handle: RuntimeHandle) -> tuple[dict[str, Any], ...]:
        return self._conversation_marketplaces.get(handle.conversation_id, ())

    def load_plugin(self, handle: RuntimeHandle, plugin_ref: str) -> None:
        self._loaded_plugins.setdefault(handle.conversation_id or "", set()).add(plugin_ref)

    def conversation_mcp_configured(
        self, handle: RuntimeHandle, server_name: str, url: str
    ) -> bool:
        del url
        return any(
            server_name in plugin
            for plugin in self._loaded_plugins.get(handle.conversation_id or "", set())
        )

    def upload_workspace_file(
        self,
        handle: RuntimeHandle,
        *,
        filename: str,
        content_type: str,
        content: bytes,
        attachment_owner_id: str | None = None,
    ) -> str:
        del content_type, content
        owner = attachment_owner_id or handle.conversation_id
        safe_name = (
            "".join(
                character
                if character.isascii() and (character.isalnum() or character in "._-")
                else "_"
                for character in filename
            ).strip("._-")[:181]
            or "attachment"
        )
        working_directory = handle.working_directory or handle.workspace_root
        return f"{working_directory}/.uploads/{owner}-{uuid4().hex}--{safe_name}"

    def workspace_snapshot(self, handle: RuntimeHandle, path: str) -> RuntimeWorkspaceSnapshot:
        del handle
        return RuntimeWorkspaceSnapshot(
            entries=(
                RuntimeWorkspaceEntry(path=f"{path.rstrip('/')}/README.md", kind="file", size=128),
                RuntimeWorkspaceEntry(path=f"{path.rstrip('/')}/src", kind="directory"),
            ),
            repositories=(),
        )

    def download_workspace_file(self, handle: RuntimeHandle, path: str) -> RuntimeWorkspaceFile:
        del handle
        return RuntimeWorkspaceFile(path.rsplit("/", 1)[-1], "text/plain", b"mock workspace file\n")

    def conversation_context(self, handle: RuntimeHandle) -> dict[str, int | str | None]:
        condenser = self._conversation_condensers.get(handle.conversation_id)
        return {
            "used_tokens": None,
            "window_tokens": None,
            "cumulative_tokens": None,
            "provider_id": None,
            "model_name": None,
            "reasoning_effort": None,
            "condenser_max_size": condenser.max_size if condenser is not None else None,
            "condenser_max_tokens": condenser.max_tokens if condenser is not None else None,
            "view_event_count": None,
        }

    def interrupt(self, handle: RuntimeHandle) -> None:
        del handle

    def input_readiness(self, handle: RuntimeHandle) -> RuntimeInputReadiness:
        ready = self.can_accept_input(handle)
        status = self._results.get(handle.job_id, RuntimeResult(status="IDLE")).status.lower()
        if ready and status != "paused":
            status = "idle"
        elif not ready and status not in {
            "starting",
            "running",
            "executing",
            "stopping",
            "waiting_for_confirmation",
        }:
            status = "running"
        return RuntimeInputReadiness(ready=ready, execution_status=status)

    def conversation_activity_snapshot(
        self, handle: RuntimeHandle
    ) -> dict[str, RuntimeConversationActivity]:
        del handle
        return {
            conversation_id: RuntimeConversationActivity(
                conversation_id=conversation_id,
                execution_status=result.status.casefold(),
                updated_at="1970-01-01T00:00:00+00:00",
            )
            for conversation_id, result in self._results.items()
        }

    def running_conversation_ids(self, handle: RuntimeHandle) -> set[str]:
        return self.conversation_ids_by_status(handle, "running")

    def conversation_ids_by_status(self, handle: RuntimeHandle, status: str) -> set[str]:
        del handle
        return {
            conversation_id
            for conversation_id, result in self._results.items()
            if result.status.casefold() == status.casefold()
        }

    def can_accept_input(self, handle: RuntimeHandle) -> bool:
        return self._results.get(handle.job_id, RuntimeResult(status="IDLE")).status != "RUNNING"

    def navigate(self, handle: RuntimeHandle, event_id: str | None) -> None:
        del handle, event_id

    def run(self, handle: RuntimeHandle) -> RuntimeResult:
        result = RuntimeResult(status="RUNNING", cursor=handle.cursor)
        self._results[handle.job_id] = result
        return result

    def get_pending_confirmation(self, handle: RuntimeHandle) -> RuntimePendingConfirmation | None:
        del handle
        return None

    def get_pending_question(self, handle: RuntimeHandle) -> RuntimePendingQuestion | None:
        del handle
        return None

    def respond_to_confirmation(
        self,
        handle: RuntimeHandle,
        expected_pending_digest: str,
        accept: bool,
        reason: str,
    ) -> RuntimeResult:
        del expected_pending_digest, accept, reason
        result = RuntimeResult(status="RUNNING", cursor=handle.cursor)
        self._results[handle.job_id] = result
        return result

    def condense(self, handle: RuntimeHandle) -> RuntimeResult:
        result = RuntimeResult(status="RUNNING", cursor=handle.cursor)
        self._results[handle.job_id] = result
        return result

    def start_goal(self, handle: RuntimeHandle, objective: str, max_iterations: int) -> None:
        del handle, objective, max_iterations

    def stop_goal(self, handle: RuntimeHandle) -> None:
        del handle

    def resume_goal(self, handle: RuntimeHandle) -> None:
        del handle

    def ask_agent(
        self, handle: RuntimeHandle, question: str, *, timeout_seconds: float
    ) -> RuntimeAskAgentResult:
        del handle, timeout_seconds
        # Gate and transition sidecars use the same native Conversation API as ordinary
        # Agents, but their contract requires a JSON decision.  Keep the mock
        # deterministic so local/demo runs exercise the real parser path.
        if "isolated workflow transition Agent" in question:
            context = json.loads(question.split("Gate context:\n", 1)[1])
            return RuntimeAskAgentResult(
                response=json.dumps(
                    {
                        "decision": "PASS",
                        "summary": "Mock transition selected frozen successors",
                        "reasons": [],
                        "evidence": [],
                        "details": {"selected_node_keys": context["allowed_node_keys"]},
                    }
                )
            )
        if "isolated workflow gate Agent" in question or "隔离运行的工作流门禁 Agent" in question:
            return RuntimeAskAgentResult(
                response=json.dumps(
                    {
                        "decision": "PASS",
                        "summary": "Mock 门禁审查通过",
                        "reasons": [],
                        "evidence": [],
                        "details": {},
                    }
                )
            )
        return RuntimeAskAgentResult(response=f"Mock diagnostic: {question}")

    def resolve_fork_boundary(self, handle: RuntimeHandle, event_id: str) -> str:
        del handle
        return event_id

    def fork_conversation(
        self,
        handle: RuntimeHandle,
        *,
        target_conversation_id: str,
        title: str,
        from_event_id: str | None,
        expected_source_leaf_event_id: str,
        reset_metrics: bool,
        child_authority: NativeForkChildAuthority | None = None,
    ) -> RuntimeForkResult:
        del title
        fork_handle = RuntimeHandle(
            job_id=handle.job_id,
            conversation_id=target_conversation_id,
            cursor=from_event_id or expected_source_leaf_event_id,
            runtime_resource_id=handle.runtime_resource_id,
            runtime_resource_name=handle.runtime_resource_name,
            workspace_root=handle.workspace_root,
        )
        self._results[fork_handle.job_id] = RuntimeResult(status="IDLE", cursor=fork_handle.cursor)
        inherited_condenser = self._conversation_condensers.get(handle.conversation_id)
        self._conversation_marketplaces[target_conversation_id] = self.conversation_marketplaces(
            handle
        )
        if inherited_condenser is not None:
            self._conversation_condensers[target_conversation_id] = inherited_condenser
        return RuntimeForkResult(
            handle=fork_handle,
            source_conversation_id=handle.conversation_id,
            source_event_id=from_event_id,
            leaf_event_id=fork_handle.cursor,
            reset_metrics=reset_metrics,
        )

    def append_message(self, handle: RuntimeHandle, content: str) -> RuntimeResult:
        events = self._events.setdefault(handle.job_id, [])
        cursor = str(len(events) + 2)
        events.append(RuntimeEvent(cursor, "MESSAGE", {"source": "user", "content": content}))
        return RuntimeResult(status="IDLE", cursor=cursor)

    def run_pending_message(self, handle: RuntimeHandle, event_id: str) -> RuntimeResult:
        if not any(event.cursor == event_id for event in self._events.get(handle.job_id, [])):
            raise DomainError("RUNTIME_MESSAGE_IDENTITY_UNAVAILABLE", "Message not found", 409)
        return self.run(handle)

    def send_message(
        self, handle: RuntimeHandle, content: str, image_urls: tuple[str, ...] = ()
    ) -> RuntimeResult:
        image_note = f" · {len(image_urls)} image(s)" if image_urls else ""
        is_gate_turn = (
            "workflow gate Agent" in content
            or "工作流门禁 Agent" in content
            or "previous gate result" in content
            or "JSON gate result" in content
        )
        answer = f"Mock response: {content}{image_note}"
        if is_gate_turn:
            answer = self.ask_agent(handle, content, timeout_seconds=1).response
            if answer.startswith("Mock diagnostic:"):
                answer = json.dumps(
                    {
                        "decision": "PASS",
                        "summary": "Mock 门禁审查通过",
                        "reasons": [],
                        "evidence": [],
                        "details": {},
                    }
                )
        events = self._events.setdefault(handle.job_id, [])
        user_cursor = str(len(events) + 2)
        assistant_cursor = str(len(events) + 3)
        events.extend(
            (
                RuntimeEvent(user_cursor, "MESSAGE", {"source": "user", "content": content}),
                RuntimeEvent(
                    assistant_cursor,
                    "MESSAGE",
                    {"source": "agent", "content": answer, "parent_id": user_cursor},
                ),
            )
        )
        result = RuntimeResult(
            status="COMPLETED",
            outputs={"result": ("TEXT", answer)},
            final_message=answer,
            completion_event_id=f"mock-finish-{assistant_cursor}",
            completion_event_kind="FINISH_ACTION",
            cursor=assistant_cursor,
        )
        self._results[handle.job_id] = result
        return result

    def resume(
        self, handle: RuntimeHandle, content: str, image_urls: tuple[str, ...] = ()
    ) -> RuntimeResult:
        return self.send_message(handle, content, image_urls)

    def cancel(self, handle: RuntimeHandle) -> None:
        self._results[handle.job_id] = RuntimeResult(status="CANCELLED")

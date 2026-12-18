from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import math
import re
import shlex
import tarfile
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast
from urllib.parse import unquote, urlparse
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, ValidationError
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake
from websockets.sync.client import connect as sync_connect

from flowweave.bootstrap.settings import Settings
from flowweave.runtime.auth import derive_runtime_session_key
from flowweave.runtime.base import (
    RuntimeAgentSpec,
    RuntimeAskAgentResult,
    RuntimeCondenser,
    RuntimeContract,
    RuntimeConversationActivity,
    RuntimeConversationIdentity,
    RuntimeConversationRuntime,
    RuntimeEvent,
    RuntimeEventBatch,
    RuntimeEventType,
    RuntimeForkResult,
    RuntimeHandle,
    RuntimeInputReadiness,
    RuntimeLLMTimeoutPolicy,
    RuntimeMCP,
    RuntimeMCPOAuthCallbackRequest,
    RuntimeMCPOAuthJobRequest,
    RuntimeMCPOAuthStartRequest,
    RuntimeMCPOAuthStatus,
    RuntimeMCPProbeRequest,
    RuntimeMCPProbeResult,
    RuntimeMessageSearchResult,
    RuntimePendingAction,
    RuntimePendingConfirmation,
    RuntimePendingQuestion,
    RuntimePluginValidationRequest,
    RuntimePluginValidationResult,
    RuntimeProvider,
    RuntimeResult,
    RuntimeTaskUsageSnapshot,
    RuntimeUsageSnapshot,
    RuntimeWakeup,
    RuntimeWorkspaceEntry,
    RuntimeWorkspaceFile,
    RuntimeWorkspaceSnapshot,
    StartAttemptRequest,
)
from flowweave.runtime.child_contract import (
    CHILD_HTTP_OPERATIONS,
    CHILD_POLICY_PROMPT_V6,
    CHILD_TOOL_NAMES,
    TASK_POLICY_PROMPT_V6,
    TASK_TOOL_NAMES,
    V3_SOURCE_COMMIT,
)
from flowweave.runtime.child_creation import (
    NativeChildConfiguration,
    NativeChildInvocation,
    NativeChildLaunchRequest,
    NativeChildPreparation,
    NativeForkChildAuthority,
    child_contract_error,
)
from flowweave.runtime.child_governance import (
    NativeChildPreparationOverrides,
    NativeChildResolution,
    NativeGovernedChildPreparation,
    NativeParentConfiguration,
)
from flowweave.runtime.child_governance_contract import (
    GOVERNED_CONVERSATION_FORK_CAPABILITY,
    GOVERNED_FORK_COMPATIBLE_SOURCES,
    V4_CHILD_HTTP_OPERATIONS,
    V4_SOURCE_COMMIT,
    V5_COMPATIBLE_SOURCE_ARCHIVES,
)
from flowweave.runtime.child_interaction import (
    NativeChildInstructionSource,
    NativeCommandInvocation,
    NativeCommandRequest,
    NativeCommandResult,
    NativeListPage,
    NativeQueryInvocation,
    NativeQueryRequest,
    NativeQueryResult,
    NativeReadPage,
    NativeWaitResult,
)
from flowweave.runtime.contract import OPTIONAL_HTTP_OPERATIONS
from flowweave.runtime.git_identity import GIT_IDENTITY_SCRIPT
from flowweave.runtime.model_catalog import declared_context_window
from flowweave.runtime.read_budget import formal_read_budget, hydration_time_left
from flowweave.runtime.workspace_git import WORKSPACE_GIT_SCRIPT
from flowweave.shared.errors import DomainError
from flowweave.shared.infrastructure.docker_controller import (
    DockerControllerClient,
    DockerControllerError,
    controller_is_remote,
    validate_owned_runtime_plugin,
)
from flowweave.shared.infrastructure.http_transport import (
    HttpTransportPool,
    registered_http_transport,
)
from flowweave.shared.observability import current_metrics
from flowweave.shared.secret_redaction import redact_secret_text, redact_secret_value

logger = logging.getLogger(__name__)
_INTERACTIVE_READ_TIMEOUT_SECONDS = 8.0
# Browser uploads are capped at 25 MiB.  OpenHands streams the multipart body to
# disk, but transferring the largest valid attachment through a remote Runtime can
# legitimately exceed the shared 30-second interactive HTTP budget.
_ATTACHMENT_UPLOAD_TIMEOUT_SECONDS = 120.0
_EVENT_HISTORY_PAGE_SIZE = 100
# An interactive reconciliation may cross pages after a native fork or
# navigate, but it must never turn a normal state read into a scan of an
# unbounded EventLog. Eight native pages retain 800 formal events, including
# the existing legacy-fork recovery window, while keeping one FlowWeave request
# within its shared interactive read deadline. Older history remains available
# through the explicit page endpoint and durable session replay.
_EVENT_HISTORY_MAX_PAGES = 8
# Activity polling is bounded even if a malformed native cursor keeps advancing.
_CONVERSATION_ACTIVITY_MAX_PAGES = 8
_CONVERSATION_STATE_PATH = re.compile(r"^/api/conversations/[^/]+$")
_CONVERSATION_EVENTS_SEARCH_PATH = re.compile(r"^/api/conversations/[^/]+/events/search$")
_CONVERSATION_EVENT_BY_ID_PATH = re.compile(r"^/api/conversations/[^/]+/events/[^/]+$")
_DIAGNOSTIC_EVENT_CACHE_LIMIT = 2_048
_SAFE_DIAGNOSTIC_TOKEN = re.compile(r"^[A-Za-z0-9_.:-]{1,200}$")
_SAFE_DIAGNOSTIC_MODEL = re.compile(r"^[A-Za-z0-9_.:/-]{1,200}$")
_LLM_TOOL_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9_.-]+$")
_LLM_TOOL_NAME_ERROR = re.compile(r"Invalid ['\"]tools\[(?P<index>\d+)\]\.name['\"]", re.IGNORECASE)
_SAFE_ERROR_CODE = re.compile(r"^(?:[A-Z][A-Za-z0-9]*(?:Error|Exception)|[A-Z][A-Z0-9_]{2,80})$")
_EMPTY_RESPONSE_CORRECTIVE_NUDGE = (
    "Your last response did not include a function call or a message. "
    "Please use a tool to proceed with the task."
)


def _codex_model_canonical_name(model: str) -> str:
    """Return a prompt-recognized canonical identity for a catalog Codex model.

    ``model`` remains the exact model selected and frozen for the Conversation.
    This field is only the OpenHands SDK's capability/prompt lookup identity.
    The fixed SDK recognizes the GPT-5 Codex prompt variant through
    ``gpt-5.5-codex`` but does not yet list the newer subscription catalog
    names (for example ``gpt-5.6-sol``).  Keep unknown models on the existing
    conservative alias so an unverified catalog entry cannot acquire a prompt
    or capability profile by name alone.
    """

    normalized = model.strip().lower()
    if normalized.startswith("openai/"):
        normalized = normalized.removeprefix("openai/")
    if declared_context_window(normalized) is not None:
        return "openai/gpt-5.5-codex"
    return "openai/codex-auto-review"


def _operation_for_path(path: str) -> str:
    if _CONVERSATION_STATE_PATH.fullmatch(path):
        return "openhands.conversation_state"
    if _CONVERSATION_EVENTS_SEARCH_PATH.fullmatch(path):
        return "openhands.conversation_events_search"
    if _CONVERSATION_EVENT_BY_ID_PATH.fullmatch(path):
        return "openhands.conversation_event_by_id"
    return "openhands.other"


@dataclass
class _TransientStreamSlot:
    """One browser-only projection of an upstream StreamContext item."""

    attempt: int
    last_order: int = -1


class _TransientStreamProjection:
    """Validate and retire StreamContext progress without retaining it.

    The legacy OpenHands events socket intentionally has no StreamContext frames,
    so its old ``StreamingDeltaEvent`` shape remains a best-effort compatibility
    path.  This projection accepts the formal session-frame shape when an
    authorized Relay can provide it, but owns no replay state and is discarded
    with this one Relay connection.
    """

    def __init__(self) -> None:
        self._slots: dict[str, _TransientStreamSlot] = {}

    @staticmethod
    def _identity(value: object) -> str | None:
        if (
            isinstance(value, str)
            and value
            and len(value) <= 200
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}", value)
        ):
            return value
        return None

    @staticmethod
    def _nonnegative_int(value: object, *, minimum: int = 0) -> int | None:
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            return None
        return value

    def project(
        self,
        event: dict[str, object],
        visible: Callable[[dict[str, object]], tuple[dict[str, Any], ...]],
    ) -> tuple[dict[str, Any], ...]:
        """Return a redacted browser projection for one upstream frame."""

        frame_type = event.get("type")
        if frame_type == "item_started":
            item_id = self._identity(event.get("item_id"))
            attempt = self._nonnegative_int(event.get("attempt"), minimum=1)
            if item_id is None or attempt is None:
                return ()
            current = self._slots.get(item_id)
            if current is not None and attempt < current.attempt:
                return ()
            if current is not None and attempt == current.attempt:
                return ()
            self._slots[item_id] = _TransientStreamSlot(attempt=attempt)
            # A retry supersedes the prior text for this formal item, rather
            # than appending a second answer.  The browser never sees IDs from
            # unrelated slots and uses this only to clear its ephemeral draft.
            return ({"type": "stream_reset", "item_id": item_id},) if current else ()

        if frame_type == "delta":
            item_id = self._identity(event.get("item_id"))
            attempt = self._nonnegative_int(event.get("attempt"), minimum=1)
            order = self._nonnegative_int(event.get("order"))
            content = event.get("content")
            if (
                item_id is None
                or attempt is None
                or order is None
                or not isinstance(content, str)
                or event.get("kind") != "text"
            ):
                return ()
            slot = self._slots.get(item_id)
            if slot is None or slot.attempt != attempt or order <= slot.last_order:
                return ()
            slot.last_order = order
            safe_content = redact_secret_text(content)
            return (
                ({"type": "delta", "content": safe_content, "item_id": item_id},)
                if safe_content
                else ()
            )

        if frame_type == "item_aborted":
            item_id = self._identity(event.get("item_id"))
            attempt = self._nonnegative_int(event.get("attempt"), minimum=1)
            slot = self._slots.get(item_id) if item_id is not None else None
            if slot is None or attempt != slot.attempt:
                return ()
            del self._slots[item_id]
            return ({"type": "stream_closed", "item_id": item_id},)

        if frame_type == "retry":
            attempt = self._nonnegative_int(event.get("attempt"), minimum=1)
            maximum = self._nonnegative_int(event.get("max_attempts"), minimum=1)
            failure_kind = event.get("failure_kind")
            final = event.get("final")
            model_role = event.get("model_role")
            allowed_kinds = {
                "timeout",
                "connection",
                "service_unavailable",
                "empty_response",
                "rate_limit",
                "auth",
                "quota",
                "config",
                "context_limit",
                "content_policy",
                "internal",
                "unknown",
            }
            if (
                attempt is None
                or maximum is None
                or attempt > maximum
                or maximum > 3
                or failure_kind not in allowed_kinds
                or not isinstance(final, bool)
                or model_role not in {"primary", "fallback"}
            ):
                return ()
            return (
                {
                    "type": "model_retry",
                    "attempt": attempt,
                    "max_attempts": maximum,
                    "failure_kind": failure_kind,
                    "final": final,
                    "model_role": model_role,
                },
            )

        if frame_type == "sync":
            # ``through_seq`` is a connection mark, not an acknowledgement:
            # a live-only client did not receive that earlier history.
            return ()

        if frame_type == "durable":
            seq = self._nonnegative_int(event.get("seq"))
            nested = event.get("event")
            if seq is None or not isinstance(nested, dict):
                return ()
            frames = self._project_durable(cast(dict[str, object], nested), visible)
            # A cursor is browser-connection state only.  Send it even when
            # the event has no product projection so the next authorized
            # reconnect can request the precise native durable suffix.
            return ({"type": "durable_cursor", "seq": seq}, *frames)

        if frame_type == "transient":
            nested = event.get("event")
            if not isinstance(nested, dict):
                return ()
            return self._project_durable(cast(dict[str, object], nested), visible)

        return self._project_durable(event, visible)

    def _project_durable(
        self,
        event: dict[str, object],
        visible: Callable[[dict[str, object]], tuple[dict[str, Any], ...]],
    ) -> tuple[dict[str, Any], ...]:
        frames = visible(event)
        item_id = self._identity(event.get("id"))
        if item_id is None or item_id not in self._slots:
            return frames
        del self._slots[item_id]
        return (*frames, {"type": "stream_closed", "item_id": item_id})

    def close_all(self) -> tuple[dict[str, Any], ...]:
        """Close only local slots after a clean Relay exhaustion."""

        item_ids = tuple(self._slots)
        self._slots.clear()
        return tuple({"type": "stream_closed", "item_id": item_id} for item_id in item_ids)


class OpenHandsRuntime:
    """OpenHands Agent Server adapter backed by the node's configured model provider."""

    def __init__(
        self, settings: Settings, *, http_transport: HttpTransportPool | None = None
    ) -> None:
        self.settings = settings
        self.root_session_api_key = settings.openhands_session_api_key
        self.manager_scope = settings.sandbox_manager_scope
        self.workspace_root = settings.workspace_root.resolve()
        self.openhands_workspace_root = settings.openhands_workspace_root
        self._contracts: dict[str, list[dict[str, str]]] = {}
        # Production construction always injects the Container-owned pool. A
        # runtime created outside that lifecycle (for example a one-shot tool
        # or a unit test) gets a lazy private pool instead of registering an
        # immortal process-global client. This also keeps the legacy httpx
        # transport seam available to those callers.
        self._http_transport = http_transport or registered_http_transport(settings)
        self._owns_http_transport = self._http_transport is None
        # Formal terminal events are durable, so browser refreshes and event
        # polling would otherwise emit the same diagnostic indefinitely. Keep
        # a bounded, process-local dedupe cache keyed only by opaque hashes.
        self._terminal_diagnostic_events: OrderedDict[str, None] = OrderedDict()
        self._terminal_diagnostic_lock = threading.Lock()
        # Capability discovery is scoped to the generation-specific Agent
        # Server URL. It contains no Conversation or Secret data and naturally
        # expires when the Runtime Provider routes to a replacement generation.
        self._conversation_runtime_route_support: dict[str, bool] = {}
        # Formal read calls are synchronous at this adapter boundary. These
        # semaphores provide a process-local bulkhead keyed by the generation
        # URL, so a Runtime with many bound Conversations cannot exhaust the
        # shared HTTP client or API read worker capacity. Reentrancy matters:
        # readiness may call the formal Runtime availability route.
        self._formal_read_slots: dict[str, threading.BoundedSemaphore] = {}
        self._formal_read_slots_lock = threading.Lock()
        self._formal_read_depth = threading.local()
        self._formal_read_active: dict[str, int] = {}
        # Context, pending-confirmation and workspace activity are display
        # projections. Keep one low-priority read per Runtime generation so a
        # browser refresh storm cannot create unbounded native HTTP work or
        # take slots needed by hydration and formal event recovery.
        self._auxiliary_read_slots: dict[str, threading.BoundedSemaphore] = {}
        self._auxiliary_read_slots_lock = threading.Lock()
        self._auxiliary_read_depth = threading.local()
        # Historical full-text scans are explicitly lower priority than formal
        # browser reads. They use a separate one-at-a-time bulkhead and a
        # short page timeout, rather than occupying the hydration bulkhead.
        self._background_search_slots: dict[str, threading.BoundedSemaphore] = {}
        self._background_search_slots_lock = threading.Lock()

    def _transport(self) -> HttpTransportPool:
        if self._http_transport is None:
            self._http_transport = HttpTransportPool.build()
        return self._http_transport

    async def aclose(self) -> None:
        """Close only a private fallback transport created outside Container."""

        if self._owns_http_transport and self._http_transport is not None:
            await self._http_transport.aclose()
            self._http_transport = None

    @staticmethod
    def _diagnostic_fingerprint(value: object) -> str | None:
        """Return a stable opaque correlation value safe for service logs."""

        if not isinstance(value, str) or not value:
            return None
        return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:16]

    @staticmethod
    def _safe_diagnostic_token(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = value.strip()
        return normalized if _SAFE_DIAGNOSTIC_TOKEN.fullmatch(normalized) else None

    @staticmethod
    def _safe_error_code(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = value.strip()
        return normalized if _SAFE_ERROR_CODE.fullmatch(normalized) else None

    @staticmethod
    def _safe_diagnostic_model(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = value.strip()
        return normalized if _SAFE_DIAGNOSTIC_MODEL.fullmatch(normalized) else None

    @classmethod
    def _terminal_error_signature(cls, item: dict[str, Any]) -> str:
        """Classify known safe error shapes without logging upstream text."""

        detail = cls._event_text(item)
        if "ResponseIncompleteEvent" in detail:
            return "responses_incomplete_event"
        if "Responses stream finished without a completed response" in detail:
            return "responses_missing_completed_event"
        if "Unexpected completed event" in detail:
            return "responses_unexpected_terminal_event"
        match = _LLM_TOOL_NAME_ERROR.search(detail[:8_192])
        if match is not None:
            return f"llm_tool_name_rejected_{int(match.group('index'))}"
        return "unclassified"

    @classmethod
    def _incomplete_response_reason(cls, item: dict[str, Any]) -> str:
        """Return only a bounded, allow-listed Responses termination reason."""

        if cls._terminal_error_signature(item) != "responses_incomplete_event":
            return "not_applicable"
        detail = cls._event_text(item).lower()
        for reason in ("max_output_tokens", "content_filter", "refusal"):
            if reason in detail:
                return reason
        if any(marker in detail for marker in ("gateway", "connection terminated", "timeout")):
            return "gateway_termination"
        # OpenHands currently drops the structured
        # ResponseIncompleteEvent.incomplete_details field.
        return "not_exposed"

    @classmethod
    def _llm_diagnostic_snapshot(cls, llm: object) -> dict[str, object]:
        """Project only opaque or allow-listed LLM identity fields."""

        config = cast(dict[str, object], llm) if isinstance(llm, dict) else {}
        usage_id = config.get("usage_id")
        provider_id = cls._flowweave_provider_id(usage_id) or usage_id
        extra_body = config.get("litellm_extra_body")
        extra_body_map = cast(dict[str, object], extra_body) if isinstance(extra_body, dict) else {}
        reasoning = extra_body_map.get("reasoning")
        reasoning_map = cast(dict[str, object], reasoning) if isinstance(reasoning, dict) else {}
        reasoning_effort = config.get("reasoning_effort") or reasoning_map.get("effort")
        return {
            "provider": cls._diagnostic_fingerprint(provider_id),
            "model": cls._safe_diagnostic_model(config.get("model")),
            "model_fingerprint": cls._diagnostic_fingerprint(config.get("model")),
            "base_url": cls._diagnostic_fingerprint(config.get("base_url")),
            "api_mode": cls._safe_diagnostic_token(config.get("api_mode")) or "chat",
            "reasoning": cls._safe_diagnostic_token(reasoning_effort),
        }

    @staticmethod
    def _flowweave_provider_id(usage_id: object) -> str | None:
        if not isinstance(usage_id, str) or not usage_id.startswith("flowweave:"):
            return None
        provider_id = usage_id.removeprefix("flowweave:").split(":binding:", 1)[0]
        return provider_id or None

    @classmethod
    def _llm_diagnostic_matches(cls, expected: object, actual: object) -> dict[str, bool]:
        expected_snapshot = cls._llm_diagnostic_snapshot(expected)
        actual_snapshot = cls._llm_diagnostic_snapshot(actual)
        return {
            "provider": expected_snapshot["provider"] == actual_snapshot["provider"],
            "model": (
                expected_snapshot["model_fingerprint"] == actual_snapshot["model_fingerprint"]
            ),
            "base_url": (expected_snapshot["base_url"] == actual_snapshot["base_url"]),
            "api_mode": (expected_snapshot["api_mode"] == actual_snapshot["api_mode"]),
            "reasoning": (expected_snapshot["reasoning"] == actual_snapshot["reasoning"]),
        }

    def _log_llm_binding_diagnostic(
        self,
        handle: RuntimeHandle,
        *,
        operation: str,
        expected: object,
        actual: object,
        matches: bool,
        source_conversation_id: str | None = None,
    ) -> None:
        expected_snapshot = self._llm_diagnostic_snapshot(expected)
        actual_snapshot = self._llm_diagnostic_snapshot(actual)
        field_matches = self._llm_diagnostic_matches(expected, actual)
        logger.warning(
            "native_llm_binding_diagnostic operation=%s conversation=%s source_conversation=%s "
            "runtime=%s matches=%s expected_provider=%s expected_model=%s "
            "expected_model_fingerprint=%s expected_base_url=%s expected_api_mode=%s "
            "expected_reasoning=%s actual_provider=%s actual_model=%s "
            "actual_model_fingerprint=%s actual_base_url=%s actual_api_mode=%s "
            "actual_reasoning=%s provider_matches=%s model_matches=%s "
            "base_url_matches=%s api_mode_matches=%s reasoning_matches=%s",
            operation,
            self._diagnostic_fingerprint(handle.conversation_id),
            self._diagnostic_fingerprint(source_conversation_id),
            self._diagnostic_fingerprint(
                handle.runtime_resource_name or handle.runtime_resource_id
            ),
            matches,
            expected_snapshot["provider"],
            expected_snapshot["model"],
            expected_snapshot["model_fingerprint"],
            expected_snapshot["base_url"],
            expected_snapshot["api_mode"],
            expected_snapshot["reasoning"],
            actual_snapshot["provider"],
            actual_snapshot["model"],
            actual_snapshot["model_fingerprint"],
            actual_snapshot["base_url"],
            actual_snapshot["api_mode"],
            actual_snapshot["reasoning"],
            field_matches["provider"],
            field_matches["model"],
            field_matches["base_url"],
            field_matches["api_mode"],
            field_matches["reasoning"],
        )

    def _log_native_terminal_diagnostics(
        self,
        handle: RuntimeHandle,
        items: list[dict[str, Any]],
        state: dict[str, Any] | None,
        *,
        source: str,
    ) -> None:
        """Emit one redacted correlation record for each native terminal error.

        This is adapter-level observability rather than a second Conversation
        store: all facts are read from formal OpenHands event/state APIs. It
        never logs event text, prompts, model output, credentials, endpoint
        URLs, or raw response identifiers.
        """

        for item in items:
            if str(item.get("kind") or "") not in {
                "ConversationErrorEvent",
                "AgentErrorEvent",
            }:
                continue
            event_id = self._event_identity(item)[0]
            # Keep opaque values even in the in-process cache so correlation
            # identifiers never outlive a request in raw form.
            dedupe_key = (
                f"{self._diagnostic_fingerprint(handle.conversation_id)}:"
                f"{self._diagnostic_fingerprint(event_id)}"
            )
            with self._terminal_diagnostic_lock:
                if dedupe_key in self._terminal_diagnostic_events:
                    continue
                self._terminal_diagnostic_events[dedupe_key] = None
                self._terminal_diagnostic_events.move_to_end(dedupe_key)
                if len(self._terminal_diagnostic_events) > _DIAGNOSTIC_EVENT_CACHE_LIMIT:
                    self._terminal_diagnostic_events.popitem(last=False)

            classification = item.get("classification")
            classification_map = (
                cast(dict[str, object], classification) if isinstance(classification, dict) else {}
            )
            agent = (state or {}).get("agent")
            agent_map = cast(dict[str, object], agent) if isinstance(agent, dict) else {}
            active_llm = self._llm_diagnostic_snapshot(agent_map.get("llm"))
            try:
                context = self._conversation_context_from_state(state or {})
            except Exception:  # pragma: no cover - observability must not affect reads
                context = {}
            error_code = self._safe_diagnostic_token(item.get("code"))
            logger.warning(
                "native_terminal_error_diagnostic source=%s conversation=%s event=%s parent=%s "
                "runtime=%s error_code=%s error_code_fingerprint=%s signature=%s "
                "incomplete_reason=%s "
                "response=%s classification_kind=%s classification_retryable=%s "
                "classification_action=%s execution_status=%s state_leaf=%s "
                "active_provider=%s active_model=%s active_model_fingerprint=%s "
                "active_base_url=%s "
                "active_api_mode=%s active_reasoning=%s context_used=%s "
                "context_window=%s context_cumulative=%s",
                source,
                self._diagnostic_fingerprint(handle.conversation_id),
                self._diagnostic_fingerprint(event_id),
                self._diagnostic_fingerprint(item.get("parent_id")),
                self._diagnostic_fingerprint(
                    handle.runtime_resource_name or handle.runtime_resource_id
                ),
                error_code,
                None if error_code else self._diagnostic_fingerprint(str(item.get("code") or "")),
                self._terminal_error_signature(item),
                self._incomplete_response_reason(item),
                self._diagnostic_fingerprint(item.get("llm_response_id")),
                self._safe_diagnostic_token(classification_map.get("kind")),
                classification_map.get("retryable")
                if isinstance(classification_map.get("retryable"), bool)
                else None,
                self._safe_diagnostic_token(classification_map.get("user_action")),
                self._safe_diagnostic_token((state or {}).get("execution_status")),
                self._diagnostic_fingerprint((state or {}).get("leaf_event_id")),
                active_llm["provider"],
                active_llm["model"],
                active_llm["model_fingerprint"],
                active_llm["base_url"],
                active_llm["api_mode"],
                active_llm["reasoning"],
                context.get("used_tokens"),
                context.get("window_tokens"),
                context.get("cumulative_tokens"),
            )

    def log_delivery_diagnostic(
        self,
        handle: RuntimeHandle,
        *,
        operation: str,
        readiness: RuntimeInputReadiness | None = None,
        model_rebind: bool = False,
        fork_recovery: bool = False,
        compaction: bool = False,
    ) -> None:
        """Log safe native state at a user-event delivery boundary.

        Diagnostics are best effort: a state/event read failure must never
        reject or duplicate the user event.
        """

        safe_operation = self._safe_diagnostic_token(operation) or "unknown"
        try:
            state = self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS)
            native_readiness = readiness or self._input_readiness_from_state(state)
            leaf_event_id = self._formal_identity(
                state.get("leaf_event_id"), field="leaf_event_id", required=False
            )
            items, history_cursor = self._active_event_window(
                handle.conversation_id,
                leaf_event_id,
                None,
                base_url=self._base_url_for_handle(handle),
                session_api_key=self._session_key_for_handle(handle),
            )
            context = self._conversation_context_from_state(state)
            agent = state.get("agent")
            agent_map = cast(dict[str, object], agent) if isinstance(agent, dict) else {}
            active_llm = self._llm_diagnostic_snapshot(agent_map.get("llm"))
            leaf_kind = self._safe_diagnostic_token(items[-1].get("kind")) if items else None
            logger.warning(
                "native_delivery_diagnostic operation=%s conversation=%s runtime=%s "
                "ready=%s execution_status=%s state_leaf=%s window_events=%s "
                "window_truncated=%s leaf_kind=%s user_events=%s assistant_events=%s "
                "error_events=%s model_rebind=%s fork_recovery=%s compaction=%s "
                "active_provider=%s active_model=%s active_model_fingerprint=%s "
                "active_base_url=%s active_api_mode=%s active_reasoning=%s "
                "context_used=%s context_window=%s context_cumulative=%s "
                "condenser_max_size=%s condenser_max_tokens=%s",
                safe_operation,
                self._diagnostic_fingerprint(handle.conversation_id),
                self._diagnostic_fingerprint(
                    handle.runtime_resource_name or handle.runtime_resource_id
                ),
                native_readiness.ready,
                self._safe_diagnostic_token(native_readiness.execution_status),
                self._diagnostic_fingerprint(leaf_event_id),
                len(items),
                history_cursor is not None,
                leaf_kind,
                sum(
                    1
                    for item in items
                    if str(item.get("kind") or "") == "MessageEvent"
                    and str(item.get("source") or "").lower() in {"user", "human"}
                ),
                sum(
                    1
                    for item in items
                    if str(item.get("kind") or "") == "MessageEvent"
                    and str(item.get("source") or "").lower() in {"agent", "assistant"}
                ),
                sum(
                    1
                    for item in items
                    if str(item.get("kind") or "") in {"ConversationErrorEvent", "AgentErrorEvent"}
                ),
                model_rebind,
                fork_recovery,
                compaction,
                active_llm["provider"],
                active_llm["model"],
                active_llm["model_fingerprint"],
                active_llm["base_url"],
                active_llm["api_mode"],
                active_llm["reasoning"],
                context.get("used_tokens"),
                context.get("window_tokens"),
                context.get("cumulative_tokens"),
                context.get("condenser_max_size"),
                context.get("condenser_max_tokens"),
            )
        except Exception as exc:  # pragma: no cover - defensive observability boundary
            logger.warning(
                "native_delivery_diagnostic_failed operation=%s conversation=%s runtime=%s "
                "failure_type=%s",
                safe_operation,
                self._diagnostic_fingerprint(handle.conversation_id),
                self._diagnostic_fingerprint(
                    handle.runtime_resource_name or handle.runtime_resource_id
                ),
                self._safe_diagnostic_token(type(exc).__name__) or "unknown",
            )

    @staticmethod
    def _environment_route(job_id: str) -> tuple[str, bool] | None:
        for prefix, disposable in (
            ("env-exec:", True),
            ("env-chat:", False),
            ("agent-workspace:", False),
        ):
            if job_id.startswith(prefix):
                container_name = job_id.removeprefix(prefix)
                if container_name:
                    return container_name, disposable
        return None

    def _base_url_for_handle(self, handle: RuntimeHandle) -> str:
        if handle.job_id.startswith("agent-workspace:"):
            # The Agent Workspace is an independent, durable Runtime.  Its
            # job ID identifies the logical Workspace, never the currently
            # active container.  Always route through the generation-scoped
            # managed resource returned by the locator.
            if not handle.runtime_resource_name:
                raise DomainError(
                    "RUNTIME_ROUTE_REQUIRED",
                    "The Agent Workspace Conversation has no active Runtime resource",
                    409,
                    {"conversation_id": handle.conversation_id},
                )
            return f"http://{handle.runtime_resource_name}:8000"
        route = self._environment_route(handle.job_id)
        if route is None:
            raise DomainError(
                "RUNTIME_ROUTE_REQUIRED",
                "The Conversation is not routed through a FlowRun Runtime generation",
                409,
                {"conversation_id": handle.conversation_id},
            )
        return f"http://{route[0]}:8000"

    def _session_key_for_resource(self, resource_name: str) -> str:
        if not resource_name:
            raise DomainError(
                "RUNTIME_ROUTE_REQUIRED",
                "The request is not routed through a managed Runtime resource",
                409,
            )
        return derive_runtime_session_key(
            self.root_session_api_key, self.manager_scope, resource_name
        )

    def _session_key_for_handle(self, handle: RuntimeHandle) -> str:
        if handle.job_id.startswith("agent-workspace:"):
            return self._session_key_for_resource(handle.runtime_resource_name)
        route = self._environment_route(handle.job_id)
        if route is None:
            raise DomainError(
                "RUNTIME_ROUTE_REQUIRED",
                "The Conversation is not routed through a FlowRun Runtime generation",
                409,
                {"conversation_id": handle.conversation_id},
            )
        return self._session_key_for_resource(route[0])

    def _request(
        self,
        method: str,
        path: str,
        *,
        missing_ok: bool = False,
        background: bool = False,
        control: bool = False,
        native_child: bool = False,
        wrap_event_list: bool = False,
        base_url: str,
        session_api_key: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        started_at = time.monotonic()
        outcome = "error"
        try:
            remaining = hydration_time_left()
            if remaining is not None:
                kwargs["timeout"] = min(float(kwargs.get("timeout", 30.0)), remaining)
            client = (
                self._transport().background
                if background
                else self._transport().control
                if control
                else self._transport().regular
            )
            response = client.request(
                method,
                f"{base_url.rstrip('/')}{path}",
                headers={"X-Session-API-Key": session_api_key},
                **kwargs,
            )
            hydration_time_left()
            if missing_ok and response.status_code == 404:
                return {"_flowweave_missing": True}
            response.raise_for_status()
            if response.status_code == 204:
                outcome = "ok"
                return {}
            # OpenHands event history can contain persisted terminal or tool
            # output with literal control characters. Accept that JSON lexical
            # compatibility; event pages still undergo identity validation.
            value = cast(object, json.loads(response.content, strict=False))
            if wrap_event_list and isinstance(value, list):
                outcome = "ok"
                return {"items": value}
            if not isinstance(value, dict):
                raise ValueError("OpenHands response must be an object")
            outcome = "ok"
            return cast(dict[str, Any], value)
        except httpx.HTTPStatusError as exc:
            if native_child:
                status = exc.response.status_code
                raise DomainError(
                    "RUNTIME_CHILD_REQUEST_REJECTED",
                    "OpenHands 子会话请求被拒绝",
                    status if 400 <= status < 500 else 502,
                    {"status_code": status, "outcome_unknown": status >= 500},
                ) from None
            # OpenHands initializes configured MCP servers before accepting the
            # first user event.  Preserve only this explicit, stable failure
            # class so callers can distinguish a known MCP outage from an
            # ambiguous response loss; never surface the upstream traceback.
            if path == "/api/conversations" and exc.response.status_code >= 500:
                body = exc.response.text
                if "MCPTimeoutError" in body:
                    raise DomainError(
                        "MCP_INITIALIZATION_UNAVAILABLE",
                        "A configured MCP server timed out during initialization",
                        503,
                        {"error_kind": "timeout"},
                    ) from exc
                if "MCPConnectionError" in body or "MCPConnectionFailed" in body:
                    raise DomainError(
                        "MCP_INITIALIZATION_UNAVAILABLE",
                        "A configured MCP server could not connect during initialization",
                        503,
                        {"error_kind": "connection"},
                    ) from exc
            if path == "/api/conversations" and exc.response.status_code == 400:
                # Azure/OpenAI rejects an invalid function name before the
                # first model turn. Keep only the tool index and a name that
                # matches the provider's accepted character set; never retain
                # or log the upstream response body, which can contain URLs or
                # other request details.
                match = _LLM_TOOL_NAME_ERROR.search(exc.response.text[:8_192])
                if match is not None:
                    tool_index = int(match.group("index"))
                    raw_request_body = kwargs.get("json")
                    request_body = (
                        cast(dict[str, Any], raw_request_body)
                        if isinstance(raw_request_body, dict)
                        else {}
                    )
                    raw_agent = request_body.get("agent")
                    agent = cast(dict[str, Any], raw_agent) if isinstance(raw_agent, dict) else {}
                    raw_llm = agent.get("llm")
                    llm = cast(dict[str, Any], raw_llm) if isinstance(raw_llm, dict) else {}
                    model_name = llm.get("model")
                    logger.warning(
                        "llm_tool_name_rejected runtime=%s tool_index=%d model=%s",
                        self._diagnostic_fingerprint(urlparse(base_url).hostname),
                        tool_index,
                        self._safe_diagnostic_model(model_name),
                    )
                    raise DomainError(
                        "LLM_TOOL_NAME_INCOMPATIBLE",
                        "当前会话中的工具名称不符合模型网关要求；请检查已启用的 MCP 工具目录。",
                        422,
                        {
                            "tool_index": tool_index,
                        },
                    ) from exc
            if path.endswith("/load_plugin") and exc.response.status_code in {400, 404}:
                # The native loader also uses 404 for missing marketplaces and
                # plugins. Confirm the Conversation before classifying that 404.
                if exc.response.status_code == 404:
                    self._request(
                        "GET",
                        path.removesuffix("/load_plugin"),
                        base_url=base_url,
                        session_api_key=session_api_key,
                    )
                raise DomainError(
                    "RUNTIME_PLUGIN_LOAD_REJECTED",
                    "会话能力加载失败，请检查能力市场注册及所选版本后重试。",
                    409,
                    {"status_code": exc.response.status_code},
                ) from exc
            # OpenHands 1.44 returns 400, rather than 404, when its DELETE
            # conversation endpoint cannot find the native Conversation.  Its
            # service returns False only for an absent record, so this is the
            # same idempotent outcome as the 404 used by the other
            # conversation endpoints.
            if path.startswith("/api/conversations/") and (
                exc.response.status_code == 404
                or (method == "DELETE" and exc.response.status_code == 400)
            ):
                raise DomainError(
                    "RUNTIME_CONVERSATION_MISSING",
                    "The original OpenHands Conversation is unavailable and cannot be replaced",
                    409,
                    {"status_code": exc.response.status_code, "path": path},
                ) from exc
            raise DomainError(
                "OPENHANDS_REQUEST_FAILED",
                "OpenHands Agent Server rejected the request",
                502,
                {
                    "status_code": exc.response.status_code,
                    "outcome_unknown": False,
                },
            ) from exc
        except httpx.TimeoutException as exc:
            outcome = "timeout"
            formal_read_depths = cast(
                dict[str, int] | None,
                getattr(self._formal_read_depth, "depths", None),
            )
            if formal_read_depths:
                raise DomainError(
                    "RUNTIME_BUSINESS_READ_TIMEOUT",
                    "OpenHands formal Runtime read exceeded its deadline",
                    504,
                    {"outcome_unknown": True, "transport_failure": "timeout"},
                ) from (None if native_child else exc)
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "OpenHands Agent Server request exceeded its deadline",
                503,
                {"outcome_unknown": True, "transport_failure": "timeout"},
            ) from (None if native_child else exc)
        except httpx.HTTPError as exc:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "OpenHands Agent Server connection was interrupted before a response",
                503,
                {"outcome_unknown": True, "transport_failure": "connection"},
            ) from (None if native_child else exc)
        except ValueError as exc:
            raise DomainError(
                "OPENHANDS_RESPONSE_INVALID",
                "OpenHands Agent Server returned an invalid response",
                502,
                {"outcome_unknown": native_child and method != "GET"},
            ) from (None if native_child else exc)
        finally:
            duration = time.monotonic() - started_at
            if metrics := current_metrics():
                metrics.observe_operation(_operation_for_path(path), duration, outcome=outcome)
            if duration >= 1.0:
                logger.warning(
                    "slow OpenHands request method=%s path=%s runtime=%s duration_ms=%d outcome=%s",
                    method,
                    path,
                    urlparse(base_url).hostname or "unknown",
                    int(duration * 1000),
                    outcome,
                )

    @staticmethod
    def _incompatible(reason: str, **details: object) -> DomainError:
        return DomainError(
            "RUNTIME_CONTRACT_INCOMPATIBLE",
            "OpenHands Agent Server does not satisfy the frozen Runtime contract",
            409,
            {"reason": reason, **details},
        )

    @classmethod
    def _validate_runtime_contract(
        cls,
        contract: RuntimeContract,
        *,
        ready: dict[str, Any],
        server_info: dict[str, Any],
        openapi: dict[str, Any],
    ) -> None:
        if ready.get("status") != "ready":
            raise cls._incompatible("server_not_ready")

        raw_capabilities: object = server_info.get("capabilities")
        raw_tools: object = server_info.get("usable_tools")
        if not isinstance(raw_capabilities, list):
            raise cls._incompatible("invalid_server_capabilities")
        capability_values = cast(list[object], raw_capabilities)
        if any(not isinstance(item, str) or not item for item in capability_values):
            raise cls._incompatible("invalid_server_capabilities")
        capabilities = cast(list[str], capability_values)
        if len(set(capabilities)) != len(capabilities):
            raise cls._incompatible("invalid_server_capabilities")
        if not isinstance(raw_tools, list):
            raise cls._incompatible("invalid_usable_tools")
        tool_values = cast(list[object], raw_tools)
        if any(not isinstance(item, str) or not item for item in tool_values):
            raise cls._incompatible("invalid_usable_tools")
        usable_tools = cast(list[str], tool_values)
        if len(set(usable_tools)) != len(usable_tools):
            raise cls._incompatible("invalid_usable_tools")
        missing_capabilities = sorted(
            set(contract.required_server_capabilities) - set(capabilities)
        )
        missing_tools = sorted(set(contract.required_tools) - set(usable_tools))
        if missing_capabilities or missing_tools:
            raise cls._incompatible(
                "missing_capabilities",
                missing_server_capabilities=missing_capabilities,
                missing_tools=missing_tools,
            )

        raw_paths = openapi.get("paths")
        if not isinstance(raw_paths, dict):
            raise cls._incompatible("invalid_openapi_paths")
        paths = cast(dict[object, object], raw_paths)
        missing_operations: list[dict[str, str]] = []
        for method, path in contract.required_http_operations:
            raw_operation = paths.get(path)
            if not isinstance(raw_operation, dict) or method.lower() not in raw_operation:
                if (method, path) not in OPTIONAL_HTTP_OPERATIONS:
                    missing_operations.append({"method": method, "path": path})
        if missing_operations:
            raise cls._incompatible(
                "missing_http_operations", missing_operations=missing_operations
            )

        try:
            create_operation = cast(
                dict[str, Any], cast(dict[str, Any], paths["/api/conversations"])["post"]
            )
            request_body = cast(dict[str, Any], create_operation["requestBody"])
            content = cast(dict[str, Any], request_body["content"])
            media_type = cast(dict[str, Any], content["application/json"])
            request_schema: object = media_type["schema"]
            components = cast(dict[str, Any], openapi["components"])
            schemas = cast(dict[str, Any], components["schemas"])
            start_schema = cast(dict[str, Any], schemas["StartConversationRequest"])
            start_fields: object = start_schema["properties"]
        except (KeyError, TypeError):
            raise cls._incompatible("invalid_start_conversation_schema") from None
        if not isinstance(request_schema, dict):
            raise cls._incompatible("invalid_start_conversation_schema")
        request_schema_map = cast(dict[str, object], request_schema)
        if request_schema_map.get("$ref") != "#/components/schemas/StartConversationRequest":
            raise cls._incompatible("invalid_start_conversation_schema")
        if not isinstance(start_fields, dict):
            raise cls._incompatible("invalid_start_conversation_schema")
        start_properties = cast(dict[object, object], start_fields)
        missing_fields = sorted(
            set(contract.required_start_fields) - {str(field) for field in start_properties}
        )
        if missing_fields:
            raise cls._incompatible(
                "missing_start_conversation_fields", missing_fields=missing_fields
            )

    def _negotiate_runtime_contract(
        self,
        contract: RuntimeContract | None,
        *,
        required_tools: tuple[str, ...],
        base_url: str,
        session_api_key: str,
    ) -> None:
        if contract is None:
            raise self._incompatible("snapshot_contract_missing")
        if tuple(sorted(set(required_tools))) != contract.required_tools:
            raise self._incompatible(
                "snapshot_tool_contract_mismatch",
                expected=list(contract.required_tools),
                actual=sorted(set(required_tools)),
            )
        ready = self._request("GET", "/ready", base_url=base_url, session_api_key=session_api_key)
        server_info = self._request(
            "GET", "/server_info", base_url=base_url, session_api_key=session_api_key
        )
        openapi = self._request(
            "GET", "/openapi.json", base_url=base_url, session_api_key=session_api_key
        )
        self._validate_runtime_contract(
            contract, ready=ready, server_info=server_info, openapi=openapi
        )

    def probe_mcp(self, request: RuntimeMCPProbeRequest) -> RuntimeMCPProbeResult:
        """Probe one MCP server through the target environment's Agent Server."""

        config = dict(request.server.config)
        transport = str(config.pop("transport", config.pop("type", "")) or "")
        if not transport:
            transport = "stdio" if config.get("command") else "streamable-http"
        server: dict[str, Any] = {
            key: value
            for key, value in config.items()
            if key
            in {
                "command",
                "args",
                "env",
                "cwd",
                "url",
                "headers",
                "auth",
                "timeout",
                "sse_read_timeout",
                "keep_alive",
            }
        }
        server["type"] = transport
        if request.oauth_secret_reference_id is not None:
            raw_auth = server.get("auth")
            if not isinstance(raw_auth, dict):
                raise DomainError(
                    "MCP_OAUTH_PROTOCOL_ERROR",
                    "Governed OAuth state requires auth.strategy=oauth2",
                    422,
                )
            auth = cast(dict[str, Any], raw_auth)
            if auth.get("strategy") != "oauth2":
                raise DomainError(
                    "MCP_OAUTH_PROTOCOL_ERROR",
                    "Governed OAuth state requires auth.strategy=oauth2",
                    422,
                )
            oauth_auth = dict(auth)
            if request.oauth_state is not None:
                oauth_auth["state"] = request.oauth_state
            server["auth"] = oauth_auth
        payload: dict[str, Any] = {
            "name": request.server.name,
            "server": server,
            "timeout": request.timeout,
        }
        if request.read_only_tool_call is not None:
            payload["tool_call"] = {
                "name": request.read_only_tool_call.name,
                "arguments": dict(request.read_only_tool_call.arguments),
            }
        response = self._request(
            "POST",
            "/api/mcp/test",
            base_url=request.base_url,
            session_api_key=self._session_key_for_resource(request.runtime_resource_name),
            json=payload,
        )
        raw_oauth_state = response.get("oauth_state")
        if raw_oauth_state is not None and request.oauth_secret_reference_id is None:
            raise DomainError(
                "MCP_OAUTH_LIFECYCLE_REQUIRED",
                "MCP OAuth state requires Secret Reference governance",
                422,
            )
        if raw_oauth_state is not None and not isinstance(raw_oauth_state, dict):
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands returned invalid MCP OAuth state",
                502,
            )
        ok = response.get("ok")
        if ok is False:
            error_kind = str(response.get("error_kind") or "unknown")
            if error_kind not in {"timeout", "connection", "unknown"}:
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands returned an invalid MCP probe error kind",
                    502,
                )
            return RuntimeMCPProbeResult(
                ok=False,
                error_kind=cast(Literal["timeout", "connection", "unknown"], error_kind),
            )
        if ok is not True:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands returned an invalid MCP probe response",
                502,
            )
        raw_tools: object = response.get("tools")
        if not isinstance(raw_tools, list):
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands MCP probe omitted the Tool catalog",
                502,
            )
        tool_names: list[str] = []
        invalid_tool_names: list[tuple[int, str]] = []
        for raw_tool in cast(list[object], raw_tools):
            if not isinstance(raw_tool, str):
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands MCP probe omitted the Tool catalog",
                    502,
                )
            tool_index = len(tool_names)
            tool_names.append(raw_tool)
            if not raw_tool or not _LLM_TOOL_NAME_PATTERN.fullmatch(raw_tool):
                invalid_tool_names.append((tool_index, raw_tool))
        tool_result: object = response.get("tool_result")
        tool_call_is_error: bool | None = None
        tool_call_text: str | None = None
        if tool_result is not None:
            if not isinstance(tool_result, dict):
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands returned an invalid MCP Tool result",
                    502,
                )
            tool_result_mapping = cast(dict[object, object], tool_result)
            raw_is_error = tool_result_mapping.get("is_error")
            raw_text = tool_result_mapping.get("text")
            if not isinstance(raw_is_error, bool) or not isinstance(raw_text, str):
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands returned an invalid MCP Tool result",
                    502,
                )
            tool_call_is_error = raw_is_error
            tool_call_text = raw_text
        return RuntimeMCPProbeResult(
            ok=True,
            tools=tuple(dict.fromkeys(tool_names)),
            invalid_tool_names=tuple(invalid_tool_names),
            tool_call_is_error=tool_call_is_error,
            tool_call_text=tool_call_text,
            oauth_state=(
                cast(dict[str, Any], raw_oauth_state) if isinstance(raw_oauth_state, dict) else None
            ),
        )

    def validate_plugin(
        self, request: RuntimePluginValidationRequest
    ) -> RuntimePluginValidationResult:
        """Run the native Plugin loader through one ownership-checked Runtime."""

        try:
            if controller_is_remote(self.settings):
                response = DockerControllerClient(
                    self.settings, http_transport=self._transport()
                ).post(
                    "/v1/runtimes/validate-plugin",
                    {
                        "resource_name": request.runtime_resource_name,
                        "resource_id": request.runtime_resource_id,
                        "validation_id": request.validation_id,
                        "plugin_path": request.plugin.source,
                    },
                    timeout=30,
                )
            else:
                response = validate_owned_runtime_plugin(
                    self.settings,
                    resource_name=request.runtime_resource_name,
                    resource_id=request.runtime_resource_id,
                    validation_id=request.validation_id,
                    plugin_path=request.plugin.source,
                )
        except DomainError:
            raise
        except Exception as exc:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "The target Runtime Plugin loader is unavailable",
                503,
            ) from exc
        fields = {
            "plugin_name": str,
            "plugin_version": str,
            "skill_count": int,
            "command_count": int,
            "agent_count": int,
            "mcp_server_count": int,
            "has_hooks": bool,
        }
        if any(
            key not in response
            or isinstance(response[key], bool) != (expected is bool)
            or not isinstance(response[key], expected)
            for key, expected in fields.items()
        ):
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "The target Runtime returned an invalid Plugin loader report",
                502,
            )
        counts = (
            response["skill_count"],
            response["command_count"],
            response["agent_count"],
            response["mcp_server_count"],
        )
        if any(value < 0 for value in counts):
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "The target Runtime returned an invalid Plugin loader report",
                502,
            )
        return RuntimePluginValidationResult(
            plugin_name=response["plugin_name"],
            plugin_version=response["plugin_version"],
            skill_count=response["skill_count"],
            command_count=response["command_count"],
            agent_count=response["agent_count"],
            mcp_server_count=response["mcp_server_count"],
            has_hooks=response["has_hooks"],
        )

    @staticmethod
    def _mcp_server_payload(server: RuntimeMCP) -> dict[str, Any]:
        config = dict(server.config)
        transport = str(config.pop("transport", config.pop("type", "")) or "")
        if not transport:
            transport = "stdio" if config.get("command") else "streamable-http"
        payload = {
            key: value
            for key, value in config.items()
            if key
            in {
                "command",
                "args",
                "env",
                "cwd",
                "url",
                "headers",
                "auth",
                "timeout",
                "sse_read_timeout",
                "keep_alive",
            }
        }
        payload["type"] = transport
        return payload

    @staticmethod
    def _oauth_status(response: dict[str, Any]) -> RuntimeMCPOAuthStatus:
        raw_status = response.get("status")
        if raw_status is None and response.get("authorization_url") is not None:
            raw_status = "authorizing"
        if raw_status is None and response.get("ok") is False:
            raw_status = "failed"
        if raw_status not in {"pending", "authorizing", "succeeded", "failed"}:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands returned an invalid MCP OAuth status",
                502,
            )
        job_id = response.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands omitted the MCP OAuth job identity",
                502,
            )
        raw_url = response.get("authorization_url")
        if raw_url is not None and (not isinstance(raw_url, str) or not raw_url):
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands returned an invalid MCP OAuth authorization URL",
                502,
            )
        raw_tools = response.get("tools")
        tools: tuple[str, ...] = ()
        if raw_tools is not None:
            if not isinstance(raw_tools, list):
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands returned an invalid MCP OAuth Tool catalog",
                    502,
                )
            raw_tool_items = cast(list[object], raw_tools)
            if not all(isinstance(item, str) for item in raw_tool_items):
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands returned an invalid MCP OAuth Tool catalog",
                    502,
                )
            tools = tuple(dict.fromkeys(item for item in raw_tool_items if isinstance(item, str)))
        raw_state = response.get("oauth_state")
        if raw_state is not None and not isinstance(raw_state, dict):
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands returned invalid MCP OAuth state",
                502,
            )
        raw_error_kind = response.get("error_kind")
        if raw_error_kind is not None and raw_error_kind not in {
            "timeout",
            "connection",
            "unknown",
        }:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands returned an invalid MCP OAuth error kind",
                502,
            )
        return RuntimeMCPOAuthStatus(
            ok=response.get("ok") is True,
            status=cast(
                Literal["pending", "authorizing", "succeeded", "failed"],
                raw_status,
            ),
            job_id=job_id,
            authorization_url=raw_url,
            callback_ready=response.get("callback_ready") is True,
            tools=tools,
            error_kind=cast(
                Literal["timeout", "connection", "unknown"] | None,
                raw_error_kind,
            ),
            oauth_state=(cast(dict[str, Any], raw_state) if isinstance(raw_state, dict) else None),
        )

    def start_mcp_oauth(self, request: RuntimeMCPOAuthStartRequest) -> RuntimeMCPOAuthStatus:
        server = self._mcp_server_payload(request.server)
        raw_auth: object = server.get("auth")
        if not isinstance(raw_auth, dict):
            raise DomainError(
                "MCP_OAUTH_PROTOCOL_ERROR",
                "MCP OAuth start requires auth.strategy=oauth2",
                422,
            )
        auth = cast(dict[str, Any], raw_auth)
        if auth.get("strategy") != "oauth2":
            raise DomainError(
                "MCP_OAUTH_PROTOCOL_ERROR",
                "MCP OAuth start requires auth.strategy=oauth2",
                422,
            )
        if "state" in auth:
            raise DomainError(
                "MCP_OAUTH_PROTOCOL_ERROR",
                "Initial MCP OAuth authorization cannot include stored state",
                422,
            )
        response = self._request(
            "POST",
            "/api/mcp/oauth/start",
            base_url=request.base_url,
            session_api_key=self._session_key_for_resource(request.runtime_resource_name),
            json={
                "name": request.server.name,
                "server": server,
                "timeout": request.timeout,
            },
        )
        return self._oauth_status(response)

    def read_mcp_oauth(self, request: RuntimeMCPOAuthJobRequest) -> RuntimeMCPOAuthStatus:
        response = self._request(
            "GET",
            f"/api/mcp/oauth/status/{request.job_id}",
            base_url=request.base_url,
            session_api_key=self._session_key_for_resource(request.runtime_resource_name),
        )
        return self._oauth_status(response)

    def submit_mcp_oauth_callback(
        self, request: RuntimeMCPOAuthCallbackRequest
    ) -> RuntimeMCPOAuthStatus:
        response = self._request(
            "POST",
            f"/api/mcp/oauth/callback/{request.job_id}",
            base_url=request.base_url,
            session_api_key=self._session_key_for_resource(request.runtime_resource_name),
            json={"callback_url": request.callback_url},
        )
        return self._oauth_status(response)

    @staticmethod
    def _model_name(provider: RuntimeProvider) -> str:
        model = provider.model
        if provider.api_protocol == "ANTHROPIC":
            return model if model.startswith("anthropic/") else f"anthropic/{model}"
        # FlowWeave model IDs may themselves contain slashes (for example,
        # a gateway's provider/model name). Always make LiteLLM's transport
        # provider explicit, while preserving the complete upstream ID after
        # the OpenAI-compatible provider prefix.
        return model if model.startswith("openai/") else f"openai/{model}"

    def _llm_payload(
        self,
        provider: RuntimeProvider,
        *,
        timeout_policy: RuntimeLLMTimeoutPolicy | None = None,
        fallback_profile_names: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        model = self._model_name(provider)
        # FlowWeave stores ``None`` as the product-level "default" choice.
        # OpenHands 1.47 defines that default as ``high``, while its persisted
        # ConversationState uses ``exclude_none=True``.  Sending a literal null
        # would therefore survive only in memory: reload drops the field and
        # reconstructs it as high, making an immediately persisted switch look
        # like binding drift.  Resolve the default before crossing the Runtime
        # boundary so create, switch, persistence and reload use one identity.
        reasoning_effort = provider.reasoning_effort or "high"
        llm: dict[str, Any] = {
            "model": model,
            "base_url": provider.base_url,
            "api_key": provider.api_key,
            "usage_id": f"flowweave:{provider.provider_id}",
            "reasoning_effort": reasoning_effort,
            # Agent Server decides whether to wire its formal token callback
            # when the Event Service is created.  Keep it enabled from the
            # first provider so a later switch_llm to a streaming-only
            # provider (notably Codex OAuth) does not inherit a callback-less
            # Conversation and get downgraded to a non-streaming request.
            "stream": True,
            # A stream which never yields an event must become a formal
            # OpenHands failure. Leaving LiteLLM's read timeout unset lets a
            # stalled upstream request hold a Conversation in RUNNING forever,
            # preventing the configured retry chain from ever running. This
            # shared payload covers FlowRun node sessions, direct Agent
            # Workspace conversations, LLM switches, and condensers.
            # OpenHands interprets this as the total number of transport
            # attempts, including the initial call. Keep the product
            # contract at three attempts so live progress can truthfully reach
            # 3/3 without a frontend timer or a second send.
            "num_retries": 3,
            "retry_multiplier": 2.0,
            "retry_min_wait": 1,
            "retry_max_wait": 4,
            "timeout": (timeout_policy.hard_timeout_seconds if timeout_policy is not None else 120),
        }
        if timeout_policy is not None:
            llm["stream_idle_timeout"] = timeout_policy.stream_idle_timeout_seconds
        # This is pinned Runtime catalog metadata, not a platform estimate.
        # Supplying it before the first request makes OpenHands initialize the
        # zero-token metric with the same bound shown by the product UI.
        window = declared_context_window(model)
        if window is not None:
            llm["max_input_tokens"] = window
        if provider.auth_type == "CODEX_OAUTH" or provider.api_protocol == "RESPONSES":
            extra_body: dict[str, Any] = {"store": False}
            if reasoning_effort:
                extra_body["reasoning"] = {"effort": reasoning_effort}
            llm.update({"api_mode": "responses", "litellm_extra_body": extra_body})
            if provider.auth_type == "CODEX_OAUTH":
                llm.update(
                    {
                        # Keep the actual ``model`` above untouched: it is the
                        # user-selected, frozen model sent to Codex.  The
                        # canonical identity only selects OpenHands' prompt and
                        # feature metadata.  A recognized Codex GPT-5 identity
                        # enables its concise streaming guidance without changing
                        # the subscription transport contract below.
                        "model_canonical_name": _codex_model_canonical_name(model),
                        "extra_headers": provider.extra_headers,
                        "temperature": None,
                        "max_output_tokens": None,
                        "capability_overrides": {
                            "supports_responses_api": True,
                            "supports_sampling_params": False,
                        },
                    }
                )
        else:
            # ``api_mode`` is an explicit OpenHands 1.47 contract.  Do not
            # leave a prior Responses binding to SDK inference when switching
            # this Conversation back to Chat Completions.
            llm["api_mode"] = "chat"
        # Vision is a global per-model-name FlowWeave fact. Proxy aliases often
        # hide the model from LiteLLM's catalog, so never leave it to inference.
        overrides = cast(dict[str, Any], llm.setdefault("capability_overrides", {}))
        overrides["supports_vision"] = provider.supports_vision
        if fallback_profile_names:
            # OpenHands owns execution of this formal fallback strategy. The
            # profile names identify Runtime-local, encrypted-at-rest records
            # created below from the already-frozen FlowWeave session policy.
            llm["fallback_strategy"] = {"fallback_llms": list(fallback_profile_names)}
        return llm

    def _switch_llm_payload(
        self,
        provider: RuntimeProvider,
        *,
        registry_salt: str,
        timeout_policy: RuntimeLLMTimeoutPolicy | None = None,
        fallback_profile_names: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Build a config-scoped primary LLM registry identity.

        OpenHands' formal ``switch_llm`` contract is first-write-wins for an
        existing usage_id.  A provider-only key would therefore retain the
        first model, reasoning choice, endpoint or credential registered for
        that provider.  Hash the complete effective payload so identical
        configurations reuse metrics, while every material change gets a new
        immutable registry slot.  Key the digest with the private Runtime
        session key so the public usage_id cannot be used as an offline oracle
        for credentials or headers.
        """

        llm = self._llm_payload(
            provider,
            timeout_policy=timeout_policy,
            fallback_profile_names=fallback_profile_names,
        )
        serialized = json.dumps(llm, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        digest = hmac.new(registry_salt.encode(), serialized.encode(), hashlib.sha256).hexdigest()[
            :24
        ]
        llm["usage_id"] = f"flowweave:{provider.provider_id}:binding:{digest}"
        return llm

    @staticmethod
    def _fallback_profile_names(
        fallback_providers: tuple[RuntimeProvider, ...],
    ) -> tuple[str, ...]:
        """Return bounded Runtime-local profile identities for frozen fallbacks.

        Profile names must not be generated per attempt: OpenHands deliberately
        limits a persistence store to fifty profiles, while a FlowRun can own
        many Conversations. The frozen provider/model/effort identity is the
        policy boundary, so reusing its named profile is safe; the live
        credential is still resolved only at the Runtime call boundary.
        """

        return tuple(
            "flowweave-fb-"
            + hashlib.sha256(
                f"{item.provider_id}\0{item.model}\0{item.reasoning_effort or ''}".encode()
            ).hexdigest()[:32]
            for item in fallback_providers
        )

    def _configure_fallback_profiles(
        self,
        *,
        provider: RuntimeProvider,
        base_url: str,
        session_api_key: str,
        timeout_policy: RuntimeLLMTimeoutPolicy | None,
    ) -> tuple[str, ...]:
        if not provider.fallback_providers:
            return ()
        names = self._fallback_profile_names(provider.fallback_providers)
        for name, fallback in zip(names, provider.fallback_providers, strict=True):
            self._request(
                "POST",
                f"/api/profiles/{name}",
                base_url=base_url,
                session_api_key=session_api_key,
                json={
                    "llm": self._llm_payload(fallback, timeout_policy=timeout_policy),
                    "include_secrets": True,
                },
            )
        return names

    def _condenser_payload(
        self,
        condenser: RuntimeCondenser,
        provider: RuntimeProvider | None,
        *,
        timeout_policy: RuntimeLLMTimeoutPolicy | None,
    ) -> dict[str, Any]:
        if condenser.kind == "NO_OP":
            return {"kind": "NoOpCondenser"}
        if condenser.kind != "LLM_SUMMARIZING":
            raise DomainError(
                "RUNTIME_CONFIGURATION_INVALID",
                "Unsupported OpenHands condenser mode",
                422,
                {"kind": condenser.kind},
            )
        if provider is None:
            raise DomainError(
                "RUNTIME_CONFIGURATION_INVALID",
                "LLM summarizing condenser is missing its frozen model provider",
                422,
            )
        llm = self._llm_payload(provider, timeout_policy=timeout_policy)
        # OpenHands accounts usage by usage_id. Keep summarization separate from
        # the main agent ledger while reusing the frozen provider/model/secret.
        llm["usage_id"] = "condenser"
        payload: dict[str, Any] = {
            "kind": "LLMSummarizingCondenser",
            "llm": llm,
            "max_size": condenser.max_size,
            "keep_first": condenser.keep_first,
            "minimum_progress": condenser.minimum_progress,
            "hard_context_reset_max_retries": (condenser.hard_context_reset_max_retries),
            "hard_context_reset_context_scaling": (condenser.hard_context_reset_context_scaling),
        }
        if condenser.max_tokens is not None:
            payload["max_tokens"] = condenser.max_tokens
        elif condenser.max_tokens_ratio is not None:
            if not 0 < condenser.max_tokens_ratio < 1:
                raise DomainError(
                    "RUNTIME_CONFIGURATION_INVALID",
                    "OpenHands condenser token ratio must be between zero and one",
                    422,
                )
            raw_window = llm.get("max_input_tokens")
            if isinstance(raw_window, int) and not isinstance(raw_window, bool) and raw_window > 0:
                payload["max_tokens"] = int(raw_window * condenser.max_tokens_ratio)
        return payload

    def _workspace_path(self, value: str) -> str:
        path = Path(value)
        try:
            relative = path.resolve().relative_to(self.workspace_root)
        except ValueError:
            relative = Path(path.name)
        return str(self.openhands_workspace_root / relative)

    @staticmethod
    def _validated_workspace_root(value: str) -> PurePosixPath:
        if not value:
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                "The Runtime user workspace root is required",
                422,
            )
        root = PurePosixPath(value)
        if (
            not root.is_absolute()
            or root.as_posix() != value
            or any(part in {"", ".", ".."} for part in root.parts)
        ):
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                "The Runtime workspace root is invalid",
                422,
            )
        prefix = PurePosixPath("/runtime/workspace")
        if not root.is_relative_to(prefix):
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                "The Runtime record workspace root is invalid",
                422,
            )
        relative = root.relative_to(prefix)
        if len(relative.parts) == 1:
            identity = relative.parts[0]
            identity_kind = "record"
        elif relative.parts[:1] == ("project",) and len(relative.parts) == 2:
            identity = relative.parts[1]
            identity_kind = "record"
        elif relative.parts[:2] == ("project", "users") and len(relative.parts) == 3:
            identity = relative.parts[2]
            identity_kind = "user"
        else:
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                "The Runtime workspace root is invalid",
                422,
            )
        try:
            parsed_identity = str(UUID(identity))
        except ValueError as exc:
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                f"The Runtime {identity_kind} workspace identity is invalid",
                422,
            ) from exc
        if parsed_identity != identity:
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                f"The Runtime {identity_kind} workspace identity is not canonical",
                422,
            )
        return root

    def _request_workspace_path(self, request: StartAttemptRequest) -> str:
        workspace_root = self._validated_workspace_root(request.workspace_root)
        if request.runtime_working_directory:
            working = PurePosixPath(request.runtime_working_directory)
            workspace_roots = (
                workspace_root,
                PurePosixPath("/runtime/workspace/nodes"),
            )
            if (
                not working.is_absolute()
                or not any(working.is_relative_to(root) for root in workspace_roots)
                or working.as_posix() != request.runtime_working_directory
                or any(part in {"", ".", ".."} for part in working.parts)
            ):
                raise DomainError(
                    "RUNTIME_WORKSPACE_INVALID",
                    "The Attempt Runtime working directory is invalid",
                    422,
                )
            return working.as_posix()
        if request.runtime_resource_name:
            workspace = PurePosixPath(request.workspace_ref)
            if (
                workspace.is_absolute()
                and ".." not in workspace.parts
                and workspace.is_relative_to(workspace_root)
            ):
                # Agent Workspace conversations may freeze a selected project
                # subdirectory. The running Agent Server sees the same mounted
                # project root, so preserve that native absolute path instead
                # of translating it through the host workspace root.
                return request.workspace_ref
        if (
            request.runtime_sandbox_id
            and request.node_workspace_ref.startswith("/runtime/workspace/nodes/")
            and request.runtime_working_dir_relative
        ):
            working = Path(request.runtime_working_dir_relative)
            if working.is_absolute() or any(part in {"", ".", ".."} for part in working.parts):
                raise DomainError(
                    "RUNTIME_WORKSPACE_INVALID",
                    "The FlowRun Runtime working directory is invalid",
                    422,
                )
            return str(Path(request.node_workspace_ref).joinpath(*working.parts))
        return self._workspace_path(request.workspace_ref)

    @staticmethod
    def _artifact_input(binding: dict[str, Any]) -> dict[str, Any]:
        artifact = cast(dict[str, Any], binding.get("artifact") or {})
        metadata = cast(dict[str, Any], artifact.get("metadata") or {})
        return {
            "field_key": binding.get("field_key"),
            "display_name": binding.get("display_name"),
            "description": binding.get("description"),
            "artifact_type": artifact.get("artifact_type"),
            "inline_content": artifact.get("inline_content"),
            "uri": artifact.get("uri"),
            "runtime_path": artifact.get("runtime_path"),
            "mime_type": artifact.get("mime_type"),
            "filename": metadata.get("filename"),
            "metadata": metadata,
        }

    @staticmethod
    def _output_contract(request: StartAttemptRequest) -> list[dict[str, str]]:
        if request.interaction_mode == "COLLABORATION":
            return []
        project_root = OpenHandsRuntime._validated_workspace_root(request.workspace_root)
        workspace_root = request.output_workspace_root or project_root.as_posix()
        root = PurePosixPath(workspace_root)
        if (
            not root.is_absolute()
            or root.as_posix() != workspace_root
            or ".." in root.parts
            or not root.is_relative_to(project_root)
        ):
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                "The execution output workspace is invalid",
                422,
            )
        return [
            {
                "field_key": field_key,
                "artifact_type": target.get("artifact_type", "URL"),
                "run_name": target.get("run_name", ""),
                "title": target.get("title", field_key),
                "display_name": target.get("display_name", field_key),
                "description": target.get("description", ""),
                "workspace_root": workspace_root,
            }
            for field_key, target in request.output_targets.items()
        ]

    @staticmethod
    def _public_output_contract(contract: list[dict[str, str]]) -> list[dict[str, str]]:
        """Return only the node-declared output facts visible to the Agent.

        ``workspace_root`` is Runtime parser state, not part of the node
        contract.  In particular, an execution Agent must not learn where
        FlowWeave persists an Attempt or where its output will later flow.
        """

        visible_keys = ("field_key", "artifact_type", "display_name", "description")
        return [{key: item[key] for key in visible_keys if key in item} for item in contract]

    def _initial_text(self, request: StartAttemptRequest) -> str:
        asset = cast(dict[str, Any], request.node.get("asset") or {})
        executor = cast(dict[str, Any], asset.get("executor") or {})
        startup = str(request.startup_prompt or executor.get("startup_prompt") or "").strip()
        if request.startup_capability_key:
            startup = f"${request.startup_capability_key}\n{startup}".strip()
        task = startup or f"执行节点：{asset.get('name') or request.node.get('instance_key')}"
        if not request.bindings:
            return task
        provider = request.agent_spec.provider
        lines = [task, "", "本次节点输入："]
        for binding in request.bindings:
            item = self._artifact_input(binding)
            if item.get("artifact_type") == "FILE":
                filename = item.get("filename") or item.get("field_key")
                value = f"已附加文件：{filename}"
                # A text-only model receives the uploaded image's workspace
                # path in place of the inline image part.
                if (
                    provider is not None
                    and not provider.supports_vision
                    and str(item.get("mime_type") or "").startswith("image/")
                    and item.get("runtime_path")
                ):
                    value += f"（工作区路径：{item['runtime_path']}）"
            else:
                value = item.get("uri") or item.get("inline_content")
            lines.append(
                f"- {item.get('display_name') or item.get('field_key')} "
                f"[{item.get('field_key')} · {item.get('artifact_type')}]: {value}"
            )
        return "\n".join(lines)

    def _initial_content(self, request: StartAttemptRequest) -> list[dict[str, Any]]:
        parts: list[dict[str, Any]] = [{"type": "text", "text": self._initial_text(request)}]
        image_urls = [
            str(item.get("image_data_url"))
            for item in request.input_attachments
            if str(item.get("mime_type") or "").startswith("image/")
            and str(item.get("image_data_url") or "").startswith("data:image/")
        ]
        provider = request.agent_spec.provider
        if image_urls and (provider is None or provider.supports_vision):
            parts.append({"type": "image", "image_urls": image_urls})
        return parts

    def _vision_image_urls(
        self, handle: RuntimeHandle, image_urls: tuple[str, ...]
    ) -> tuple[str, ...]:
        """Drop inline images when the Conversation's native LLM is text-only.

        OpenHands ends a turn with "model does not support image" when image
        content reaches a non-vision LLM. Keep the existing attachment paths
        in the text so workspace tools can still access the files.
        """

        if not image_urls:
            return image_urls
        agent = self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS).get(
            "agent"
        )
        llm = cast(dict[str, Any], agent).get("llm") if isinstance(agent, dict) else None
        overrides = (
            cast(dict[str, Any], llm).get("capability_overrides") if isinstance(llm, dict) else None
        )
        if (
            isinstance(overrides, dict)
            and cast(dict[str, Any], overrides).get("supports_vision") is False
        ):
            logger.info(
                "native_user_images_downgraded_to_paths conversation=%s image_count=%s",
                self._diagnostic_fingerprint(handle.conversation_id),
                len(image_urls),
            )
            return ()
        return image_urls

    def _context_text(self, request: StartAttemptRequest) -> str:
        asset = cast(dict[str, Any], request.node.get("asset") or {})
        executor = cast(dict[str, Any], asset.get("executor") or {})
        startup = str(request.startup_prompt or executor.get("startup_prompt") or "").strip()
        context = str(executor.get("context_prompt") or "").strip()
        raw_contexts = asset.get("context_capabilities")
        contexts: list[dict[str, Any]] = []
        if isinstance(raw_contexts, list):
            for raw_context in cast(list[object], raw_contexts):
                if not isinstance(raw_context, dict):
                    raise DomainError("SNAPSHOT_CONTEXT_INVALID", "节点 Context Snapshot 无效", 409)
                contexts.append(cast(dict[str, Any], raw_context))
        inputs = [self._artifact_input(item) for item in request.bindings]
        outputs = self._output_contract(request)
        collaboration = request.interaction_mode == "COLLABORATION"
        sections = (
            [
                "你正在一个由人工新建的独立协作会话中。等待并响应用户在本会话中的请求。"
                "节点启动提示词在本会话中仅作背景，不是需要独立执行的预设任务。"
                "可用 Skill 与 MCP 均为候选能力：先理解用户意图，再自行选择真正相关的能力；"
                "用户通过 $ 显式指定能力时必须优先遵循。不要仅因某项能力是节点默认值就调用它。"
            ]
            if collaboration
            else []
        )
        if collaboration and startup:
            sections.append(
                "节点预置说明（仅作协作背景，不是需要独立执行或立即答复的用户任务）：\n" + startup
            )
        if context:
            heading = "节点背景上下文（仅作协作参考）" if collaboration else "任务上下文"
            sections.append(f"{heading}：\n{context}")
        if contexts:
            rendered_contexts: list[str] = []
            for item in contexts:
                text = str(item.get("text") or "").strip()
                if not text:
                    raise DomainError("SNAPSHOT_CONTEXT_INVALID", "节点 Context 内容缺失", 409)
                rendered_contexts.append(
                    f"[{str(item.get('capability_key') or 'Context')}]\n{text}"
                )
            sections.append(
                "已冻结 Context（仅作系统级会话背景）：\n" + "\n\n".join(rendered_contexts)
            )
        if collaboration and request.semantic_history:
            sections.append(
                "这是显式创建的语义分支。下列内容只是源会话截至分叉点的可见文本副本，"
                "仅供理解用户语境；它不是本 Runtime 的既有历史，也不继承 Tool/Observation、"
                "Agent state、已激活 Skill、Condensation、usage stats 或 Runtime HEAD。"
                "不要把这些副本描述为已在本会话执行过的事件，也不要重复回答最后一条文本。"
                "等待用户的新消息后再继续。\n"
                + json.dumps(request.semantic_history, ensure_ascii=False)
            )
        if request.node_workspace_ref:
            resource_lines = [
                "当前工作目录已由运行环境准备好；需要保留的工作文件请在其中创建。",
            ]
            if request.agent_spec.mcp_servers:
                resource_lines.append("可用 MCP Servers：")
                resource_lines.extend(
                    f"- {server.name}: {server.workspace_path}"
                    for server in request.agent_spec.mcp_servers
                )
            resource_lines.append(
                "Skill 与 MCP 是可选能力；根据用户当前消息动态选择。"
                "Skill 的目录、内容和附带资源只通过 OpenHands 原生 Skill 触发或 "
                "invoke_skill 结果披露。"
                if collaboration
                else "Skill 的目录、内容和附带资源只通过 OpenHands 原生 Skill 触发或 "
                "invoke_skill 结果披露。"
            )
            sections.append("运行资源：\n" + "\n".join(resource_lines))
        input_heading = "当前 Attempt 输入（协作参考）" if collaboration else "流程输入"
        rendered_inputs = json.dumps(inputs, ensure_ascii=False, default=str)
        sections.append(f"{input_heading}：\n{rendered_inputs}")
        if outputs:
            sections.append(
                "请先用自然语言给出本次业务结论：明确目标是否完成，并列出实质失败、"
                "阻塞条件或未完成项；不得把文件已生成等同于业务成功，也不得声称平台门禁、"
                "验收或流程流转已经完成。随后在回复末尾另起一行写"
                "---FLOWWEAVE_OUTPUTS---，并只在该标记后附上候选输出 JSON，例如："
                '{"outputs":{"link":{"artifact_type":"URL","uri":"https://..."},'
                '"report":{"artifact_type":"FILE","path":"report.pdf"}}}'
                "。URL 输出必须是安全 HTTP(S) uri；FILE 输出必须在当前工作目录中创建，"
                "并返回从当前工作目录起的规范相对 POSIX path。不得提交当前工作目录外的文件，"
                "也不得写入 token、cookie 或凭据。平台会在服务端单独校验候选输出。\n"
                + json.dumps(self._public_output_contract(outputs), ensure_ascii=False)
            )
        return "\n\n".join(sections)

    @staticmethod
    def _apply_subagent_policy(
        configured_tools: list[dict[str, Any]], *, spec: RuntimeAgentSpec
    ) -> None:
        """Configure only OpenHands' formal delegation-tool scope.

        MCP inheritance itself stays native: the pinned TaskManager replaces a
        child config with the resolved parent config. The tool parameter limits
        a child to parent-reachable tools while preserving native exemptions
        such as TaskTrackerTool's conversation-local state.
        """

        if spec.subagent_policy is None:
            return
        for tool in configured_tools:
            if tool.get("name") not in {
                "task_tool_set",
                "workflow_tool_set",
                "workflow",
            }:
                continue
            params = tool.get("params")
            if not isinstance(params, dict):
                raise DomainError(
                    "RUNTIME_SUBAGENT_POLICY_INVALID",
                    "Delegation tool parameters are invalid",
                    409,
                )
            existing_scope = params.get("sub_agent_scope")
            if existing_scope not in (None, {"tools": True}):
                raise DomainError(
                    "RUNTIME_SUBAGENT_POLICY_INVALID",
                    "Delegation tools must remain scoped to the parent tool set",
                    409,
                )
            params["sub_agent_scope"] = {"tools": True}

    @staticmethod
    def _validate_subagent_mcp_boundary(agent: dict[str, Any], spec: RuntimeAgentSpec) -> None:
        """Verify the V2 request exposes one exact initial parent MCP set."""

        if spec.subagent_policy is None:
            return
        expected = {server.name: server.config for server in spec.mcp_servers}
        if any(not name for name in expected) or len(expected) != len(spec.mcp_servers):
            raise DomainError(
                "RUNTIME_SUBAGENT_MCP_BOUNDARY_INVALID",
                "Frozen MCP server names must be unique and non-empty",
                409,
            )
        actual = agent.get("mcp_config")
        if expected:
            if not isinstance(actual, dict) or actual != expected:
                raise DomainError(
                    "RUNTIME_SUBAGENT_MCP_BOUNDARY_INVALID",
                    "The initial parent MCP configuration drifted from the frozen spec",
                    409,
                )
        elif actual is not None:
            raise DomainError(
                "RUNTIME_SUBAGENT_MCP_BOUNDARY_INVALID",
                "An unbound MCP server cannot enter the parent request",
                409,
            )

        tools = agent.get("tools")
        if not isinstance(tools, list):
            raise DomainError(
                "RUNTIME_SUBAGENT_POLICY_INVALID",
                "The parent delegation tool set is invalid",
                409,
            )
        for tool in tools:
            if not isinstance(tool, dict) or tool.get("name") not in {
                "task_tool_set",
                "workflow_tool_set",
                "workflow",
            }:
                continue
            params = tool.get("params")
            if not isinstance(params, dict) or params.get("sub_agent_scope") != {"tools": True}:
                raise DomainError(
                    "RUNTIME_SUBAGENT_POLICY_INVALID",
                    "Delegation tools must carry the native parent tool scope",
                    409,
                )

    def _create(self, request: StartAttemptRequest, *, run: bool) -> RuntimeHandle:
        spec = request.agent_spec
        provider = spec.provider
        if provider is None:
            raise DomainError(
                "MODEL_PROVIDER_REQUIRED",
                "The node executor must select a model provider before it can run",
                422,
            )
        skills = [
            {
                "name": skill.name,
                "content": skill.content,
                "description": skill.description or None,
                "source": skill.source or None,
                "trigger": (
                    {"type": "keyword", "keywords": list(skill.activation_keywords)}
                    if skill.activation_keywords
                    else None
                ),
                "is_agentskills_format": True,
                "disable_model_invocation": skill.disable_model_invocation,
            }
            for skill in spec.skills
        ]
        if not spec.tools:
            raise DomainError(
                "RUNTIME_AGENT_SPEC_INVALID",
                "Runtime Agent Spec must allow at least one Tool",
                409,
            )
        if not request.environment_image or not (
            request.runtime_sandbox_id
            and request.runtime_resource_name
            and request.runtime_base_url
        ):
            raise DomainError(
                "RUNTIME_SANDBOX_REQUIRED",
                "Every FlowRun must use a published Environment Runtime allocation",
                500,
            )
        configured_tools: list[dict[str, Any]] = [
            {"name": tool.name, "params": dict(tool.params)} for tool in spec.tools
        ]
        if spec.subagent_policy is not None:
            self._apply_subagent_policy(
                configured_tools,
                spec=spec,
            )
        structured_finish = next(
            (tool for tool in configured_tools if tool["name"] == "FinishTool"), None
        )
        if structured_finish is not None and not isinstance(
            structured_finish["params"].get("response_schema"), dict
        ):
            raise DomainError(
                "RUNTIME_AGENT_SPEC_INVALID",
                "FinishTool structured response schema is invalid",
                409,
            )
        agent: dict[str, Any] = {
            "kind": "Agent",
            "llm": self._llm_payload(
                provider,
                timeout_policy=spec.llm_timeout_policy,
                fallback_profile_names=self._configure_fallback_profiles(
                    provider=provider,
                    base_url=request.runtime_base_url,
                    session_api_key=self._session_key_for_resource(request.runtime_resource_name),
                    timeout_policy=spec.llm_timeout_policy,
                ),
            ),
            "condenser": self._condenser_payload(
                spec.condenser,
                spec.condenser_provider,
                timeout_policy=spec.llm_timeout_policy,
            ),
            "tools": configured_tools,
            "tool_concurrency_limit": spec.tool_concurrency_limit,
        }
        default_tools = (
            ["ThinkTool"] if structured_finish is not None else ["FinishTool", "ThinkTool"]
        )
        if spec.ask_user:
            default_tools.append("AskUserTool")
        if structured_finish is not None or spec.ask_user:
            # FinishTool is a native default. Replacing it with an explicit
            # structured schema requires omitting the default copy.
            agent["include_default_tools"] = default_tools
        if spec.critic is not None:
            critic: dict[str, Any] = {
                "kind": spec.critic.kind,
                "mode": spec.critic.mode,
            }
            if spec.critic.max_iterations > 0:
                critic["iterative_refinement"] = {
                    "success_threshold": spec.critic.success_threshold,
                    "max_iterations": spec.critic.max_iterations,
                }
            agent["critic"] = critic
        frozen_suffix = spec.agent_context.system_message_suffix
        runtime_suffix = self._context_text(request)
        system_suffix = (
            f"{frozen_suffix}\n\n{runtime_suffix}"
            if frozen_suffix and runtime_suffix
            else frozen_suffix or runtime_suffix
        )
        agent["agent_context"] = {
            "skills": skills,
            "system_message_suffix": system_suffix or None,
            "user_message_suffix": spec.agent_context.user_message_suffix or None,
            "load_user_skills": spec.agent_context.load_user_skills,
            "load_public_skills": spec.agent_context.load_public_skills,
            "marketplace_path": spec.agent_context.marketplace_path,
            "registered_marketplaces": [
                dict(item) for item in spec.agent_context.registered_marketplaces
            ],
            "load_project_skills": spec.agent_context.load_project_skills,
            "load_memory": spec.agent_context.load_memory,
            "disabled_skills": list(spec.agent_context.disabled_skills),
        }
        if spec.agent_context.current_datetime is not None:
            agent["agent_context"]["current_datetime"] = spec.agent_context.current_datetime
        if spec.mcp_servers:
            agent["mcp_config"] = {server.name: server.config for server in spec.mcp_servers}
        if spec.subagent_policy is not None:
            self._validate_subagent_mcp_boundary(agent, spec)
        payload: dict[str, Any] = {
            "workspace": {
                "kind": "LocalWorkspace",
                "working_dir": self._request_workspace_path(request),
            },
            "worktree": False,
            "max_iterations": spec.budgets.max_iterations,
            "agent": agent,
            "confirmation_policy": {
                "kind": (
                    "AlwaysConfirm" if spec.confirmation_policy == "ALWAYS" else "NeverConfirm"
                )
            },
        }
        child_tools = set(CHILD_TOOL_NAMES) & {tool.name for tool in spec.tools}
        child_profile = None
        if child_tools:
            source = spec.runtime_contract.source_commit if spec.runtime_contract else None
            child_profile = (
                "OH_FW_V5"
                if source in V5_COMPATIBLE_SOURCE_ARCHIVES
                else "OH_FW_V4"
                if source == V4_SOURCE_COMMIT
                else "OH_FW_V3"
            )
            operations = (
                V4_CHILD_HTTP_OPERATIONS
                if child_profile in {"OH_FW_V4", "OH_FW_V5"}
                else CHILD_HTTP_OPERATIONS
            )
            if (
                child_tools != set(CHILD_TOOL_NAMES)
                or spec.runtime_contract is None
                or source
                not in {V3_SOURCE_COMMIT, V4_SOURCE_COMMIT, *V5_COMPATIBLE_SOURCE_ARCHIVES}
                or not set(operations) <= set(spec.runtime_contract.required_http_operations)
            ):
                raise self._incompatible("governed_parent_contract_required")
            # These private-to-deployment factories are lazily imported by the
            # formal creation API, rather than advertised by the base preset.
            payload["tool_module_qualnames"] = {
                name: "openhands.tools.child_conversation."
                + ("governed" if index == 0 else "queries" if index < 4 else "commands")
                for index, name in enumerate(CHILD_TOOL_NAMES)
            }
        # V6 delegation policy reaches the model through the native
        # AgentContext suffix; child conversations have no child tools.
        delegation_policy = (
            CHILD_POLICY_PROMPT_V6
            if child_tools
            else TASK_POLICY_PROMPT_V6
            if TASK_TOOL_NAMES & {tool.name for tool in spec.tools}
            else None
        )
        if delegation_policy:
            existing_suffix = agent["agent_context"].get("system_message_suffix")
            agent["agent_context"]["system_message_suffix"] = (
                f"{existing_suffix}\n\n{delegation_policy}"
                if existing_suffix
                else delegation_policy
            )
        # Conversation secrets are a native OpenHands request field.  Keep
        # these values out of Runtime manifests, image configuration, and the
        # persisted FlowWeave conversation locator.
        if request.conversation_secrets:
            # ``StartConversationRequest.secrets`` is a mapping to OpenHands
            # ``SecretSource`` instances, not raw strings.  A raw credential
            # reaches the SDK's discriminated-union validator as ``str`` and
            # makes it attempt ``pop("kind")`` on that string.  Materialize
            # the formal StaticSecret wire form at this boundary; values remain
            # request-only and are never persisted in FlowWeave state.
            payload["secrets"] = {
                name: {"kind": "StaticSecret", "value": value}
                for name, value in request.conversation_secrets.items()
            }
        if request.conversation_id is not None:
            try:
                payload["conversation_id"] = str(UUID(request.conversation_id))
            except ValueError as exc:
                raise DomainError(
                    "RUNTIME_CONVERSATION_ID_INVALID",
                    "The requested Conversation identity is invalid",
                    422,
                ) from exc
        if (
            request.execution_key.startswith("agent-workspace:")
            or request.interaction_mode == "COLLABORATION"
        ):
            # The frozen OpenHands auto-title path is not enabled for
            # every governed provider protocol. Keep title metadata isolated
            # from the Conversation/Event lifecycle and generate it once in a
            # FlowWeave worker with the binding's frozen provider selection.
            payload["autotitle"] = False
        if spec.agent_profile is not None:
            # The immutable FlowWeave Profile has already been materialized in
            # the explicit Agent payload above.  Never send agent_profile_id:
            # OpenHands would resolve it from its mutable server-side stores.
            payload["observability_metadata"] = {
                "flowweave.agent_profile_version_id": spec.agent_profile.capability_version_id,
                "flowweave.agent_profile_key": spec.agent_profile.capability_key,
                "flowweave.agent_profile_digest": spec.agent_profile.digest,
                "flowweave.agent_profile_schema_version": spec.agent_profile.schema_version,
                "flowweave.agent_profile_source_id": spec.agent_profile.source_profile_id,
                "flowweave.agent_profile_source_revision": spec.agent_profile.source_revision,
            }
        if spec.agent_definitions:
            payload["agent_definitions"] = [
                {
                    "name": definition.name,
                    "description": definition.description,
                    "model": "inherit",
                    "tools": list(definition.tools),
                    "skills": [],
                    "system_prompt": definition.system_prompt,
                    "when_to_use_examples": list(definition.when_to_use_examples),
                    "permission_mode": definition.permission_mode,
                    "max_iteration_per_run": definition.max_iteration_per_run,
                    "max_budget_per_run": definition.max_budget_per_run,
                    "condenser": {"kind": "NoOpCondenser"},
                    "metadata": {},
                }
                for definition in spec.agent_definitions
            ]
        if spec.plugins:
            payload["plugins"] = [{"source": plugin.source} for plugin in spec.plugins]
        if spec.hook_config:
            payload["hook_config"] = spec.hook_config
        if run:
            payload["initial_message"] = {
                "role": "user",
                "content": self._initial_content(request),
                "run": True,
            }
        target_base_url = request.runtime_base_url
        target_session_key = self._session_key_for_resource(request.runtime_resource_name)
        if request.git_identity is not None:
            self.workspace_git_identity(
                RuntimeHandle(
                    job_id=f"env-exec:{request.runtime_resource_name}",
                    conversation_id="",
                    runtime_resource_id=request.runtime_sandbox_id,
                    runtime_resource_name=request.runtime_resource_name,
                    workspace_root=request.workspace_root,
                ),
                identity=request.git_identity,
            )
        self._negotiate_runtime_contract(
            spec.runtime_contract,
            required_tools=(
                tuple(
                    tool.name
                    for tool in spec.tools
                    if tool.name != "FinishTool" and tool.name not in child_tools
                )
                if spec.runtime_contract is not None
                else tuple(tool.name for tool in spec.tools)
            ),
            base_url=target_base_url,
            session_api_key=target_session_key,
        )
        created = self._request(
            "POST",
            "/api/conversations",
            base_url=target_base_url,
            session_api_key=target_session_key,
            json=payload,
        )
        conversation_id = str(created.get("id") or "")
        if not conversation_id:
            raise DomainError("RUNTIME_PROTOCOL_ERROR", "Missing conversation id", 502)
        try:
            canonical_conversation_id = str(UUID(conversation_id))
        except ValueError as exc:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands returned an invalid Conversation identity",
                502,
            ) from exc
        if canonical_conversation_id != conversation_id:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands returned a non-canonical Conversation identity",
                502,
            )
        self._contracts[conversation_id] = self._output_contract(request)
        cursor_value = created.get("leaf_event_id") or created.get("last_user_message_id")
        cursor = str(cursor_value) if cursor_value else None
        job_id = f"{'env-exec' if run else 'env-chat'}:{request.runtime_resource_name}"
        handle = RuntimeHandle(
            job_id=job_id,
            conversation_id=conversation_id,
            cursor=cursor,
            runtime_resource_id=request.runtime_sandbox_id,
            runtime_resource_name=request.runtime_resource_name,
            output_contract={item["field_key"]: item for item in self._contracts[conversation_id]},
            workspace_root=request.workspace_root,
            protocol_profile=child_profile,
            llm_timeout_policy=spec.llm_timeout_policy,
        )
        created_agent = created.get("agent")
        created_agent_map = (
            cast(dict[str, object], created_agent) if isinstance(created_agent, dict) else {}
        )
        actual_llm = created_agent_map.get("llm")
        llm_matches = self._llm_diagnostic_matches(agent["llm"], actual_llm)
        self._log_llm_binding_diagnostic(
            handle,
            operation="create_run" if run else "create_idle",
            expected=agent["llm"],
            actual=actual_llm,
            matches=all(llm_matches.values()),
        )
        return handle

    def create_conversation(self, request: StartAttemptRequest) -> RuntimeHandle:
        return self._create(request, run=False)

    def _child_request(
        self, handle: RuntimeHandle, method: str, suffix: str = "", **kwargs: Any
    ) -> dict[str, Any]:
        # An unset Workspace profile is not permission to use the latest protocol.
        if handle.protocol_profile not in {"OH_FW_V3", "OH_FW_V4", "OH_FW_V5"}:
            raise DomainError(
                "RUNTIME_CHILD_UNSUPPORTED", "当前冻结 Runtime 协议不支持受治理子会话", 409
            )
        try:
            conversation_id = UUID(handle.conversation_id)
        except ValueError:
            raise child_contract_error() from None
        return self._request(
            method,
            f"/api/conversations/{conversation_id}{suffix}",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            control=method != "GET",
            native_child=True,
            timeout=kwargs.pop("timeout", 30.0),
            **kwargs,
        )

    @staticmethod
    def _child_response[T: BaseModel](
        model: type[T], value: dict[str, Any], *, outcome_unknown: bool = False
    ) -> T:
        # Pydantic validation errors may contain upstream task/token values.
        try:
            return model.model_validate(value)
        except ValidationError:
            raise child_contract_error(outcome_unknown=outcome_unknown) from None

    @staticmethod
    def _require_child_governance(handle: RuntimeHandle) -> None:
        if handle.protocol_profile not in {"OH_FW_V4", "OH_FW_V5"}:
            raise DomainError(
                "RUNTIME_CHILD_UNSUPPORTED", "当前冻结 Runtime 协议不支持子准备凭据治理", 409
            )

    def parent_conversation_configuration(self, handle: RuntimeHandle) -> NativeParentConfiguration:
        self._require_child_governance(handle)
        value = self._child_request(handle, "GET", params={"include_skills": "true"})
        result = self._child_response(NativeParentConfiguration, value)
        if result.id != UUID(handle.conversation_id):
            raise child_contract_error()
        return result

    def resolve_child_launcher(
        self, handle: RuntimeHandle, request: NativeChildLaunchRequest
    ) -> NativeChildResolution:
        self._require_child_governance(handle)
        value = self._child_request(
            handle, "POST", "/children/launcher/resolve", json=request.verifier_payload()
        )
        resolved = self._child_response(NativeChildResolution, value)
        if (
            resolved.identity.parent_conversation_id != UUID(handle.conversation_id)
            or resolved.invocation.request_digest != request.request_digest()
        ):
            raise child_contract_error()
        return resolved

    def prepare_governed_child_conversation(
        self,
        handle: RuntimeHandle,
        creation_id: UUID,
        request: NativeChildLaunchRequest,
        overrides: NativeChildPreparationOverrides,
    ) -> NativeGovernedChildPreparation:
        self._require_child_governance(handle)
        value = self._child_request(
            handle,
            "POST",
            f"/children/preparations/{creation_id}/governed",
            json={**request.preparation_payload(), "overrides": overrides.wire_payload()},
        )
        prepared = self._child_preparation_response(handle, creation_id, value, request)
        if not isinstance(prepared, NativeGovernedChildPreparation) or (
            prepared.governance_id != overrides.governance_id
        ):
            raise child_contract_error(outcome_unknown=True)
        return prepared

    def verify_child_query(
        self, handle: RuntimeHandle, request: NativeQueryRequest
    ) -> NativeQueryInvocation:
        self._require_child_governance(handle)
        value = self._child_request(
            handle, "POST", "/children/queries/verify", json=request.wire_payload()
        )
        claim = self._child_response(NativeQueryInvocation, value)
        if (
            claim.policy.parent_conversation_id != UUID(handle.conversation_id)
            or claim.query != request.query
        ):
            raise child_contract_error()
        return claim

    def query_children(
        self, handle: RuntimeHandle, request: NativeQueryRequest
    ) -> NativeQueryResult:
        self._require_child_governance(handle)
        # The platform reserves a bounded long-read slot for native wait.
        value = self._child_request(
            handle, "POST", "/children/queries", json=request.wire_payload(), timeout=35.0
        )
        expected = {
            "list": NativeListPage,
            "read": NativeReadPage,
            "wait": NativeWaitResult,
        }[request.query.operation]
        result = self._child_response(expected, value)
        snapshots = result.items if isinstance(result, NativeListPage) else [result.snapshot]
        if (isinstance(result, NativeListPage) and len(result.items) > request.query.limit) or any(
            item.parent_conversation_id != UUID(handle.conversation_id)
            or (
                request.query.conversation_id is not None
                and item.conversation_id != request.query.conversation_id
            )
            for item in snapshots
        ):
            raise child_contract_error()
        if isinstance(result, NativeReadPage) and (
            len(result.items) > request.query.limit
            or sum(len(item.text or "") for item in result.items) > request.query.max_chars
        ):
            raise child_contract_error()
        return result

    def verify_child_command(
        self, handle: RuntimeHandle, request: NativeCommandRequest
    ) -> NativeCommandInvocation:
        self._require_child_governance(handle)
        value = self._child_request(
            handle, "POST", "/children/commands/verify", json=request.wire_payload()
        )
        claim = self._child_response(NativeCommandInvocation, value)
        if (
            claim.policy.parent_conversation_id != UUID(handle.conversation_id)
            or claim.command != request.command
        ):
            raise child_contract_error()
        return claim

    def command_child(
        self, handle: RuntimeHandle, request: NativeCommandRequest
    ) -> NativeCommandResult:
        self._require_child_governance(handle)
        value = self._child_request(
            handle, "POST", "/children/commands", json=request.wire_payload()
        )
        result = self._child_response(NativeCommandResult, value, outcome_unknown=True)
        if (
            result.conversation_id != request.command.conversation_id
            or result.operation != request.command.operation
        ):
            raise child_contract_error(outcome_unknown=True)
        return result

    def send_child_message(
        self,
        handle: RuntimeHandle,
        submission_id: UUID,
        content: str,
        image_urls: tuple[str, ...] = (),
    ) -> str:
        self._require_child_governance(handle)
        parts: list[dict[str, Any]] = [{"type": "text", "text": content}]
        image_urls = self._vision_image_urls(handle, image_urls)
        if image_urls:
            parts.append({"type": "image", "image_urls": list(image_urls)})
        result = self._child_request(
            handle,
            "POST",
            "/events",
            json={
                "role": "user",
                "content": parts,
                "run": True,
                "submission_id": str(submission_id),
            },
        )
        event_id = result.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            raise child_contract_error(outcome_unknown=True)
        return event_id

    def verify_child_launcher(
        self, handle: RuntimeHandle, request: NativeChildLaunchRequest
    ) -> NativeChildInvocation:
        value = self._child_request(
            handle, "POST", "/children/launcher/verify", json=request.verifier_payload()
        )
        invocation = self._child_response(NativeChildInvocation, value)
        if (
            invocation.policy.parent_conversation_id != UUID(handle.conversation_id)
            or invocation.request_digest != request.request_digest()
        ):
            raise child_contract_error()
        return invocation

    def _child_preparation_response(
        self,
        handle: RuntimeHandle,
        creation_id: UUID,
        value: dict[str, Any],
        request: NativeChildLaunchRequest | None = None,
    ) -> NativeChildPreparation:
        prepared = self._child_response(
            NativeGovernedChildPreparation
            if handle.protocol_profile in {"OH_FW_V4", "OH_FW_V5"}
            else NativeChildPreparation,
            value,
            outcome_unknown=request is not None,
        )
        identity = prepared.receipt.identity
        if (
            identity.parent_conversation_id != UUID(handle.conversation_id)
            or identity.creation_id != creation_id
            or (request and prepared.receipt.request_digest != request.request_digest())
        ):
            raise child_contract_error(outcome_unknown=request is not None)
        return prepared

    def prepare_child_conversation(
        self, handle: RuntimeHandle, creation_id: UUID, request: NativeChildLaunchRequest
    ) -> NativeChildPreparation:
        value = self._child_request(
            handle,
            "POST",
            f"/children/preparations/{creation_id}",
            json=request.preparation_payload(),
        )
        return self._child_preparation_response(handle, creation_id, value, request)

    def read_child_preparation(
        self, handle: RuntimeHandle, creation_id: UUID
    ) -> NativeChildPreparation | None:
        try:
            value = self._child_request(handle, "GET", f"/children/preparations/{creation_id}")
        except DomainError as exc:
            if (
                exc.code == "RUNTIME_CHILD_REQUEST_REJECTED"
                and exc.details.get("status_code") == 404
            ):
                return None
            raise
        return self._child_preparation_response(handle, creation_id, value)

    def release_child_conversation(
        self, handle: RuntimeHandle, creation_id: UUID, request: NativeChildLaunchRequest
    ) -> NativeChildPreparation:
        value = self._child_request(
            handle,
            "POST",
            f"/children/preparations/{creation_id}/release",
            json=request.preparation_payload(),
        )
        return self._child_preparation_response(handle, creation_id, value, request)

    def child_conversation_configuration(self, handle: RuntimeHandle) -> NativeChildConfiguration:
        value = self._child_request(handle, "GET", params={"include_skills": "true"})
        configuration = self._child_response(NativeChildConfiguration, value)
        if configuration.id != UUID(handle.conversation_id):
            raise child_contract_error()
        return configuration

    def conversation_secret_names(self, handle: RuntimeHandle) -> frozenset[str]:
        """Read names only from the identity-checked native Conversation state."""

        registry = self._conversation_state(handle, timeout=3.0).get("secret_registry")
        sources = registry.get("secret_sources") if isinstance(registry, dict) else None
        return frozenset(sources) if isinstance(sources, dict) else frozenset()

    def update_conversation_secrets(
        self,
        handle: RuntimeHandle,
        secrets: dict[str, str],
        *,
        descriptions: dict[str, str] | None = None,
    ) -> None:
        """Use OpenHands' additive secret update endpoint without persisting values."""

        if descriptions:
            info = self._request(
                "GET",
                "/server_info",
                base_url=self._base_url_for_handle(handle),
                session_api_key=self._session_key_for_handle(handle),
            )
            if "conversation_dynamic_context_v1" not in info.get("capabilities", []):
                raise DomainError(
                    "AGENT_CREDENTIAL_CONTEXT_UNSUPPORTED",
                    "当前运行环境尚不支持认证目录同步，请升级运行环境后重试；认证同步状态未更新。",
                    409,
                )
        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/secrets",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={
                "secrets": {
                    name: {
                        "kind": "StaticSecret",
                        "value": value,
                        **(
                            {"description": descriptions[name]}
                            if descriptions and name in descriptions
                            else {}
                        ),
                    }
                    for name, value in secrets.items()
                }
            },
        )

    def conversation_title(self, handle: RuntimeHandle) -> str | None:
        title = self._conversation_state(handle).get("title")
        return title.strip() if isinstance(title, str) and title.strip() else None

    def rename_conversation(self, handle: RuntimeHandle, title: str) -> None:
        self._request(
            "PATCH",
            f"/api/conversations/{handle.conversation_id}",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={"title": title},
        )

    def delete_conversation(self, handle: RuntimeHandle) -> None:
        self._request(
            "DELETE",
            f"/api/conversations/{handle.conversation_id}",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
        )

    def start(self, request: StartAttemptRequest) -> RuntimeHandle:
        return self._create(request, run=True)

    @staticmethod
    def _formal_identity(value: object, *, field: str, required: bool) -> str | None:
        if value is None and not required:
            return None
        if (
            not isinstance(value, str)
            or not value
            or len(value) > 200
            or (
                not (field == "parent_id" and value == "__root__")
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}", value) is None
            )
        ):
            raise DomainError(
                "RUNTIME_EVENT_IDENTITY_INVALID",
                "OpenHands returned an invalid formal event identity",
                502,
                {"field": field},
            )
        return value

    @staticmethod
    def _llm_response_id(value: object) -> str | None:
        """Return the opaque native LLM response correlation key."""
        if value is None:
            return None
        # OpenHands declares EventID as a plain string alias. Provider response
        # IDs are correlation values, not event-tree identities.
        if not isinstance(value, str):
            raise DomainError(
                "RUNTIME_EVENT_IDENTITY_INVALID",
                "OpenHands returned an invalid LLM response identity",
                502,
                {"field": "llm_response_id"},
            )
        return value

    @classmethod
    def _event_identity(
        cls, item: dict[str, Any]
    ) -> tuple[str, str | None, str | None, str | None]:
        event_id = cls._formal_identity(item.get("id"), field="id", required=True)
        assert event_id is not None
        return (
            event_id,
            cls._formal_identity(item.get("parent_id"), field="parent_id", required=False),
            cls._formal_identity(item.get("action_id"), field="action_id", required=False),
            cls._formal_identity(item.get("tool_call_id"), field="tool_call_id", required=False),
        )

    def _record_formal_read_bulkhead_metrics(self) -> None:
        """Publish aggregate bulkhead pressure without Runtime-identifying labels."""

        metrics = current_metrics()
        if metrics is None:
            return
        with self._formal_read_slots_lock:
            active = sum(self._formal_read_active.values())
            generations = len(self._formal_read_slots)
        metrics.gauge("flowweave_runtime_formal_read_active", active)
        metrics.gauge(
            "flowweave_runtime_formal_read_capacity",
            generations * self.settings.runtime_read_per_runtime_concurrency,
        )
        metrics.gauge("flowweave_runtime_formal_read_generations", generations)

    @contextmanager
    def _formal_read_bulkhead(self, handle: RuntimeHandle) -> Iterator[None]:
        # A native-only caller also gets one total budget. Nested calls cannot
        # renew the API deadline or the enclosing formal operation's deadline.
        with formal_read_budget(self.settings.runtime_event_read_timeout_seconds):
            with self._formal_read_admission(handle):
                yield

    @contextmanager
    def _formal_read_admission(self, handle: RuntimeHandle) -> Iterator[None]:
        """Bound formal state reads for one Runtime generation.

        The key is the generation-scoped Runtime URL, never a Conversation ID,
        so metrics/logs do not gain high-cardinality or user-visible labels.
        Nested formal reads for the same Runtime are reentrant and consume one
        slot, rather than self-deadlocking readiness/availability checks.
        """

        key = self._base_url_for_handle(handle)
        depths = cast(
            dict[str, int] | None,
            getattr(self._formal_read_depth, "depths", None),
        )
        if depths is None:
            depths = {}
            self._formal_read_depth.depths = depths
        depth = int(depths.get(key, 0))
        if depth:
            depths[key] = depth + 1
            try:
                yield
            finally:
                remaining = int(depths[key]) - 1
                if remaining:
                    depths[key] = remaining
                else:
                    depths.pop(key, None)
            return
        with self._formal_read_slots_lock:
            slot = self._formal_read_slots.get(key)
            if slot is None:
                slot = threading.BoundedSemaphore(
                    self.settings.runtime_read_per_runtime_concurrency
                )
                self._formal_read_slots[key] = slot
        remaining = hydration_time_left()
        slot_timeout = self.settings.runtime_read_slot_timeout_seconds
        if remaining is not None:
            slot_timeout = min(slot_timeout, remaining)
        wait_started = time.monotonic()
        acquired = slot.acquire(timeout=slot_timeout)
        if metrics := current_metrics():
            metrics.observe_operation(
                "runtime.formal_read.admission_wait",
                time.monotonic() - wait_started,
                outcome="ok" if acquired else "saturated",
            )
        if not acquired:
            hydration_time_left()
            if metrics := current_metrics():
                metrics.increment("flowweave_runtime_read_bulkhead_saturated_total")
            self._record_formal_read_bulkhead_metrics()
            raise DomainError(
                "RUNTIME_READ_PER_RUNTIME_SATURATED",
                "This Runtime has too many active formal reads; retry shortly",
                503,
                {"outcome_unknown": False},
            )
        depths[key] = 1
        with self._formal_read_slots_lock:
            self._formal_read_active[key] = self._formal_read_active.get(key, 0) + 1
        self._record_formal_read_bulkhead_metrics()
        started_at = time.monotonic()
        outcome = "error"
        try:
            hydration_time_left()
            yield
            hydration_time_left()
            outcome = "ok"
        finally:
            depths.pop(key, None)
            with self._formal_read_slots_lock:
                remaining_active = self._formal_read_active.get(key, 1) - 1
                if remaining_active:
                    self._formal_read_active[key] = remaining_active
                else:
                    self._formal_read_active.pop(key, None)
            slot.release()
            self._record_formal_read_bulkhead_metrics()
            if metrics := current_metrics():
                metrics.observe_operation(
                    "runtime.formal_read.slot_duration",
                    time.monotonic() - started_at,
                    outcome=outcome,
                )

    @contextmanager
    def _auxiliary_read_bulkhead(self, handle: RuntimeHandle) -> Iterator[None]:
        """Run one low-priority display read per Runtime generation.

        These projections may be retried by a browser as a session surface
        settles. They deliberately never consume the formal event-read lane;
        on contention the caller receives a bounded 503 instead of adding
        another blocked OpenHands HTTP request.
        """

        key = self._base_url_for_handle(handle)
        depths = getattr(self._auxiliary_read_depth, "depths", None)
        if depths is None:
            depths = {}
            self._auxiliary_read_depth.depths = depths
        if key in depths:
            depths[key] += 1
            try:
                yield
            finally:
                remaining = int(depths[key]) - 1
                if remaining:
                    depths[key] = remaining
                else:
                    depths.pop(key, None)
            return
        with self._auxiliary_read_slots_lock:
            slot = self._auxiliary_read_slots.get(key)
            if slot is None:
                slot = threading.BoundedSemaphore(1)
                self._auxiliary_read_slots[key] = slot
        if not slot.acquire(timeout=self.settings.runtime_auxiliary_read_slot_timeout_seconds):
            if metrics := current_metrics():
                metrics.increment("flowweave_runtime_auxiliary_read_saturated_total")
            raise DomainError(
                "RUNTIME_AUXILIARY_READ_SATURATED",
                "This Runtime is busy with an auxiliary display read; retry shortly",
                503,
                {"outcome_unknown": False},
            )
        depths[key] = 1
        try:
            yield
        finally:
            depths.pop(key, None)
            slot.release()

    @contextmanager
    def _background_search_bulkhead(self, handle: RuntimeHandle) -> Iterator[None]:
        """Allow one short, low-priority event search per Runtime generation."""

        key = self._base_url_for_handle(handle)
        with self._background_search_slots_lock:
            slot = self._background_search_slots.get(key)
            if slot is None:
                slot = threading.BoundedSemaphore(
                    self.settings.runtime_background_search_per_runtime_concurrency
                )
                self._background_search_slots[key] = slot
        # A complete background scan queues behind the existing search rather
        # than failing after the former 0.1-second deadline. It remains bounded
        # so a lost Runtime request cannot strand the Worker indefinitely.
        if not slot.acquire(timeout=self.settings.runtime_background_search_slot_timeout_seconds):
            if metrics := current_metrics():
                metrics.increment("flowweave_runtime_background_search_bulkhead_saturated_total")
            raise DomainError(
                "RUNTIME_BACKGROUND_SEARCH_QUEUE_TIMEOUT",
                "Background conversation search waited too long for its Runtime",
                503,
                {"outcome_unknown": False},
            )
        try:
            yield
        finally:
            slot.release()

    def _yield_background_search_to_formal_reads(self, handle: RuntimeHandle) -> None:
        """Keep the next low-priority search page behind active hydration reads."""

        key = self._base_url_for_handle(handle)
        while True:
            hydration_time_left()
            with self._formal_read_slots_lock:
                if not self._formal_read_active.get(key, 0):
                    return
            # At most one short search request is in flight. Once it returns,
            # yield between pages until browser hydration drains instead of
            # adding another native EventLog request.
            time.sleep(0.025)

    def _conversation_state(
        self, handle: RuntimeHandle, *, timeout: float | None = None
    ) -> dict[str, Any]:
        try:
            expected_id = str(UUID(handle.conversation_id))
        except ValueError as exc:
            raise DomainError(
                "RUNTIME_CONVERSATION_ID_INVALID",
                "The OpenHands Conversation locator is invalid",
                409,
            ) from exc
        if expected_id != handle.conversation_id:
            raise DomainError(
                "RUNTIME_CONVERSATION_ID_INVALID",
                "The OpenHands Conversation locator is not canonical",
                409,
            )
        request_options: dict[str, Any] = {"timeout": timeout} if timeout is not None else {}
        state = self._request(
            "GET",
            f"/api/conversations/{handle.conversation_id}",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            **request_options,
        )
        if str(state.get("id") or "") != handle.conversation_id:
            raise DomainError(
                "RUNTIME_CONVERSATION_IDENTITY_DRIFT",
                "OpenHands returned a different Conversation identity",
                409,
                {"conversation_id": handle.conversation_id},
            )
        raw_workspace = state.get("workspace")
        workspace = cast(dict[str, Any], raw_workspace) if isinstance(raw_workspace, dict) else {}
        working_dir_raw = workspace.get("working_dir")
        working_dir = PurePosixPath(working_dir_raw) if isinstance(working_dir_raw, str) else None
        workspace_roots = (
            self._validated_workspace_root(handle.workspace_root),
            PurePosixPath("/runtime/workspace/nodes"),
        )
        if (
            workspace.get("kind") != "LocalWorkspace"
            or working_dir is None
            or not working_dir.is_absolute()
            or ".." in working_dir.parts
            or not any(working_dir.is_relative_to(root) for root in workspace_roots)
        ):
            raise DomainError(
                "RUNTIME_WORKSPACE_IDENTITY_DRIFT",
                "The reloaded Conversation is not bound to the FlowRun workspace",
                409,
                {"conversation_id": handle.conversation_id},
            )
        expected_persistence = str(
            PurePosixPath("/runtime/state/conversations") / UUID(handle.conversation_id).hex
        )
        if state.get("persistence_dir") != expected_persistence:
            raise DomainError(
                "RUNTIME_PERSISTENCE_IDENTITY_DRIFT",
                "The reloaded Conversation is not bound to external OpenHands state",
                409,
                {"conversation_id": handle.conversation_id},
            )
        return state

    @staticmethod
    def _conversation_runtime_info(data: dict[str, Any]) -> RuntimeConversationRuntime:
        raw_status = data.get("runtime_status")
        raw_can_resume = data.get("can_resume")
        if raw_status not in {
            "available",
            "starting",
            "missing",
            "ownership_lost",
            "error",
        } or not isinstance(raw_can_resume, bool):
            raise DomainError(
                "RUNTIME_CONVERSATION_RUNTIME_INVALID",
                "OpenHands returned an invalid Conversation Runtime state",
                502,
            )
        raw_error = data.get("runtime_error")
        error_code: str | None = None
        if raw_error is not None:
            if not isinstance(raw_error, dict):
                raise DomainError(
                    "RUNTIME_CONVERSATION_RUNTIME_INVALID",
                    "OpenHands returned an invalid Conversation Runtime state",
                    502,
                )
            candidate = raw_error.get("code")
            if isinstance(candidate, str) and _SAFE_DIAGNOSTIC_TOKEN.fullmatch(candidate):
                error_code = candidate
        return RuntimeConversationRuntime(
            status=cast(
                Literal["available", "starting", "missing", "ownership_lost", "error"], raw_status
            ),
            can_resume=raw_can_resume,
            error_code=error_code,
        )

    def _supports_conversation_runtime_routes(self, handle: RuntimeHandle) -> bool:
        """Discover the formal capability before using its optional new routes.

        Existing frozen Runtime images remain readable even though their
        contracts predate this capability. New contracts require it during
        startup; the discovery fallback here prevents a control-plane rollout
        from reclassifying historical conversations as missing.
        """

        base_url = self._base_url_for_handle(handle)
        cached = self._conversation_runtime_route_support.get(base_url)
        if cached is not None:
            return cached
        server_info = self._request(
            "GET",
            "/server_info",
            base_url=base_url,
            session_api_key=self._session_key_for_handle(handle),
        )
        raw_capabilities = server_info.get("capabilities")
        if not isinstance(raw_capabilities, list) or any(
            not isinstance(value, str) or not value for value in raw_capabilities
        ):
            raise DomainError(
                "RUNTIME_SERVER_CAPABILITIES_INVALID",
                "OpenHands returned invalid Server capabilities",
                502,
            )
        capabilities = cast(list[str], raw_capabilities)
        if len(capabilities) != len(set(capabilities)):
            raise DomainError(
                "RUNTIME_SERVER_CAPABILITIES_INVALID",
                "OpenHands returned invalid Server capabilities",
                502,
            )
        supported = "conversation_runtime_routes_v1" in capabilities
        self._conversation_runtime_route_support[base_url] = supported
        return supported

    def conversation_runtime(self, handle: RuntimeHandle) -> RuntimeConversationRuntime:
        """Read formal Conversation Runtime availability without taking ownership."""

        with self._formal_read_bulkhead(handle):
            return self._conversation_runtime(handle)

    def _conversation_runtime(self, handle: RuntimeHandle) -> RuntimeConversationRuntime:
        data = self._request(
            "GET",
            f"/api/conversations/{handle.conversation_id}/runtime",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS,
        )
        return self._conversation_runtime_info(data)

    def reprovision_conversation_runtime(self, handle: RuntimeHandle) -> RuntimeConversationRuntime:
        """Expose the formal route without making FlowWeave own its lifecycle.

        FlowWeave deliberately does not invoke this as a recovery strategy:
        the Runtime Provider owns generation replacement, and invoking the
        upstream Docker-specific action would violate that boundary.
        """

        data = self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/runtime/reprovision",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS,
        )
        return self._conversation_runtime_info(data)

    def reload_conversation(
        self,
        handle: RuntimeHandle,
        *,
        expected: RuntimeConversationIdentity | None = None,
    ) -> RuntimeConversationIdentity:
        """Hydrate one persisted Conversation by its original OpenHands identity."""

        with self._formal_read_bulkhead(handle):
            return self._reload_conversation(handle, expected=expected)

    def _reload_conversation(
        self,
        handle: RuntimeHandle,
        *,
        expected: RuntimeConversationIdentity | None = None,
    ) -> RuntimeConversationIdentity:
        if expected is not None and expected.conversation_id != handle.conversation_id:
            raise DomainError(
                "RUNTIME_RELOAD_IDENTITY_MISMATCH",
                "The reload probe targets a different OpenHands Conversation",
                409,
                {"conversation_id": handle.conversation_id},
            )
        state = self._conversation_state(handle)
        leaf_event_id = self._formal_identity(
            state.get("leaf_event_id"), field="leaf_event_id", required=False
        )
        probe_event_id = (
            expected.event_id
            if expected is not None and expected.event_id is not None
            else leaf_event_id
        )
        event: dict[str, Any] | None = None
        if probe_event_id is not None:
            try:
                event = self._request(
                    "GET",
                    f"/api/conversations/{handle.conversation_id}/events/{probe_event_id}",
                    base_url=self._base_url_for_handle(handle),
                    session_api_key=self._session_key_for_handle(handle),
                )
            except DomainError as exc:
                # A restored Conversation can retain a non-tree terminal
                # ConversationErrorEvent as ``leaf_event_id``.  The native
                # state route has already loaded the Conversation, but that
                # artifact is intentionally unavailable from the per-event
                # route.  For ordinary history reads, use the latest formal
                # event window instead of treating the whole Conversation as
                # missing.  Strict callers that supplied an expected identity
                # keep their fail-closed behavior.
                if exc.code != "RUNTIME_CONVERSATION_MISSING" or expected is not None:
                    raise
                probe_event_id = None
            if event is not None and str(event.get("id") or "") != probe_event_id:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_DRIFT",
                    "OpenHands reloaded a different event identity",
                    409,
                    {"conversation_id": handle.conversation_id},
                )
        if probe_event_id is None:
            page = self._request(
                "GET",
                f"/api/conversations/{handle.conversation_id}/events/search",
                base_url=self._base_url_for_handle(handle),
                session_api_key=self._session_key_for_handle(handle),
                params={"limit": 1, "sort_order": "TIMESTAMP_DESC"},
            )
            raw_items = page.get("items")
            if not isinstance(raw_items, list) or any(
                not isinstance(item, dict) for item in cast(list[object], raw_items)
            ):
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "OpenHands returned an invalid event identity page",
                    502,
                )
            if raw_items:
                event = cast(dict[str, Any], raw_items[0])

        event_identity = self._event_identity(event) if event is not None else None
        raw_workspace = cast(dict[str, Any], state["workspace"])
        identity = RuntimeConversationIdentity(
            conversation_id=handle.conversation_id,
            workspace_working_dir=str(raw_workspace["working_dir"]),
            persistence_dir=str(state["persistence_dir"]),
            event_id=event_identity[0] if event_identity is not None else None,
            parent_id=event_identity[1] if event_identity is not None else None,
            action_id=event_identity[2] if event_identity is not None else None,
            tool_call_id=event_identity[3] if event_identity is not None else None,
        )
        if expected is not None and identity != expected:
            raise DomainError(
                "RUNTIME_RELOAD_IDENTITY_MISMATCH",
                "The original OpenHands Conversation or event identity did not survive reload",
                409,
                {"conversation_id": handle.conversation_id},
            )
        return identity

    @staticmethod
    def _text_content(value: object) -> str:
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            item = cast(dict[str, object], value)
            text = item.get("text")
            if isinstance(text, str):
                return text
            return OpenHandsRuntime._text_content(item.get("content"))
        if not isinstance(value, list):
            return ""
        values: list[str] = []
        for raw in cast(list[object], value):
            if isinstance(raw, dict):
                item = cast(dict[str, object], raw)
                text = item.get("text")
                if isinstance(text, str):
                    values.append(text)
        return "\n".join(values)

    @classmethod
    def _event_text(cls, item: dict[str, Any]) -> str:
        kind = str(item.get("kind") or "")
        if kind == "ConversationErrorEvent":
            # This is the formal OpenHands top-level failure event.  It is not
            # a model response, but suppressing its detail leaves a completed
            # failed turn indistinguishable from a missing response.
            detail = item.get("detail")
            return detail[:20_000] if isinstance(detail, str) else ""
        if kind == "AgentErrorEvent":
            # AgentErrorEvent is used for tool-scaffold failures, including the
            # synthetic observation OpenHands writes when a tool is interrupted
            # by an explicit user pause.  Preserve its formal error text rather
            # than turning it into an empty, generic UI failure.
            error = item.get("error")
            return error[:20_000] if isinstance(error, str) else ""
        if kind == "MessageEvent":
            message = item.get("llm_message")
            if isinstance(message, dict):
                return cls._text_content(cast(dict[str, object], message).get("content"))
        if kind == "ActionEvent":
            action = item.get("action")
            if isinstance(action, dict):
                action_item = cast(dict[str, object], action)
                if str(action_item.get("kind") or "") == "FinishAction":
                    return cls._text_content(action_item.get("message"))
                if str(action_item.get("kind") or "") == "ThinkAction":
                    # ThinkAction's user-facing progress is part of the
                    # formal native action payload, not the provider thought
                    # channel. Prefer it so it remains available even when
                    # an LLM returns no top-level commentary text.
                    return cls._text_content(action_item.get("thought"))
            # ActionEvent owns visible commentary at the event level. The
            # nested action contains tool arguments, not the model thought.
            return cls._text_content(item.get("thought"))
        if kind == "ObservationEvent":
            observation = item.get("observation")
            if isinstance(observation, dict):
                observation_item = cast(dict[str, object], observation)
                # FinishAction.message is the one formal user-facing final
                # response. FinishObservation only confirms execution of the
                # built-in finish tool, so projecting its echoed content would
                # render the same assistant reply twice. Keep the observation's
                # formal identities and event name, but no visible body.
                if str(observation_item.get("kind") or "") == "FinishObservation":
                    return ""
                value = observation_item.get("content") or observation_item.get("message")
                return cls._text_content(value)
            value = item.get("content") or item.get("message")
            return cls._text_content(value)
        return ""

    @classmethod
    def _event_type(cls, item: dict[str, Any]) -> RuntimeEventType:
        kind = str(item.get("kind") or "")
        if kind == "CondensationRequest":
            return "CONDENSATION_REQUESTED"
        if kind == "Condensation":
            return "CONDENSATION_COMPLETED"
        if kind == "SecurityAnalysisEvent":
            return "SECURITY_ANALYSIS"
        if kind == "MessageEvent":
            return "MESSAGE"
        if kind == "ActionEvent":
            action = item.get("action")
            action_kind = (
                str(cast(dict[str, object], action).get("kind") or "")
                if isinstance(action, dict)
                else ""
            )
            if action_kind == "FinishAction":
                return "COMPLETED"
            return "THOUGHT" if action_kind == "ThinkAction" else "TOOL_CALL"
        if kind == "ObservationEvent":
            return "TOOL_RESULT"
        if "error" in kind.lower():
            return "ERROR"
        return "STATE"

    @classmethod
    def _security_analysis(cls, item: dict[str, Any]) -> dict[str, Any]:
        """Project only the formal, non-sensitive SecurityAnalysisEvent fields."""

        def label(field: str) -> str:
            value = item.get(field)
            if (
                not isinstance(value, str)
                or not value
                or len(value) > 200
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}", value) is None
            ):
                raise DomainError(
                    "RUNTIME_SECURITY_ANALYSIS_PROTOCOL_DRIFT",
                    "OpenHands SecurityAnalysisEvent metadata is invalid",
                    502,
                    {"field": field},
                )
            return value

        raw_risks = item.get("risks")
        if not isinstance(raw_risks, dict):
            raise DomainError(
                "RUNTIME_SECURITY_ANALYSIS_PROTOCOL_DRIFT",
                "OpenHands SecurityAnalysisEvent risks are invalid",
                502,
            )
        risks: list[dict[str, str]] = []
        for raw_action_id, raw_risk in raw_risks.items():
            try:
                action_id = cls._formal_identity(
                    raw_action_id,
                    field="action_id",
                    required=True,
                )
            except DomainError as exc:
                raise DomainError(
                    "RUNTIME_SECURITY_ANALYSIS_PROTOCOL_DRIFT",
                    "OpenHands SecurityAnalysisEvent action identity is invalid",
                    502,
                ) from exc
            if action_id is None or raw_risk not in {"UNKNOWN", "LOW", "MEDIUM", "HIGH"}:
                raise DomainError(
                    "RUNTIME_SECURITY_ANALYSIS_PROTOCOL_DRIFT",
                    "OpenHands SecurityAnalysisEvent risk is invalid",
                    502,
                )
            risks.append({"action_id": action_id, "security_risk": raw_risk})
        risks.sort(key=lambda risk: risk["action_id"])
        return {
            "analyzer": label("analyzer"),
            "policy": label("policy"),
            "risks": risks,
        }

    @classmethod
    def _critic_result(cls, item: dict[str, Any]) -> dict[str, Any] | None:
        raw = item.get("critic_result")
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise DomainError(
                "RUNTIME_CRITIC_PROTOCOL_DRIFT",
                "OpenHands Critic result is not an object",
                502,
            )
        value = cast(dict[str, Any], raw)
        score = value.get("score")
        if (
            isinstance(score, bool)
            or not isinstance(score, int | float)
            or not math.isfinite(float(score))
            or not 0.0 <= float(score) <= 1.0
        ):
            raise DomainError(
                "RUNTIME_CRITIC_PROTOCOL_DRIFT",
                "OpenHands Critic score is invalid",
                502,
            )
        raw_message = value.get("message")
        if raw_message is not None and not isinstance(raw_message, str):
            raise DomainError(
                "RUNTIME_CRITIC_PROTOCOL_DRIFT",
                "OpenHands Critic message is invalid",
                502,
            )
        return {
            "score": float(score),
            "message": redact_secret_text(raw_message[:2000])
            if isinstance(raw_message, str)
            else None,
        }

    @classmethod
    def _goal_status(cls, item: dict[str, Any]) -> dict[str, Any] | None:
        if item.get("kind") != "ConversationStateUpdateEvent" or item.get("key") != "goal":
            return None
        raw = item.get("value")
        if not isinstance(raw, dict):
            raise DomainError(
                "RUNTIME_GOAL_PROTOCOL_DRIFT",
                "OpenHands Goal status is not an object",
                502,
            )
        value = cast(dict[str, Any], raw)
        status = str(value.get("status") or "")
        iteration = value.get("iteration")
        max_iterations = value.get("max_iterations")
        objective = value.get("objective")
        if (
            status not in {"running", "complete", "capped", "interrupted"}
            or not isinstance(value.get("active"), bool)
            or isinstance(iteration, bool)
            or not isinstance(iteration, int)
            or iteration < 0
            or isinstance(max_iterations, bool)
            or not isinstance(max_iterations, int)
            or max_iterations < 1
            or not isinstance(objective, str)
            or not objective.strip()
        ):
            raise DomainError(
                "RUNTIME_GOAL_PROTOCOL_DRIFT",
                "OpenHands Goal status contains invalid fields",
                502,
            )
        verdict = value.get("verdict")
        safe_verdict: dict[str, Any] | None = None
        if verdict is not None:
            if not isinstance(verdict, dict):
                raise DomainError(
                    "RUNTIME_GOAL_PROTOCOL_DRIFT",
                    "OpenHands Goal verdict is invalid",
                    502,
                )
            verdict_value = cast(dict[str, Any], verdict)
            score = verdict_value.get("score")
            if (
                isinstance(score, bool)
                or not isinstance(score, int | float)
                or not math.isfinite(float(score))
                or not 0.0 <= float(score) <= 1.0
                or not isinstance(verdict_value.get("complete"), bool)
            ):
                raise DomainError(
                    "RUNTIME_GOAL_PROTOCOL_DRIFT",
                    "OpenHands Goal verdict contains invalid fields",
                    502,
                )
            safe_verdict = {
                "score": float(score),
                "complete": verdict_value["complete"],
                "missing": redact_secret_text(str(verdict_value.get("missing") or "")[:2000]),
            }
        return {
            "active": value["active"],
            "status": status,
            "iteration": iteration,
            "max_iterations": max_iterations,
            "objective": redact_secret_text(objective[:20_000]),
            "verdict": safe_verdict,
        }

    @classmethod
    def _safe_event_detail(cls, value: object, *, depth: int = 0) -> object:
        if depth >= 6:
            return "[truncated]"
        if isinstance(value, dict):
            return redact_secret_value(
                {
                    str(key): cls._safe_event_detail(child, depth=depth + 1)
                    for key, child in list(cast(dict[object, object], value).items())[:100]
                },
                depth=depth,
            )
        if isinstance(value, list):
            sequence = cast(list[object], value)
            return [cls._safe_event_detail(item, depth=depth + 1) for item in sequence[:100]]
        if isinstance(value, str):
            return redact_secret_text(value[:20_000])
        return (
            value
            if value is None or isinstance(value, int | float | bool)
            else redact_secret_text(str(value))
        )

    @staticmethod
    def _condensation_failure_classification(detail: str) -> dict[str, object]:
        """Return a stable, non-sensitive category for native condenser failures.

        OpenHands 1.47 currently emits ``NoCondensationAvailableException``
        with a human-readable detail rather than a structured reason.  Restrict
        this compatibility mapping to that one formal error code and never
        expose the source detail, which can contain a provider exception.
        """

        if detail.startswith("Cannot condense 0 events") or detail.startswith(
            "Unable to compute forgotten events"
        ):
            reason = "no_eligible_events"
        elif detail.startswith(
            "Cannot apply condensation: events forgotten below minimum progress"
        ):
            reason = "insufficient_progress"
        elif detail.startswith("Summarization LLM call failed:"):
            reason = "summary_model_failed"
        else:
            reason = "unknown"
        return {
            "kind": "condensation",
            "reason": reason,
            "retryable": False,
        }

    @staticmethod
    def _structured_finish_annotation_ids(item: dict[str, Any]) -> list[str] | None:
        tool_call = item.get("tool_call")
        if not isinstance(tool_call, dict):
            return None
        arguments: Any = cast(dict[str, Any], tool_call).get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                return None
        if not isinstance(arguments, dict):
            return None
        raw_ids: Any = cast(dict[str, Any], arguments).get("collaboration_annotation_ids")
        if not isinstance(raw_ids, list):
            return None
        annotation_ids: list[str] = []
        for value in cast(list[Any], raw_ids):
            if not isinstance(value, str):
                return None
            annotation_id = value.strip()
            if not annotation_id or len(annotation_id) > 200:
                return None
            if annotation_id not in annotation_ids:
                annotation_ids.append(annotation_id)
        return annotation_ids

    @classmethod
    def _event_payload(cls, item: dict[str, Any]) -> dict[str, Any]:
        kind = str(item.get("kind") or "UNKNOWN")
        event_text = cls._event_text(item)
        source = item.get("source")
        if kind == "MessageEvent":
            message = item.get("llm_message")
            role = (
                str(cast(dict[str, object], message).get("role") or "").lower()
                if isinstance(message, dict)
                else ""
            )
            # The initial bootstrap input can be recorded as an environment
            # event. Do not apply that role fallback to the native empty-response
            # recovery nudge: it is a silent runtime control signal, not user
            # input, even when OpenHands assigns its LLM message a user role.
            if (
                str(source or "").lower() not in {"user", "human", "assistant", "agent"}
                and role in {"user", "human", "assistant", "agent"}
                and event_text != _EMPTY_RESPONSE_CORRECTIVE_NUDGE
            ):
                source = role
        payload: dict[str, Any] = {
            "source_type": kind,
            "source": source,
            "content": redact_secret_text(event_text),
        }
        instruction = item.get("parent_instruction")
        if instruction is not None:
            try:
                payload["parent_instruction"] = NativeChildInstructionSource.model_validate(
                    instruction
                ).model_dump(mode="json")
            except ValueError:
                raise child_contract_error() from None
            sender = item.get("sender")
            if isinstance(sender, str):
                payload["sender"] = sender
        timestamp = item.get("timestamp")
        if isinstance(timestamp, str) and timestamp:
            payload["timestamp"] = timestamp[:80]
        if kind == "ActionEvent":
            action = item.get("action")
            native_think = (
                cls._text_content(cast(dict[str, object], action).get("thought"))
                if isinstance(action, dict)
                and str(cast(dict[str, object], action).get("kind") or "") == "ThinkAction"
                else ""
            )
            thought = redact_secret_text(
                (native_think or cls._text_content(item.get("thought")))[:20_000]
            )
            if thought:
                payload["thought"] = thought
            summary = item.get("summary")
            if isinstance(summary, str) and summary:
                payload["summary"] = redact_secret_text(summary[:2_000])
        if kind in {"ActionEvent", "ObservationEvent"}:
            action_id = cls._formal_identity(
                item.get("id") if kind == "ActionEvent" else item.get("action_id"),
                field="action_id",
                required=False,
            )
            tool_call_id = cls._formal_identity(
                item.get("tool_call_id"), field="tool_call_id", required=False
            )
            if action_id is not None:
                payload["action_id"] = action_id
            if tool_call_id is not None:
                payload["tool_call_id"] = tool_call_id
            tool_name = item.get("tool_name")
            if isinstance(tool_name, str) and tool_name:
                payload["tool_name"] = tool_name[:200]
        if kind == "ActionEvent":
            llm_response_id = cls._llm_response_id(item.get("llm_response_id"))
            if llm_response_id is not None:
                payload["llm_response_id"] = llm_response_id
            security_risk = item.get("security_risk")
            if isinstance(security_risk, str) and security_risk in {
                "UNKNOWN",
                "LOW",
                "MEDIUM",
                "HIGH",
            }:
                payload["security_risk"] = security_risk
        parent_id = cls._formal_identity(item.get("parent_id"), field="parent_id", required=False)
        if parent_id is not None:
            payload["parent_id"] = parent_id
        critic_result = cls._critic_result(item)
        if critic_result is not None:
            payload["critic_result"] = critic_result
        goal_status = cls._goal_status(item)
        if goal_status is not None:
            payload["goal_status"] = goal_status
        goal_followup = item.get("_flowweave_goal_followup")
        if isinstance(goal_followup, dict):
            payload["goal_followup"] = goal_followup
        if kind == "CondensationRequest":
            payload["event_name"] = kind
        elif kind == "Condensation":
            payload.update(
                {
                    "event_name": kind,
                    "forgotten_event_ids": sorted(
                        str(value) for value in item.get("forgotten_event_ids", [])
                    ),
                    "summary": cls._safe_event_detail(item.get("summary")),
                    "summary_offset": item.get("summary_offset"),
                    "llm_response_id": item.get("llm_response_id"),
                }
            )
        elif kind == "SecurityAnalysisEvent":
            # Native analyzer details can contain arbitrary rationale or
            # provider data. Preserve only the formal action IDs and verdicts.
            payload.update(
                {
                    "event_name": kind,
                    "security_analysis": cls._security_analysis(item),
                }
            )
        elif kind in {"ConversationErrorEvent", "AgentErrorEvent"}:
            payload["event_name"] = kind
            code = item.get("code")
            if isinstance(code, str):
                safe_code = cls._safe_error_code(code)
                if safe_code is not None:
                    payload["error_code"] = safe_code
            if code == "NoCondensationAvailableException":
                # Do not return a provider exception, request excerpt, endpoint,
                # or stack embedded in the native condenser detail.  The formal
                # error code plus this bounded category remains auditable.
                payload["content"] = "Context condensation did not complete."
                payload["classification"] = cls._condensation_failure_classification(event_text)
            else:
                classification = item.get("classification")
                if isinstance(classification, dict):
                    payload["classification"] = cls._safe_event_detail(
                        cast(dict[str, Any], classification)
                    )
        raw_detail = (
            item.get("action")
            if kind == "ActionEvent"
            else item.get("observation")
            if kind == "ObservationEvent"
            else None
        )
        if isinstance(raw_detail, dict):
            detail = cast(dict[str, Any], raw_detail)
            event_name = str(detail.get("kind") or kind)
            private_detail_fields = {
                "kind",
                "message",
                "thought",
                "reasoning_content",
                "thinking_blocks",
                "responses_reasoning_item",
            }
            if kind == "ActionEvent" and event_name == "TaskAction":
                # A native Task prompt may contain credentials or private input.
                # OpenHands owns that execution payload; FlowWeave persists only
                # the governed lifecycle projection and stable event identities.
                private_detail_fields.add("prompt")
            payload["event_name"] = event_name
            payload["details"] = cls._safe_event_detail(
                {key: value for key, value in detail.items() if key not in private_detail_fields}
            )
            if kind == "ActionEvent" and event_name == "FinishAction":
                annotation_ids = cls._structured_finish_annotation_ids(item)
                if annotation_ids is not None:
                    payload["collaboration_annotation_ids"] = annotation_ids
            if kind == "ActionEvent" and event_name == "TaskAction":
                payload["runtime_task"] = {
                    "phase": "REQUESTED",
                    "action_event_id": str(item.get("id") or ""),
                    "tool_call_id": str(item.get("tool_call_id") or ""),
                    "llm_response_id": str(item.get("llm_response_id") or ""),
                    "subagent_type": str(detail.get("subagent_type") or "general-purpose"),
                    "description": cls._safe_event_detail(detail.get("description")),
                    "resume_task_id": cls._safe_event_detail(detail.get("resume")),
                }
            elif kind == "ObservationEvent" and event_name == "TaskObservation":
                status = str(detail.get("status") or "error").lower()
                is_error = bool(detail.get("is_error"))
                payload["runtime_task"] = {
                    "phase": ("COMPLETED" if status == "completed" and not is_error else "ERROR"),
                    "action_event_id": str(item.get("action_id") or ""),
                    "observation_event_id": str(item.get("id") or ""),
                    "tool_call_id": str(item.get("tool_call_id") or ""),
                    "task_id": str(detail.get("task_id") or "unknown"),
                    "subagent_type": str(detail.get("subagent") or "unknown"),
                    "status": status,
                    "outcome": {
                        "is_error": is_error,
                        "content": cls._safe_event_detail(detail.get("content") or []),
                    },
                }
            elif kind == "ActionEvent" and event_name == "InvokeSkillAction":
                payload["runtime_skill"] = {
                    "phase": "INVOKED",
                    "skill_name": str(detail.get("name") or ""),
                    "action_event_id": str(item.get("id") or ""),
                    "tool_call_id": str(item.get("tool_call_id") or ""),
                    "llm_response_id": str(item.get("llm_response_id") or ""),
                }
            elif kind == "ObservationEvent" and event_name == "InvokeSkillObservation":
                payload["runtime_skill"] = {
                    "phase": "LOADED" if not bool(detail.get("is_error")) else "ERROR",
                    "skill_name": str(detail.get("skill_name") or ""),
                    "action_event_id": str(item.get("action_id") or ""),
                    "observation_event_id": str(item.get("id") or ""),
                    "tool_call_id": str(item.get("tool_call_id") or ""),
                }
        if kind == "MessageEvent":
            activated = item.get("activated_skills")
            if isinstance(activated, list):
                activated_values = cast(list[object], activated)
                activated_names = [name for name in activated_values[:100] if isinstance(name, str)]
                payload["activated_skills"] = [name[:200] for name in activated_names]
        return payload

    def _events(
        self,
        conversation_id: str,
        cursor: str | None,
        *,
        base_url: str,
        session_api_key: str,
    ) -> tuple[list[dict[str, Any]], str | None]:
        deadline = time.monotonic() + _INTERACTIVE_READ_TIMEOUT_SECONDS
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "OpenHands event history did not respond within the interactive read limit",
                503,
                {"outcome_unknown": False},
            )
        params: dict[str, Any] = {
            "limit": _EVENT_HISTORY_PAGE_SIZE,
            "sort_order": "TIMESTAMP",
        }
        if cursor:
            params["page_id"] = cursor
        data = self._request(
            "GET",
            f"/api/conversations/{conversation_id}/events/search",
            base_url=base_url,
            session_api_key=session_api_key,
            params=params,
            timeout=max(0.1, remaining_seconds),
        )
        raw_items: object = data.get("items", [])
        if not isinstance(raw_items, list) or any(
            not isinstance(item, dict) for item in cast(list[object], raw_items)
        ):
            raise DomainError(
                "RUNTIME_EVENT_IDENTITY_INVALID",
                "OpenHands returned an invalid event identity page",
                502,
            )
        items = [cast(dict[str, Any], item) for item in cast(list[object], raw_items)]
        event_ids = [self._event_identity(item)[0] for item in items]
        if len(set(event_ids)) != len(event_ids):
            raise DomainError(
                "RUNTIME_EVENT_IDENTITY_INVALID",
                "OpenHands returned duplicate formal event identities",
                502,
            )
        if cursor:
            anchor_index = next(
                (index for index, item in enumerate(items) if str(item.get("id") or "") == cursor),
                None,
            )
            if anchor_index is None:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_MISMATCH",
                    "The persisted OpenHands event anchor is missing after reload",
                    409,
                    {"conversation_id": conversation_id, "event_id": cursor},
                )
            items = items[anchor_index + 1 :]
        # OpenHands treats page_id as an inclusive event anchor, not as an
        # opaque "start after this event" cursor.  The adapter persists the
        # last projected event id as its cursor, so exposing the anchor again
        # would replay a previous FinishAction as the result of the next human
        # message.  Only events created after the persisted anchor belong to
        # the current poll.  If OpenHands cannot find the anchor it starts at
        # the beginning of the log; reject that fallback rather than replaying
        # arbitrary history into the current turn.
        next_cursor = str(items[-1].get("id")) if items and items[-1].get("id") else cursor
        return items, next_cursor

    @classmethod
    def _annotate_goal_followups(cls, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Mark the user message OpenHands' Goal loop sends after a failed audit.

        ``_run_goal_loop`` first persists ``goal`` status (active, with the
        Judge verdict) and then sends the follow-up as a ``source=user``
        MessageEvent under the same parent. That message is a loop control
        input, not something the person typed, so identify it by this formal
        structure and take ``missing`` from the structured verdict. Message
        text is never parsed, and no persisted data is rewritten, so
        conversations created before this change are recognised too.
        """

        pending: dict[str, dict[str, Any]] = {}
        result: list[dict[str, Any]] = []
        for item in items:
            kind = item.get("kind")
            parent_id = item.get("parent_id")
            parent = parent_id if isinstance(parent_id, str) else None
            if kind == "ConversationStateUpdateEvent" and item.get("key") == "goal":
                value = item.get("value")
                if isinstance(value, dict) and parent is not None:
                    status = cast(dict[str, Any], value)
                    verdict = status.get("verdict")
                    if (
                        status.get("active") is True
                        and status.get("status") == "running"
                        and isinstance(verdict, dict)
                        and cast(dict[str, Any], verdict).get("complete") is False
                    ):
                        pending[parent] = {
                            "iteration": status.get("iteration"),
                            "max_iterations": status.get("max_iterations"),
                            "missing": str(cast(dict[str, Any], verdict).get("missing") or "")[
                                :4000
                            ],
                        }
                result.append(item)
                continue
            if (
                kind == "MessageEvent"
                and str(item.get("source") or "").lower() == "user"
                and parent is not None
                and parent in pending
            ):
                followup = pending.pop(parent)
                if isinstance(followup.get("iteration"), int) and not isinstance(
                    followup.get("iteration"), bool
                ):
                    item = {**item, "_flowweave_goal_followup": followup}
            result.append(item)
        return result

    def _goal_updates_after_leaf(
        self,
        conversation_id: str,
        leaf_event_id: str,
        *,
        base_url: str,
        session_api_key: str,
    ) -> list[dict[str, Any]]:
        """Read the Goal status updates OpenHands appended after the active leaf.

        A state update never becomes the leaf, so the final ``goal`` verdict
        (complete, capped or interrupted) is written after the last real event
        and lies past the leaf. A window anchored at the leaf walks backwards and
        cannot see it. Read only the newest events of the log, which is where
        such updates are, and keep the Goal ones whose parent is the leaf.
        """

        try:
            data = self._request(
                "GET",
                f"/api/conversations/{conversation_id}/events/search",
                base_url=base_url,
                session_api_key=session_api_key,
                params={"limit": 20, "sort_order": "TIMESTAMP_DESC"},
                timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS,
            )
        except DomainError:
            # The Goal verdict only refines the presentation. A failed side read
            # must never fail the read of the conversation itself.
            return []
        raw_items = data.get("items", [])
        if not isinstance(raw_items, list):
            return []
        found: list[dict[str, Any]] = []
        for raw in cast(list[object], raw_items):
            if not isinstance(raw, dict):
                continue
            item = cast(dict[str, Any], raw)
            if self._event_identity(item)[0] == leaf_event_id:
                break
            if item.get("kind") == "ConversationStateUpdateEvent" and item.get("key") == "goal":
                found.append(item)
        return found

    def _with_goal_status_events(
        self,
        branch: list[dict[str, Any]],
        candidates: Iterable[dict[str, Any]],
        *,
        extra_parent_ids: frozenset[str] = frozenset(),
    ) -> list[dict[str, Any]]:
        """Re-attach OpenHands Goal status updates to a parent-walked branch.

        A ``ConversationStateUpdateEvent`` is a state-sync artifact, not a tree
        node: it hangs off the active leaf but never becomes the leaf, so the
        parent walk skips it. The Goal chip is derived from exactly these
        events, so keep each one whose formal ``parent_id`` is on the branch,
        placed right after that parent (chronological order is preserved).
        """

        parents = {self._event_identity(item)[0] for item in branch} | extra_parent_ids
        by_parent: dict[str, list[dict[str, Any]]] = {}
        for item in candidates:
            if item.get("kind") != "ConversationStateUpdateEvent" or item.get("key") != "goal":
                continue
            parent_id = self._formal_identity(
                item.get("parent_id"), field="parent_id", required=False
            )
            if parent_id in parents:
                by_parent.setdefault(parent_id, []).append(item)
        if not by_parent:
            return branch

        def ordered(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return sorted(items, key=lambda value: str(value.get("timestamp") or ""))

        result: list[dict[str, Any]] = []
        for parent_id in sorted(extra_parent_ids):
            result.extend(ordered(by_parent.pop(parent_id, [])))
        for item in branch:
            result.append(item)
            result.extend(ordered(by_parent.pop(self._event_identity(item)[0], [])))
        return result

    def _active_event_window(
        self,
        conversation_id: str,
        leaf_event_id: str | None,
        history_cursor: str | None,
        *,
        base_url: str,
        session_api_key: str,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Read one bounded native HEAD window without reconstructing all history.

        OpenHands 1.44 exposes timestamp-descending pages but not a reverse
        active-branch iterator.  A current window therefore starts at the
        formal HEAD and follows only parents present in that one page.  Older
        branch history is deliberately read only after an explicit request.
        """

        anchor = history_cursor or leaf_event_id
        if not anchor:
            return [], None
        params: dict[str, Any] = {
            "limit": _EVENT_HISTORY_PAGE_SIZE,
            "sort_order": "TIMESTAMP_DESC",
            "page_id": anchor,
        }
        data = self._request(
            "GET",
            f"/api/conversations/{conversation_id}/events/search",
            base_url=base_url,
            session_api_key=session_api_key,
            params=params,
            timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS,
        )
        raw_items = data.get("items", [])
        if not isinstance(raw_items, list) or any(
            not isinstance(item, dict) for item in cast(list[object], raw_items)
        ):
            raise DomainError(
                "RUNTIME_EVENT_IDENTITY_INVALID",
                "OpenHands returned an invalid event identity page",
                502,
            )
        page_items = [cast(dict[str, Any], item) for item in cast(list[object], raw_items)]
        by_id = {self._event_identity(item)[0]: item for item in page_items}
        if len(by_id) != len(page_items) or anchor not in by_id:
            raise DomainError(
                "RUNTIME_EVENT_IDENTITY_MISMATCH",
                "The requested OpenHands event window is missing its formal anchor",
                409,
                {"conversation_id": conversation_id, "event_id": anchor},
            )
        chain: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        current_event_id: str | None = anchor
        while current_event_id is not None:
            item = by_id.get(current_event_id)
            if item is None:
                break
            if current_event_id in seen_ids:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "The active OpenHands event branch is cyclic",
                    502,
                    {"conversation_id": conversation_id, "event_id": current_event_id},
                )
            seen_ids.add(current_event_id)
            chain.append(item)
            parent_id = self._formal_identity(
                item.get("parent_id"), field="parent_id", required=False
            )
            current_event_id = None if parent_id == "__root__" else parent_id
        # ``chain`` is newest-to-oldest.  The returned transcript stays in
        # chronological order, while the missing parent remains the official
        # continuation token for a user-triggered older-history read.
        return (
            self._annotate_goal_followups(
                self._with_goal_status_events(list(reversed(chain)), page_items)
            ),
            current_event_id,
        )

    def _active_events_after_cursor(
        self,
        conversation_id: str,
        leaf_event_id: str,
        cursor: str,
        *,
        base_url: str,
        session_api_key: str,
    ) -> list[dict[str, Any]]:
        """Return only the current native HEAD descendants of ``cursor``.

        ``events/search`` is a chronological EventLog view, not a branch
        iterator.  A timestamp-forward request anchored at the last projected
        event can therefore include a newer event from a detached branch after
        a native navigate or fork/recovery.  Walk backwards from the formal
        HEAD instead.  Pagination remains an OpenHands read concern: FlowWeave
        retains no sequence or event-log cursor and uses only official event
        identities for the transient reconciliation.
        """

        anchor = self._formal_identity(cursor, field="cursor", required=True)
        assert anchor is not None
        if leaf_event_id == anchor:
            # Native state already proves this exact cached leaf is current.
            # No event search is needed when there are no descendants.
            return []
        page_id = leaf_event_id
        pages_seen: set[str] = set()
        by_id: dict[str, dict[str, Any]] = {}
        deadline = time.monotonic() + _INTERACTIVE_READ_TIMEOUT_SECONDS

        for _page in range(_EVENT_HISTORY_MAX_PAGES):
            if page_id in pages_seen:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "OpenHands returned a cyclic event-history continuation",
                    502,
                    {"conversation_id": conversation_id, "event_id": page_id},
                )
            pages_seen.add(page_id)
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                raise DomainError(
                    "EXECUTOR_UNAVAILABLE",
                    "OpenHands active event history did not respond within "
                    "the interactive read limit",
                    503,
                    {"outcome_unknown": False},
                )
            data = self._request(
                "GET",
                f"/api/conversations/{conversation_id}/events/search",
                base_url=base_url,
                session_api_key=session_api_key,
                params={
                    "limit": _EVENT_HISTORY_PAGE_SIZE,
                    "sort_order": "TIMESTAMP_DESC",
                    "page_id": page_id,
                },
                timeout=max(0.1, remaining_seconds),
            )
            raw_items = data.get("items", [])
            if not isinstance(raw_items, list) or any(
                not isinstance(item, dict) for item in cast(list[object], raw_items)
            ):
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "OpenHands returned an invalid active event page",
                    502,
                )
            page_items = [cast(dict[str, Any], item) for item in cast(list[object], raw_items)]
            page_by_id = {self._event_identity(item)[0]: item for item in page_items}
            if len(page_by_id) != len(page_items) or page_id not in page_by_id:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_MISMATCH",
                    "The OpenHands active event page is missing its formal anchor",
                    409,
                    {"conversation_id": conversation_id, "event_id": page_id},
                )
            overlap = set(by_id).intersection(page_by_id)
            if overlap:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "OpenHands repeated formal event identities across history pages",
                    502,
                    {"conversation_id": conversation_id},
                )
            by_id.update(page_by_id)

            chain: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            current_event_id: str | None = leaf_event_id
            while current_event_id is not None:
                if current_event_id == anchor:
                    return self._annotate_goal_followups(
                        self._with_goal_status_events(
                            list(reversed(chain)),
                            by_id.values(),
                            extra_parent_ids=frozenset({anchor}),
                        )
                    )
                item = by_id.get(current_event_id)
                if item is None:
                    break
                if current_event_id in seen_ids:
                    raise DomainError(
                        "RUNTIME_EVENT_IDENTITY_INVALID",
                        "The active OpenHands event branch is cyclic",
                        502,
                        {"conversation_id": conversation_id, "event_id": current_event_id},
                    )
                seen_ids.add(current_event_id)
                chain.append(item)
                parent_id = self._formal_identity(
                    item.get("parent_id"), field="parent_id", required=False
                )
                current_event_id = None if parent_id == "__root__" else parent_id

            if current_event_id is None:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_MISMATCH",
                    "The persisted OpenHands event anchor is not on the active branch",
                    409,
                    {"conversation_id": conversation_id, "event_id": anchor},
                )
            next_page_id = self._formal_identity(
                data.get("next_page_id"), field="next_page_id", required=False
            )
            if next_page_id is None:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_MISMATCH",
                    "The persisted OpenHands event anchor is missing after reload",
                    409,
                    {"conversation_id": conversation_id, "event_id": anchor},
                )
            page_id = next_page_id

        raise DomainError(
            "RUNTIME_EVENT_HISTORY_BUDGET_EXHAUSTED",
            "OpenHands active event history exceeds the bounded interactive read budget",
            503,
            {
                "conversation_id": conversation_id,
                "max_pages": _EVENT_HISTORY_MAX_PAGES,
                "page_size": _EVENT_HISTORY_PAGE_SIZE,
            },
        )

    @staticmethod
    def _canonical_digest(value: object) -> str:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _active_branch(
        events: list[dict[str, Any]], leaf_event_id: str | None
    ) -> list[dict[str, Any]]:
        """Reproduce ConversationState.active_branch from the public event tree."""

        if not events or not leaf_event_id:
            return events
        by_id = {str(item.get("id")): item for item in events if item.get("id")}
        leaf = by_id.get(leaf_event_id)
        if leaf is None:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands active branch leaf is missing from the event log",
                502,
                {"leaf_event_id": leaf_event_id},
            )
        # Pre-tree conversations have no parent ids. OpenHands treats their
        # persisted linear log as the active branch.
        if not any(item.get("parent_id") is not None for item in events):
            return events[: events.index(leaf) + 1]
        branch: list[dict[str, Any]] = []
        current = leaf
        visited: set[str] = set()
        while True:
            event_id = str(current.get("id") or "")
            if not event_id or event_id in visited:
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands event tree contains an invalid active branch",
                    502,
                )
            visited.add(event_id)
            branch.append(current)
            parent_id = current.get("parent_id")
            if parent_id in {None, "__root__"}:
                break
            current = by_id.get(str(parent_id))
            if current is None:
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands active branch parent is missing from the event log",
                    502,
                    {"parent_id": str(parent_id)},
                )
        branch.reverse()
        return branch

    def _active_branch_through(
        self,
        conversation_id: str,
        *,
        leaf_event_id: str,
        stop_event_id: str,
        base_url: str,
        session_api_key: str,
        abort_on: Callable[[dict[str, Any]], bool] | None = None,
    ) -> list[dict[str, Any]] | None:
        """Read the native active branch backwards until ``stop_event_id``.

        Event search pages are capped at 100 items. A fork can legitimately
        contain far more copied events, so a single page must never be used to
        reconstruct its active branch. Start from the formal HEAD and follow
        formal parent identities across the server-provided descending pages.

        ``abort_on`` lets a caller that only needs to reject a branch stop at
        the first event that already decides the answer, returning ``None``
        without walking (and budgeting) the rest of a long branch.
        """

        current_event_id = leaf_event_id
        page_id = leaf_event_id
        page_ids_seen: set[str] = set()
        event_ids_seen: set[str] = set()
        branch_newest_first: list[dict[str, Any]] = []
        deadline = time.monotonic() + _INTERACTIVE_READ_TIMEOUT_SECONDS

        for _page in range(_EVENT_HISTORY_MAX_PAGES):
            if page_id in page_ids_seen:
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands event pagination cannot resolve the active branch",
                    502,
                    {"conversation_id": conversation_id, "event_id": current_event_id},
                )
            page_ids_seen.add(page_id)
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                raise DomainError(
                    "EXECUTOR_UNAVAILABLE",
                    "OpenHands active event history did not respond within "
                    "the interactive read limit",
                    503,
                    {"outcome_unknown": False},
                )
            data = self._request(
                "GET",
                f"/api/conversations/{conversation_id}/events/search",
                base_url=base_url,
                session_api_key=session_api_key,
                params={
                    "limit": _EVENT_HISTORY_PAGE_SIZE,
                    "sort_order": "TIMESTAMP_DESC",
                    "page_id": page_id,
                },
                timeout=max(0.1, remaining_seconds),
            )
            raw_items = data.get("items", [])
            if not isinstance(raw_items, list) or any(
                not isinstance(item, dict) for item in cast(list[object], raw_items)
            ):
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "OpenHands returned an invalid event identity page",
                    502,
                )
            items = [cast(dict[str, Any], item) for item in cast(list[object], raw_items)]
            by_id = {self._event_identity(item)[0]: item for item in items}
            if len(by_id) != len(items):
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "OpenHands returned duplicate formal event identities",
                    502,
                )

            while current_event_id in by_id:
                if current_event_id in event_ids_seen:
                    raise DomainError(
                        "RUNTIME_PROTOCOL_ERROR",
                        "OpenHands event tree contains an invalid active branch",
                        502,
                        {"conversation_id": conversation_id, "event_id": current_event_id},
                    )
                event_ids_seen.add(current_event_id)
                item = by_id[current_event_id]
                branch_newest_first.append(item)
                if current_event_id == stop_event_id:
                    return list(reversed(branch_newest_first))
                if abort_on is not None and abort_on(item):
                    return None
                parent_id = self._formal_identity(
                    item.get("parent_id"), field="parent_id", required=False
                )
                if parent_id in {None, "__root__"}:
                    return None
                current_event_id = parent_id

            next_page_id = data.get("next_page_id")
            if not isinstance(next_page_id, str) or not next_page_id:
                raise DomainError(
                    "RUNTIME_PROTOCOL_ERROR",
                    "OpenHands active branch parent is missing from the event log",
                    502,
                    {"conversation_id": conversation_id, "event_id": current_event_id},
                )
            page_id = next_page_id

        raise DomainError(
            "RUNTIME_EVENT_HISTORY_BUDGET_EXHAUSTED",
            "OpenHands active event history exceeds the bounded interactive read budget",
            503,
            {
                "conversation_id": conversation_id,
                "max_pages": _EVENT_HISTORY_MAX_PAGES,
                "page_size": _EVENT_HISTORY_PAGE_SIZE,
            },
        )

    @classmethod
    def _pending_actions(
        cls, events: list[dict[str, Any]], leaf_event_id: str | None
    ) -> tuple[RuntimePendingAction, ...]:
        """Match OpenHands 1.40.0 ConversationState.get_unmatched_actions."""

        branch = cls._active_branch(events, leaf_event_id)
        observed_action_ids: set[str] = set()
        observed_tool_call_ids: set[str] = set()
        pending: list[RuntimePendingAction] = []
        for event in reversed(branch):
            kind = str(event.get("kind") or "")
            if kind in {"ObservationEvent", "UserRejectObservation"}:
                action_id = str(event.get("action_id") or "")
                if action_id:
                    observed_action_ids.add(action_id)
                continue
            if kind == "AgentErrorEvent":
                tool_call_id = str(event.get("tool_call_id") or "")
                if tool_call_id:
                    observed_tool_call_ids.add(tool_call_id)
                continue
            if kind != "ActionEvent" or not isinstance(event.get("action"), dict):
                continue
            action_id = str(event.get("id") or "")
            tool_call_id = str(event.get("tool_call_id") or "")
            if action_id in observed_action_ids or tool_call_id in observed_tool_call_ids:
                continue
            raw_action = cast(dict[str, Any], event["action"])
            tool_name = str(event.get("tool_name") or raw_action.get("kind") or "")
            canonical = {
                "action_id": action_id,
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "action": raw_action,
            }
            safe_arguments = cls._safe_event_detail(
                {key: value for key, value in raw_action.items() if key != "kind"}
            )
            pending.insert(
                0,
                RuntimePendingAction(
                    action_id=action_id,
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    arguments=(
                        cast(dict[str, Any], safe_arguments)
                        if isinstance(safe_arguments, dict)
                        else {}
                    ),
                    security_risk=str(event.get("security_risk") or "UNKNOWN"),
                    summary=str(event.get("summary") or ""),
                    digest=cls._canonical_digest(canonical),
                ),
            )
        return tuple(pending)

    def get_pending_confirmation(self, handle: RuntimeHandle) -> RuntimePendingConfirmation | None:
        with self._auxiliary_read_bulkhead(handle):
            return self._get_pending_confirmation(handle)

    def _get_pending_confirmation(self, handle: RuntimeHandle) -> RuntimePendingConfirmation | None:
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        state = self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS)
        if str(state.get("execution_status") or "").lower() != "waiting_for_confirmation":
            return None
        leaf = str(state.get("leaf_event_id") or "") or None
        events, cursor = self._events(
            handle.conversation_id,
            None,
            base_url=base_url,
            session_api_key=session_api_key,
        )
        actions = self._pending_actions(events, leaf)
        if not actions:
            raise DomainError(
                "RUNTIME_PROTOCOL_ERROR",
                "OpenHands is waiting for confirmation without pending actions",
                502,
            )
        digest = self._canonical_digest([action.digest for action in actions])
        return RuntimePendingConfirmation(digest, actions, cursor or leaf)

    def get_pending_question(self, handle: RuntimeHandle) -> RuntimePendingQuestion | None:
        """Read the latest unanswered ask_user on the formal active branch."""

        with (
            self._auxiliary_read_bulkhead(handle),
            formal_read_budget(_INTERACTIVE_READ_TIMEOUT_SECONDS),
        ):
            state = self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS)
            if str(state.get("execution_status") or "").lower() == "deleting":
                return None
            leaf = str(state.get("leaf_event_id") or "") or None
            if leaf is None:
                return None
            history_cursor = None
            seen_anchors: set[str] = set()
            for _page in range(_EVENT_HISTORY_MAX_PAGES):
                hydration_time_left()
                anchor = history_cursor or leaf
                if anchor in seen_anchors:
                    raise DomainError(
                        "RUNTIME_PROTOCOL_ERROR",
                        "OpenHands event tree contains an invalid active branch",
                        502,
                        {"event_id": anchor},
                    )
                seen_anchors.add(anchor)
                events, history_cursor = self._active_event_window(
                    handle.conversation_id,
                    leaf,
                    history_cursor,
                    base_url=self._base_url_for_handle(handle),
                    session_api_key=self._session_key_for_handle(handle),
                )
                # A question remains open until a newer user message on this branch.
                # Stop as soon as either is found, without restoring older history.
                for event in reversed(events):
                    kind = str(event.get("kind") or "")
                    if kind == "MessageEvent" and event.get("source") == "user":
                        return None
                    if kind != "ActionEvent" or str(event.get("tool_name") or "") != "ask_user":
                        continue
                    action = event.get("action")
                    if not isinstance(action, dict):
                        continue
                    options = action.get("options")
                    recommendation = action.get("recommendation")
                    follow_ups: list[tuple[str, tuple[str, ...], str | None]] = []
                    for item in action.get("questions") or []:
                        if (
                            not isinstance(item, dict)
                            or not str(item.get("question") or "").strip()
                        ):
                            continue
                        raw_options = item.get("options")
                        follow_ups.append(
                            (
                                str(item["question"]),
                                tuple(str(o) for o in raw_options)
                                if isinstance(raw_options, list)
                                else (),
                                str(item["recommendation"]) if item.get("recommendation") else None,
                            )
                        )
                    return RuntimePendingQuestion(
                        follow_ups=tuple(follow_ups),
                        action_id=str(event.get("id") or ""),
                        tool_call_id=str(event.get("tool_call_id") or ""),
                        question=str(action.get("question") or ""),
                        options=tuple(str(item) for item in options)
                        if isinstance(options, list)
                        else (),
                        recommendation=str(recommendation) if recommendation else None,
                        cursor=leaf,
                    )
                if history_cursor is None:
                    return None
            raise DomainError(
                "RUNTIME_EVENT_HISTORY_BUDGET_EXHAUSTED",
                "OpenHands pending question exceeds the bounded interactive read budget",
                503,
                {"max_pages": _EVENT_HISTORY_MAX_PAGES, "page_size": _EVENT_HISTORY_PAGE_SIZE},
            )

    def respond_to_confirmation(
        self,
        handle: RuntimeHandle,
        expected_pending_digest: str,
        accept: bool,
        reason: str,
    ) -> RuntimeResult:
        pending = self._get_pending_confirmation(handle)
        if pending is None or pending.pending_actions_digest != expected_pending_digest:
            raise DomainError(
                "RUNTIME_CONFIRMATION_DRIFTED",
                "The OpenHands pending action batch changed; refresh before deciding",
                409,
                {
                    "expected_pending_digest": expected_pending_digest,
                    "actual_pending_digest": (
                        pending.pending_actions_digest if pending is not None else None
                    ),
                },
            )
        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/events/respond_to_confirmation",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={"accept": accept, "reason": reason},
        )
        return RuntimeResult(status="RUNNING", cursor=pending.cursor)

    def _outputs(self, handle: RuntimeHandle, text: str) -> dict[str, tuple[str, str]]:
        expected = handle.output_contract or {
            item["field_key"]: item for item in self._contracts.get(handle.conversation_id, [])
        }
        # New execution replies preserve the Agent's natural-language business
        # conclusion and place the machine-readable delivery contract behind a
        # stable marker.  Keep accepting legacy whole-message JSON so existing
        # conversations and in-flight Attempts remain recoverable.
        marker = "---FLOWWEAVE_OUTPUTS---"
        candidate = text.rsplit(marker, 1)[-1].strip() if marker in text else text.strip()
        if candidate.startswith("```"):
            lines = candidate.splitlines()
            candidate = "\n".join(lines[1:-1]).strip() if len(lines) >= 3 else ""
        try:
            value: object = json.loads(candidate)
        except ValueError:
            start, end = candidate.find("{"), candidate.rfind("}")
            if start < 0 or end <= start:
                return {}
            try:
                value = json.loads(candidate[start : end + 1])
            except ValueError:
                return {}
        if not isinstance(value, dict):
            return {}
        raw_outputs = cast(dict[str, object], value).get("outputs")
        if not isinstance(raw_outputs, dict):
            return {}
        outputs: dict[str, tuple[str, str]] = {}
        for field_key, raw in cast(dict[object, object], raw_outputs).items():
            key = str(field_key)
            contract = expected.get(key)
            if contract is None:
                continue
            if isinstance(raw, str):
                value = raw
            elif isinstance(raw, dict):
                item = cast(dict[object, object], raw)
                value = str(item.get("uri") or item.get("url") or item.get("path") or "")
            else:
                continue
            artifact_type = contract.get("artifact_type", "URL")
            if artifact_type == "URL":
                parsed = urlparse(value)
                if (
                    parsed.scheme not in {"http", "https"}
                    or not parsed.netloc
                    or parsed.username is not None
                    or parsed.password is not None
                ):
                    continue
            elif artifact_type == "FILE":
                path = PurePosixPath(value)
                root = PurePosixPath(contract.get("workspace_root") or "/invalid")
                if (
                    path.is_absolute()
                    or not path.parts
                    or path.as_posix() != value
                    or any(part in {"", ".", ".."} for part in path.parts)
                    or not root.is_absolute()
                    or ".." in root.parts
                ):
                    continue
                value = str(root.joinpath(*path.parts))
            else:
                continue
            outputs[key] = (artifact_type, value)
        return outputs

    def _result_from_events(
        self,
        handle: RuntimeHandle,
        items: list[dict[str, Any]],
        cursor: str | None,
        *,
        assistant_message_is_final: bool = False,
    ) -> RuntimeResult | None:
        # A native Conversation keeps every ancestor in its active HEAD
        # branch.  Once a blocked turn is followed by a new user message, the
        # previous turn's terminal event is still present and must not be
        # replayed as the result of the new turn.  Restrict reconciliation to
        # events after the latest user message when one is available.  Event
        # batches anchored after that message have no user item, so they retain
        # the existing whole-batch behavior.
        latest_user_index = next(
            (
                index
                for index in range(len(items) - 1, -1, -1)
                if str(items[index].get("kind") or "") == "MessageEvent"
                and (
                    (
                        isinstance(items[index].get("llm_message"), dict)
                        and str(
                            cast(dict[str, Any], items[index]["llm_message"]).get("role") or ""
                        ).lower()
                        == "user"
                    )
                    or str(items[index].get("source") or "").lower() == "user"
                )
            ),
            None,
        )
        start_index = latest_user_index + 1 if latest_user_index is not None else 0
        for index in range(len(items) - 1, start_index - 1, -1):
            item = items[index]
            if self._event_type(item) == "COMPLETED":
                text = redact_secret_text(self._event_text(item))
                return RuntimeResult(
                    status="COMPLETED",
                    outputs=self._outputs(handle, text),
                    final_message=text,
                    completion_event_id=self._event_identity(item)[0],
                    completion_event_kind="FINISH_ACTION",
                    cursor=cursor,
                )
            if self._event_type(item) == "ERROR":
                # OpenHands writes this exact AgentErrorEvent as the terminal
                # observation for a tool that an operator intentionally
                # paused.  It remains a formal, visible event, but it is not
                # a failed Conversation turn: the native Conversation is in
                # ``paused`` and can be resumed without a new user message.
                # Treating it as RuntimeResult(FAILED) races the pause
                # projection and permanently strands the FlowRun Attempt.
                if self._is_explicit_pause_interruption(item):
                    continue
                # Tool-call validation errors are formal, retryable Agent outcomes.
                # OpenHands feeds them back to the model so it can correct the call;
                # they are not terminal Runtime failures.
                if self._is_retryable_agent_tool_error(item):
                    continue
                # OpenHands 1.42/1.44 can publish an asynchronous native
                # auto-title provider failure as a generic ConversationErrorEvent
                # after the real assistant message.  The title is auxiliary
                # metadata: a turn that already has an assistant reply is not
                # failed.  Retain true errors that occur before any reply.
                if self._is_late_auxiliary_title_error(item, items[:index]):
                    continue
                return RuntimeResult(
                    status="FAILED",
                    error=redact_secret_text(self._event_text(item)) or "OpenHands failed",
                    cursor=cursor,
                )
            if assistant_message_is_final and str(item.get("kind") or "") == "MessageEvent":
                message = item.get("llm_message")
                role = (
                    str(cast(dict[str, object], message).get("role") or "").lower()
                    if isinstance(message, dict)
                    else ""
                )
                if role == "assistant" or str(item.get("source") or "").lower() == "agent":
                    text = redact_secret_text(self._event_text(item))
                    if text:
                        return RuntimeResult(
                            status="COMPLETED",
                            outputs=self._outputs(handle, text),
                            final_message=text,
                            completion_event_id=self._event_identity(item)[0],
                            completion_event_kind="ASSISTANT_MESSAGE",
                            cursor=cursor,
                        )
        return None

    @staticmethod
    def _is_explicit_pause_interruption(item: dict[str, Any]) -> bool:
        """Recognize only OpenHands' synthetic result for an explicit pause.

        Do not widen this to arbitrary interrupted-tool errors: a restart,
        crash, timeout, or tool failure still has to be projected as a real
        Runtime failure.  The exact text is emitted by the fixed OpenHands
        Agent Server when its native interrupt endpoint stops an in-flight
        tool.
        """

        return (
            str(item.get("kind") or "") == "AgentErrorEvent"
            and str(item.get("error") or "")
            == "Tool call interrupted before completion. The conversation was paused."
        )

    @staticmethod
    def _is_retryable_agent_tool_error(item: dict[str, Any]) -> bool:
        if str(item.get("kind") or "") != "AgentErrorEvent":
            return False
        if not str(item.get("tool_name") or "") or not str(item.get("tool_call_id") or ""):
            return False
        classification = item.get("classification")
        return (
            isinstance(classification, dict)
            and classification.get("kind") == "agent_action"
            and classification.get("retryable") is True
            and classification.get("user_action") == "retry"
        )

    @staticmethod
    def _is_legacy_autotitle_protocol_error(item: dict[str, Any]) -> bool:
        """Identify the pre-fix OpenHands native-title error publication.

        OpenHands 1.42/1.44 emitted a background title-generation failure as
        a top-level conversation error.  This exact error is non-critical
        metadata, not a user-turn failure.  Keep the signature intentionally
        narrow so normal provider, tool, and model errors remain visible.
        """

        if (
            str(item.get("kind") or "") != "ConversationErrorEvent"
            or str(item.get("source") or "") != "environment"
            or str(item.get("code") or "") != "NotFoundError"
            or item.get("action")
            or item.get("action_id")
            or item.get("tool_call_id")
        ):
            return False
        detail = item.get("detail")
        return (
            isinstance(detail, str)
            and "litellm.NotFoundError" in detail
            and "OpenAIException" in detail
            and "Error code: 404" in detail
        )

    @staticmethod
    def _is_late_auxiliary_title_error(
        error: dict[str, Any], prior_items: list[dict[str, Any]]
    ) -> bool:
        """Recognize OpenHands' unscoped auto-title error publication.

        OpenHands 1.42/1.44 publishes auto-title failures as generic error
        events after the response they describe.  The native event has no
        action/tool identity and shares its direct user-message parent with
        the already-published assistant reply.  Do not suppress real errors
        from a different turn or an Action/Tool lifecycle.
        """

        if str(error.get("kind") or "") != "ConversationErrorEvent":
            return False
        if error.get("action_id") or error.get("tool_call_id") or error.get("action"):
            return False
        parent_id = str(error.get("parent_id") or "")
        if not parent_id or parent_id == "__root__":
            return False
        for item in prior_items:
            if str(item.get("kind") or "") != "MessageEvent":
                continue
            if str(item.get("parent_id") or "") != parent_id:
                continue
            message = item.get("llm_message")
            role = (
                str(cast(dict[str, object], message).get("role") or "").lower()
                if isinstance(message, dict)
                else ""
            )
            if role == "assistant" or str(item.get("source") or "").lower() == "agent":
                return bool(OpenHandsRuntime._event_text(item))
        return False

    def read_events(self, handle: RuntimeHandle) -> RuntimeEventBatch:
        with self._formal_read_bulkhead(handle):
            return self._read_events(handle)

    def _read_events(self, handle: RuntimeHandle) -> RuntimeEventBatch:
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        if handle.cursor:
            items, cursor = self._events(
                handle.conversation_id,
                handle.cursor,
                base_url=base_url,
                session_api_key=session_api_key,
            )
            history_cursor = None
        else:
            recent = self._request(
                "GET",
                f"/api/conversations/{handle.conversation_id}/events/search",
                base_url=base_url,
                session_api_key=session_api_key,
                params={"limit": _EVENT_HISTORY_PAGE_SIZE, "sort_order": "TIMESTAMP_DESC"},
                timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS,
            )
            raw_items = recent.get("items", [])
            if not isinstance(raw_items, list) or any(
                not isinstance(item, dict) for item in cast(list[object], raw_items)
            ):
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "OpenHands returned an invalid event identity page",
                    502,
                )
            newest_first = [cast(dict[str, Any], item) for item in cast(list[object], raw_items)]
            ids = [self._event_identity(item)[0] for item in newest_first]
            if len(set(ids)) != len(ids):
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_INVALID",
                    "OpenHands returned duplicate formal event identities",
                    502,
                )
            items = list(reversed(newest_first))
            cursor = ids[0] if ids else None
            history_cursor = self._formal_identity(
                recent.get("next_page_id"), field="next_page_id", required=False
            )
        visible_items = [
            item for item in items if not self._is_legacy_autotitle_protocol_error(item)
        ]
        events = tuple(
            RuntimeEvent(
                cursor=self._event_identity(item)[0],
                event_type=self._event_type(item),
                payload=self._event_payload(item),
            )
            for item in visible_items
        )
        state = self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS)
        self._log_native_terminal_diagnostics(handle, visible_items, state, source="event_page")
        state_cursor = str(state.get("leaf_event_id") or cursor or handle.cursor or "") or None
        return RuntimeEventBatch(
            events=events,
            cursor=cursor,
            history_cursor=history_cursor,
            result=self._result_from_events(handle, items, cursor),
            task_usage=self._task_usage_snapshots(state, source_cursor=state_cursor),
            usage=self._usage_snapshots(state),
            stored_event_count=self._stored_event_count(state),
            context=self._conversation_context_from_state(state),
            readiness=self._input_readiness_from_state(state),
        )

    def read_active_events(self, handle: RuntimeHandle) -> RuntimeEventBatch:
        """Read only the native HEAD branch without hiding or deleting old events."""

        with self._formal_read_bulkhead(handle):
            return self._read_active_events(handle)

    def _read_active_events(self, handle: RuntimeHandle) -> RuntimeEventBatch:
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        state: dict[str, Any] | None = None
        if handle.history_cursor and handle.active_branch_leaf_event_id:
            leaf_event_id = self._formal_identity(
                handle.active_branch_leaf_event_id, field="leaf_event_id", required=True
            )
        else:
            state = self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS)
            leaf_event_id = self._formal_identity(
                state.get("leaf_event_id"), field="leaf_event_id", required=False
            )
        if handle.cursor and not handle.history_cursor:
            if leaf_event_id is None:
                raise DomainError(
                    "RUNTIME_EVENT_IDENTITY_MISMATCH",
                    "OpenHands has no active event identity for cursor reconciliation",
                    409,
                    {"conversation_id": handle.conversation_id},
                )
            active_items = self._active_events_after_cursor(
                handle.conversation_id,
                leaf_event_id,
                handle.cursor,
                base_url=base_url,
                session_api_key=session_api_key,
            )
            active_items = [
                item for item in active_items if not self._is_legacy_autotitle_protocol_error(item)
            ]
            cursor = leaf_event_id
            history_cursor = None
        else:
            active_items, history_cursor = self._active_event_window(
                handle.conversation_id,
                leaf_event_id,
                handle.history_cursor,
                base_url=base_url,
                session_api_key=session_api_key,
            )
            active_items = [
                item for item in active_items if not self._is_legacy_autotitle_protocol_error(item)
            ]
            cursor = leaf_event_id
            if (
                state is not None
                and leaf_event_id
                and not handle.history_cursor
                and str(state.get("execution_status") or "").lower()
                in {"finished", "idle", "error", "stuck", "paused"}
            ):
                # The Goal loop's final verdict (complete, capped or interrupted)
                # is appended after the last real event, past the leaf, so a
                # window anchored at the leaf cannot see it. Only a run that has
                # ended can have one, so the extra read is limited to that case.
                active_items = self._with_goal_status_events(
                    active_items,
                    self._goal_updates_after_leaf(
                        handle.conversation_id,
                        leaf_event_id,
                        base_url=base_url,
                        session_api_key=session_api_key,
                    ),
                )
        events = tuple(
            RuntimeEvent(
                cursor=self._event_identity(item)[0],
                event_type=self._event_type(item),
                payload=self._event_payload(item),
            )
            for item in active_items
        )
        if state is None and any(
            str(item.get("kind") or "") in {"ConversationErrorEvent", "AgentErrorEvent"}
            for item in active_items
        ):
            # A historical-page read can reuse a caller-supplied native leaf
            # without loading state. Terminal diagnostics still need the
            # formal active Agent/LLM to distinguish stale binding from an
            # inherited Conversation/Fork failure.
            state = self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS)
        self._log_native_terminal_diagnostics(handle, active_items, state, source="active_branch")
        state_cursor = (
            str((state or {}).get("leaf_event_id") or cursor or handle.cursor or "") or None
        )
        return RuntimeEventBatch(
            events=events,
            cursor=cursor,
            history_cursor=history_cursor,
            result=(
                None
                if handle.history_cursor
                else self._result_from_events(
                    handle,
                    active_items,
                    cursor,
                    assistant_message_is_final=(
                        str((state or {}).get("execution_status") or "").lower() == "finished"
                    ),
                )
            ),
            task_usage=(
                self._task_usage_snapshots(state, source_cursor=state_cursor)
                if state is not None
                else ()
            ),
            usage=self._usage_snapshots(state) if state is not None else (),
            stored_event_count=self._stored_event_count(state),
            context=self._conversation_context_from_state(state) if state is not None else None,
            readiness=self._input_readiness_from_state(state) if state is not None else None,
        )

    def _read_event(
        self,
        handle: RuntimeHandle,
        event_id: str,
        *,
        timeout: float | None = None,
        background: bool = False,
    ) -> RuntimeEvent | None:
        """Read one formal event identity without scanning a history window.

        OpenHands scopes this endpoint to the supplied Conversation, so the
        response proves both event existence and conversation ownership. This
        deliberately supports commands against old browser-visible events
        after local cache eviction or a new browser session.
        """

        validated_event_id = self._formal_identity(event_id, field="id", required=True)
        assert validated_event_id is not None
        request_options: dict[str, Any] = {"timeout": timeout} if timeout is not None else {}
        item = self._request(
            "GET",
            f"/api/conversations/{handle.conversation_id}/events/{validated_event_id}",
            missing_ok=True,
            background=background,
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            **request_options,
        )
        if item.get("_flowweave_missing") is True:
            return None
        if self._event_identity(item)[0] != validated_event_id:
            raise DomainError(
                "RUNTIME_EVENT_IDENTITY_DRIFT",
                "OpenHands returned a different event identity",
                409,
            )
        return RuntimeEvent(
            cursor=validated_event_id,
            event_type=self._event_type(item),
            payload=self._event_payload(item),
        )

    def read_event(self, handle: RuntimeHandle, event_id: str) -> RuntimeEvent | None:
        """Read one formal event for an interactive conversation operation."""

        return self._read_event(handle, event_id)

    def read_search_event(self, handle: RuntimeHandle, event_id: str) -> RuntimeEvent | None:
        """Read a durable search hit without entering the interactive read lane."""

        # Search never reserves a foreground slot. Native batch reads execute
        # on the server's background lane, while this adapter yields to hydration.
        with formal_read_budget(self.settings.runtime_event_read_timeout_seconds):
            self._yield_background_search_to_formal_reads(handle)
            with self._background_search_bulkhead(handle):
                return self._read_event(
                    handle,
                    event_id,
                    background=True,
                    timeout=self.settings.runtime_background_search_page_timeout_seconds,
                )

    def read_search_events(
        self, handle: RuntimeHandle, event_ids: tuple[str, ...]
    ) -> dict[str, RuntimeEvent]:
        if not event_ids:
            return {}
        if len(event_ids) > 100:
            raise DomainError("RUNTIME_SEARCH_BATCH_TOO_LARGE", "搜索结果页过大", 422)
        with formal_read_budget(self.settings.runtime_event_read_timeout_seconds):
            self._yield_background_search_to_formal_reads(handle)
            with self._background_search_bulkhead(handle):
                page = self._request(
                    "GET",
                    f"/api/conversations/{handle.conversation_id}/events",
                    json=list(event_ids),
                    background=True,
                    wrap_event_list=True,
                    base_url=self._base_url_for_handle(handle),
                    session_api_key=self._session_key_for_handle(handle),
                    timeout=self.settings.runtime_event_read_timeout_seconds,
                )
        items = page.get("items")
        if not isinstance(items, list) or len(items) != len(event_ids):
            raise DomainError("RUNTIME_SEARCH_PROTOCOL_DRIFT", "搜索事件批次无效", 502)
        results = {}
        for event_id, item in zip(event_ids, items, strict=True):
            if item is None:
                continue
            if not isinstance(item, dict) or self._event_identity(item)[0] != event_id:
                raise DomainError("RUNTIME_SEARCH_PROTOCOL_DRIFT", "搜索事件身份不匹配", 502)
            results[event_id] = RuntimeEvent(
                cursor=event_id,
                event_type=self._event_type(item),
                payload=self._event_payload(item),
            )
        return results

    def search_conversations(
        self, handles: tuple[RuntimeHandle, ...], query: str
    ) -> dict[str, Any]:
        if not handles:
            return {"hits": [], "is_partial": False}
        first = handles[0]
        base_url = self._base_url_for_handle(first)
        key = self._session_key_for_handle(first)
        if any(self._base_url_for_handle(handle) != base_url for handle in handles):
            raise DomainError("RUNTIME_SEARCH_SCOPE_INVALID", "搜索范围跨运行环境", 422)
        ids = {handle.conversation_id for handle in handles}
        options = {
            "base_url": base_url,
            "session_api_key": key,
            "background": True,
            "timeout": 10.0,
        }
        info = self._request("GET", "/server_info", **options)
        if "conversation_session_search_v1" not in info.get("capabilities", []):
            raise DomainError(
                "RUNTIME_CONVERSATION_SEARCH_UNSUPPORTED",
                "当前运行环境尚未支持新版会话搜索，请升级运行环境",
                409,
            )
        with self._background_search_bulkhead(first):
            status = self._request(
                "POST",
                "/api/conversation-searches",
                json={"conversation_ids": sorted(ids), "query": query},
                **options,
            )
            search_id = str(UUID(status["id"]))
            path = f"/api/conversation-searches/{search_id}"
            hits: list[dict[str, Any]] = []
            seen: set[tuple[str, str]] = set()
            cursor: str | None = None
            seen_cursors: set[str] = set()
            deadline = time.monotonic() + 30.0
            try:
                while True:
                    params: dict[str, Any] = {"limit": 100}
                    if cursor:
                        params["cursor"] = cursor
                    page = self._request("GET", f"{path}/results", params=params, **options)
                    for hit in page.get("items", []):
                        conversation_id = hit.get("conversation_id")
                        event_id = hit.get("event_id")
                        if (
                            conversation_id not in ids
                            or not isinstance(event_id, str)
                            or not event_id
                        ):
                            raise DomainError(
                                "RUNTIME_SEARCH_PROTOCOL_DRIFT", "搜索结果身份不匹配", 502
                            )
                        identity = (conversation_id, event_id)
                        if identity not in seen:
                            seen.add(identity)
                            hits.append(
                                {
                                    "conversation_id": conversation_id,
                                    "event_id": event_id,
                                    "timestamp": hit.get("timestamp"),
                                    "snippet": hit.get("snippet"),
                                }
                            )
                    cursor = page.get("next_cursor")
                    if not cursor:
                        if page.get("state") == "RUNNING" and time.monotonic() < deadline:
                            time.sleep(0.5)
                            refreshed = self._request("POST", f"{path}/refresh", json={}, **options)
                            previous_path = path
                            search_id = str(UUID(refreshed["id"]))
                            path = f"/api/conversation-searches/{search_id}"
                            try:
                                self._request("DELETE", previous_path, **options)
                            except Exception:
                                logger.warning("native_search_cleanup_failed")
                            # Each revision is a separate snapshot, never merge
                            # old candidate order into a fresh result set.
                            hits.clear()
                            seen.clear()
                            seen_cursors.clear()
                            continue
                        return {"hits": hits, "is_partial": page.get("completeness") != "COMPLETE"}
                    if not isinstance(cursor, str) or cursor in seen_cursors:
                        raise DomainError("RUNTIME_SEARCH_PROTOCOL_DRIFT", "搜索分页无效", 502)
                    seen_cursors.add(cursor)
            finally:
                try:
                    self._request("DELETE", path, **options)
                except Exception:
                    logger.warning("native_search_cleanup_failed")

    def search_message_events(
        self, handle: RuntimeHandle, query: str
    ) -> RuntimeMessageSearchResult:
        """Search one native EventLog without creating a FlowWeave transcript copy.

        The fixed Agent Server owns filtering and pagination. This is a
        Worker-only historical operation; interactive reads retain their
        bounded page budget.
        """

        needle = query.strip()
        if not needle:
            return RuntimeMessageSearchResult()
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        page_id: str | None = None
        seen_page_ids: set[str] = set()
        seen_event_ids: set[str] = set()
        matches: list[RuntimeEvent] = []
        with self._background_search_bulkhead(handle):
            while True:
                self._yield_background_search_to_formal_reads(handle)
                if page_id is not None:
                    if page_id in seen_page_ids:
                        raise DomainError(
                            "RUNTIME_EVENT_IDENTITY_INVALID",
                            "OpenHands returned a cyclic event-search continuation",
                            502,
                        )
                    seen_page_ids.add(page_id)
                params: dict[str, str | int] = {
                    "body": needle,
                    "limit": _EVENT_HISTORY_PAGE_SIZE,
                    "sort_order": "TIMESTAMP_DESC",
                }
                if page_id is not None:
                    params["page_id"] = page_id
                page = self._request(
                    "GET",
                    f"/api/conversations/{handle.conversation_id}/events/search",
                    background=True,
                    base_url=base_url,
                    session_api_key=session_api_key,
                    params=params,
                    timeout=self.settings.runtime_background_search_page_timeout_seconds,
                )
                raw_items = page.get("items", [])
                if not isinstance(raw_items, list) or any(
                    not isinstance(item, dict) for item in cast(list[object], raw_items)
                ):
                    raise DomainError(
                        "RUNTIME_EVENT_IDENTITY_INVALID",
                        "OpenHands returned an invalid event-search page",
                        502,
                    )
                for raw in cast(list[object], raw_items):
                    item = cast(dict[str, Any], raw)
                    event_id = self._event_identity(item)[0]
                    if event_id in seen_event_ids:
                        continue
                    seen_event_ids.add(event_id)
                    event = RuntimeEvent(
                        cursor=event_id,
                        event_type=self._event_type(item),
                        payload=self._event_payload(item),
                    )
                    source = str(event.payload.get("source") or "").lower()
                    content = str(event.payload.get("content") or "")
                    if (
                        event.event_type == "MESSAGE"
                        and source in {"user", "human", "agent", "assistant"}
                        and needle.casefold() in content.casefold()
                    ):
                        matches.append(event)
                next_page_id = page.get("next_page_id")
                if not isinstance(next_page_id, str) or not next_page_id:
                    return RuntimeMessageSearchResult(events=tuple(matches))
                page_id = self._formal_identity(next_page_id, field="next_page_id", required=True)

    @classmethod
    def _usage_snapshots(cls, state: dict[str, Any]) -> tuple[RuntimeUsageSnapshot, ...]:
        stats = state.get("stats")
        if stats is None:
            return ()
        if not isinstance(stats, dict):
            raise DomainError(
                "RUNTIME_USAGE_PROTOCOL_DRIFT",
                "OpenHands Conversation stats have an invalid usage envelope",
                502,
            )
        stats_value = cast(dict[str, Any], stats)
        usage_to_metrics = stats_value.get("usage_to_metrics", {})
        if not isinstance(usage_to_metrics, dict):
            raise DomainError(
                "RUNTIME_USAGE_PROTOCOL_DRIFT",
                "OpenHands Conversation stats have an invalid usage envelope",
                502,
            )
        snapshots: list[RuntimeUsageSnapshot] = []
        for raw_usage_id, raw_metrics in sorted(
            cast(dict[object, object], usage_to_metrics).items(),
            key=lambda item: str(item[0]),
        ):
            usage_id = str(raw_usage_id)
            if not usage_id or len(usage_id) > 200 or not isinstance(raw_metrics, dict):
                raise DomainError(
                    "RUNTIME_USAGE_PROTOCOL_DRIFT",
                    "OpenHands usage identity or metrics are invalid",
                    502,
                )
            metrics = cast(dict[str, Any], raw_metrics)
            raw_tokens = metrics.get("accumulated_token_usage")
            if raw_tokens is not None and not isinstance(raw_tokens, dict):
                raise DomainError(
                    "RUNTIME_USAGE_PROTOCOL_DRIFT",
                    "OpenHands token usage is invalid",
                    502,
                    {"usage_id": usage_id},
                )
            tokens = cast(dict[str, Any], raw_tokens) if isinstance(raw_tokens, dict) else {}

            def counter(
                name: str,
                *,
                token_snapshot: dict[str, Any] = tokens,
                current_usage_id: str = usage_id,
            ) -> int:
                value = token_snapshot.get(name, 0)
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise DomainError(
                        "RUNTIME_USAGE_PROTOCOL_DRIFT",
                        "OpenHands token usage contains an invalid counter",
                        502,
                        {"usage_id": current_usage_id, "field": name},
                    )
                return value

            raw_cost = metrics.get("accumulated_cost", 0.0)
            if (
                isinstance(raw_cost, bool)
                or not isinstance(raw_cost, int | float)
                or not math.isfinite(float(raw_cost))
                or float(raw_cost) < 0
            ):
                raise DomainError(
                    "RUNTIME_USAGE_PROTOCOL_DRIFT",
                    "OpenHands usage contains an invalid accumulated cost",
                    502,
                    {"usage_id": usage_id},
                )
            snapshots.append(
                RuntimeUsageSnapshot(
                    usage_id=usage_id,
                    model_name=str(metrics.get("model_name") or "default")[:200],
                    accumulated_cost=float(raw_cost),
                    prompt_tokens=counter("prompt_tokens"),
                    completion_tokens=counter("completion_tokens"),
                    cache_read_tokens=counter("cache_read_tokens"),
                    cache_write_tokens=counter("cache_write_tokens"),
                    reasoning_tokens=counter("reasoning_tokens"),
                    context_window=counter("context_window"),
                    per_turn_tokens=counter("per_turn_token"),
                )
            )
        return tuple(snapshots)

    @classmethod
    def _task_usage_snapshots(
        cls, state: dict[str, Any], *, source_cursor: str | None
    ) -> tuple[RuntimeTaskUsageSnapshot, ...]:
        """Normalize only the formal cumulative Task metrics exposed by 1.40.0."""

        stats = state.get("stats")
        if stats is None:
            return ()
        if not isinstance(stats, dict):
            raise DomainError(
                "RUNTIME_TASK_USAGE_PROTOCOL_DRIFT",
                "OpenHands Conversation stats have an invalid Task usage envelope",
                502,
            )
        stats_map = cast(dict[str, object], stats)
        raw_usage_map = stats_map.get("usage_to_metrics", {})
        if not isinstance(raw_usage_map, dict):
            raise DomainError(
                "RUNTIME_TASK_USAGE_PROTOCOL_DRIFT",
                "OpenHands Conversation stats have an invalid Task usage envelope",
                502,
            )
        snapshots: list[RuntimeTaskUsageSnapshot] = []
        for usage_id, raw_metrics in sorted(
            cast(dict[object, object], raw_usage_map).items(),
            key=lambda item: str(item[0]),
        ):
            key = str(usage_id)
            if not key.startswith("task:"):
                continue
            task_id = key.removeprefix("task:")
            if not task_id or len(task_id) > 100 or not isinstance(raw_metrics, dict):
                raise DomainError(
                    "RUNTIME_TASK_USAGE_PROTOCOL_DRIFT",
                    "OpenHands Task usage has an invalid identity or metrics snapshot",
                    502,
                    {"usage_id": key[:120]},
                )
            metrics = cast(dict[str, object], raw_metrics)
            raw_tokens = metrics.get("accumulated_token_usage")
            if raw_tokens is not None and not isinstance(raw_tokens, dict):
                raise DomainError(
                    "RUNTIME_TASK_USAGE_PROTOCOL_DRIFT",
                    "OpenHands Task token usage snapshot is invalid",
                    502,
                    {"task_id": task_id},
                )
            tokens = cast(dict[str, object], raw_tokens) if isinstance(raw_tokens, dict) else {}

            def nonnegative_int(
                field: str,
                *,
                token_snapshot: dict[str, object] = tokens,
                runtime_task_id: str = task_id,
            ) -> int:
                value = token_snapshot.get(field, 0)
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise DomainError(
                        "RUNTIME_TASK_USAGE_PROTOCOL_DRIFT",
                        "OpenHands Task token usage contains an invalid counter",
                        502,
                        {"task_id": runtime_task_id, "field": field},
                    )
                return value

            raw_cost = metrics.get("accumulated_cost", 0.0)
            if (
                isinstance(raw_cost, bool)
                or not isinstance(raw_cost, int | float)
                or not math.isfinite(float(raw_cost))
                or float(raw_cost) < 0
            ):
                raise DomainError(
                    "RUNTIME_TASK_USAGE_PROTOCOL_DRIFT",
                    "OpenHands Task usage contains an invalid accumulated cost",
                    502,
                    {"task_id": task_id},
                )
            model_name = str(metrics.get("model_name") or "default")[:200]
            accumulated_cost = float(raw_cost)
            prompt_tokens = nonnegative_int("prompt_tokens")
            completion_tokens = nonnegative_int("completion_tokens")
            cache_read_tokens = nonnegative_int("cache_read_tokens")
            cache_write_tokens = nonnegative_int("cache_write_tokens")
            reasoning_tokens = nonnegative_int("reasoning_tokens")
            context_window = nonnegative_int("context_window")
            per_turn_tokens = nonnegative_int("per_turn_token")
            normalized: dict[str, str | float | int] = {
                "task_id": task_id,
                "model_name": model_name,
                "accumulated_cost": accumulated_cost,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cache_read_tokens": cache_read_tokens,
                "cache_write_tokens": cache_write_tokens,
                "reasoning_tokens": reasoning_tokens,
                "context_window": context_window,
                "per_turn_tokens": per_turn_tokens,
            }
            snapshots.append(
                RuntimeTaskUsageSnapshot(
                    task_id=task_id,
                    source_cursor=source_cursor,
                    digest=cls._canonical_digest(normalized),
                    model_name=model_name,
                    accumulated_cost=accumulated_cost,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cache_read_tokens=cache_read_tokens,
                    cache_write_tokens=cache_write_tokens,
                    reasoning_tokens=reasoning_tokens,
                    context_window=context_window,
                    per_turn_tokens=per_turn_tokens,
                )
            )
        return tuple(snapshots)

    async def stream_events(
        self, handle: RuntimeHandle, *, after_seq: int | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """Project an authorized session socket without persisting its sequence."""

        projection = _TransientStreamProjection()
        route = self._environment_route(handle.job_id)
        if route is not None and controller_is_remote(self.settings):
            if not handle.runtime_resource_id or not handle.runtime_resource_name:
                raise DomainError(
                    "AGENT_STREAM_UNAVAILABLE",
                    "The isolated Runtime stream has no verified sandbox binding",
                    409,
                )
            stream = DockerControllerClient(
                self.settings, http_transport=self._transport()
            ).stream_runtime_events(
                resource_name=handle.runtime_resource_name,
                resource_id=handle.runtime_resource_id,
                conversation_id=handle.conversation_id,
                after_seq=after_seq,
            )
            try:
                async for event in stream:
                    for visible in projection.project(
                        cast(dict[str, object], event), self._visible_stream_event
                    ):
                        yield visible
                for visible in projection.close_all():
                    yield visible
            finally:
                close = getattr(stream, "aclose", None)
                if close is not None:
                    await close()
            return

        base_url = self._base_url_for_handle(handle)
        websocket_url = (
            f"{base_url.replace('https://', 'wss://').replace('http://', 'ws://')}"
            f"/sockets/session/{handle.conversation_id}"
        )
        if after_seq is not None:
            websocket_url += f"?after_seq={after_seq}"
        async with connect(
            websocket_url,
            open_timeout=10,
            ping_interval=20,
            ping_timeout=20,
            max_size=2 * 1024 * 1024,
        ) as upstream:
            await upstream.send(
                json.dumps(
                    {
                        "type": "auth",
                        "session_api_key": self._session_key_for_handle(handle),
                    }
                )
            )
            async for raw in upstream:
                if not isinstance(raw, str):
                    continue
                try:
                    value: object = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(value, dict):
                    continue
                event = cast(dict[str, object], value)
                for visible in projection.project(event, self._visible_stream_event):
                    yield visible
        for visible in projection.close_all():
            yield visible

    def _wait_for_wakeup_frame(
        self,
        handle: RuntimeHandle,
        *,
        channel: Literal["CONVERSATION", "BASH"],
        timeout_seconds: float,
    ) -> bool:
        route = self._environment_route(handle.job_id)
        if route is not None and controller_is_remote(self.settings):
            if not handle.runtime_resource_id or not handle.runtime_resource_name:
                raise DomainError(
                    "RUNTIME_WAKEUP_UNAVAILABLE",
                    "The isolated Runtime wake-up has no verified sandbox binding",
                    409,
                )
            return DockerControllerClient(
                self.settings, http_transport=self._transport()
            ).wait_runtime_event(
                resource_name=handle.runtime_resource_name,
                resource_id=handle.runtime_resource_id,
                conversation_id=handle.conversation_id if channel == "CONVERSATION" else "",
                channel=channel,
                timeout_seconds=timeout_seconds,
            )

        base_url = self._base_url_for_handle(handle)
        path = (
            f"/sockets/events/{handle.conversation_id}"
            if channel == "CONVERSATION"
            else "/sockets/bash-events"
        )
        websocket_url = (
            f"{base_url.replace('https://', 'wss://').replace('http://', 'ws://')}{path}"
        )
        with sync_connect(
            websocket_url,
            open_timeout=10,
            ping_interval=20,
            ping_timeout=20,
            max_size=2 * 1024 * 1024,
        ) as upstream:
            upstream.send(
                json.dumps(
                    {
                        "type": "auth",
                        "session_api_key": self._session_key_for_handle(handle),
                    }
                )
            )
            try:
                upstream.recv(timeout=timeout_seconds)
            except TimeoutError:
                return False
            return True

    @staticmethod
    def _bash_event_identity(raw: object) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        event = cast(dict[str, object], raw)
        event_id = str(event.get("id") or "")
        if not event_id:
            return None
        return {
            "event_id": event_id,
            "kind": str(event.get("kind") or "UNKNOWN")[:80],
            "timestamp": str(event.get("timestamp") or "")[:80],
            "command_id": str(event.get("command_id") or "")[:200] or None,
            "order": event.get("order") if isinstance(event.get("order"), int) else None,
            "exit_code": (
                event.get("exit_code") if isinstance(event.get("exit_code"), int) else None
            ),
            "actor": "HUMAN_OR_SYSTEM",
            "source": "DIRECT_BASH",
        }

    def _read_bash_event_identities(
        self, handle: RuntimeHandle, cursor: str | None
    ) -> tuple[tuple[dict[str, Any], ...], str | None]:
        """Read a bounded Bash page after the last stable timestamp/event identity."""
        cursor_timestamp = ""
        cursor_event_id = ""
        if cursor:
            try:
                cursor_value = cast(object, json.loads(cursor))
            except ValueError:
                cursor_value = None
            if isinstance(cursor_value, dict):
                cursor_item = cast(dict[str, object], cursor_value)
                cursor_timestamp = str(cursor_item.get("timestamp") or "")
                cursor_event_id = str(cursor_item.get("event_id") or "")
        data = self._request(
            "GET",
            "/api/bash/bash_events/search",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            params=(
                {"timestamp__gte": cursor_timestamp, "limit": 100}
                if cursor_timestamp
                else {"limit": 100}
            ),
        )
        identities = tuple(
            item
            for raw in cast(list[object], data.get("items") or [])
            for item in [self._bash_event_identity(raw)]
            if item is not None
            and (str(item["timestamp"]), str(item["event_id"]))
            > (cursor_timestamp, cursor_event_id)
        )
        if len(identities) >= 100:
            raise DomainError(
                "RUNTIME_BASH_COMPENSATION_BACKLOG",
                "Bash REST compensation exceeded one bounded page; retry after review",
                409,
            )
        next_cursor = (
            json.dumps(
                {
                    "timestamp": identities[-1]["timestamp"],
                    "event_id": identities[-1]["event_id"],
                },
                separators=(",", ":"),
            )
            if identities
            else cursor
        )
        return identities, next_cursor

    def wait_for_wakeup(
        self,
        handle: RuntimeHandle,
        *,
        channel: Literal["CONVERSATION", "BASH"],
        timeout_seconds: float,
        cursor: str | None = None,
    ) -> RuntimeWakeup:
        try:
            notified = self._wait_for_wakeup_frame(
                handle,
                channel=channel,
                timeout_seconds=timeout_seconds,
            )
        except (
            OSError,
            TimeoutError,
            ConnectionClosed,
            InvalidHandshake,
            DockerControllerError,
        ) as exc:
            raise DomainError(
                "RUNTIME_WAKEUP_UNAVAILABLE",
                "OpenHands Runtime wake-up channel is unavailable; REST polling remains active",
                503,
            ) from exc
        if channel == "CONVERSATION":
            return RuntimeWakeup(channel=channel, notified=notified, cursor=cursor)
        events, next_cursor = self._read_bash_event_identities(handle, cursor)
        return RuntimeWakeup(
            channel=channel,
            notified=notified or bool(events),
            cursor=next_cursor,
            events=events,
        )

    @classmethod
    def _visible_stream_event(cls, event: dict[str, object]) -> tuple[dict[str, Any], ...]:
        """Project only user-visible, formal events into a transient browser stream.

        The browser owns this short-lived projection.  REST event reads remain the
        recovery source after a refresh, and provider-private reasoning fields are
        never included in the stream.
        """

        kind = str(event.get("kind") or "")
        if cls._is_legacy_autotitle_protocol_error(cast(dict[str, Any], event)):
            return ()
        if kind == "StreamingDeltaEvent":
            content = event.get("content")
            return (
                ({"type": "delta", "content": redact_secret_text(content)},)
                if isinstance(content, str) and content
                else ()
            )

        if kind not in {
            "ActionEvent",
            "ObservationEvent",
            "CondensationRequest",
            "Condensation",
            "SecurityAnalysisEvent",
            "ConversationErrorEvent",
            "MessageEvent",
        }:
            return ()

        if kind == "MessageEvent":
            raw_message = event.get("llm_message")
            message = cast(dict[str, object], raw_message) if isinstance(raw_message, dict) else {}
            if str(message.get("role") or "").lower() != "assistant":
                return ()

        raw = cast(dict[str, Any], event)
        event_id = cls._event_identity(raw)[0]
        payload = cls._event_payload(raw)
        # A streamed assistant MessageEvent can be progress while its native
        # conversation remains running. REST marks the event final only after
        # the authoritative native completion read confirms it.
        if kind == "MessageEvent":
            payload["final_reply"] = False
        projected = {
            "id": event_id,
            "event_type": cls._event_type(raw),
            "payload": payload,
        }
        return ({"type": "event", "event": projected},)

    def inspect(self, handle: RuntimeHandle) -> RuntimeResult:
        base_url = self._base_url_for_handle(handle)
        data = self._conversation_state(handle)
        status = str(data.get("execution_status") or "running").lower()
        cursor = str(data.get("leaf_event_id") or handle.cursor or "") or None
        if status == "finished":
            turn_anchor = str(data.get("last_user_message_id") or handle.cursor or "") or None
            items, event_cursor = self._events(
                handle.conversation_id,
                turn_anchor,
                base_url=base_url,
                session_api_key=self._session_key_for_handle(handle),
            )
            result = self._result_from_events(
                handle,
                items,
                event_cursor or cursor,
                assistant_message_is_final=True,
            )
            # A finished status without a completion event after this turn's
            # anchor can occur while event persistence is catching up.  Keep
            # polling instead of completing the turn with an old or empty
            # result.
            return result or RuntimeResult(status="RUNNING", cursor=event_cursor or handle.cursor)
        if status in {"error", "stuck"}:
            return RuntimeResult(
                status="FAILED",
                error=str(data.get("error") or f"OpenHands status: {status}"),
                cursor=cursor,
            )
        if status == "waiting_for_confirmation":
            return RuntimeResult(
                status="CONFIRMATION_REQUIRED",
                cursor=cursor,
            )
        return RuntimeResult(status="RUNNING", cursor=cursor)

    def _message_user_event_ids(self, handle: RuntimeHandle) -> frozenset[str]:
        """Read a bounded native identity window, without inspecting message text."""

        page = self._request(
            "GET",
            f"/api/conversations/{handle.conversation_id}/events/search",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            params={
                # EventService's query filter uses the Python class identity;
                # the short JSON discriminator below is only a response type.
                "kind": "openhands.sdk.event.llm_convertible.message.MessageEvent",
                "source": "user",
                "sort_order": "TIMESTAMP_DESC",
                "limit": 100,
            },
        )
        items = page.get("items")
        if not isinstance(items, list):
            raise DomainError(
                "RUNTIME_MESSAGE_IDENTITY_UNAVAILABLE",
                "OpenHands did not return a formal user event identity window",
                502,
            )
        identities: set[str] = set()
        for item in items:
            if (
                not isinstance(item, dict)
                or item.get("kind") != "MessageEvent"
                or item.get("source") != "user"
            ):
                raise DomainError(
                    "RUNTIME_MESSAGE_IDENTITY_UNAVAILABLE",
                    "OpenHands returned an invalid formal user event identity",
                    502,
                )
            identity = self._formal_identity(item.get("id"), field="id", required=True)
            assert identity is not None
            identities.add(identity)
        return frozenset(identities)

    def _appended_user_event_id(self, handle: RuntimeHandle, before: frozenset[str]) -> str:
        # A running native step can defer base_state.json autosave even though
        # the MessageEvent is already durable. Never claim an old state/handle
        # cursor. Set membership is independent of page order and content. If
        # concurrent writers add several events, preserve uncertainty instead
        # of assigning another request's event to this message.
        try:
            added = self._message_user_event_ids(handle) - before
        except DomainError as exc:
            raise DomainError(
                "AGENT_MESSAGE_DELIVERY_AMBIGUOUS",
                "The message was accepted but its formal identity could not be read",
                504,
                {"outcome_unknown": True},
            ) from exc
        if len(added) != 1:
            raise DomainError(
                "AGENT_MESSAGE_DELIVERY_AMBIGUOUS",
                "The message was accepted but its formal identity is not unique",
                504,
                {"outcome_unknown": True},
            )
        return next(iter(added))

    def send_message(
        self, handle: RuntimeHandle, content: str, image_urls: tuple[str, ...] = ()
    ) -> RuntimeResult:
        return self._submit_user_message(handle, content, image_urls, run=True)

    def append_message(self, handle: RuntimeHandle, content: str) -> RuntimeResult:
        return self._submit_user_message(handle, content, (), run=False)

    def _submit_user_message(
        self, handle: RuntimeHandle, content: str, image_urls: tuple[str, ...], *, run: bool
    ) -> RuntimeResult:
        try:
            image_urls = self._vision_image_urls(handle, image_urls)
            before = self._message_user_event_ids(handle)
        except DomainError as exc:
            if run and exc.status < 500:
                raise
            # A failed read cannot have created a user event. The caller may
            # safely retry this submission with the original idempotency key.
            raise DomainError(
                "RUNTIME_MESSAGE_NOT_SUBMITTED",
                "消息未发送：暂时无法读取会话，请重试",
                503,
                {"native_append_started": False},
            ) from exc
        parts: list[dict[str, Any]] = []
        if content:
            parts.append({"type": "text", "text": content})
        if image_urls:
            parts.append({"type": "image", "image_urls": list(image_urls)})
        try:
            created = self._request(
                "POST",
                f"/api/conversations/{handle.conversation_id}/events",
                base_url=self._base_url_for_handle(handle),
                session_api_key=self._session_key_for_handle(handle),
                # A native running Agent may hold its event-state lock until the
                # current LLM/tool step finishes. This formal event append must
                # wait for that boundary rather than timing out at the ordinary
                # short control-request limit and inviting a duplicate retry.
                timeout=3600 if run else 30,
                json={
                    "role": "user",
                    "content": parts,
                    "run": run,
                },
            )
        except DomainError as exc:
            if run and self._is_v2_run_slot_rejection(handle, exc):
                return self._retry_v2_persisted_user_event_run(
                    handle, self._appended_user_event_id(handle, before)
                )
            error_code = self._safe_diagnostic_token(exc.code)
            logger.warning(
                "native_user_event_append_failed conversation=%s runtime=%s "
                "error_code=%s error_code_fingerprint=%s status=%s outcome_unknown=%s "
                "text_chars=%s image_count=%s",
                self._diagnostic_fingerprint(handle.conversation_id),
                self._diagnostic_fingerprint(
                    handle.runtime_resource_name or handle.runtime_resource_id
                ),
                error_code,
                None if error_code else self._diagnostic_fingerprint(exc.code),
                exc.status,
                exc.details.get("outcome_unknown") is True,
                len(content),
                len(image_urls),
            )
            raise
        cursor_value: object | None = None
        cursor_source = "missing"
        # Newer native responses can provide the exact appended event ID.
        # Success-only responses require formal EventLog identity reconciliation.
        for field in ("event_id", "id"):
            if created.get(field):
                cursor_value = created[field]
                cursor_source = field
                break
        if not cursor_value:
            cursor_value = self._appended_user_event_id(handle, before)
            cursor_source = "formal_event_identity_delta"
        cursor = str(cursor_value) if cursor_value else None
        logger.warning(
            "native_user_event_append_accepted conversation=%s runtime=%s cursor=%s "
            "cursor_source=%s text_chars=%s image_count=%s",
            self._diagnostic_fingerprint(handle.conversation_id),
            self._diagnostic_fingerprint(
                handle.runtime_resource_name or handle.runtime_resource_id
            ),
            self._diagnostic_fingerprint(cursor),
            cursor_source,
            len(content),
            len(image_urls),
        )
        return RuntimeResult(status="RUNNING" if run else "IDLE", cursor=cursor)

    @staticmethod
    def _is_v2_run_slot_rejection(handle: RuntimeHandle, error: DomainError) -> bool:
        """Recognize the 1.54 guarantee: the user event exists but `/run` did not start."""

        return (
            handle.protocol_profile in {"OH_FW_V2", "OH_FW_V3", "OH_FW_V4", "OH_FW_V5"}
            and error.code == "OPENHANDS_REQUEST_FAILED"
            and error.details.get("status_code") == 429
            and error.details.get("outcome_unknown") is False
        )

    def _retry_v2_persisted_user_event_run(
        self, handle: RuntimeHandle, cursor: str
    ) -> RuntimeResult:
        """Confirm the persisted native event, then retry only `/run` once."""

        try:
            self.run(replace(handle, cursor=cursor))
        except DomainError as run_error:
            run_status = run_error.details.get("status_code")
            if (
                run_error.code == "OPENHANDS_REQUEST_FAILED"
                and run_error.details.get("outcome_unknown") is False
                and run_status == 409
            ):
                # A concurrent `/run` won the race. The persisted event remains
                # the only user-message identity returned to the browser.
                return RuntimeResult(status="RUNNING", cursor=cursor)
            if (
                run_error.code == "OPENHANDS_REQUEST_FAILED"
                and run_error.details.get("outcome_unknown") is False
                and run_status == 429
            ):
                logger.warning(
                    "native_user_event_saved_run_capacity_exceeded conversation=%s runtime=%s "
                    "cursor=%s",
                    self._diagnostic_fingerprint(handle.conversation_id),
                    self._diagnostic_fingerprint(
                        handle.runtime_resource_name or handle.runtime_resource_id
                    ),
                    self._diagnostic_fingerprint(cursor),
                )
                raise DomainError(
                    "AGENT_RUN_CAPACITY_EXCEEDED",
                    "The user message was saved but the Agent Server has no run capacity",
                    429,
                    {
                        "event_persisted": True,
                        "cursor": cursor,
                        "retry_operation": "run",
                        "outcome_unknown": False,
                    },
                ) from run_error
            raise
        logger.warning(
            "native_user_event_saved_run_retried conversation=%s runtime=%s cursor=%s",
            self._diagnostic_fingerprint(handle.conversation_id),
            self._diagnostic_fingerprint(
                handle.runtime_resource_name or handle.runtime_resource_id
            ),
            self._diagnostic_fingerprint(cursor),
        )
        return RuntimeResult(status="RUNNING", cursor=cursor)

    def upload_workspace_file(
        self,
        handle: RuntimeHandle,
        *,
        filename: str,
        content_type: str,
        content: bytes,
        attachment_owner_id: str | None = None,
    ) -> str:
        """Write an attachment via OpenHands' formal workspace file API."""
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename).strip("._-")[:181] or "attachment"
        # Attachment object names are opaque and scoped to the platform
        # conversation.  Keep the user-facing filename exclusively in the
        # database projection; it must not leak into the workspace path.
        owner_id = attachment_owner_id or handle.conversation_id
        try:
            owner_id = str(UUID(owner_id))
        except (TypeError, ValueError) as exc:
            raise DomainError("RUNTIME_PROTOCOL_ERROR", "附件会话标识无效", 502) from exc
        # Keep an opaque, conversation-scoped object prefix while retaining a
        # safe display suffix.  The suffix lets the workspace and browsers
        # identify ordinary files (notably PDFs) without trusting a caller
        # supplied path.
        workspace_root = self._validated_workspace_root(handle.workspace_root)
        # A FlowRun input upload has no separate working directory: its frozen
        # record root is the directory. Compare canonical strings on both sides.
        expected_directory = handle.working_directory or workspace_root.as_posix()
        working_directory = PurePosixPath(expected_directory)
        if (
            not working_directory.is_absolute()
            or not working_directory.is_relative_to(workspace_root)
            or working_directory.as_posix() != expected_directory
            or any(part in {"", ".", ".."} for part in working_directory.parts)
        ):
            raise DomainError(
                "RUNTIME_WORKSPACE_INVALID",
                "The Agent Workspace working directory is invalid",
                422,
            )
        target = f"{working_directory}/.uploads/{owner_id}-{uuid4().hex}--{safe_name}"
        try:
            response = self._transport().regular.post(
                f"{self._base_url_for_handle(handle)}/api/file/upload",
                headers={"X-Session-API-Key": self._session_key_for_handle(handle)},
                params={"path": target},
                files={"file": (safe_name, content, content_type)},
                timeout=_ATTACHMENT_UPLOAD_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "OpenHands 工作区文件上传被拒绝",
                503,
                {"status_code": exc.response.status_code},
            ) from exc
        except httpx.HTTPError as exc:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE", "OpenHands 工作区文件上传不可用", 503
            ) from exc
        return target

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
        values = {
            "root": handle.workspace_root,
            "repository": repository_path,
            "action": action,
            "ref": ref,
            "expected_head": expected_head,
            "expected_ref": expected_ref,
        }
        result = self._request(
            "POST",
            "/api/bash/execute_bash_command",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={
                "command": "python3 -c "
                + shlex.quote(WORKSPACE_GIT_SCRIPT)
                + " "
                + shlex.quote(json.dumps(values)),
                "timeout": 15,
            },
            timeout=18,
        )
        try:
            data = json.loads(str(result.get("stdout") or ""))
            if result.get("exit_code") != 0 or not isinstance(data, dict):
                raise ValueError("Invalid Git result")
        except (TypeError, ValueError) as exc:
            raise DomainError("AGENT_WORKSPACE_GIT_UNAVAILABLE", "Git 操作暂时不可用", 503) from exc
        if data.get("ok") is True:
            return
        code = str(data.get("error", "UNAVAILABLE"))
        messages = {
            "REMOTE_UNAVAILABLE": "远端状态待确认，请检查工作区 Git 认证和网络后重试",
            "BRANCH_INVALID": "请选择有效的本地或远程跟踪分支",
            "BRANCH_MISSING": "分支已不存在，请刷新分支列表",
            "LOCAL_EXISTS": "已存在同名本地分支，请选择该本地分支",
            "STALE": "当前分支或提交已变化，请刷新后重新选择",
            "BUSY": "该仓库正在切换分支，请稍后重试",
            "SWITCH_CONFLICT": (
                "无法切换分支，请先处理未提交或未跟踪文件、进行中的合并及其他工作树占用"
            ),
        }
        raise DomainError(
            "AGENT_WORKSPACE_GIT_" + code,
            messages.get(code, "Git 操作未完成，请刷新仓库状态后重试"),
            502 if code == "REMOTE_UNAVAILABLE" else 409,
        )

    def workspace_git_identity(
        self,
        handle: RuntimeHandle,
        *,
        identity: tuple[str, str] | None = None,
        profile: tuple[str, str] | None = None,
        credential_file: str | None = None,
    ) -> dict[str, str | bool]:
        values: dict[str, object] = {"root": handle.workspace_root}
        if profile is not None:
            values["profile"] = list(profile)
        if identity is not None:
            values.update(author=identity[0], email=identity[1])
        if credential_file is not None:
            values["credential_file"] = credential_file
        result = self._request(
            "POST",
            "/api/bash/execute_bash_command",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={
                "command": "python3 -c "
                + shlex.quote(GIT_IDENTITY_SCRIPT)
                + " "
                + shlex.quote(json.dumps(values)),
                "timeout": 12,
            },
            timeout=15,
        )
        try:
            if result.get("exit_code") != 0:
                stderr = redact_secret_text(str(result.get("stderr") or ""))[:240]
                stdout = redact_secret_text(str(result.get("stdout") or ""))[:240]
                logger.warning(
                    "workspace_git_identity_command_failed runtime=%s exit_code=%s "
                    "stderr=%r stdout=%r",
                    self._diagnostic_fingerprint(handle.runtime_resource_name),
                    result.get("exit_code"),
                    stderr,
                    stdout,
                )
                raise ValueError("Git operation failed")
            raw = json.loads(str(result.get("stdout") or ""))
            if not isinstance(raw, dict):
                raise ValueError("Invalid Git configuration response")
            data = cast(dict[str, object], raw)
            author, email, configured = (
                data.get("author"),
                data.get("email"),
                data.get("configured"),
            )
            if (
                not isinstance(author, str)
                or not isinstance(email, str)
                or not isinstance(configured, bool)
            ):
                raise ValueError("Invalid Git identity")
            if credential_file is not None and data.get("credential_configured") is not True:
                raise ValueError("Managed credential registration was not confirmed")
            if identity is not None and (not configured or (author, email) != identity):
                raise ValueError("Git write was not confirmed")
            return {
                "author": author if configured else "",
                "email": email if configured else "",
                "configured": configured,
            }
        except (ValueError, TypeError) as exc:
            raise DomainError(
                "AGENT_GIT_CONFIG_UNAVAILABLE", "无法确认工作区 Git 配置，请稍后重试", 503
            ) from exc

    def workspace_snapshot(self, handle: RuntimeHandle, path: str) -> RuntimeWorkspaceSnapshot:
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_resource(handle.runtime_resource_name)
        try:
            response = self._transport().regular.get(
                f"{base_url}/api/file/archive",
                headers={"X-Session-API-Key": session_api_key},
                params={"path": path, "format": "tar.gz", "use_default_excludes": "true"},
                timeout=45,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE", "OpenHands 工作区文件索引不可用", 503
            ) from exc
        encoded_archive_root = response.headers.get("X-Archive-Repo-Root")
        try:
            archive_root = (
                unquote(encoded_archive_root, errors="strict") if encoded_archive_root else path
            )
        except UnicodeDecodeError as exc:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE", "OpenHands 工作区文件索引路径无效", 503
            ) from exc
        parsed_root = PurePosixPath(archive_root)
        if (
            not parsed_root.is_absolute()
            or parsed_root.as_posix() != archive_root
            or ".." in parsed_root.parts
            or archive_root != path
        ):
            raise DomainError("EXECUTOR_UNAVAILABLE", "OpenHands 工作区文件索引路径无效", 503)
        entries: dict[str, RuntimeWorkspaceEntry] = {}
        try:
            with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as archive:
                for member in archive:
                    parts = PurePosixPath(member.name).parts
                    if len(parts) <= 1:
                        continue
                    relative = "/".join(parts[1:])
                    relative_parts = PurePosixPath(relative).parts
                    if not relative or any(
                        part in {"", ".", ".."} or part.startswith(".") for part in relative_parts
                    ):
                        continue
                    entry_path = f"{archive_root.rstrip('/')}/{relative}"
                    kind = "directory" if member.isdir() else "file"
                    entries[entry_path] = RuntimeWorkspaceEntry(entry_path, kind, member.size)
                    for index in range(1, len(relative_parts)):
                        parent = f"{archive_root.rstrip('/')}/{'/'.join(relative_parts[:index])}"
                        entries.setdefault(parent, RuntimeWorkspaceEntry(parent, "directory"))
        except (tarfile.TarError, OSError, ValueError) as exc:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE", "OpenHands 工作区文件索引格式无效", 503
            ) from exc
        repository = {
            "path": archive_root,
            "remote": response.headers.get("X-Archive-Repo-Remote", ""),
            "branch": response.headers.get("X-Archive-Branch", ""),
            "head": response.headers.get("X-Archive-Head-Commit", ""),
        }
        repositories = (repository,) if any(repository.values()) else ()
        entries_by_path = tuple(sorted(entries.values(), key=lambda item: item.path.lower()))
        return RuntimeWorkspaceSnapshot(entries_by_path, repositories)

    def download_workspace_file(self, handle: RuntimeHandle, path: str) -> RuntimeWorkspaceFile:
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_resource(handle.runtime_resource_name)
        try:
            response = self._transport().regular.get(
                f"{base_url}/api/file/download",
                headers={"X-Session-API-Key": session_api_key},
                params={"path": path},
                timeout=45,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise DomainError("EXECUTOR_UNAVAILABLE", "OpenHands 工作区文件不可用", 503) from exc
        return RuntimeWorkspaceFile(
            filename=Path(path).name,
            content_type=response.headers.get("content-type", "application/octet-stream"),
            content=response.content,
        )

    @staticmethod
    def _stored_event_count(state: dict[str, Any] | None) -> int | None:
        value = (state or {}).get("stored_event_count")
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise DomainError(
                "RUNTIME_EVENT_COUNT_INVALID",
                "OpenHands returned an invalid stored event count",
                502,
            )
        return value

    @classmethod
    def _conversation_context_from_state(cls, state: dict[str, Any]) -> dict[str, int | str | None]:
        """Expose the current LLM's formal OpenHands context usage snapshot."""
        agent = cast(object, state.get("agent"))
        agent_config = cast(dict[str, Any], agent) if isinstance(agent, dict) else {}
        llm = (
            cast(dict[str, Any], agent_config.get("llm"))
            if isinstance(agent_config.get("llm"), dict)
            else {}
        )
        condenser = (
            cast(dict[str, Any], agent_config.get("condenser"))
            if isinstance(agent_config.get("condenser"), dict)
            else {}
        )
        usage_id = llm.get("usage_id")
        provider_id = cls._flowweave_provider_id(usage_id)
        usage_snapshots = cls._usage_snapshots(state)
        active_usage = next(
            (
                usage
                for usage in usage_snapshots
                if isinstance(usage_id, str) and usage.usage_id == usage_id
            ),
            None,
        )
        model = llm.get("model")
        # ``usage_id`` is the authoritative association. Older persisted
        # Conversations can carry an LLM configuration whose usage_id predates
        # the persisted stats key, though. In that narrow case OpenHands still
        # gives us an unambiguous formal association when there is exactly one
        # non-task, non-condenser metric bucket for the active model. Do not
        # select among multiple buckets: that would turn a display projection
        # into an unsafe guess after a model switch or delegated work.
        if active_usage is None and isinstance(model, str):
            compatible_usages = tuple(
                usage
                for usage in usage_snapshots
                if not usage.usage_id.startswith(("task:", "condenser"))
                and usage.model_name == model
            )
            if len(compatible_usages) == 1:
                active_usage = compatible_usages[0]
        # The fixed Runtime catalog is product truth for known models.  The
        # active usage bucket is still the sole source of token consumption,
        # but providers may report a larger, drifting generic context window
        # (for example 1.1m for gpt-5.6-sol) and must not change this display.
        catalog_window = declared_context_window(model) if isinstance(model, str) else None
        raw_window = llm.get("max_input_tokens")
        configured_window = (
            raw_window
            if isinstance(raw_window, int) and not isinstance(raw_window, bool) and raw_window > 0
            else None
        )
        usage_window = (
            active_usage.context_window
            if active_usage is not None and active_usage.context_window > 0
            else None
        )
        window = catalog_window or configured_window or usage_window
        cumulative = 0
        found = False
        for usage in usage_snapshots:
            cumulative += (
                usage.prompt_tokens
                + usage.completion_tokens
                + usage.cache_read_tokens
                + usage.cache_write_tokens
                + usage.reasoning_tokens
            )
            found = True
        return {
            # ``per_turn_token`` is only the latest completed LLM request. It
            # is never a safe approximation of the current active View and
            # must not be accumulated locally across turns or condensations.
            # The exact value is merged by ``conversation_context`` from the
            # dedicated OpenHands current-View endpoint.
            "used_tokens": None,
            "window_tokens": window,
            "cumulative_tokens": cumulative if found else None,
            "usage_current": False,
            "provider_id": provider_id,
            "model_name": llm.get("model") if isinstance(llm.get("model"), str) else None,
            "reasoning_effort": (
                llm.get("reasoning_effort")
                if isinstance(llm.get("reasoning_effort"), str)
                else None
            ),
            "condenser_max_size": (
                condenser.get("max_size") if isinstance(condenser.get("max_size"), int) else None
            ),
            "condenser_max_tokens": (
                condenser.get("max_tokens")
                if isinstance(condenser.get("max_tokens"), int)
                else None
            ),
        }

    def _conversation_view_context_metrics(
        self, handle: RuntimeHandle
    ) -> tuple[int, int | None] | None:
        payload = self._request(
            "GET",
            f"/api/conversations/{handle.conversation_id}/context",
            missing_ok=True,
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS,
        )
        if payload.get("_flowweave_missing") is True:
            # Historical frozen Runtime contracts may predate this endpoint.
            # Their current View usage is unknown; never fall back to the
            # latest request's ``per_turn_token``.
            return None
        total_tokens = payload.get("total_tokens")
        if isinstance(total_tokens, bool) or not isinstance(total_tokens, int) or total_tokens < 0:
            raise DomainError(
                "RUNTIME_USAGE_PROTOCOL_DRIFT",
                "OpenHands current View context metrics are invalid",
                502,
                {"field": "total_tokens"},
            )

        # The first FlowWeave 1.47 fork exposed only ``total_tokens`` from
        # this endpoint. Existing generations may therefore support the
        # endpoint without yet exposing the current View event count.
        # Preserve their exact token projection, but keep event usage unknown
        # instead of falling back to the complete loaded EventLog.
        if "event_count" not in payload:
            return total_tokens, None
        event_count = payload["event_count"]
        if isinstance(event_count, bool) or not isinstance(event_count, int) or event_count < 0:
            raise DomainError(
                "RUNTIME_USAGE_PROTOCOL_DRIFT",
                "OpenHands current View context metrics are invalid",
                502,
                {"field": "event_count"},
            )
        return total_tokens, event_count

    def conversation_context(self, handle: RuntimeHandle) -> dict[str, int | str | None]:
        with self._auxiliary_read_bulkhead(handle):
            context = self._conversation_context_from_state(
                self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS)
            )
            metrics = self._conversation_view_context_metrics(handle)
            context["used_tokens"] = metrics[0] if metrics is not None else None
            context["view_event_count"] = metrics[1] if metrics is not None else None
            context["usage_current"] = metrics is not None
            return context

    def switch_model(self, handle: RuntimeHandle, provider: RuntimeProvider) -> None:
        session_api_key = self._session_key_for_handle(handle)
        expected = self._switch_llm_payload(
            provider,
            registry_salt=session_api_key,
            timeout_policy=handle.llm_timeout_policy,
            fallback_profile_names=self._configure_fallback_profiles(
                provider=provider,
                base_url=self._base_url_for_handle(handle),
                session_api_key=session_api_key,
                timeout_policy=handle.llm_timeout_policy,
            ),
        )
        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/switch_llm",
            base_url=self._base_url_for_handle(handle),
            session_api_key=session_api_key,
            json={"llm": expected},
        )
        # A successful switch endpoint response alone is not evidence that
        # OpenHands installed that LLM.  Conversations persist in the Runtime
        # and an old/configured LLM can otherwise remain active after a
        # restart or a server-side switch failure.  In particular, never let
        # an API-key conversation silently continue with a Codex OAuth LLM.
        state = self._conversation_state(handle)
        agent = state.get("agent")
        agent_config = cast(dict[str, Any], agent) if isinstance(agent, dict) else {}
        llm_value = agent_config.get("llm")
        actual = cast(dict[str, Any], llm_value) if isinstance(llm_value, dict) else {}
        expected_base_url = str(expected["base_url"]).rstrip("/")
        actual_base_url_value = actual.get("base_url")
        actual_base_url = (
            actual_base_url_value.rstrip("/") if isinstance(actual_base_url_value, str) else None
        )
        matches = (
            actual.get("usage_id") == expected["usage_id"]
            and actual.get("model") == expected["model"]
            and actual_base_url == expected_base_url
        )
        if provider.auth_type == "CODEX_OAUTH" or provider.api_protocol == "RESPONSES":
            matches = matches and actual.get("api_mode") == "responses"
        else:
            matches = matches and actual.get("api_mode") in {"chat", "auto"}
        matches = matches and self._llm_diagnostic_matches(expected, actual)["reasoning"]
        self._log_llm_binding_diagnostic(
            handle,
            operation="switch",
            expected=expected,
            actual=actual,
            matches=matches,
        )
        if not matches:
            raise DomainError(
                "RUNTIME_LLM_BINDING_DRIFT",
                "OpenHands did not apply the selected model provider",
                409,
                {
                    "expected": {
                        "provider_id": provider.provider_id,
                        "model": expected["model"],
                        "base_url": expected_base_url,
                        "auth_type": provider.auth_type,
                    },
                    "actual": {
                        "provider_id": actual.get("usage_id"),
                        "model": actual.get("model"),
                        "base_url": actual_base_url,
                        "api_mode": actual.get("api_mode"),
                        "model_canonical_name": actual.get("model_canonical_name"),
                    },
                },
            )

    def restore_condenser_credentials(
        self, handle: RuntimeHandle, provider: RuntimeProvider
    ) -> None:
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        info = self._request(
            "GET", "/server_info", base_url=base_url, session_api_key=session_api_key
        )
        if "conversation_condenser_credentials_restore_v1" not in info.get("capabilities", []):
            raise DomainError(
                "RUNTIME_CONDENSER_RESTORE_UNSUPPORTED", "当前 Runtime 不支持摘要器认证恢复", 409
            )
        expected = self._llm_payload(provider, timeout_policy=handle.llm_timeout_policy)
        result = self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/switch_llm",
            base_url=base_url,
            session_api_key=session_api_key,
            json={"llm": expected, "restore_missing_condenser_credentials": True},
        )
        state = self._conversation_state(handle)
        agent_value = state.get("agent")
        agent = cast(dict[str, Any], agent_value) if isinstance(agent_value, dict) else {}
        condenser_value = agent.get("condenser")
        condenser = (
            cast(dict[str, Any], condenser_value) if isinstance(condenser_value, dict) else {}
        )
        llm_value = condenser.get("llm")
        actual = cast(dict[str, Any], llm_value) if isinstance(llm_value, dict) else {}
        if not (
            result.get("condenser_credentials_present") is True
            and actual.get("model") == expected["model"]
            and str(actual.get("base_url") or "").rstrip("/")
            == str(expected["base_url"]).rstrip("/")
            and self._llm_diagnostic_matches(expected, actual)["reasoning"]
        ):
            raise DomainError(
                "RUNTIME_CONDENSER_RESTORE_FAILED", "OpenHands 未确认摘要器认证恢复", 409
            )

    def conversation_marketplaces(self, handle: RuntimeHandle) -> tuple[dict[str, Any], ...]:
        state = self._conversation_state(handle)
        raw_agent = state.get("agent")
        agent = cast(dict[str, Any], raw_agent) if isinstance(raw_agent, dict) else {}
        raw_context = agent.get("agent_context")
        context = cast(dict[str, Any], raw_context) if isinstance(raw_context, dict) else {}
        registrations = context.get("registered_marketplaces")
        if not isinstance(registrations, list):
            return ()
        return tuple(
            dict(cast(dict[str, Any], item))
            for item in cast(list[object], registrations)
            if isinstance(item, dict)
        )

    def load_plugin(self, handle: RuntimeHandle, plugin_ref: str) -> None:
        """Use OpenHands' formal conversation-level dynamic Plugin loader."""

        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/load_plugin",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={"plugin_ref": plugin_ref},
        )

    def conversation_mcp_configured(
        self, handle: RuntimeHandle, server_name: str, url: str
    ) -> bool:
        """Read persisted native configuration, including after an uncertain loader response.

        This proves configuration acknowledgement, not live tool availability.
        Secret values are deliberately neither returned nor compared by the platform.
        """
        agent = self._conversation_state(handle).get("agent")
        servers = agent.get("mcp_config") if isinstance(agent, dict) else None
        server = servers.get(server_name) if isinstance(servers, dict) else None
        if not isinstance(server, dict):
            return False
        # ConversationInfo reconstructs the Agent from a redacted model dump.
        # MCP secret-map validation then drops masked header values, so public
        # state cannot prove whether Authorization is installed. Authentication
        # is exercised by the native MCP probe; this read acknowledges only
        # the exact non-secret configuration and its enabled state.
        return (
            server.get("url") == url
            and server.get("transport") == "streamable-http"
            and server.get("enabled") is not False
        )

    def interrupt(self, handle: RuntimeHandle) -> None:
        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/interrupt",
            control=True,
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={},
        )

    @staticmethod
    def _input_readiness_from_state(state: dict[str, Any]) -> RuntimeInputReadiness:
        status = str(state.get("execution_status") or "").lower()
        ready = status not in {
            "starting",
            "running",
            "executing",
            "stopping",
            "waiting_for_confirmation",
        }
        return RuntimeInputReadiness(ready=ready, execution_status=status or "unknown")

    def input_readiness(self, handle: RuntimeHandle) -> RuntimeInputReadiness:
        """Read one native execution-state snapshot for input and UI recovery.

        This is deliberately a transient OpenHands read rather than a
        FlowWeave conversation state projection.  Interrupt is asynchronous,
        so an accepted interrupt request alone must not unlock a second send.
        """

        with self._formal_read_bulkhead(handle):
            return self._input_readiness(handle)

    def _input_readiness(self, handle: RuntimeHandle) -> RuntimeInputReadiness:
        if self._supports_conversation_runtime_routes(handle):
            runtime_info = self.conversation_runtime(handle)
            if runtime_info.status != "available":
                # ``missing``, ``ownership_lost`` and ``error`` remain
                # visible to the existing read paths, while this shared write
                # gate makes the Conversation read-only until the Runtime
                # Provider performs its own fenced recovery. ``can_resume``
                # is intentionally not interpreted here.
                return RuntimeInputReadiness(
                    ready=False, execution_status=f"runtime_{runtime_info.status}"
                )
        state = self._conversation_state(handle, timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS)
        return self._input_readiness_from_state(state)

    def conversation_activity_snapshot(
        self, handle: RuntimeHandle
    ) -> dict[str, RuntimeConversationActivity]:
        """Read bounded native catalog activity without per-conversation state reads."""

        page_id: str | None = None
        pages_read = 0
        activity: dict[str, RuntimeConversationActivity] = {}
        with self._auxiliary_read_bulkhead(handle):
            while pages_read < _CONVERSATION_ACTIVITY_MAX_PAGES:
                params: dict[str, str | int] = {"limit": 100}
                if page_id:
                    params["page_id"] = page_id
                page = self._request(
                    "GET",
                    "/api/conversations/activity",
                    base_url=self._base_url_for_handle(handle),
                    session_api_key=self._session_key_for_handle(handle),
                    params=params,
                    timeout=_INTERACTIVE_READ_TIMEOUT_SECONDS,
                )
                pages_read += 1
                for item in page.get("items", []):
                    if not isinstance(item, dict):
                        continue
                    conversation_id = item.get("id")
                    status = item.get("execution_status")
                    updated_at = item.get("updated_at")
                    if not (
                        isinstance(conversation_id, str)
                        and isinstance(status, str)
                        and isinstance(updated_at, str)
                    ):
                        continue
                    try:
                        canonical_conversation_id = str(UUID(conversation_id))
                    except ValueError:
                        continue
                    activity[canonical_conversation_id] = RuntimeConversationActivity(
                        conversation_id=canonical_conversation_id,
                        execution_status=status.casefold(),
                        updated_at=updated_at,
                    )
                next_page = page.get("next_page_id")
                if not isinstance(next_page, str) or not next_page or next_page == page_id:
                    return activity
                page_id = next_page
        return activity

    def running_conversation_ids(self, handle: RuntimeHandle) -> set[str]:
        """Read native RUNNING conversations through OpenHands' list API."""

        return self.conversation_ids_by_status(handle, "running")

    def conversation_ids_by_status(self, handle: RuntimeHandle, status: str) -> set[str]:
        """Read native conversations in one formal execution status."""

        page_id: str | None = None
        conversation_ids: set[str] = set()
        while True:
            params: dict[str, str | int] = {"status": status, "limit": 100}
            if page_id:
                params["page_id"] = page_id
            page = self._request(
                "GET",
                "/api/conversations/search",
                base_url=self._base_url_for_handle(handle),
                session_api_key=self._session_key_for_handle(handle),
                params=params,
            )
            for item in page.get("items", []):
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    conversation_ids.add(item["id"])
            next_page = page.get("next_page_id")
            if not isinstance(next_page, str) or not next_page or next_page == page_id:
                return conversation_ids
            page_id = next_page

    def can_accept_input(self, handle: RuntimeHandle) -> bool:
        return self.input_readiness(handle).ready

    def navigate(self, handle: RuntimeHandle, event_id: str | None) -> None:
        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/navigate",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={"event_id": event_id},
        )

    def run(self, handle: RuntimeHandle) -> RuntimeResult:
        """Start the native OpenHands loop without fabricating a user message."""

        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        state = self._conversation_state(handle)
        status = str(state.get("execution_status") or "").lower()
        # A FlowWeave recovery may continue the same formal Conversation after
        # OpenHands ended a transient model call in ``error``. Never restart a
        # finished turn: that could execute it twice. Running states remain
        # owned by the normal event-reconciliation path.
        if status in {"idle", "paused", "error"}:
            self._request(
                "POST",
                f"/api/conversations/{handle.conversation_id}/run",
                base_url=base_url,
                session_api_key=session_api_key,
                json={},
            )
        cursor = str(state.get("leaf_event_id") or handle.cursor or "") or None
        return RuntimeResult(status="RUNNING", cursor=cursor)

    def run_pending_message(self, handle: RuntimeHandle, event_id: str) -> RuntimeResult:
        """Resume only an acknowledged native user event on the current branch.

        Persisted append and run are separate operations. Retrying this method
        never appends a message and never deliberately resumes a native pause.
        Formal parent ids fence navigation; message text is never inspected.
        """
        identity = self._formal_identity(event_id, field="id", required=True)
        deadline = time.monotonic() + 8
        state = self._conversation_state(handle, timeout=5)
        cursor = self._formal_identity(
            state.get("leaf_event_id"), field="leaf_event_id", required=False
        )
        leaf = cursor
        found = False
        for _ in range(200):
            remaining = deadline - time.monotonic()
            if cursor is None or remaining <= 0:
                break
            event = self._request(
                "GET",
                f"/api/conversations/{handle.conversation_id}/events/{cursor}",
                base_url=self._base_url_for_handle(handle),
                session_api_key=self._session_key_for_handle(handle),
                timeout=min(remaining, 3),
            )
            if event.get("id") != cursor:
                raise DomainError("RUNTIME_MESSAGE_IDENTITY_UNAVAILABLE", "Native event drift", 409)
            if cursor == identity:
                found = event.get("kind") == "MessageEvent" and event.get("source") == "user"
                break
            cursor = self._formal_identity(
                event.get("parent_id"), field="parent_id", required=False
            )
        if not found:
            raise DomainError(
                "RUNTIME_MESSAGE_BRANCH_UNVERIFIED",
                "The acknowledged user event is not in the bounded current native branch",
                409,
            )
        status = str(state.get("execution_status") or "unknown").lower()
        if status == "idle" and leaf == identity:
            self._request(
                "POST",
                f"/api/conversations/{handle.conversation_id}/run",
                base_url=self._base_url_for_handle(handle),
                session_api_key=self._session_key_for_handle(handle),
                json={},
            )
            return RuntimeResult(status="RUNNING", cursor=identity)
        if status in {"running", "executing", "starting"}:
            return RuntimeResult(status="RUNNING", cursor=identity)
        if status in {"finished", "stuck", "error"} and leaf != identity:
            return RuntimeResult(status="COMPLETED", cursor=identity)
        return RuntimeResult(status="WAITING", cursor=identity)

    def condense(self, handle: RuntimeHandle) -> RuntimeResult:
        """Request native condensation; completion is observed via event cursor."""

        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/condense",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            # The native endpoint waits for the condenser LLM.  It routinely
            # takes longer than the 30 second default used for ordinary Agent
            # Server commands, especially for large contexts.  Keep this
            # request below the browser proxy's 3600 second ceiling while
            # allowing a normal model retry/backoff cycle to finish.
            timeout=180,
        )
        # HTTP success only means CondensationRequest was accepted. The durable
        # Condensation event is projected by read_events after the agent step.
        return RuntimeResult(status="RUNNING", cursor=handle.cursor)

    def start_goal(self, handle: RuntimeHandle, objective: str, max_iterations: int) -> None:
        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/goal",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            json={"objective": objective, "max_iterations": max_iterations},
        )

    def stop_goal(self, handle: RuntimeHandle) -> None:
        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/goal/stop",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
        )

    def resume_goal(self, handle: RuntimeHandle) -> None:
        self._request(
            "POST",
            f"/api/conversations/{handle.conversation_id}/goal/resume",
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
        )

    def ask_agent(
        self, handle: RuntimeHandle, question: str, *, timeout_seconds: float
    ) -> RuntimeAskAgentResult:
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        before_state = self._conversation_state(handle)
        before = next(
            (
                item
                for item in self._usage_snapshots(before_state)
                if item.usage_id == "ask-agent-llm"
            ),
            None,
        )
        try:
            response = self._transport().regular.post(
                f"{base_url}/api/conversations/{handle.conversation_id}/ask_agent",
                headers={"X-Session-API-Key": session_api_key},
                json={"question": question},
                timeout=timeout_seconds,
            )
            response.raise_for_status()
            value = cast(object, response.json())
        except httpx.TimeoutException as exc:
            raise DomainError(
                "RUNTIME_ASK_AGENT_TIMEOUT",
                "OpenHands ask_agent exceeded the governed timeout",
                504,
            ) from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise DomainError(
                    "RUNTIME_CONVERSATION_MISSING",
                    "Agent Runtime conversation no longer exists",
                    409,
                ) from exc
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "OpenHands ask_agent was rejected",
                503,
                {"status_code": exc.response.status_code},
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise DomainError(
                "EXECUTOR_UNAVAILABLE",
                "OpenHands ask_agent is unavailable",
                503,
            ) from exc
        if not isinstance(value, dict):
            raise DomainError(
                "RUNTIME_ASK_AGENT_PROTOCOL_DRIFT",
                "OpenHands ask_agent returned an invalid response",
                502,
            )
        response_value = cast(dict[str, object], value).get("response")
        if not isinstance(response_value, str):
            raise DomainError(
                "RUNTIME_ASK_AGENT_PROTOCOL_DRIFT",
                "OpenHands ask_agent returned an invalid response",
                502,
            )
        answer = response_value
        if len(answer.encode("utf-8")) > 256 * 1024:
            raise DomainError(
                "RUNTIME_ASK_AGENT_RESPONSE_TOO_LARGE",
                "OpenHands ask_agent response exceeds the governed size limit",
                502,
            )
        after_state = self._conversation_state(handle)
        after = next(
            (
                item
                for item in self._usage_snapshots(after_state)
                if item.usage_id == "ask-agent-llm"
            ),
            None,
        )
        return RuntimeAskAgentResult(response=answer, before_usage=before, after_usage=after)

    @staticmethod
    def _is_finish_action(item: dict[str, Any]) -> bool:
        action = item.get("action")
        return bool(
            item.get("kind") == "ActionEvent"
            and isinstance(action, dict)
            and cast(dict[str, object], action).get("kind") == "FinishAction"
        )

    @staticmethod
    def _is_finish_observation(item: dict[str, Any]) -> bool:
        observation = item.get("observation")
        return bool(
            item.get("kind") == "ObservationEvent"
            and isinstance(observation, dict)
            and cast(dict[str, object], observation).get("kind") == "FinishObservation"
        )

    def resolve_fork_boundary(self, handle: RuntimeHandle, event_id: str) -> str:
        """Resolve a visible final reply to its fully executed native boundary."""

        validated_event_id = self._formal_identity(event_id, field="id", required=True)
        assert validated_event_id is not None
        event_id = validated_event_id
        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        selected = self._request(
            "GET",
            f"/api/conversations/{handle.conversation_id}/events/{event_id}",
            base_url=base_url,
            session_api_key=session_api_key,
        )
        if self._event_identity(selected)[0] != event_id:
            raise DomainError(
                "RUNTIME_EVENT_IDENTITY_DRIFT",
                "OpenHands returned a different fork event identity",
                409,
            )
        if not self._is_finish_action(selected):
            return event_id

        selected_tool_call_id = self._event_identity(selected)[3]
        # FinishAction is the user-visible final reply, while FinishObservation
        # records that the built-in finish tool has been executed.  Forking at
        # the action alone leaves it pending in the copied View.  Wait briefly
        # for the formally correlated observation so an immediately requested
        # fork still receives a complete, writable native branch.
        deadline = time.monotonic() + 2.0
        while True:
            # Event search is paginated from the oldest event.  A long-lived
            # conversation can therefore have the selected FinishAction and
            # its formal observation far beyond the first page.  Anchor the
            # search on the selected formal id so this loop examines only its
            # following native events, rather than mistaking an older page for
            # an unpersisted execution boundary.
            items, _ = self._events(
                handle.conversation_id,
                event_id,
                base_url=base_url,
                session_api_key=session_api_key,
            )
            matches: list[str] = []
            for item in items:
                if not self._is_finish_observation(item):
                    continue
                observation_id, _, action_id, tool_call_id = self._event_identity(item)
                if action_id != event_id:
                    continue
                if selected_tool_call_id is not None and tool_call_id != selected_tool_call_id:
                    continue
                matches.append(observation_id)
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                raise DomainError(
                    "RUNTIME_FORK_BOUNDARY_AMBIGUOUS",
                    "OpenHands returned multiple observations for one final reply",
                    502,
                    {"conversation_id": handle.conversation_id, "event_id": event_id},
                )
            if time.monotonic() >= deadline:
                raise DomainError(
                    "RUNTIME_FORK_BOUNDARY_INCOMPLETE",
                    "OpenHands has not persisted the final reply execution boundary",
                    503,
                    {"conversation_id": handle.conversation_id, "event_id": event_id},
                )
            time.sleep(0.1)

    @staticmethod
    def _is_user_turn_start(item: dict[str, Any]) -> bool:
        return item.get("kind") == "MessageEvent" and str(item.get("source") or "").lower() in {
            "user",
            "human",
        }

    def _fork_boundary_precedes_active_turn(
        self,
        handle: RuntimeHandle,
        *,
        source_leaf_event_id: str,
        fork_event_id: str | None,
    ) -> bool:
        """Whether a fixed fork boundary is outside the source's active turn."""

        if fork_event_id is None:
            return False
        branch = self._active_branch_through(
            handle.conversation_id,
            leaf_event_id=source_leaf_event_id,
            stop_event_id=fork_event_id,
            base_url=self._base_url_for_handle(handle),
            session_api_key=self._session_key_for_handle(handle),
            # A newer user turn already answers the question; stop there so a
            # long source branch cannot exhaust the bounded history budget.
            abort_on=self._is_user_turn_start,
        )
        if branch is None:
            # A visible event outside the active branch cannot belong to its
            # currently executing turn.
            return True
        return any(self._is_user_turn_start(item) for item in branch[1:])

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
        """Create or recover one native fork with a caller-owned identity."""

        base_url = self._base_url_for_handle(handle)
        session_api_key = self._session_key_for_handle(handle)
        if child_authority is not None:
            info = self._request(
                "GET", "/server_info", base_url=base_url, session_api_key=session_api_key
            )
            capabilities = info.get("capabilities")
            if (
                not isinstance(capabilities, list)
                or GOVERNED_CONVERSATION_FORK_CAPABILITY not in capabilities
                or info.get("build_git_sha") not in GOVERNED_FORK_COMPATIBLE_SOURCES
                or info.get("build_git_ref") != info.get("build_git_sha")
            ):
                raise DomainError(
                    "AGENT_CHILD_PARENT_FORK_UNSUPPORTED",
                    "当前运行环境尚不支持分叉会话的独立子会话授权",
                    409,
                )
        source_state = self._conversation_state(handle)
        source_leaf = str(source_state.get("leaf_event_id") or "") or None
        source_status = str(source_state.get("execution_status") or "").lower()
        source_is_busy = source_status in {
            "starting",
            "running",
            "executing",
            "stopping",
            "waiting_for_confirmation",
        }
        fork_precedes_active_turn = (
            source_leaf is not None
            and (source_leaf != expected_source_leaf_event_id or source_is_busy)
            and self._fork_boundary_precedes_active_turn(
                handle,
                source_leaf_event_id=source_leaf,
                fork_event_id=from_event_id,
            )
        )
        if source_leaf != expected_source_leaf_event_id and not fork_precedes_active_turn:
            raise DomainError(
                "RUNTIME_FORK_HEAD_DRIFT",
                "OpenHands source HEAD changed before the native fork",
                409,
            )
        if (
            source_status
            in {"starting", "running", "executing", "stopping", "waiting_for_confirmation"}
            and not fork_precedes_active_turn
        ):
            raise DomainError(
                "RUNTIME_FORK_SOURCE_BUSY",
                "OpenHands source conversation is still executing",
                409,
            )
        payload: dict[str, object] = {
            "id": target_conversation_id,
            "title": title,
            "reset_metrics": reset_metrics,
        }
        if from_event_id is not None:
            payload["from_event_id"] = from_event_id
        if child_authority is not None:
            payload["child_authority"] = child_authority.model_dump(mode="json")
        try:
            created = self._request(
                "POST",
                f"/api/conversations/{handle.conversation_id}/fork",
                base_url=base_url,
                session_api_key=session_api_key,
                json=payload,
            )
        except DomainError as exc:
            conflict = exc.details.get("status_code") == 409
            ambiguous = exc.details.get("outcome_unknown") is True
            if not (conflict or ambiguous):
                raise
            try:
                created = self._request(
                    "GET",
                    f"/api/conversations/{target_conversation_id}",
                    base_url=base_url,
                    session_api_key=session_api_key,
                )
            except DomainError as read_error:
                if read_error.status == 404 or read_error.details.get("status_code") == 404:
                    if not conflict:
                        raise exc from read_error
                    raise DomainError(
                        "RUNTIME_FORK_REJECTED", "运行环境拒绝了此分叉点或授权配置", 409
                    ) from exc
                raise

        created_id = str(created.get("id") or "")
        source_id = str(created.get("forked_from_conversation_id") or "")
        raw_source_event = created.get("forked_from_event_id")
        source_event = str(raw_source_event) if raw_source_event is not None else None
        leaf = str(created.get("leaf_event_id") or "") or None
        if (
            created_id != target_conversation_id
            or source_id != handle.conversation_id
            or source_event != from_event_id
            or leaf != (from_event_id or expected_source_leaf_event_id)
        ):
            raise DomainError(
                "RUNTIME_FORK_IDENTITY_DRIFT",
                "OpenHands returned a fork with mismatched source or event identity",
                409,
            )
        fork_handle = RuntimeHandle(
            job_id=handle.job_id,
            conversation_id=created_id,
            cursor=leaf,
            runtime_resource_id=handle.runtime_resource_id,
            runtime_resource_name=handle.runtime_resource_name,
            workspace_root=handle.workspace_root,
            llm_timeout_policy=handle.llm_timeout_policy,
            protocol_profile=handle.protocol_profile,
            working_directory=handle.working_directory,
        )
        source_agent = source_state.get("agent")
        source_agent_map = (
            cast(dict[str, object], source_agent) if isinstance(source_agent, dict) else {}
        )
        created_agent = created.get("agent")
        created_agent_map = (
            cast(dict[str, object], created_agent) if isinstance(created_agent, dict) else {}
        )
        if child_authority is not None:
            config = child_authority.model_dump(mode="json")
            expected_tools = {
                name: {
                    "policy": config["policy"],
                    **(
                        {"launch_url": config["launch_url"]}
                        if index == 0
                        else {"access_url": config["query_url" if index < 4 else "command_url"]}
                    ),
                }
                for index, name in enumerate(CHILD_TOOL_NAMES)
            }
            raw_tools = created_agent_map.get("tools")
            actual_tools = [
                (item["name"], item.get("params"))
                for item in (raw_tools if isinstance(raw_tools, list) else [])
                if isinstance(item, dict)
                and isinstance(item.get("name"), str)
                and item["name"] in expected_tools
            ]
            if (
                len(actual_tools) != len(expected_tools)
                or dict(actual_tools) != expected_tools
                or created.get("parent_conversation_id") is not None
            ):
                raise DomainError("RUNTIME_FORK_IDENTITY_DRIFT", "分叉会话子会话授权校验失败", 409)
        source_llm = source_agent_map.get("llm")
        fork_llm = created_agent_map.get("llm")
        inherited_matches = self._llm_diagnostic_matches(source_llm, fork_llm)
        self._log_llm_binding_diagnostic(
            fork_handle,
            operation="fork_inheritance",
            expected=source_llm,
            actual=fork_llm,
            matches=all(inherited_matches.values()),
            source_conversation_id=handle.conversation_id,
        )
        self._log_fork_diagnostic(
            handle,
            fork_handle,
            source_state=source_state,
            target_state=created,
            reset_metrics=reset_metrics,
            llm_matches=all(inherited_matches.values()),
        )
        return RuntimeForkResult(
            handle=fork_handle,
            source_conversation_id=source_id,
            source_event_id=source_event,
            leaf_event_id=leaf,
            reset_metrics=reset_metrics,
        )

    def _log_fork_diagnostic(
        self,
        source_handle: RuntimeHandle,
        target_handle: RuntimeHandle,
        *,
        source_state: dict[str, Any],
        target_state: dict[str, Any],
        reset_metrics: bool,
        llm_matches: bool,
    ) -> None:
        """Correlate a native fork without retaining its event tree."""

        try:
            snapshots: list[tuple[int, bool, dict[str, int | str | None]]] = []
            for current_handle, state in (
                (source_handle, source_state),
                (target_handle, target_state),
            ):
                leaf = self._formal_identity(
                    state.get("leaf_event_id"), field="leaf_event_id", required=False
                )
                items, history_cursor = self._active_event_window(
                    current_handle.conversation_id,
                    leaf,
                    None,
                    base_url=self._base_url_for_handle(current_handle),
                    session_api_key=self._session_key_for_handle(current_handle),
                )
                snapshots.append(
                    (
                        len(items),
                        history_cursor is not None,
                        self._conversation_context_from_state(state),
                    )
                )
            source_snapshot, target_snapshot = snapshots
            source_context = source_snapshot[2]
            target_context = target_snapshot[2]
            logger.warning(
                "native_fork_diagnostic source_conversation=%s target_conversation=%s "
                "runtime=%s reset_metrics=%s llm_matches=%s source_window_events=%s "
                "source_window_truncated=%s target_window_events=%s "
                "target_window_truncated=%s source_context_used=%s source_context_window=%s "
                "source_context_cumulative=%s target_context_used=%s "
                "target_context_window=%s target_context_cumulative=%s",
                self._diagnostic_fingerprint(source_handle.conversation_id),
                self._diagnostic_fingerprint(target_handle.conversation_id),
                self._diagnostic_fingerprint(
                    source_handle.runtime_resource_name or source_handle.runtime_resource_id
                ),
                reset_metrics,
                llm_matches,
                source_snapshot[0],
                source_snapshot[1],
                target_snapshot[0],
                target_snapshot[1],
                source_context.get("used_tokens"),
                source_context.get("window_tokens"),
                source_context.get("cumulative_tokens"),
                target_context.get("used_tokens"),
                target_context.get("window_tokens"),
                target_context.get("cumulative_tokens"),
            )
        except Exception as exc:  # pragma: no cover - defensive observability boundary
            logger.warning(
                "native_fork_diagnostic_failed source_conversation=%s "
                "target_conversation=%s runtime=%s failure_type=%s",
                self._diagnostic_fingerprint(source_handle.conversation_id),
                self._diagnostic_fingerprint(target_handle.conversation_id),
                self._diagnostic_fingerprint(
                    source_handle.runtime_resource_name or source_handle.runtime_resource_id
                ),
                self._safe_diagnostic_token(type(exc).__name__) or "unknown",
            )

    def resume(
        self, handle: RuntimeHandle, content: str, image_urls: tuple[str, ...] = ()
    ) -> RuntimeResult:
        self.interrupt(handle)
        return self.send_message(handle, content, image_urls)

    def cancel(self, handle: RuntimeHandle) -> None:
        path = f"/api/conversations/{handle.conversation_id}"
        base_url = self._base_url_for_handle(handle)
        route = self._environment_route(handle.job_id)
        try:
            interrupted = self._request(
                "POST",
                f"{path}/interrupt",
                missing_ok=True,
                base_url=base_url,
                session_api_key=self._session_key_for_handle(handle),
                json={},
            )
            if interrupted.get("_flowweave_missing"):
                return
            for poll_no in range(10):
                data = self._request(
                    "GET",
                    path,
                    missing_ok=True,
                    base_url=base_url,
                    session_api_key=self._session_key_for_handle(handle),
                )
                if data.get("_flowweave_missing"):
                    return
                status = str(data.get("execution_status") or "").lower()
                if status not in {"starting", "running", "executing", "stopping"}:
                    return
                if poll_no < 9:
                    time.sleep(0.1)
            raise DomainError(
                "EXECUTOR_CANCEL_UNCONFIRMED",
                "OpenHands accepted the interrupt but the Agent is still running",
                503,
                {"conversation_id": handle.conversation_id},
            )
        except DomainError:
            # Managed Runtime deletion is authoritative and handled by the
            # sandbox control plane. The HTTP endpoint may already be gone.
            if route is None:
                raise

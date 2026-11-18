from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import InternalError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from flowweave.modules.agent_sessions.application import (
    conversations as session_conversations,
)
from flowweave.modules.agent_sessions.application import (
    credential_sync,
    flow_node_conversations,
    flow_node_host,
    flow_node_workspace,
    runtime_config,
)
from flowweave.modules.agent_sessions.application import usage as usage_projection
from flowweave.modules.agent_sessions.application.event_branch import (
    complete_active_branch,
    complete_latest_user_turn,
    terminal_assistant_message_ids,
)
from flowweave.modules.agent_sessions.application.host import (
    ACCESS_TERMINAL,
    CREATE_SESSIONS,
    READ_SESSIONS,
)
from flowweave.modules.agent_sessions.application.workspace_file_links import (
    project_sandbox_file_links,
)
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationUsageBucket
from flowweave.modules.agent_sessions.public import AgentConversationBinding
from flowweave.modules.agent_workspaces.application import work_directories
from flowweave.modules.conversations.application import locator
from flowweave.modules.conversations.application import service as conversation_service
from flowweave.runtime.base import (
    RuntimeConversationActivity,
    RuntimeEvent,
    RuntimeEventBatch,
    RuntimeHandle,
    RuntimeInputReadiness,
    RuntimeProvider,
    RuntimeResult,
)
from flowweave.runtime.protocol_profiles import FlowRunProtocolProfile
from flowweave.shared.domain.openhands import OpenHandsServerIdentity
from flowweave.shared.errors import DomainError
from flowweave.shared.models import (
    BackgroundTask,
    EnvironmentVersion,
    FlowDefinition,
    FlowRun,
    FlowRunRuntime,
    FlowRunRuntimeAllocation,
    FlowRunRuntimeSecretReference,
    NodeAttempt,
    NodeRun,
    RunEvent,
    RunSnapshot,
    TerminalEnvironment,
)
from flowweave.shared.schemas import FlowRunConversationCreateWrite
from flowweave.shared.settings import settings_context


def test_usage_cost_defaults_to_zero_before_orm_flush() -> None:
    assert usage_projection._cost(None) == Decimal("0")
    assert usage_projection._cost(0.125) == Decimal("0.125")


def test_usage_token_defaults_to_zero_before_orm_flush() -> None:
    bucket = AgentConversationUsageBucket(binding_id="binding", usage_id="usage")

    assert bucket.observed_prompt_tokens is None
    assert usage_projection._token_count(bucket.observed_prompt_tokens) == 0
    assert usage_projection._token_count(17) == 17


def test_credential_sync_schema_guard_maps_missing_postgres_schema() -> None:
    class MissingColumn(Exception):
        sqlstate = "42703"

    class SessionWithMissingSchema:
        rollback_calls = 0

        def execute(self, _statement: object) -> None:
            raise ProgrammingError("SELECT", {}, MissingColumn())

        def rollback(self) -> None:
            self.rollback_calls += 1

    db = SessionWithMissingSchema()

    with pytest.raises(DomainError) as caught:
        credential_sync.ensure_credential_sync_schema(db)  # type: ignore[arg-type]

    assert caught.value.code == "AGENT_CREDENTIAL_SYNC_SCHEMA_OUTDATED"
    assert caught.value.status == 503
    assert caught.value.message == "认证同步功能尚未完成升级，请联系管理员完成数据库迁移后重试"
    assert db.rollback_calls == 1


def test_credential_sync_schema_guard_reraises_unrelated_database_error() -> None:
    class UnexpectedDatabaseError(Exception):
        sqlstate = "XX000"

    class SessionWithUnexpectedError:
        rollback_calls = 0

        def execute(self, _statement: object) -> None:
            raise ProgrammingError("SELECT", {}, UnexpectedDatabaseError())

        def rollback(self) -> None:
            self.rollback_calls += 1

    db = SessionWithUnexpectedError()

    with pytest.raises(ProgrammingError):
        credential_sync.ensure_credential_sync_schema(db)  # type: ignore[arg-type]

    assert db.rollback_calls == 0


def test_credential_sync_schema_guard_maps_wrapped_postgres_missing_schema() -> None:
    class MissingTable(Exception):
        sqlstate = "42P01"

    class SessionWithWrappedMissingSchema:
        rollback_calls = 0

        def execute(self, _statement: object) -> None:
            raise InternalError("SELECT", {}, MissingTable())

        def rollback(self) -> None:
            self.rollback_calls += 1

    db = SessionWithWrappedMissingSchema()

    with pytest.raises(DomainError) as caught:
        credential_sync.ensure_credential_sync_schema(db)  # type: ignore[arg-type]

    assert caught.value.code == "AGENT_CREDENTIAL_SYNC_SCHEMA_OUTDATED"
    assert caught.value.status == 503
    assert db.rollback_calls == 1


def test_credential_sync_schema_guard_requires_credential_sync_owner() -> None:
    class MissingCredentialSyncOwner(Exception):
        sqlstate = "42703"

    class SessionWithMissingCredentialSyncOwner:
        rollback_calls = 0
        statements: list[str] = []

        def execute(self, statement: object) -> None:
            self.statements.append(str(statement))
            if "owner_user_id" in str(statement):
                raise ProgrammingError("SELECT", {}, MissingCredentialSyncOwner())

        def rollback(self) -> None:
            self.rollback_calls += 1

    db = SessionWithMissingCredentialSyncOwner()

    with pytest.raises(DomainError) as caught:
        credential_sync.ensure_credential_sync_schema(db)  # type: ignore[arg-type]

    assert caught.value.code == "AGENT_CREDENTIAL_SYNC_SCHEMA_OUTDATED"
    assert caught.value.status == 503
    assert db.rollback_calls == 1
    assert db.statements == [
        "SELECT credential_sync_initialized_at FROM agent_conversation_bindings LIMIT 1",
        "SELECT binding_id FROM agent_conversation_credential_syncs LIMIT 1",
        "SELECT owner_user_id FROM agent_conversation_credential_syncs LIMIT 1",
    ]


def test_credential_sync_state_distinguishes_new_and_modified_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    binding = SimpleNamespace(
        id="binding-1",
        credential_sync_initialized_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    credentials = [
        {"id": "current", "row_version": 1},
        {"id": "modified", "row_version": 2},
        {"id": "new", "row_version": 1},
    ]
    synced = {
        "current": SimpleNamespace(credential_row_version=1, context_version=1),
        "modified": SimpleNamespace(credential_row_version=1, context_version=1),
    }
    monkeypatch.setattr(credential_sync, "list_credentials", lambda _db: credentials)
    monkeypatch.setattr(credential_sync, "_sync_rows", lambda _db, _binding_id: synced)

    state = credential_sync.list_credential_sync_state(SimpleNamespace(), binding)  # type: ignore[arg-type]

    assert [item["sync_state"] for item in state["credentials"]] == [
        "CURRENT",
        "MODIFIED",
        "NEW",
    ]


def test_conversation_reference_projection_hides_selected_text_from_message_body() -> None:
    selected_text = "这段引用只能以附件卡片显示"
    prompt, image_urls = session_conversations.message_payload(
        "请基于引用继续处理",
        (),
        ({"event_id": "assistant-event-1", "content": selected_text},),
    )

    assert image_urls == ()
    assert session_conversations._MESSAGE_CONTEXT_V5_MARKER in prompt
    assert prompt.index(selected_text) < prompt.index("请基于引用继续处理")
    assert "reference_materials" in prompt
    assert "current_user_request" in prompt
    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )
    assert display_content == "请基于引用继续处理"
    assert selected_text not in display_content
    assert references == ({"event_id": "assistant-event-1", "content": selected_text},)
    assert workspace_references == ()
    assert annotations == ()


def test_annotation_rule_uses_structured_finish_output() -> None:
    assert "collaboration_annotation_ids" in runtime_config.COLLABORATION_ANNOTATION_CONTEXT
    assert "不要在回复正文写注释标记" in runtime_config.COLLABORATION_ANNOTATION_CONTEXT
    assert runtime_config.TOOLS[-1].name == "FinishTool"
    assert runtime_config.TOOLS[-1].params["response_schema"] == (
        runtime_config.COLLABORATION_ANNOTATION_FINISH_SCHEMA
    )
    assert "FinishTool" not in runtime_config.runtime_contract_tool_names()
    assert "逐条给出与每条相关注释对应的具体回应" in runtime_config.COLLABORATION_ANNOTATION_CONTEXT
    prompt, _image_urls = session_conversations.message_payload(
        "请开始修改",
        (),
        annotations=(
            {
                "id": "annotation-1",
                "anchor_kind": "CONVERSATION_TEXT",
                "anchor": {"event_id": "native-event", "quote": "选中内容"},
                "comment": "用户评论",
            },
        ),
    )

    payload = json.loads(prompt.rpartition(session_conversations._MESSAGE_CONTEXT_V5_MARKER)[2])
    assert payload["collaboration_annotations"][0]["id"] == "annotation-1"
    assert "annotation_reply_instruction" not in payload
    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )
    assert display_content == "请开始修改"
    assert references == ()
    assert workspace_references == ()
    assert annotations == (
        {
            "id": "annotation-1",
            "anchor_kind": "CONVERSATION_TEXT",
            "anchor": {"event_id": "native-event", "quote": "选中内容"},
            "comment": "用户评论",
        },
    )


def test_structured_reply_annotations_use_only_owning_user_annotation_ids() -> None:
    user_content, _image_urls = session_conversations.message_payload(
        "请修改这里",
        (),
        annotations=(
            {
                "id": "annotation-1",
                "anchor_kind": "CONVERSATION_TEXT",
                "anchor": {"event_id": "source", "quote": "选中内容"},
                "comment": "请调整",
            },
        ),
    )
    events = (
        RuntimeEvent(
            cursor="user-1",
            event_type="MESSAGE",
            payload={"source": "user", "content": user_content},
        ),
        RuntimeEvent(
            cursor="finish-1",
            event_type="COMPLETED",
            payload={
                "parent_id": "user-1",
                "collaboration_annotation_ids": ["unknown", "annotation-1", "annotation-1"],
            },
        ),
    )

    resolved = session_conversations._structured_reply_annotations(events)

    assert [item["id"] for item in resolved["finish-1"]] == ["annotation-1"]


def test_plain_message_bypasses_context_envelope() -> None:
    prompt, _image_urls = session_conversations.message_payload("开始实现代码", (), ())

    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )

    assert session_conversations._MESSAGE_CONTEXT_V5_MARKER not in prompt
    assert prompt == "开始实现代码"
    assert display_content == "开始实现代码"
    assert references == ()
    assert annotations == ()
    assert workspace_references == ()


@pytest.mark.parametrize("host", ["workspace", "flow-node"])
@pytest.mark.parametrize(
    "filename",
    [
        "2026-10-23_美股估值增量任务受影响证券摘要.txt",
        "中文目录/报告📄.txt",
        "图表/收益变化.svg",
        "报告(最终版).txt",
    ],
)
@pytest.mark.parametrize("encoded", [False, True])
def test_sandbox_file_links_preserve_unicode_paths_and_binding(
    host: str, filename: str, encoded: bool
) -> None:
    root = (
        "/runtime/workspace/project/users/00000000-0000-0000-0000-000000000001"
        "/.flowweave/automations/00000000-0000-0000-0000-000000000002"
    )
    path = f"{root}/{filename}"
    target = quote(path) if encoded else path
    content = f"[下载受影响证券文本摘要](sandbox:{target})"
    if host == "workspace":
        projected = session_conversations.project_sandbox_images(
            content, workspace_id="workspace-1", binding_id="binding-1", working_directory=root
        )
        route = "/api/v1/agent-workspaces/workspace-1/workspace/file"
    else:
        projected = flow_node_conversations.project_sandbox_images(
            content,
            flow_run_id="flow-run-1",
            attempt_id="attempt-1",
            binding_id="binding-1",
            working_directory=root,
        )
        route = "/api/v1/flow-runs/flow-run-1/node-attempts/attempt-1/agent-sessions/workspace/file"

    href = projected.removeprefix("[下载受影响证券文本摘要](").removesuffix(")")
    url = urlsplit(href)
    assert url.path == route
    assert parse_qs(url.query) == {"path": [path], "binding_id": ["binding-1"]}


@pytest.mark.parametrize(
    "target",
    [
        "/etc/passwd",
        "/runtime/state/conversations/secret.json",
        "/runtime/workspace/project-other/report.txt",
        "/runtime/workspace/project/report%FF.txt",
    ],
)
def test_sandbox_file_links_leave_unsupported_destinations_intact(target: str) -> None:
    content = f"[文件](sandbox:{target})"
    assert project_sandbox_file_links(content, lambda path: f"/file?{path}") == content


def test_workspace_generated_images_project_svg_and_preserve_untrusted_paths() -> None:
    workspace_id = "workspace-1"
    binding_id = "binding-1"
    working_directory = "/runtime/workspace/project"
    content = "\n".join(
        (
            "![相对 SVG](assets/panel-top.svg)",
            "![运行时 SVG](sandbox:/runtime/workspace/project/assets/panel-top.svg)",
            "![完整工作区 PNG](https://hq-ai.example.test/runtime/workspace/project/.tmp/panel-top.png)",
            "![隐藏文件 PNG](https://hq-ai.example.test/runtime/workspace/project/.hidden.png)",
            "![越界路径](../outside.svg)",
            '<svg><path d="M0 0"/></svg>',
        )
    )

    projected = session_conversations.project_sandbox_images(
        content,
        workspace_id=workspace_id,
        binding_id=binding_id,
        working_directory=working_directory,
    )

    file_url = (
        "/api/v1/agent-workspaces/workspace-1/workspace/file?"
        "path=%2Fruntime%2Fworkspace%2Fproject%2Fassets%2Fpanel-top.svg&binding_id=binding-1"
    )
    png_file_url = file_url.replace("assets%2Fpanel-top.svg", ".tmp%2Fpanel-top.png")
    hidden_file_url = file_url.replace("assets%2Fpanel-top.svg", ".hidden.png")
    assert projected == "\n".join(
        (
            f"![相对 SVG]({file_url})",
            f"![运行时 SVG]({file_url})",
            f"![完整工作区 PNG]({png_file_url})",
            f"![隐藏文件 PNG]({hidden_file_url})",
            "![越界路径](../outside.svg)",
            '<svg><path d="M0 0"/></svg>',
        )
    )


@pytest.mark.parametrize("host", ["workspace", "flow-node"])
@pytest.mark.parametrize(
    "root",
    [
        "/runtime/workspace/project/users/00000000-0000-0000-0000-000000000001/my-project",
        "/runtime/workspace/project/users/00000000-0000-0000-0000-000000000002/other-project",
        "/runtime/workspace/project/00000000-0000-0000-0000-000000000003/record-project",
    ],
)
def test_browser_images_resolve_from_the_bound_workspace(host: str, root: str) -> None:
    relative = "artifacts/browser/native-conversation/browser_screenshot_12345678.png"
    content = f"![截图]({relative})"
    if host == "workspace":
        projected = session_conversations.project_sandbox_images(
            content, workspace_id="workspace", binding_id="binding", working_directory=root
        )
    else:
        projected = flow_node_conversations.project_sandbox_images(
            content,
            flow_run_id="run",
            attempt_id="attempt",
            binding_id="binding",
            working_directory=root,
        )
    href = projected.removeprefix("![截图](").removesuffix(")")
    assert parse_qs(urlsplit(href).query) == {
        "path": [f"{root}/{relative}"],
        "binding_id": ["binding"],
    }


@pytest.mark.parametrize("host", ["workspace", "flow-node"])
@pytest.mark.parametrize(
    "root", ["", "/tmp", "/runtime/workspace/project/../other", "/runtime/workspace/project//a"]
)
def test_browser_image_projection_does_not_fallback_from_invalid_workspace(
    host: str, root: str
) -> None:
    content = "![截图](artifacts/browser/screenshot.png)"
    if host == "workspace":
        result = session_conversations.project_sandbox_images(
            content, workspace_id="workspace", binding_id="binding", working_directory=root
        )
    else:
        result = flow_node_conversations.project_sandbox_images(
            content,
            flow_run_id="run",
            attempt_id="attempt",
            binding_id="binding",
            working_directory=root,
        )
    assert result == content


def test_node_workspace_generated_images_project_svg_and_preserve_untrusted_paths() -> None:
    content = "\n".join(
        (
            "![相对 SVG](assets/panel-top.svg)",
            "![运行时 SVG](sandbox:/runtime/workspace/project/assets/panel-top.svg)",
            "![完整工作区 PNG](https://hq-ai.example.test/runtime/workspace/project/.tmp/panel-top.png)",
            "![越界路径](../outside.svg)",
        )
    )

    projected = flow_node_conversations.project_sandbox_images(
        content,
        flow_run_id="flow-run-1",
        attempt_id="attempt-1",
        binding_id="binding-1",
        working_directory="/runtime/workspace/project",
    )

    file_url = (
        "/api/v1/flow-runs/flow-run-1/node-attempts/attempt-1/agent-sessions/workspace/file?"
        "path=%2Fruntime%2Fworkspace%2Fproject%2Fassets%2Fpanel-top.svg&binding_id=binding-1"
    )
    png_file_url = file_url.replace("assets%2Fpanel-top.svg", ".tmp%2Fpanel-top.png")
    assert projected == "\n".join(
        (
            f"![相对 SVG]({file_url})",
            f"![运行时 SVG]({file_url})",
            f"![完整工作区 PNG]({png_file_url})",
            "![越界路径](../outside.svg)",
        )
    )


def test_attachment_aliases_are_hidden_from_message_body() -> None:
    attachment_path = (
        "/runtime/workspace/project/uploads/"
        "00000000-0000-0000-0000-000000000001-0123456789abcdef0123456789abcdef--notes.txt"
    )
    prompt, _image_urls = session_conversations.message_payload(
        "请阅读 @附件1", ({"path": attachment_path, "filename": "notes.txt"},), ()
    )

    payload = json.loads(prompt.rpartition(session_conversations._MESSAGE_CONTEXT_V5_MARKER)[2])
    assert payload["attachment_aliases"] == [
        {"alias": "@附件1", "filename": "notes.txt", "path": attachment_path}
    ]
    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )
    assert display_content == "请阅读 @附件1"
    assert attachment_path not in display_content
    assert references == ()
    assert workspace_references == ()
    assert annotations == ()


def test_workspace_reference_aliases_are_distinct_from_attachment_aliases() -> None:
    attachment_path = (
        "/runtime/workspace/project/uploads/"
        "00000000-0000-0000-0000-000000000001-0123456789abcdef0123456789abcdef--notes.txt"
    )
    workspace_reference = {
        "path": "/runtime/workspace/project/src/main.ts",
        "kind": "file",
        "display_name": "main.ts",
    }

    prompt, _image_urls = session_conversations.message_payload(
        "请比较 @附件1 与 @本地文件1",
        ({"path": attachment_path, "filename": "notes.txt"},),
        (),
        (workspace_reference,),
    )

    payload = json.loads(prompt.rpartition(session_conversations._MESSAGE_CONTEXT_V5_MARKER)[2])
    assert payload["attachment_aliases"] == [
        {"alias": "@附件1", "filename": "notes.txt", "path": attachment_path}
    ]
    assert payload["workspace_reference_aliases"] == [
        {
            "alias": "@本地文件1",
            "filename": "main.ts",
            "path": "/runtime/workspace/project/src/main.ts",
        }
    ]
    display_content, _references, workspace_references, _annotations = (
        session_conversations.project_conversation_references(prompt)
    )
    assert display_content == "请比较 @附件1 与 @本地文件1"
    assert workspace_references == (workspace_reference,)


def test_conversation_references_are_resolved_by_formal_native_event_id() -> None:
    class Runtime:
        def read_event(self, _handle: object, event_id: str) -> RuntimeEvent | None:
            assert event_id == "native-event"
            return RuntimeEvent(
                cursor="native-event",
                event_type="MESSAGE",
                payload={"content": "服务端已验证的引用内容"},
            )

    resolved = session_conversations.resolve_conversation_references(
        Runtime(),  # type: ignore[arg-type]
        RuntimeHandle(job_id="test", conversation_id="conversation"),
        ({"event_id": "native-event"},),
    )

    assert resolved == ({"event_id": "native-event", "content": "服务端已验证的引用内容"},)


@pytest.mark.parametrize(
    ("event_type", "payload", "expected"),
    (
        ("THOUGHT", {"thought": "先确认磁盘占用"}, "先确认磁盘占用"),
        (
            "TOOL_CALL",
            {"thought": "创建失败，先检查空间", "content": "rm -rf /"},
            "创建失败，先检查空间",
        ),
    ),
)
def test_conversation_references_accept_only_explanatory_process_text(
    event_type: str, payload: dict[str, str], expected: str
) -> None:
    class Runtime:
        def read_event(self, _handle: object, event_id: str) -> RuntimeEvent | None:
            assert event_id == "native-process-event"
            return RuntimeEvent(cursor=event_id, event_type=event_type, payload=payload)  # type: ignore[arg-type]

    resolved = session_conversations.resolve_conversation_references(
        Runtime(),  # type: ignore[arg-type]
        RuntimeHandle(job_id="test", conversation_id="conversation"),
        ({"event_id": "native-process-event"},),
    )

    assert resolved == ({"event_id": "native-process-event", "content": expected},)


def test_conversation_references_reject_tool_results_even_with_text() -> None:
    class Runtime:
        def read_event(self, _handle: object, event_id: str) -> RuntimeEvent | None:
            return RuntimeEvent(
                cursor=event_id,
                event_type="TOOL_RESULT",
                payload={"content": "sensitive command output"},
            )

    with pytest.raises(DomainError, match="引用不在当前会话分支中"):
        session_conversations.resolve_conversation_references(
            Runtime(),  # type: ignore[arg-type]
            RuntimeHandle(job_id="test", conversation_id="conversation"),
            ({"event_id": "tool-result"},),
        )


def test_rewrite_target_is_read_by_id_without_history_page_scan() -> None:
    class Runtime:
        def read_active_events(self, _handle: object) -> RuntimeEventBatch:
            raise AssertionError("a rewrite target must not scan the active history window")

        def read_event(self, _handle: object, event_id: str) -> RuntimeEvent | None:
            assert event_id == "old-user-event"
            return RuntimeEvent(
                cursor=event_id,
                event_type="MESSAGE",
                payload={"source": "user", "parent_id": "old-parent"},
            )

    target = session_conversations.validated_user_message_event(
        Runtime(),  # type: ignore[arg-type]
        RuntimeHandle(job_id="test", conversation_id="conversation"),
        "old-user-event",
    )

    assert target.cursor == "old-user-event"
    assert target.payload["parent_id"] == "old-parent"


def test_rewrite_target_rejects_missing_or_non_user_native_event() -> None:
    class Runtime:
        def __init__(self, event: RuntimeEvent | None) -> None:
            self.event = event

        def read_event(self, _handle: object, _event_id: str) -> RuntimeEvent | None:
            return self.event

    handle = RuntimeHandle(job_id="test", conversation_id="conversation")
    events = (
        None,
        RuntimeEvent("tool", "TOOL_CALL", {}),
        RuntimeEvent("agent", "MESSAGE", {"source": "agent"}),
    )
    for event in events:
        with pytest.raises(DomainError) as caught:
            session_conversations.validated_user_message_event(
                Runtime(event),  # type: ignore[arg-type]
                handle,
                "requested",
            )
        assert caught.value.code == "AGENT_MESSAGE_REWRITE_UNAVAILABLE"


def test_complete_active_branch_hydrates_every_formal_history_page() -> None:
    calls: list[tuple[str | None, str | None]] = []

    def read(handle: RuntimeHandle) -> RuntimeEventBatch:
        calls.append((handle.history_cursor, handle.active_branch_leaf_event_id))
        if handle.history_cursor == "older":
            return RuntimeEventBatch(
                events=(RuntimeEvent("old-user", "MESSAGE", {"parent_id": "__root__"}),),
                cursor="latest-tool",
            )
        return RuntimeEventBatch(
            events=(RuntimeEvent("latest-tool", "TOOL_CALL", {"parent_id": "old-user"}),),
            cursor="latest-tool",
            history_cursor="older",
            result=RuntimeResult(status="RUNNING"),
        )

    hydrated = complete_active_branch(
        read, RuntimeHandle(job_id="job", conversation_id="conversation")
    )

    assert calls == [
        (None, None),
        ("older", "latest-tool"),
        # Recheck formal HEAD before accepting a branch whose older pages were
        # read using the first page's snapshot.
        (None, None),
    ]
    assert [event.cursor for event in hydrated.events] == ["old-user", "latest-tool"]
    assert hydrated.cursor == "latest-tool"
    assert hydrated.history_cursor is None
    assert hydrated.result == RuntimeResult(status="RUNNING")


def test_complete_active_branch_rejects_head_drift_between_pages() -> None:
    def read(handle: RuntimeHandle) -> RuntimeEventBatch:
        return RuntimeEventBatch(
            cursor="changed-head" if handle.history_cursor else "first-head",
            history_cursor="older" if handle.history_cursor is None else None,
        )

    with pytest.raises(ValueError, match="active branch changed"):
        complete_active_branch(read, RuntimeHandle(job_id="job", conversation_id="conversation"))


def test_complete_latest_user_turn_stitches_only_the_missing_turn_ancestor() -> None:
    calls: list[tuple[str | None, str | None]] = []

    def read(handle: RuntimeHandle) -> RuntimeEventBatch:
        calls.append((handle.history_cursor, handle.active_branch_leaf_event_id))
        if handle.history_cursor == "prior-page":
            return RuntimeEventBatch(
                events=(
                    RuntimeEvent(
                        "older-user", "MESSAGE", {"parent_id": "__root__", "source": "user"}
                    ),
                    RuntimeEvent(
                        "prior-user", "MESSAGE", {"parent_id": "older-user", "source": "user"}
                    ),
                ),
                cursor="latest-reply",
                history_cursor="older-page",
            )
        return RuntimeEventBatch(
            events=(
                RuntimeEvent("latest-action", "TOOL_CALL", {"parent_id": "prior-user"}),
                RuntimeEvent(
                    "latest-reply", "MESSAGE", {"parent_id": "latest-action", "source": "agent"}
                ),
            ),
            cursor="latest-reply",
            history_cursor="prior-page",
            result=RuntimeResult(status="COMPLETED"),
        )

    hydrated = complete_latest_user_turn(
        read, RuntimeHandle(job_id="job", conversation_id="conversation")
    )

    assert calls == [(None, None), ("prior-page", "latest-reply"), (None, None)]
    assert [event.cursor for event in hydrated.events] == [
        "older-user",
        "prior-user",
        "latest-action",
        "latest-reply",
    ]
    assert hydrated.cursor == "latest-reply"
    assert hydrated.history_cursor == "older-page"
    assert hydrated.result == RuntimeResult(status="COMPLETED")


def test_complete_latest_user_turn_keeps_one_page_when_the_turn_is_complete() -> None:
    calls: list[tuple[str | None, str | None]] = []

    def read(handle: RuntimeHandle) -> RuntimeEventBatch:
        calls.append((handle.history_cursor, handle.active_branch_leaf_event_id))
        return RuntimeEventBatch(
            events=(
                RuntimeEvent(
                    "current-user", "MESSAGE", {"parent_id": "__root__", "source": "user"}
                ),
                RuntimeEvent(
                    "current-reply", "MESSAGE", {"parent_id": "current-user", "source": "agent"}
                ),
            ),
            cursor="current-reply",
            history_cursor="older-page",
        )

    hydrated = complete_latest_user_turn(
        read, RuntimeHandle(job_id="job", conversation_id="conversation")
    )

    assert calls == [(None, None)]
    assert [event.cursor for event in hydrated.events] == ["current-user", "current-reply"]
    assert hydrated.history_cursor == "older-page"


def test_terminal_assistant_message_ids_preserve_prior_reply_after_next_user_turn() -> None:
    batch = RuntimeEventBatch(
        events=(
            RuntimeEvent("prior-user", "MESSAGE", {"parent_id": "__root__", "source": "user"}),
            RuntimeEvent(
                "prior-reply", "MESSAGE", {"parent_id": "prior-user", "source": "agent"}
            ),
            RuntimeEvent(
                "current-user", "MESSAGE", {"parent_id": "prior-reply", "source": "user"}
            ),
            RuntimeEvent(
                "current-progress",
                "MESSAGE",
                {"parent_id": "current-user", "source": "agent"},
            ),
        ),
        result=RuntimeResult(status="RUNNING"),
    )

    assert terminal_assistant_message_ids(batch) == frozenset({"prior-reply"})


def test_terminal_assistant_message_ids_keeps_current_final_and_excludes_progress() -> None:
    batch = RuntimeEventBatch(
        events=(
            RuntimeEvent("user", "MESSAGE", {"parent_id": "__root__", "source": "user"}),
            RuntimeEvent("progress", "MESSAGE", {"parent_id": "user", "source": "agent"}),
            RuntimeEvent("final", "MESSAGE", {"parent_id": "progress", "source": "agent"}),
        ),
        result=RuntimeResult(
            status="COMPLETED",
            completion_event_id="final",
            completion_event_kind="ASSISTANT_MESSAGE",
        ),
    )

    assert terminal_assistant_message_ids(batch) == frozenset({"final"})


def _goal_batch(*, active: bool, status: str) -> RuntimeEventBatch:
    return RuntimeEventBatch(
        events=(
            RuntimeEvent("goal-user", "MESSAGE", {"parent_id": "__root__", "source": "user"}),
            RuntimeEvent("round-1", "MESSAGE", {"parent_id": "goal-user", "source": "agent"}),
            RuntimeEvent(
                "judge-followup",
                "MESSAGE",
                {
                    "parent_id": "round-1",
                    "source": "user",
                    "goal_followup": {"iteration": 1, "missing": "x"},
                },
            ),
            RuntimeEvent("round-2", "MESSAGE", {"parent_id": "judge-followup", "source": "agent"}),
            RuntimeEvent(
                "goal-state",
                "STATE",
                {
                    "parent_id": "round-2",
                    "goal_status": {"active": active, "status": status, "iteration": 2},
                },
            ),
        ),
        cursor="round-2",
        result=RuntimeResult(
            status="COMPLETED",
            completion_event_id="round-2",
            completion_event_kind="ASSISTANT_MESSAGE",
        ),
    )


def test_terminal_assistant_message_ids_treats_goal_rounds_as_progress_until_the_goal_ends() -> None:
    # The Judge follow-up is a loop control input, not a new user turn, so the
    # round it answers is never a final reply.
    running = terminal_assistant_message_ids(_goal_batch(active=True, status="running"))
    assert "round-1" not in running
    # While the loop is still active even the latest finished run is only a round.
    assert running == frozenset()


def test_terminal_assistant_message_ids_keeps_only_the_last_goal_round_as_final() -> None:
    done = terminal_assistant_message_ids(_goal_batch(active=False, status="complete"))
    assert done == frozenset({"round-2"})


def test_terminal_assistant_message_ids_marks_idle_branch_leaf_reply_after_fork() -> None:
    """A fork stops on the copied reply: it is the leaf of a finished turn with no result."""

    batch = RuntimeEventBatch(
        events=(
            RuntimeEvent("user", "MESSAGE", {"parent_id": "__root__", "source": "user"}),
            RuntimeEvent("progress", "MESSAGE", {"parent_id": "user", "source": "agent"}),
            RuntimeEvent("reply", "MESSAGE", {"parent_id": "progress", "source": "agent"}),
        ),
        cursor="reply",
        result=None,
        readiness=RuntimeInputReadiness(ready=True, execution_status="idle"),
    )

    assert terminal_assistant_message_ids(batch) == frozenset({"reply"})


def test_terminal_assistant_message_ids_leaf_reply_not_final_while_running() -> None:
    batch = RuntimeEventBatch(
        events=(
            RuntimeEvent("user", "MESSAGE", {"parent_id": "__root__", "source": "user"}),
            RuntimeEvent("progress", "MESSAGE", {"parent_id": "user", "source": "agent"}),
        ),
        cursor="progress",
        result=RuntimeResult(status="RUNNING"),
        readiness=RuntimeInputReadiness(ready=False, execution_status="running"),
    )

    assert terminal_assistant_message_ids(batch) == frozenset()


def test_hydration_defers_formal_current_view_metrics_until_context_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = SimpleNamespace(id="workspace")
    binding = SimpleNamespace(
        id="binding",
        owner_user_id="user",
        host_kind="AGENT_WORKSPACE",
        runtime_session_id=None,
        openhands_conversation_id="conversation",
    )
    handle = RuntimeHandle(job_id="job", conversation_id="conversation")
    context = {
        "model_name": "test-model",
        "window_tokens": 128_000,
        "used_tokens": None,
        "view_event_count": None,
        "usage_current": False,
    }
    readiness = RuntimeInputReadiness(ready=False, execution_status="running")
    captured: dict[str, object] = {}
    calls: list[object] = []

    class Runtime:
        def reload_conversation(self, requested_handle: RuntimeHandle) -> None:
            assert requested_handle == handle

        def read_active_events(self, requested_handle: object) -> RuntimeEventBatch:
            calls.append(requested_handle)
            return RuntimeEventBatch(
                events=(RuntimeEvent("event", "MESSAGE", {"source": "user"}),),
                cursor="event",
                context=context,
                readiness=readiness,
                history_cursor="older",
            )

        def conversation_context(self, _handle: object):
            raise AssertionError("hydration must defer formal context metrics")

        def input_readiness(self, _handle: object):
            raise AssertionError("hydration must reuse its active-batch readiness")

    monkeypatch.setattr(session_conversations, "_workspace", lambda _db, _id: workspace)
    monkeypatch.setattr(session_conversations, "_binding", lambda _db, _workspace_id, _id: binding)
    monkeypatch.setattr(session_conversations, "_handle", lambda _db, _workspace, _binding: handle)
    monkeypatch.setattr(session_conversations, "get_runtime", lambda: Runtime())
    monkeypatch.setattr(
        session_conversations,
        "events",
        lambda *_args, **kwargs: captured.update(kwargs)
        or {"events": [], "history_cursor": "older"},
    )

    hydrated = session_conversations.hydrate_conversation(None, "workspace", "binding")

    batch = captured["batch_override"]
    assert calls == [handle]
    assert isinstance(batch, RuntimeEventBatch)
    assert batch.history_cursor == "older"
    assert hydrated == {
        "events": {"events": [], "history_cursor": "older"},
        "context": context,
        "readiness": readiness.as_dict(),
    }


def test_node_hydration_defers_formal_current_view_metrics_until_context_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    binding = SimpleNamespace(
        id="binding",
        owner_user_id="user",
        host_kind="FLOW_NODE",
        runtime_session_id=None,
        openhands_conversation_id="conversation",
    )
    handle = RuntimeHandle(job_id="job", conversation_id="conversation")
    context = {
        "model_name": "node-model",
        "window_tokens": 128_000,
        "used_tokens": None,
        "view_event_count": None,
        "usage_current": False,
    }
    readiness = RuntimeInputReadiness(ready=True, execution_status="idle")
    calls: list[object] = []
    captured: dict[str, RuntimeEventBatch] = {}

    class Runtime:
        def read_active_events(self, requested_handle: object) -> RuntimeEventBatch:
            calls.append(requested_handle)
            return RuntimeEventBatch(
                cursor="event",
                context=context,
                readiness=readiness,
                history_cursor="older",
            )

        def conversation_context(self, _handle: object):
            raise AssertionError("hydration must defer formal context metrics")

        def input_readiness(self, _handle: object):
            raise AssertionError("node hydration must reuse active-batch readiness")

    monkeypatch.setattr(
        flow_node_conversations, "_binding_for_attempt", lambda *_args, **_kwargs: binding
    )
    monkeypatch.setattr(
        flow_node_conversations, "_binding_for_run", lambda *_args, **_kwargs: binding
    )
    monkeypatch.setattr(
        flow_node_conversations, "_flow_run_handle", lambda *_args, **_kwargs: handle
    )
    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: Runtime())
    monkeypatch.setattr(
        flow_node_conversations,
        "_event_batch_dict",
        lambda _db, _binding, batch: captured.update(batch=batch)
        or {"events": [], "history_cursor": batch.history_cursor},
    )

    hydrated = flow_node_conversations.hydrate_node_conversation(
        None, flow_run_id="run", attempt_id="attempt", binding_id="binding"
    )

    assert calls == [handle]
    assert captured["batch"].history_cursor == "older"
    assert hydrated == {
        "events": {"events": [], "history_cursor": "older"},
        "context": context,
        "readiness": readiness.as_dict(),
    }


def test_conversation_head_reads_only_the_formal_native_leaf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = object()
    binding = object()
    calls: list[object] = []

    class Runtime:
        def read_active_events(self, handle: object) -> RuntimeEventBatch:
            calls.append(handle)
            return RuntimeEventBatch(
                events=(RuntimeEvent("latest", "MESSAGE", {"content": "ignored window"}),),
                cursor="formal-head",
            )

    runtime = Runtime()
    handle = RuntimeHandle(job_id="job", conversation_id="conversation")
    monkeypatch.setattr(session_conversations, "_workspace", lambda _db, _id: workspace)
    monkeypatch.setattr(session_conversations, "_binding", lambda _db, _workspace_id, _id: binding)
    monkeypatch.setattr(session_conversations, "_handle", lambda _db, _workspace, _binding: handle)
    monkeypatch.setattr(session_conversations, "get_runtime", lambda: runtime)

    assert session_conversations.conversation_head(None, "workspace", "binding") == {
        "cursor": "formal-head"
    }
    assert calls == [handle]


def test_node_conversation_head_reads_only_the_formal_native_leaf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []

    class Runtime:
        def read_active_events(self, handle: object) -> RuntimeEventBatch:
            calls.append(handle)
            return RuntimeEventBatch(cursor="node-formal-head")

    handle = RuntimeHandle(job_id="job", conversation_id="conversation")
    monkeypatch.setattr(flow_node_conversations, "_node_handle", lambda _db, **_kwargs: handle)
    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: Runtime())

    assert flow_node_conversations.node_conversation_head(
        None, flow_run_id="flow", attempt_id="attempt", binding_id="binding"
    ) == {"cursor": "node-formal-head"}
    assert calls == [handle]


def test_conversation_reference_resolver_rejects_client_supplied_content() -> None:
    with pytest.raises(DomainError, match="会话引用无效"):
        session_conversations.resolve_conversation_references(
            object(),  # type: ignore[arg-type]
            object(),  # type: ignore[arg-type]
            ({"event_id": "native-event", "content": "浏览器伪造内容"},),
        )


def test_conversation_reference_total_budget_is_limited() -> None:
    references = tuple(
        {"event_id": f"event-{index}", "content": "x" * 10_000} for index in range(3)
    )

    with pytest.raises(DomainError, match="引用内容过长"):
        session_conversations.message_payload("继续", (), references)


def test_message_context_v3_is_hidden_from_existing_user_messages() -> None:
    prompt = (
        "这是 FlowWeave 生成的结构化消息上下文。"
        + session_conversations._MESSAGE_CONTEXT_V3_MARKER
        + (
            '{"version":3,"references":[],"current_message":'
            '{"category":"CURRENT_USER_REQUEST","content":"开始实现代码"}}'
        )
    )

    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )

    assert display_content == "开始实现代码"
    assert references == ()
    assert workspace_references == ()


def test_message_context_v5_projects_visible_content_and_reference_cards() -> None:
    reference = {"event_id": "assistant-event-1", "content": "仅作为引用背景"}
    workspace_reference = {
        "path": "/runtime/workspace/project/src",
        "kind": "directory",
        "display_name": "src",
    }
    annotation = {
        "id": "annotation-1",
        "anchor_kind": "CONVERSATION_TEXT",
        "anchor": {"event_id": "assistant-event-1", "quote": "仅作为引用背景"},
        "comment": "请核对这段内容",
    }
    prompt, _image_urls = session_conversations.message_payload(
        "请据此继续处理",
        (),
        (reference,),
        (workspace_reference,),
        (annotation,),
    )

    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )

    assert display_content == "请据此继续处理"
    assert references == (reference,)
    assert workspace_references == (workspace_reference,)
    assert annotations == (annotation,)


def test_conversation_reference_projection_supports_legacy_suffix_format() -> None:
    prompt = (
        "请基于引用继续处理"
        + session_conversations._CONVERSATION_REFERENCE_MARKER
        + '{"references":[{"event_id":"assistant-event-1","content":"旧引用"}]}'
    )

    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )

    assert display_content == "请基于引用继续处理"
    assert references == ({"event_id": "assistant-event-1", "content": "旧引用"},)
    assert workspace_references == ()


def test_conversation_reference_projection_composes_with_attachment_context() -> None:
    attachment_path = (
        "/runtime/workspace/project/uploads/"
        "00000000-0000-0000-0000-000000000001-0123456789abcdef0123456789abcdef--design.png"
    )
    prompt, _image_urls = session_conversations.message_payload(
        "",
        ({"path": attachment_path, "image_data_url": "data:image/png;base64,aGVsbG8="},),
        ({"event_id": "assistant-event-2", "content": "不要展开此引用"},),
    )

    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )
    assert display_content == ""
    assert attachment_path not in display_content
    assert references == ({"event_id": "assistant-event-2", "content": "不要展开此引用"},)
    assert workspace_references == ()


def test_workspace_reference_projection_keeps_container_paths_out_of_message_body() -> None:
    reference = {
        "path": "/runtime/workspace/project/src",
        "kind": "directory",
        "display_name": "src",
    }
    prompt, image_urls = session_conversations.message_payload(
        "请检查这个目录",
        (),
        (),
        (reference,),
    )

    display_content, references, workspace_references, annotations = (
        session_conversations.project_conversation_references(prompt)
    )

    assert image_urls == ()
    assert display_content == "请检查这个目录"
    assert references == ()
    assert workspace_references == (reference,)


def _runtime_context(db: Session) -> tuple[str, str]:
    environment = TerminalEnvironment(
        name=f"environment-{uuid4()}",
        description="",
        base_image="python:3.13",
        base_image_digest="sha256:" + "1" * 64,
    )
    db.add(environment)
    db.flush()
    version = EnvironmentVersion(
        environment_id=environment.id,
        version_no=1,
        state="READY",
        base_image_reference="python@sha256:" + "1" * 64,
        base_image_digest="sha256:" + "1" * 64,
        image_reference="flowweave/environment-test:v1",
        image_digest="sha256:" + "2" * 64,
        manifest_json={},
    )
    flow = FlowDefinition(
        name=f"flow-{uuid4()}",
        description="",
        default_entry_key=None,
    )
    db.add_all((version, flow))
    db.flush()
    run = FlowRun(
        flow_definition_id=flow.id,
        run_no=1,
        name="runtime locator test",
        state="ACTIVE",
        environment_version_id=version.id,
    )
    secret = FlowRunRuntimeSecretReference(
        encrypted_secret_key=b"encrypted",
        secret_digest=uuid4().hex + uuid4().hex,
    )
    db.add_all((run, secret))
    db.flush()
    allocation = FlowRunRuntimeAllocation(
        flow_run_id=run.id,
        secret_reference_id=secret.id,
        relative_root=f".flow-run-runtimes/{run.id}",
    )
    db.add(allocation)
    db.flush()
    runtime = FlowRunRuntime(
        flow_run_id=run.id,
        environment_version_id=version.id,
        runtime_image_digest=version.image_digest,
        workspace_allocation_id=allocation.id,
        status="STARTING",
    )
    db.add(runtime)
    db.flush()
    return run.id, runtime.id


def _connection(runtime_session_id: str, flow_run_id: str, *, generation: int = 1):
    return SimpleNamespace(
        runtime_session_id=runtime_session_id,
        flow_run_id=flow_run_id,
        managed_runtime_id=f"runtime-{generation}",
        resource_name=f"fw-sbx-generation-{generation}",
        generation=generation,
        protocol_profile=FlowRunProtocolProfile.OH_FW_V2,
    )


def test_binding_is_an_idempotent_minimal_locator(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id = _runtime_context(db)
        monkeypatch.setattr(
            locator.sandboxes,
            "active_flow_run_runtime_connection",
            lambda _db, *, flow_run_id: _connection(runtime_session_id, flow_run_id),
        )

        first = locator.bind_openhands_conversation(
            db,
            flow_run_id=flow_run_id,
            openhands_conversation_id="conversation-original",
            display_label="会话一",
        )
        second = locator.bind_openhands_conversation(
            db,
            flow_run_id=flow_run_id,
            openhands_conversation_id="conversation-original",
            display_label="会话一（更新）",
        )

        assert second.id == first.id
        assert second.runtime_session_id == runtime_session_id
        assert second.openhands_conversation_id == "conversation-original"
        assert second.display_title == "会话一（更新）"
        assert second.host_kind == "FLOW_NODE"
        assert second.flow_run_id == flow_run_id
        assert second.conversation_scope_id == flow_run_id
        assert "flow_run_id" in AgentConversationBinding.__table__.columns


def test_binding_accepts_record_scoped_runtime_workspace(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id = _runtime_context(db)
        record_id = str(uuid4())
        binding = AgentConversationBinding(
            workspace_id=None,
            runtime_session_id=runtime_session_id,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=record_id,
            flow_run_id=flow_run_id,
            node_run_id=record_id,
            node_attempt_id=record_id,
            working_directory=f"/runtime/workspace/{record_id}",
            openhands_conversation_id=str(uuid4()),
            lifecycle="PROVISIONING",
            create_idempotency_key=f"record-workspace:{record_id}",
        )
        db.add(binding)
        db.flush()


def test_unbound_conversation_fails_closed(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        flow_run_id, _runtime_session_id = _runtime_context(db)

        with pytest.raises(DomainError) as caught:
            locator.conversation_locator(
                db,
                flow_run_id=flow_run_id,
                openhands_conversation_id="not-bound",
            )

        assert caught.value.code == "RUNTIME_CONVERSATION_UNBOUND"


def test_route_re_resolves_the_current_generation_without_changing_identity(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id = _runtime_context(db)
        current = _connection(runtime_session_id, flow_run_id, generation=1)
        monkeypatch.setattr(
            locator.sandboxes,
            "active_flow_run_runtime_connection",
            lambda _db, *, flow_run_id: current,
        )
        locator.bind_openhands_conversation(
            db,
            flow_run_id=flow_run_id,
            openhands_conversation_id="conversation-original",
        )

        current = _connection(runtime_session_id, flow_run_id, generation=2)
        handle = locator.active_runtime_handle(
            db,
            flow_run_id=flow_run_id,
            openhands_conversation_id="conversation-original",
            cursor=None,
            route_kind="COLLABORATION",
        )

        assert handle.conversation_id == "conversation-original"
        assert handle.runtime_resource_id == "runtime-2"
        assert handle.runtime_resource_name == "fw-sbx-generation-2"
        assert handle.job_id == "env-chat:fw-sbx-generation-2"
        assert handle.protocol_profile == FlowRunProtocolProfile.OH_FW_V2.value


def test_route_rejects_locator_session_drift(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id = _runtime_context(db)
        current = _connection(runtime_session_id, flow_run_id)
        monkeypatch.setattr(
            locator.sandboxes,
            "active_flow_run_runtime_connection",
            lambda _db, *, flow_run_id: current,
        )
        locator.bind_openhands_conversation(
            db,
            flow_run_id=flow_run_id,
            openhands_conversation_id="conversation-original",
        )

        current = _connection(str(uuid4()), flow_run_id, generation=2)
        with pytest.raises(DomainError) as caught:
            locator.active_runtime_handle(
                db,
                flow_run_id=flow_run_id,
                openhands_conversation_id="conversation-original",
                cursor=None,
                route_kind="EXECUTION",
            )

        assert caught.value.code == "RUNTIME_CONVERSATION_SESSION_DRIFT"


def test_detached_node_fork_routes_through_source_attempt_runtime(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        binding = AgentConversationBinding(
            runtime_session_id=runtime_session_id,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_attempt_id=None,
            openhands_conversation_id="detached-fork",
            create_idempotency_key="detached-fork",
        )
        db.add(binding)
        db.flush()
        monkeypatch.setattr(
            locator.sandboxes,
            "active_node_runtime_connection",
            lambda _db, *, flow_run_id, node_attempt_id: _connection(
                runtime_session_id, flow_run_id
            ),
        )
        monkeypatch.setattr(
            locator.sandboxes,
            "node_attempt_workspace_context",
            lambda _db, **_kwargs: SimpleNamespace(
                runtime_working_directory="/runtime/workspace/project"
            ),
        )

        handle = locator.active_runtime_handle(
            db,
            flow_run_id=flow_run_id,
            openhands_conversation_id=binding.openhands_conversation_id,
            cursor=None,
            route_kind="COLLABORATION",
        )

        assert handle.runtime_resource_name == "fw-sbx-generation-1"
        assert handle.workspace_root == "/runtime/workspace/project"


def test_node_fork_rebinds_the_frozen_model_on_the_target_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = SimpleNamespace(
        id="source-binding",
        owner_user_id="owner",
        child_parent_manifest_json=None,
        runtime_session_id="runtime-session",
        working_directory="/runtime/workspace/project",
        work_directory_version_id=None,
        display_title="源会话",
        openhands_conversation_id="source-conversation",
    )
    target = SimpleNamespace(
        openhands_conversation_id="forked-conversation",
        display_title="Fork · 源会话",
        lifecycle="PROVISIONING",
    )
    source_handle = RuntimeHandle(job_id="job", conversation_id=source.openhands_conversation_id)
    provider = RuntimeProvider(
        provider_id="provider",
        base_url="https://models.example.test/v1",
        model="frozen-model",
        api_key="secret",
    )
    from flowweave.modules.agent_sessions.application import child_parent

    monkeypatch.setattr(child_parent, "acquire_conversation_fork_lock", lambda *_: None)
    switched: list[tuple[str, RuntimeProvider, str]] = []

    class Runtime:
        def can_accept_input(self, handle: RuntimeHandle) -> bool:
            assert handle == source_handle
            return True

        def reload_conversation(self, handle: RuntimeHandle) -> SimpleNamespace:
            assert handle == source_handle
            return SimpleNamespace(event_id="source-head")

        def resolve_fork_boundary(self, handle: RuntimeHandle, event_id: str) -> str:
            assert handle == source_handle
            assert event_id == "assistant-event"
            return event_id

        def fork_conversation(self, handle: RuntimeHandle, **kwargs: object) -> SimpleNamespace:
            assert handle == source_handle
            assert kwargs["target_conversation_id"] == target.openhands_conversation_id
            return SimpleNamespace(
                handle=RuntimeHandle(
                    job_id="job", conversation_id=target.openhands_conversation_id
                ),
                source_conversation_id=source.openhands_conversation_id,
                source_event_id=kwargs["from_event_id"],
                leaf_event_id=kwargs["from_event_id"],
            )

        def switch_model(self, handle: RuntimeHandle, actual_provider: RuntimeProvider) -> None:
            switched.append((handle.conversation_id, actual_provider, target.lifecycle))

    runtime = Runtime()
    monkeypatch.setattr(
        flow_node_conversations,
        "_assert_node_session_forkable",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        flow_node_conversations, "_binding_for_attempt", lambda *_args, **_kwargs: source
    )
    monkeypatch.setattr(
        flow_node_conversations, "_node_handle", lambda *_args, **_kwargs: source_handle
    )
    monkeypatch.setattr(flow_node_conversations, "config_from_binding", lambda *_args: object())
    monkeypatch.setattr(
        flow_node_conversations, "reserve_flow_node_binding", lambda *_args, **_kwargs: target
    )
    monkeypatch.setattr(flow_node_conversations, "provider_for_config", lambda *_args: provider)
    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: runtime)
    monkeypatch.setattr(flow_node_conversations, "finish", lambda _db: None)
    monkeypatch.setattr(
        flow_node_conversations,
        "_node_session_dict",
        lambda _db, binding: {"id": binding.openhands_conversation_id},
    )

    result = flow_node_conversations.fork_node_conversation(
        SimpleNamespace(scalar=lambda _statement: None),
        flow_run_id="flow-run",
        attempt_id="attempt",
        binding_id="source-binding",
        event_id="assistant-event",
        title=None,
        idempotency_key="fork-key",
    )

    assert result == {"id": "forked-conversation"}
    assert switched == [("forked-conversation", provider, "PROVISIONING")]
    assert target.lifecycle == "ACTIVE"


def _node_session_context(db: Session) -> tuple[str, str, str]:
    flow_run_id, runtime_session_id = _runtime_context(db)
    snapshot = RunSnapshot(
        flow_run_id=flow_run_id,
        version=1,
        schema_version=1,
        definition_json={"nodes": []},
        definition_hash="a" * 64,
        runtime_manifest_json={"schema_version": 1, "nodes": {}},
        runtime_manifest_hash="b" * 64,
    )
    node_run = NodeRun(
        flow_run_id=flow_run_id,
        flow_node_snapshot_key="node-1",
        sequence_no=1,
    )
    db.add_all((snapshot, node_run))
    db.flush()
    attempt = NodeAttempt(
        node_run_id=node_run.id,
        attempt_no=1,
        snapshot_id=snapshot.id,
        state="WAITING_START_CONFIRMATION",
        workspace_ref="/runtime/workspace/project/nodes/node-1",
    )
    db.add(attempt)
    db.flush()
    return flow_run_id, runtime_session_id, attempt.id


def test_discarding_node_draft_deletes_only_its_private_attachments(
    settings, db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with settings_context(settings), db_session_factory() as db:
        flow_run_id, _runtime_session_id, attempt_id = _node_session_context(db)
        project_root = (
            settings.workspace_root / ".flow-run-runtimes" / flow_run_id / "workspace/project"
        )
        project_root.mkdir(parents=True, exist_ok=True)
        uploads = project_root / "nodes/node-1/uploads"
        uploads.mkdir(parents=True)
        owner_id = str(uuid4())
        other_owner_id = str(uuid4())
        owned = uploads / f"{owner_id}-{'a' * 32}--draft.png"
        other = uploads / f"{other_owner_id}-{'b' * 32}--other.png"
        owned.write_bytes(b"draft")
        other.write_bytes(b"other")
        monkeypatch.setattr(
            flow_node_conversations,
            "_assert_node_session_writable",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            flow_node_conversations.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: None,
        )

        assert (
            flow_node_conversations.delete_node_draft_attachments(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                owner_id=owner_id,
            )
            == 1
        )
        assert not owned.exists()
        assert other.exists()


def test_flow_node_host_resolves_a_frozen_shared_session_context(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        ensured: list[str] = []
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "ensure_flow_run_runtime",
            lambda _db, **_kwargs: ensured.append(str(_kwargs["flow_run_id"])),
        )
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "active_flow_run_runtime_connection",
            lambda _db, *, flow_run_id: _connection(runtime_session_id, flow_run_id),
        )
        monkeypatch.setattr(
            flow_node_host,
            "runtime_node",
            lambda **_kwargs: {"asset": {"name": "Node Agent"}},
        )

        host = flow_node_host.resolve_flow_node_session_host(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            require_start_permission=True,
        )

        assert host.session.host_kind == "FLOW_NODE"
        assert host.session.host_id == flow_run_id
        assert host.session.conversation_scope_id == attempt_id
        assert host.session.runtime_session_id == runtime_session_id
        # The Attempt remains the server-side authorization provenance, while
        # all interactive node sessions share the mounted FlowRun project.
        assert host.session.working_directory == "/runtime/workspace/project"
        assert host.session.permits(CREATE_SESSIONS)
        assert host.session.permits(READ_SESSIONS)
        assert host.node["asset"]["name"] == "Node Agent"
        assert ensured == [flow_run_id]


def test_flow_node_host_initializes_a_startable_attempt_without_write_permission(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        ensured: list[str] = []
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "ensure_flow_run_runtime",
            lambda _db, **_kwargs: ensured.append(str(_kwargs["flow_run_id"])),
        )
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "active_flow_run_runtime_connection",
            lambda _db, *, flow_run_id: _connection(runtime_session_id, flow_run_id),
        )
        monkeypatch.setattr(flow_node_host, "runtime_node", lambda **_kwargs: {"asset": {}})

        host = flow_node_host.resolve_flow_node_session_host(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            require_start_permission=False,
            ensure_startable_runtime=True,
        )

        assert ensured == [flow_run_id]
        assert host.session.permits(READ_SESSIONS)
        assert not host.session.permits(CREATE_SESSIONS)
        assert host.session.permits(ACCESS_TERMINAL)


def test_cancelled_node_session_restarts_only_for_read_only_history(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "CANCELLED"
        attempt.conversation_id = "aa632164-3d6a-44c8-af92-4d25f5890958"
        ensured: list[dict[str, object]] = []
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "node_attempt_workspace_context",
            lambda _db, **_kwargs: SimpleNamespace(
                attempt_owned=True,
                host_working_directory="/data/workspaces/node-1",
                runtime_working_directory="/runtime/workspace/project",
            ),
        )
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "ensure_node_attempt_runtime",
            lambda _db, **kwargs: ensured.append(kwargs),
        )
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "active_node_runtime_connection",
            lambda _db, **_kwargs: _connection(runtime_session_id, flow_run_id),
        )
        manifest_options: list[str | None] = []
        monkeypatch.setattr(
            flow_node_host,
            "runtime_server_identity",
            lambda _manifest, **kwargs: (
                manifest_options.append(kwargs.get("environment_version_id")),
                OpenHandsServerIdentity("1.44.0", "a" * 40, "a" * 40),
            )[1],
        )
        monkeypatch.setattr(
            flow_node_host,
            "runtime_node",
            lambda **_kwargs: {"asset": {}},
        )

        host = flow_node_host.resolve_flow_node_session_host(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            require_start_permission=False,
        )

        assert len(ensured) == 1
        assert ensured[0]["node_attempt_id"] == attempt_id
        assert ensured[0]["runtime_server_identity"] == OpenHandsServerIdentity(
            "1.44.0", "a" * 40, "a" * 40
        )
        assert manifest_options == [str(ensured[0]["environment_version_id"])]
        assert host.session.permits(READ_SESSIONS)
        assert not host.session.permits(CREATE_SESSIONS)


def test_flow_node_host_rejects_non_startable_or_unscoped_attempts(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "runtime_overview",
            lambda _db, _flow_run_id: {"rerun_required": False},
        )
        monkeypatch.setattr(
            flow_node_host.sandboxes,
            "active_flow_run_runtime_connection",
            lambda _db, *, flow_run_id: _connection(runtime_session_id, flow_run_id),
        )
        monkeypatch.setattr(
            flow_node_host,
            "runtime_node",
            lambda **_kwargs: {"asset": {"name": "Node Agent"}},
        )
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "RUNNING"
        with pytest.raises(DomainError, match="not ready") as blocked:
            flow_node_host.resolve_flow_node_session_host(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                require_start_permission=True,
            )
        assert blocked.value.code == "NODE_CONVERSATION_NOT_READY"

        attempt.state = "WAITING_START_CONFIRMATION"
        attempt.workspace_ref = None
        with pytest.raises(DomainError, match="isolated workspace") as unscoped:
            flow_node_host.resolve_flow_node_session_host(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                require_start_permission=True,
            )
        assert unscoped.value.code == "NODE_WORKSPACE_REQUIRED"


def test_node_session_scope_keeps_bindings_with_the_authorized_attempt(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A FlowRun shares one Runtime, but node sessions remain attempt-scoped."""

    with db_session_factory() as db:
        flow_run_id, runtime_session_id, first_attempt_id = _node_session_context(db)
        first_attempt = db.get(NodeAttempt, first_attempt_id)
        assert first_attempt is not None
        second_attempt = NodeAttempt(
            node_run_id=first_attempt.node_run_id,
            attempt_no=2,
            snapshot_id=first_attempt.snapshot_id,
            state="WAITING_START_CONFIRMATION",
            workspace_ref="/runtime/workspace/project/nodes/node-2",
        )
        db.add(second_attempt)
        db.flush()
        first_binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=first_attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=first_attempt.node_run_id,
            node_attempt_id=first_attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=first_attempt.workspace_ref,
            openhands_conversation_id="node-one-conversation",
            lifecycle="ACTIVE",
            create_idempotency_key=f"node-scope:{first_attempt_id}",
        )
        second_binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=second_attempt.id,
            flow_run_id=flow_run_id,
            node_run_id=first_attempt.node_run_id,
            node_attempt_id=second_attempt.id,
            runtime_session_id=runtime_session_id,
            working_directory=second_attempt.workspace_ref,
            openhands_conversation_id="node-two-conversation",
            lifecycle="ACTIVE",
            create_idempotency_key=f"node-scope:{second_attempt.id}",
        )
        db.add_all((first_binding, second_binding))
        db.flush()
        monkeypatch.setattr(
            conversation_service.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: SimpleNamespace(),
        )

        first_items = conversation_service.list_node_session_views(
            db, flow_run_id=flow_run_id, attempt_id=first_attempt_id
        )
        assert [item["id"] for item in first_items] == [first_binding.id]
        assert (
            conversation_service.get_node_conversation(
                db,
                flow_run_id=flow_run_id,
                attempt_id=first_attempt_id,
                binding_id=first_binding.id,
            )["id"]
            == first_binding.id
        )
        with pytest.raises(DomainError) as isolated:
            conversation_service.get_node_conversation(
                db,
                flow_run_id=flow_run_id,
                attempt_id=first_attempt_id,
                binding_id=second_binding.id,
            )
        assert isolated.value.code == "RESOURCE_NOT_FOUND"


def test_resume_node_conversation_reconciles_a_confirmed_native_pause(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lost local interrupt projection must not strand a paused Conversation."""

    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "EXECUTING"
        attempt.runtime_phase = "RUNNING"
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="native-paused-conversation",
            lifecycle="ACTIVE",
            create_idempotency_key=f"native-paused:{attempt_id}",
        )
        db.add(binding)
        db.flush()
        attempt.conversation_id = binding.openhands_conversation_id

        class NativePausedRuntime:
            def input_readiness(self, _handle: object) -> RuntimeInputReadiness:
                return RuntimeInputReadiness(ready=True, execution_status="paused")

            def run(self, _handle: object) -> RuntimeResult:
                return RuntimeResult(status="RUNNING", cursor="native-leaf")

        runtime = NativePausedRuntime()
        monkeypatch.setattr(
            flow_node_conversations, "_binding_for_attempt", lambda *_args, **_kwargs: binding
        )
        monkeypatch.setattr(
            flow_node_conversations, "_node_handle", lambda *_args, **_kwargs: object()
        )
        monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: runtime)

        result = flow_node_conversations.resume_node_conversation(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
        )

        db.expire_all()
        resumed = db.get(NodeAttempt, attempt_id)
        run = db.get(FlowRun, flow_run_id)
        assert resumed is not None
        assert run is not None
        assert result == {"accepted": True, "cursor": "native-leaf"}
        assert (resumed.state, resumed.runtime_phase, resumed.state_version) == (
            "EXECUTING",
            "RUNNING",
            3,
        )
        assert run.state == "ACTIVE"
        assert [
            event.event_type
            for event in db.scalars(
                select(RunEvent).where(RunEvent.attempt_id == attempt_id).order_by(RunEvent.cursor)
            )
        ] == ["ATTEMPT_PAUSED", "ATTEMPT_RESUMED"]
        wakeup = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.idempotency_key == f"wait-runtime-wakeup:{attempt_id}:v3:1"
            )
        )
        assert wakeup is not None
        assert wakeup.task_type == "WAIT_RUNTIME_WAKEUP"


def test_cancelled_node_attempt_fences_every_session_write(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancellation is read-only immediately, before native interrupt settles."""

    with db_session_factory() as db:
        flow_run_id, _runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "CANCELLED"
        attempt.runtime_phase = "CANCELLING"

        with pytest.raises(DomainError) as paused:
            flow_node_conversations.resume_node_conversation(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=str(uuid4()),
            )
        assert paused.value.code == "NODE_ATTEMPT_CANCELLED"

        with pytest.raises(DomainError) as sent:
            flow_node_conversations.send_node_message(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=str(uuid4()),
                content="不应发送",
            )
        assert sent.value.code == "NODE_ATTEMPT_CANCELLED"

        monkeypatch.setattr(
            flow_node_conversations.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: SimpleNamespace(
                session=SimpleNamespace(working_directory="/runtime/workspace/project")
            ),
        )
        monkeypatch.setattr(
            flow_node_conversations.sandboxes,
            "active_node_runtime_connection",
            lambda *_args, **_kwargs: SimpleNamespace(
                resource_name="node-runtime", managed_runtime_id="runtime-id"
            ),
        )
        assert flow_node_conversations.node_draft_terminal_resource_details(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        ) == ("node-runtime", "runtime-id", "/runtime/workspace/project")

        status = flow_node_conversations.node_runtime_status(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert status["state"] == "ACTIVE"
        assert status["write_available"] is False
        assert status["terminal_available"] is True
        assert "正在停止" in str(status["message"])


def test_accepted_flow_node_keeps_source_read_only_but_allows_detached_conversations(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        run = db.get(FlowRun, flow_run_id)
        assert run is not None
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "ACCEPTED"

        # Continuous execution commonly leaves an accepted predecessor behind
        # while the record advances. That old source stays read-only, but the
        # shared node-session UI must still be allowed to create or fork a
        # detached writable conversation in the same workspace.
        monkeypatch.setattr(
            flow_node_conversations.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: None,
        )
        active_status = flow_node_conversations.node_runtime_status(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert active_status["write_available"] is False
        assert active_status["fork_available"] is True
        assert "节点已完成" in str(active_status["message"])
        assert (
            flow_node_host.assert_flow_node_session_forkable(
                db, flow_run_id=flow_run_id, attempt_id=attempt_id
            ).id
            == attempt_id
        )

        run.state = "COMPLETED"
        with pytest.raises(DomainError) as blocked:
            flow_node_host.assert_flow_node_session_writable(
                db, flow_run_id=flow_run_id, attempt_id=attempt_id
            )
        assert blocked.value.code == "FLOW_RUN_TERMINAL"
        assert (
            flow_node_host.assert_flow_node_session_forkable(
                db, flow_run_id=flow_run_id, attempt_id=attempt_id
            ).id
            == attempt_id
        )

        status = flow_node_conversations.node_runtime_status(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert status["write_available"] is False
        assert status["fork_available"] is True
        assert status["terminal_available"] is True
        assert "流程已结束" in str(status["message"])

        source = AgentConversationBinding(
            runtime_session_id=runtime_session_id,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            openhands_conversation_id=str(uuid4()),
            display_title="源会话",
            create_idempotency_key="completed-node-source",
            lifecycle="ACTIVE",
        )
        db.add(source)
        db.flush()
        assert flow_node_conversations._node_session_dict(db, source)["write_available"] is False
        with pytest.raises(DomainError) as source_write:
            flow_node_conversations._assert_node_session_writable(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=source.id,
            )
        assert source_write.value.code == "NODE_ATTEMPT_COMPLETED"

        # The source URL remains a convenient place to reach the native Fork,
        # but the new locator must not inherit node ownership or its terminal
        # write fence.
        detached = AgentConversationBinding(
            runtime_session_id=runtime_session_id,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=None,
            node_attempt_id=None,
            openhands_conversation_id=str(uuid4()),
            display_title="Fork · 源会话",
            create_idempotency_key="completed-node-native-fork",
            lifecycle="ACTIVE",
        )
        db.add(detached)
        db.flush()
        assert (
            flow_node_conversations._assert_node_session_writable(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=detached.id,
            ).id
            == attempt_id
        )
        assert flow_node_conversations._node_session_dict(db, detached)["write_available"] is True
        # The sidebar consumes the bounded page projection, so it needs the
        # same per-conversation permission as the selected-session detail.
        assert (
            flow_node_conversations._node_session_page_dicts(db, [detached], set())[0][
                "write_available"
            ]
            is True
        )
        # Forks retain the source Attempt only as their display scope. Reading
        # their OpenHands history must therefore not require them to regain
        # node ownership.
        assert (
            flow_node_conversations._event_batch_dict(db, detached, RuntimeEventBatch())["events"]
            == []
        )

        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "CANCELLED"
        with pytest.raises(DomainError) as detached_cancelled:
            flow_node_conversations._assert_node_session_writable(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                binding_id=detached.id,
            )
        assert detached_cancelled.value.code == "FLOW_RUN_TERMINAL"
        with pytest.raises(DomainError) as cancelled:
            flow_node_host.assert_flow_node_session_forkable(
                db, flow_run_id=flow_run_id, attempt_id=attempt_id
            )
        assert cancelled.value.code == "FLOW_RUN_TERMINAL"


def test_terminal_node_attempt_keeps_workspace_entry_operations(
    settings, db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    from flowweave.modules.sandboxes.application.runtime_allocation import (
        allocate_flow_run_runtime,
        allocate_node_attempt_runtime,
        node_attempt_workspace_project_path,
    )

    with settings_context(settings), db_session_factory() as db:
        flow_run_id, _runtime_session_id, attempt_id = _node_session_context(db)
        run = db.get(FlowRun, flow_run_id)
        assert run is not None
        allocate_flow_run_runtime(db, flow_run_id)
        allocate_node_attempt_runtime(db, flow_run_id=flow_run_id, node_attempt_id=attempt_id)
        project_root = node_attempt_workspace_project_path(
            db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
        )
        run.state = "COMPLETED"
        monkeypatch.setattr(
            flow_node_workspace,
            "resolve_flow_node_session_host",
            lambda _db, **_kwargs: SimpleNamespace(
                session=SimpleNamespace(working_directory="/runtime/workspace/project")
            ),
        )

        flow_node_workspace.create_entry(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=None,
            work_directory_id=None,
            parent_path="/runtime/workspace/project",
            name="post-run-notes.txt",
            kind="FILE",
        )
        assert (project_root / "post-run-notes.txt").is_file()
        assert flow_node_workspace.delete_entries(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=None,
            work_directory_id=None,
            paths=("/runtime/workspace/project/post-run-notes.txt",),
        ) == ["/runtime/workspace/project/post-run-notes.txt"]
        assert not (project_root / "post-run-notes.txt").exists()


def test_resume_node_conversation_does_not_reconcile_non_paused_native_state(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "EXECUTING"
        attempt.runtime_phase = "RUNNING"
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="native-running-conversation",
            lifecycle="ACTIVE",
            create_idempotency_key=f"native-running:{attempt_id}",
        )
        db.add(binding)
        db.flush()

        monkeypatch.setattr(
            flow_node_conversations, "_binding_for_attempt", lambda *_args, **_kwargs: binding
        )
        monkeypatch.setattr(
            flow_node_conversations, "_node_handle", lambda *_args, **_kwargs: object()
        )
        monkeypatch.setattr(
            flow_node_conversations,
            "get_runtime",
            lambda: SimpleNamespace(
                input_readiness=lambda _handle: RuntimeInputReadiness(
                    ready=False, execution_status="running"
                )
            ),
        )

        with pytest.raises(DomainError) as caught:
            flow_node_conversations.resume_node_conversation(
                db, flow_run_id=flow_run_id, attempt_id=attempt_id, binding_id=binding.id
            )
        assert caught.value.code == "VERSION_CONFLICT"
        db.expire_all()
        unchanged = db.get(NodeAttempt, attempt_id)
        assert unchanged is not None
        assert (unchanged.state, unchanged.runtime_phase, unchanged.state_version) == (
            "EXECUTING",
            "RUNNING",
            1,
        )


def test_resume_node_conversation_recovers_an_end_blocked_attempt_when_openhands_is_paused(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A prior pause observation must not permanently own the native Conversation."""

    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "END_BLOCKED"
        attempt.runtime_phase = "COMPLETED"
        attempt.error_code = "END_GATE_DELIVERY_FAILED"
        attempt.error_detail = (
            "Tool call interrupted before completion. The conversation was paused."
        )
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            model_provider_id="market-provider",
            model_name="market-model",
            openhands_conversation_id="failed-paused-conversation",
            lifecycle="ACTIVE",
            create_idempotency_key=f"failed-paused:{attempt_id}",
        )
        db.add(binding)
        db.flush()
        attempt.conversation_id = binding.openhands_conversation_id

        switched: list[object] = []

        class NativePausedRuntime:
            def switch_model(self, _handle: object, provider: object) -> None:
                switched.append(provider)

            def input_readiness(self, _handle: object) -> RuntimeInputReadiness:
                return RuntimeInputReadiness(ready=True, execution_status="paused")

            def run(self, _handle: object) -> RuntimeResult:
                return RuntimeResult(status="RUNNING", cursor="resumed-leaf")

        monkeypatch.setattr(
            flow_node_conversations, "_binding_for_attempt", lambda *_args, **_kwargs: binding
        )
        monkeypatch.setattr(
            flow_node_conversations, "_node_handle", lambda *_args, **_kwargs: object()
        )
        monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: NativePausedRuntime())
        monkeypatch.setattr(flow_node_conversations, "config_from_binding", lambda *_args: object())
        monkeypatch.setattr(flow_node_conversations, "provider_for_config", lambda *_args: "market")

        result = flow_node_conversations.resume_node_conversation(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
        )

        db.expire_all()
        resumed = db.get(NodeAttempt, attempt_id)
        run = db.get(FlowRun, flow_run_id)
        assert resumed is not None
        assert run is not None
        assert result == {"accepted": True, "cursor": "resumed-leaf"}
        assert (resumed.state, resumed.runtime_phase, resumed.error_code, resumed.error_detail) == (
            "EXECUTING",
            "RUNNING",
            None,
            None,
        )
        assert run.state == "ACTIVE"
        assert switched == ["market"]
        event = db.scalar(
            select(RunEvent)
            .where(RunEvent.attempt_id == attempt_id, RunEvent.event_type == "ATTEMPT_RESUMED")
            .order_by(RunEvent.cursor.desc())
        )
        assert event is not None
        assert event.payload_json["reason"] == "NATIVE_PAUSE_AFTER_BLOCKED_PROJECTION"
        assert (
            db.scalar(
                select(BackgroundTask).where(
                    BackgroundTask.idempotency_key
                    == f"wait-runtime-wakeup:{attempt_id}:v{resumed.state_version}:1"
                )
            )
            is not None
        )


def test_node_message_keeps_an_end_blocked_attempt_observing_native_events(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "END_BLOCKED"
        attempt.runtime_phase = "COMPLETED"
        attempt.error_code = "END_GATE_DELIVERY_FAILED"
        attempt.error_detail = "A restart occurred while this tool was in progress."
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="restart-recovery-conversation",
            lifecycle="ACTIVE",
            create_idempotency_key=f"restart-recovery:{attempt_id}",
        )
        db.add(binding)
        db.flush()
        attempt.conversation_id = binding.openhands_conversation_id

        class RestartRecoveredRuntime:
            def input_readiness(self, _handle: object) -> RuntimeInputReadiness:
                return RuntimeInputReadiness(ready=False, execution_status="running")

            def switch_model(self, _handle: object, _provider: object) -> None:
                raise AssertionError("a running native turn must not be rebound")

            def send_message(
                self, _handle: object, _content: str, _images: tuple[str, ...]
            ) -> RuntimeResult:
                return RuntimeResult(status="RUNNING", cursor="new-user-turn")

        locks: list[bool] = []

        def observed_binding(*_args, **kwargs):
            locks.append(bool(kwargs.get("lock", False)))
            return binding

        monkeypatch.setattr(flow_node_conversations, "_binding_for_attempt", observed_binding)
        monkeypatch.setattr(
            flow_node_conversations, "_node_handle", lambda *_args, **_kwargs: object()
        )
        monkeypatch.setattr(
            flow_node_conversations, "get_runtime", lambda: RestartRecoveredRuntime()
        )
        monkeypatch.setattr(flow_node_conversations, "config_from_binding", lambda *_args: object())
        monkeypatch.setattr(flow_node_conversations, "provider_for_config", lambda *_args: None)

        result = flow_node_conversations.send_node_message(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
            content="请从中断处继续，并在完成后提交正式输出。",
        )

        db.expire_all()
        blocked = db.get(NodeAttempt, attempt_id)
        run = db.get(FlowRun, flow_run_id)
        assert blocked is not None
        assert run is not None
        assert result == {
            "accepted": True,
            "cursor": "new-user-turn",
            "compacted": False,
            "queued_during_turn": True,
        }
        assert not any(locks)
        assert (blocked.state, blocked.runtime_phase, blocked.error_code, blocked.error_detail) == (
            "END_BLOCKED",
            "COMPLETED",
            "END_GATE_DELIVERY_FAILED",
            "A restart occurred while this tool was in progress.",
        )
        assert run.state == "WAITING_HUMAN"
        assert (
            db.scalar(
                select(BackgroundTask).where(
                    BackgroundTask.idempotency_key
                    == f"wait-runtime-wakeup:{attempt_id}:v{blocked.state_version}:1"
                )
            )
            is not None
        )


def test_node_manual_condensation_enqueues_without_runtime_io(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    binding = SimpleNamespace(id="binding")
    task = SimpleNamespace(id="condensation-task")
    calls: list[str] = []

    class ManualCondensationRuntime:
        def can_accept_input(self, _actual_handle: RuntimeHandle) -> bool:
            raise AssertionError("the request handler must not call the runtime")

        def condense(self, _actual_handle: RuntimeHandle) -> RuntimeResult:
            calls.append("condense")
            raise AssertionError("the request handler must not wait for native condensation")

    monkeypatch.setattr(
        flow_node_conversations,
        "_assert_node_session_writable",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        flow_node_conversations,
        "_binding_for_attempt",
        lambda *_args, **_kwargs: binding,
    )
    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: ManualCondensationRuntime())
    monkeypatch.setattr(
        flow_node_conversations,
        "enqueue_manual_condensation",
        lambda _db, *, binding_id, idempotency_key: task
        if (binding_id, idempotency_key) == ("binding", "condense-key")
        else None,
    )

    result = flow_node_conversations.condense_node_conversation(
        object(),
        flow_run_id="flow-run",
        attempt_id="attempt",
        binding_id="binding",
        idempotency_key="condense-key",
    )

    assert result == {"accepted": True, "task_id": "condensation-task"}
    assert calls == []


def test_running_node_message_dispatch_has_no_database_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = flow_node_conversations.PreparedRunningNodeMessage(
        flow_run_id="flow-run",
        attempt_id="attempt",
        binding_id="binding",
        openhands_conversation_id="native-conversation",
        handle=RuntimeHandle(job_id="job", conversation_id="native-conversation"),
        provider=None,
        provider_error=None,
        content="请继续处理",
        attachments=(),
        references=(),
        workspace_references=(),
        annotations=(),
    )
    sent: list[str] = []

    class RunningRuntime:
        def input_readiness(self, _handle: RuntimeHandle) -> RuntimeInputReadiness:
            return RuntimeInputReadiness(ready=False, execution_status="running")

        def send_message(
            self, _handle: RuntimeHandle, content: str, _images: tuple[str, ...]
        ) -> RuntimeResult:
            sent.append(content)
            return RuntimeResult(status="RUNNING", cursor="native-user-event")

    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: RunningRuntime())

    result, queued_during_turn, compacted = flow_node_conversations.dispatch_running_node_message(
        prepared
    )

    assert result == RuntimeResult(status="RUNNING", cursor="native-user-event")
    assert queued_during_turn is True
    assert compacted is False
    assert sent == ["请继续处理"]


def test_idle_node_message_dispatch_rebinds_then_sends_without_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = RuntimeProvider(
        provider_id="provider",
        base_url="https://models.example.test/v1",
        model="test-model",
        api_key="test-key",
    )
    prepared = flow_node_conversations.PreparedRunningNodeMessage(
        flow_run_id="flow-run",
        attempt_id="attempt",
        binding_id="binding",
        openhands_conversation_id="native-conversation",
        handle=RuntimeHandle(job_id="job", conversation_id="native-conversation"),
        provider=provider,
        provider_error=None,
        content="请开始新的原生轮次",
        attachments=(),
        references=(),
        workspace_references=(),
        annotations=(),
    )
    calls: list[str] = []

    class IdleRuntime:
        def input_readiness(self, _handle: RuntimeHandle) -> RuntimeInputReadiness:
            return RuntimeInputReadiness(ready=True, execution_status="idle")

        def can_accept_input(self, _handle: RuntimeHandle) -> bool:
            return True

        def switch_model(self, _handle: RuntimeHandle, actual_provider: RuntimeProvider) -> None:
            assert actual_provider is provider
            calls.append("switch")

        def conversation_context(self, _handle: RuntimeHandle) -> dict[str, int]:
            return {"used_tokens": 409_599, "condenser_max_tokens": 409_600}

        def read_active_events(self, _handle: RuntimeHandle) -> RuntimeEventBatch:
            return RuntimeEventBatch(events=())

        def send_message(
            self, _handle: RuntimeHandle, content: str, _images: tuple[str, ...]
        ) -> RuntimeResult:
            assert content == "请开始新的原生轮次"
            calls.append("send")
            return RuntimeResult(status="RUNNING", cursor="native-user-event")

    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: IdleRuntime())

    result, queued_during_turn, compacted = flow_node_conversations.dispatch_running_node_message(
        prepared
    )

    assert result == RuntimeResult(status="RUNNING", cursor="native-user-event")
    assert queued_during_turn is False
    assert compacted is False
    assert calls == ["switch", "send"]


def test_idle_node_message_dispatch_condenses_at_the_frozen_native_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = RuntimeProvider(
        provider_id="provider",
        base_url="https://models.example.test/v1",
        model="test-model",
        api_key="test-key",
    )
    prepared = flow_node_conversations.PreparedRunningNodeMessage(
        flow_run_id="flow-run",
        attempt_id="attempt",
        binding_id="binding",
        openhands_conversation_id="native-conversation",
        handle=RuntimeHandle(job_id="job", conversation_id="native-conversation"),
        provider=provider,
        provider_error=None,
        content="压缩完成后继续当前任务",
        attachments=(),
        references=(),
        workspace_references=(),
        annotations=(),
    )
    calls: list[str] = []

    class ThresholdRuntime:
        events: tuple[RuntimeEvent, ...] = (
            RuntimeEvent(
                cursor="assistant-before-condense",
                event_type="MESSAGE",
                payload={"source": "agent", "parent_id": "__root__"},
            ),
        )

        def input_readiness(self, _handle: RuntimeHandle) -> RuntimeInputReadiness:
            return RuntimeInputReadiness(ready=True, execution_status="idle")

        def can_accept_input(self, _handle: RuntimeHandle) -> bool:
            return True

        def switch_model(self, _handle: RuntimeHandle, actual_provider: RuntimeProvider) -> None:
            assert actual_provider is provider
            calls.append("switch")

        def conversation_context(self, _handle: RuntimeHandle) -> dict[str, int]:
            return {"used_tokens": 409_600, "condenser_max_tokens": 409_600}

        def read_active_events(self, _handle: RuntimeHandle) -> RuntimeEventBatch:
            return RuntimeEventBatch(
                events=self.events,
                cursor=self.events[-1].cursor,
            )

        def condense(self, _handle: RuntimeHandle) -> RuntimeResult:
            calls.append("condense")
            self.events += (
                RuntimeEvent(
                    cursor="condensation-request",
                    event_type="CONDENSATION_REQUESTED",
                    payload={"parent_id": "assistant-before-condense"},
                ),
                RuntimeEvent(
                    cursor="condensation-completed",
                    event_type="CONDENSATION_COMPLETED",
                    payload={"parent_id": "condensation-request"},
                ),
            )
            return RuntimeResult(status="IDLE", cursor="condensation-completed")

        def send_message(
            self, _handle: RuntimeHandle, content: str, _images: tuple[str, ...]
        ) -> RuntimeResult:
            assert content == "压缩完成后继续当前任务"
            calls.append("send")
            return RuntimeResult(status="RUNNING", cursor="native-user-event")

    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: ThresholdRuntime())

    result, queued_during_turn, compacted = flow_node_conversations.dispatch_running_node_message(
        prepared
    )

    assert result == RuntimeResult(status="RUNNING", cursor="native-user-event")
    assert queued_during_turn is False
    assert compacted is True
    assert calls == ["switch", "condense", "send"]


def test_idle_node_message_dispatch_does_not_send_before_condensation_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = RuntimeProvider(
        provider_id="provider",
        base_url="https://models.example.test/v1",
        model="test-model",
        api_key="test-key",
    )
    prepared = flow_node_conversations.PreparedRunningNodeMessage(
        flow_run_id="flow-run",
        attempt_id="attempt",
        binding_id="binding",
        openhands_conversation_id="native-conversation",
        handle=RuntimeHandle(job_id="job", conversation_id="native-conversation"),
        provider=provider,
        provider_error=None,
        content="不能抢先发送",
        attachments=(),
        references=(),
        workspace_references=(),
        annotations=(),
    )

    class PendingRuntime:
        sent = False

        def input_readiness(self, _handle: RuntimeHandle) -> RuntimeInputReadiness:
            return RuntimeInputReadiness(ready=True, execution_status="idle")

        def switch_model(self, _handle: RuntimeHandle, _provider: RuntimeProvider) -> None:
            return None

        def conversation_context(self, _handle: RuntimeHandle) -> dict[str, int]:
            return {"used_tokens": 409_600, "condenser_max_tokens": 409_600}

        def read_active_events(self, _handle: RuntimeHandle) -> RuntimeEventBatch:
            return RuntimeEventBatch(
                events=(
                    RuntimeEvent(
                        cursor="assistant-before-condense",
                        event_type="MESSAGE",
                        payload={"source": "agent", "parent_id": "__root__"},
                    ),
                ),
                cursor="assistant-before-condense",
            )

        def condense(self, _handle: RuntimeHandle) -> RuntimeResult:
            return RuntimeResult(status="RUNNING", cursor="assistant-before-condense")

        def send_message(
            self, _handle: RuntimeHandle, _content: str, _images: tuple[str, ...]
        ) -> RuntimeResult:
            self.sent = True
            return RuntimeResult(status="RUNNING", cursor="unexpected")

    runtime = PendingRuntime()
    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: runtime)

    with pytest.raises(DomainError) as caught:
        flow_node_conversations.dispatch_running_node_message(prepared)

    assert caught.value.code == "AGENT_CONDENSATION_PENDING"
    assert runtime.sent is False


def test_node_message_model_validation_waits_for_an_idle_rebind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_error = DomainError("AGENT_MODEL_CONFIGURATION_REQUIRED", "会话缺少冻结模型", 409)
    prepared = flow_node_conversations.PreparedRunningNodeMessage(
        flow_run_id="flow-run",
        attempt_id="attempt",
        binding_id="binding",
        openhands_conversation_id="native-conversation",
        handle=RuntimeHandle(job_id="job", conversation_id="native-conversation"),
        provider=None,
        provider_error=model_error,
        content="继续当前原生轮次",
        attachments=(),
        references=(),
        workspace_references=(),
        annotations=(),
    )

    class Runtime:
        def __init__(self, readiness: RuntimeInputReadiness) -> None:
            self.readiness = readiness
            self.sent = False

        def input_readiness(self, _handle: RuntimeHandle) -> RuntimeInputReadiness:
            return self.readiness

        def send_message(
            self, _handle: RuntimeHandle, _content: str, _images: tuple[str, ...]
        ) -> RuntimeResult:
            self.sent = True
            return RuntimeResult(status="RUNNING", cursor="native-user-event")

    running = Runtime(RuntimeInputReadiness(ready=False, execution_status="running"))
    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: running)
    result, queued_during_turn, compacted = flow_node_conversations.dispatch_running_node_message(
        prepared
    )
    assert result.cursor == "native-user-event"
    assert queued_during_turn is True
    assert compacted is False
    assert running.sent is True

    idle = Runtime(RuntimeInputReadiness(ready=True, execution_status="idle"))
    monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: idle)
    with pytest.raises(DomainError) as caught:
        flow_node_conversations.dispatch_running_node_message(prepared)
    assert caught.value is model_error
    assert idle.sent is False


def test_legacy_flow_run_question_queues_during_native_async_turn(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The legacy FlowRun question endpoint must not reject a running turn."""

    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="async-running-conversation",
            lifecycle="ACTIVE",
            create_idempotency_key=f"async-running:{attempt_id}",
        )
        db.add(binding)
        db.flush()

        sent: list[tuple[str, tuple[str, ...]]] = []

        class RunningRuntime:
            def input_readiness(self, _handle: object) -> RuntimeInputReadiness:
                return RuntimeInputReadiness(ready=False, execution_status="running")

            def switch_model(self, _handle: object, _provider: object) -> None:
                raise AssertionError("a running turn must not rebind its model")

            def send_message(
                self, _handle: object, content: str, images: tuple[str, ...]
            ) -> RuntimeResult:
                sent.append((content, images))
                return RuntimeResult(status="RUNNING", cursor="queued-user-event")

        monkeypatch.setattr(flow_node_conversations, "_binding", lambda *_args, **_kwargs: binding)
        monkeypatch.setattr(flow_node_conversations, "_handle", lambda *_args, **_kwargs: object())
        monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: RunningRuntime())
        monkeypatch.setattr(
            flow_node_conversations, "_observe_task_watchdogs_after_send", lambda *_args: None
        )

        payload = SimpleNamespace(
            client_question_id="queued-turn",
            content=[SimpleNamespace(type="text", text="继续处理当前任务")],
        )
        result = flow_node_conversations.send_question(
            db, binding.id, payload, "queued-turn-key", "user-1"
        )

        assert result["accepted"] is True
        assert result["cursor"] == "queued-user-event"
        assert result["queued_during_turn"] is True
        assert sent == [("继续处理当前任务", ())]


def test_node_session_list_orders_creation_time_first(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Node session navigation follows the Agent Workspace ordering contract."""

    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        baseline = datetime(2026, 1, 1, tzinfo=UTC)
        oldest_but_recently_active = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="recently-active-conversation",
            display_title="最近活动",
            lifecycle="ACTIVE",
            create_idempotency_key="recently-active",
            created_at=baseline,
            updated_at=baseline + timedelta(hours=3),
        )
        newest = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="newest-conversation",
            display_title="最新创建",
            lifecycle="ACTIVE",
            create_idempotency_key="newest",
            created_at=baseline + timedelta(hours=2),
            updated_at=baseline + timedelta(hours=2),
        )
        oldest = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="oldest-conversation",
            display_title="最早会话",
            lifecycle="ACTIVE",
            create_idempotency_key="oldest",
            created_at=baseline + timedelta(hours=1),
            updated_at=baseline + timedelta(hours=1),
        )
        db.add_all((oldest, newest, oldest_but_recently_active))
        db.flush()
        monkeypatch.setattr(
            conversation_service.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: SimpleNamespace(),
        )

        items = conversation_service.list_node_session_views(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )

        assert [item["id"] for item in items] == [
            newest.id,
            oldest.id,
            oldest_but_recently_active.id,
        ]

        first = conversation_service.list_node_session_page(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id, limit=2
        )
        second = conversation_service.list_node_session_page(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            cursor=first["next_cursor"],
            limit=2,
        )

        assert [item["id"] for item in first["items"]] == [
            newest.id,
            oldest.id,
        ]
        assert [item["id"] for item in second["items"]] == [oldest_but_recently_active.id]
        assert second["next_cursor"] is None


def test_node_session_page_never_reads_native_runtime_state(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="no-runtime-list-read",
            display_title="不读取 Runtime",
            lifecycle="ACTIVE",
            create_idempotency_key="no-runtime-list-read",
        )
        db.add(binding)
        db.flush()
        monkeypatch.setattr(
            conversation_service.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: SimpleNamespace(),
        )
        monkeypatch.setattr(
            conversation_service,
            "get_runtime",
            lambda: pytest.fail("node session list must not call the Runtime"),
        )

        page = conversation_service.list_node_session_page(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )

        assert [item["id"] for item in page["items"]] == [binding.id]
        assert page["items"][0]["execution_status"] == "unknown"


def test_node_session_activity_maps_native_unready_ids(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        bindings = [
            AgentConversationBinding(
                workspace_id=None,
                host_kind="FLOW_NODE",
                host_id=flow_run_id,
                conversation_scope_id=attempt_id,
                flow_run_id=flow_run_id,
                node_run_id=attempt.node_run_id,
                node_attempt_id=attempt_id,
                runtime_session_id=runtime_session_id,
                working_directory=attempt.workspace_ref,
                openhands_conversation_id=native_id,
                display_title=title,
                lifecycle="ACTIVE",
                create_idempotency_key=f"activity-{native_id}",
            )
            for native_id, title in (("native-idle", "空闲会话"), ("native-running", "运行会话"))
        ]
        db.add_all(bindings)
        db.flush()
        monkeypatch.setattr(
            flow_node_conversations.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: SimpleNamespace(),
        )
        monkeypatch.setattr(
            flow_node_conversations,
            "_node_handle",
            lambda *_args, **_kwargs: RuntimeHandle(job_id="job", conversation_id=""),
        )

        class ActivityRuntime:
            calls = 0

            def conversation_activity_snapshot(self, _handle):
                self.calls += 1
                return {
                    "native-running": RuntimeConversationActivity(
                        conversation_id="native-running",
                        execution_status="waiting_for_confirmation",
                        updated_at="2999-01-01T00:00:00+00:00",
                    ),
                    "unbound-native-conversation": RuntimeConversationActivity(
                        conversation_id="unbound-native-conversation",
                        execution_status="waiting_for_confirmation",
                        updated_at="2999-01-01T00:00:00+00:00",
                    ),
                }

            def read_active_events(self, _handle):
                raise AssertionError("activity polling must not read per-conversation events")

        runtime = ActivityRuntime()
        monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: runtime)

        activity = flow_node_conversations.node_session_activity(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )

    assert activity["running_binding_ids"] == [bindings[1].id]
    assert activity["possibly_stuck_binding_ids"] == []
    assert activity["failed_binding_ids"] == []
    assert [item["id"] for item in activity["conversations"]] == [bindings[1].id]
    assert bindings[0].id not in activity["running_binding_ids"]
    assert runtime.calls == 1


@pytest.mark.parametrize(
    "completion_failure",
    [
        None,
        ("RUNTIME_READ_PER_RUNTIME_SATURATED", 503),
        ("RUNTIME_BUSINESS_READ_TIMEOUT", 504),
        ("EXECUTOR_UNAVAILABLE", 503),
    ],
)
def test_node_session_activity_marks_unread_after_missing_terminal_snapshot(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch, completion_failure
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="node-final-reply-unread",
            display_title="节点后台完成会话",
            lifecycle="ACTIVE",
            create_idempotency_key="node-final-reply-unread",
        )
        db.add(binding)
        db.flush()
        monkeypatch.setattr(
            flow_node_conversations.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: SimpleNamespace(),
        )
        monkeypatch.setattr(
            flow_node_conversations,
            "_node_handle",
            lambda *_args, **_kwargs: RuntimeHandle(job_id="job", conversation_id=""),
        )
        monkeypatch.setattr(
            flow_node_conversations,
            "_handle",
            lambda *_args, **_kwargs: RuntimeHandle(job_id="job", conversation_id=""),
        )

        class ActivityRuntime:
            visible = True
            final_result: RuntimeResult | None = None
            failure: DomainError | None = None

            def conversation_activity_snapshot(self, _handle):
                if not self.visible:
                    return {}
                return {
                    binding.openhands_conversation_id: RuntimeConversationActivity(
                        conversation_id=binding.openhands_conversation_id,
                        execution_status="running",
                        updated_at="2999-01-01T00:00:00+00:00",
                    )
                }

            def read_active_events(self, _handle):
                if self.failure is not None:
                    raise self.failure
                return RuntimeEventBatch(result=self.final_result)

        runtime = ActivityRuntime()
        monkeypatch.setattr(flow_node_conversations, "get_runtime", lambda: runtime)

        flow_node_conversations.node_session_activity(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert binding.activity_was_running is True

        runtime.visible = False
        flow_node_conversations.node_session_activity(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert binding.terminal_reconciliation_pending is True
        assert binding.unread is False

        if completion_failure:
            code, status = completion_failure
            runtime.failure = DomainError(code, "temporary completion read failure", status)
            activity = flow_node_conversations.node_session_activity(
                db, flow_run_id=flow_run_id, attempt_id=attempt_id
            )
            assert activity["running_binding_ids"] == []
            assert binding.terminal_reconciliation_pending is True
            assert binding.unread is False
            assert binding.last_notified_completion_event_id is None
            db.commit()
            db.refresh(binding)
            assert binding.terminal_reconciliation_pending is True
            runtime.failure = None

        runtime.final_result = RuntimeResult(
            status="COMPLETED",
            final_message="节点正式最终回复",
            completion_event_id="node-assistant-final",
            completion_event_kind="ASSISTANT_MESSAGE",
        )
        flow_node_conversations.node_session_activity(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert binding.unread is True
        assert binding.unread_origin == "MANUAL"
        assert binding.terminal_reconciliation_pending is False
        assert binding.last_notified_completion_event_id == "node-assistant-final"


def test_node_session_unread_state_persists_in_conversation_projection(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="unread-node-conversation",
            display_title="节点未读会话",
            lifecycle="ACTIVE",
            create_idempotency_key="unread-node",
        )
        db.add(binding)
        db.flush()
        monkeypatch.setattr(
            conversation_service.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: SimpleNamespace(),
        )

        updated_at = binding.updated_at
        marked = conversation_service.set_node_session_unread(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
            unread=True,
            unread_origin="MANUAL",
        )
        page = conversation_service.list_node_session_page(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )

        assert marked["unread"] is True
        assert marked["unread_origin"] == "MANUAL"
        assert binding.updated_at == updated_at
        assert page["items"][0]["unread"] is True
        assert page["items"][0]["unread_origin"] == "MANUAL"

        system_marked = conversation_service.set_node_session_unread(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
            unread=True,
            unread_origin="SYSTEM",
        )
        assert system_marked["unread_origin"] == "SYSTEM"

        cleared = conversation_service.set_node_session_unread(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
            unread=False,
        )
        assert cleared["unread"] is False
        assert cleared["unread_origin"] is None

        acknowledged = conversation_service.set_node_session_unread(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
            unread=False,
            unread_origin="SYSTEM",
        )
        assert acknowledged["unread"] is False
        assert acknowledged["unread_origin"] == "SYSTEM"


def test_node_session_activity_persists_system_unread_and_honors_acknowledgement(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        flow_run_id, runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        binding = AgentConversationBinding(
            workspace_id=None,
            host_kind="FLOW_NODE",
            host_id=flow_run_id,
            conversation_scope_id=attempt_id,
            flow_run_id=flow_run_id,
            node_run_id=attempt.node_run_id,
            node_attempt_id=attempt_id,
            runtime_session_id=runtime_session_id,
            working_directory=attempt.workspace_ref,
            openhands_conversation_id="node-system-unread",
            display_title="节点异常未读会话",
            lifecycle="ACTIVE",
            create_idempotency_key="node-system-unread",
        )
        db.add(binding)
        db.flush()
        monkeypatch.setattr(
            conversation_service.agent_sessions,
            "resolve_flow_node_session_host",
            lambda *_args, **_kwargs: SimpleNamespace(),
        )
        monkeypatch.setattr(
            conversation_service,
            "_node_handle",
            lambda *_args, **_kwargs: RuntimeHandle(job_id="job", conversation_id=""),
        )

        class FailedRuntime:
            failed = True

            def conversation_activity_snapshot(self, _handle):
                return (
                    {
                        binding.openhands_conversation_id: RuntimeConversationActivity(
                            conversation_id=binding.openhands_conversation_id,
                            execution_status="error",
                            updated_at="2999-01-01T00:00:00+00:00",
                        )
                    }
                    if self.failed
                    else {}
                )

        runtime = FailedRuntime()
        monkeypatch.setattr(conversation_service, "get_runtime", lambda: runtime)

        activity = conversation_service.node_session_activity(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert activity["failed_binding_ids"] == [binding.id]
        assert binding.unread is True
        assert binding.unread_origin == "SYSTEM"

        conversation_service.set_node_session_unread(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            binding_id=binding.id,
            unread=False,
            unread_origin="SYSTEM",
        )
        conversation_service.node_session_activity(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert binding.unread is False
        assert binding.unread_origin == "SYSTEM"

        runtime.failed = False
        conversation_service.node_session_activity(
            db, flow_run_id=flow_run_id, attempt_id=attempt_id
        )
        assert binding.unread_origin is None


def test_node_workspace_projection_shares_project_across_node_attempts(
    settings, db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every node in one continuous run sees the same project files."""

    from flowweave.modules.sandboxes.application.runtime_allocation import (
        allocate_flow_run_runtime,
        allocate_node_attempt_runtime,
        node_attempt_workspace_project_path,
    )

    settings = settings.model_copy(
        update={
            "runtime_host_workspace_root": "/srv/flowweave/workspaces",
            "ide_ssh_host": "dev.flowweave.test",
            "ide_ssh_user": "flowweave",
        }
    )
    with settings_context(settings), db_session_factory() as db:
        flow_run_id, runtime_session_id, first_attempt_id = _node_session_context(db)
        first_attempt = db.get(NodeAttempt, first_attempt_id)
        assert first_attempt is not None
        second_node_run = NodeRun(
            flow_run_id=flow_run_id,
            flow_node_snapshot_key="node-2",
            sequence_no=2,
        )
        db.add(second_node_run)
        db.flush()
        second_attempt = NodeAttempt(
            node_run_id=second_node_run.id,
            attempt_no=1,
            snapshot_id=first_attempt.snapshot_id,
            state="WAITING_START_CONFIRMATION",
            workspace_ref="",
        )
        db.add(second_attempt)
        db.flush()
        allocate_flow_run_runtime(db, flow_run_id)
        allocate_node_attempt_runtime(db, flow_run_id=flow_run_id, node_attempt_id=first_attempt_id)
        allocate_node_attempt_runtime(
            db, flow_run_id=flow_run_id, node_attempt_id=second_attempt.id
        )
        first_root = node_attempt_workspace_project_path(
            db, flow_run_id=flow_run_id, node_attempt_id=first_attempt_id
        )
        second_root = node_attempt_workspace_project_path(
            db, flow_run_id=flow_run_id, node_attempt_id=second_attempt.id
        )
        assert first_root == second_root
        (first_root / "first.txt").write_text("first")
        (second_root / "second.txt").write_text("second")
        first_attempt.workspace_ref = str(first_root)
        second_attempt.workspace_ref = str(second_root)
        db.flush()
        monkeypatch.setattr(
            flow_node_workspace,
            "resolve_flow_node_session_host",
            lambda _db, **_kwargs: SimpleNamespace(
                attempt_id=_kwargs["attempt_id"],
                session=SimpleNamespace(
                    working_directory=(
                        "/runtime/workspace/project"
                        if _kwargs["attempt_id"] == first_attempt_id
                        else "/runtime/workspace/project"
                    )
                ),
            ),
        )

        details = flow_node_workspace.details(
            db, flow_run_id=flow_run_id, attempt_id=first_attempt_id
        )
        assert details["ide"]["gateway"] == {
            "supported": True,
            "status": "可通过 SSH 连接",
            "note": "在 JetBrains Gateway 中选择 SSH，并打开以下宿主机目录。",
            "transport": "SSH_REMOTE",
            "host": "dev.flowweave.test",
            "port": 22,
            "user": "flowweave",
            "path": str(
                Path("/srv/flowweave/workspaces") / first_root.relative_to(settings.workspace_root)
            ),
            "ssh_command": "ssh -p 22 flowweave@dev.flowweave.test",
        }
        paths = {item["path"] for item in details["files"]}
        first_runtime_path = "/runtime/workspace/project/first.txt"
        second_runtime_path = "/runtime/workspace/project/second.txt"
        assert first_runtime_path in paths
        assert second_runtime_path in paths
        content, _content_type, filename, _total_size, _next_offset = flow_node_workspace.read_file(
            db,
            flow_run_id=flow_run_id,
            attempt_id=first_attempt_id,
            binding_id=None,
            work_directory_id=None,
            path=first_runtime_path,
        )
        assert content == b"first"
        assert filename == "first.txt"
        second_content, _content_type, second_filename, _total_size, _next_offset = (
            flow_node_workspace.read_file(
                db,
                flow_run_id=flow_run_id,
                attempt_id=second_attempt.id,
                binding_id=None,
                work_directory_id=None,
                path=first_runtime_path,
            )
        )
        assert second_content == b"first"
        assert second_filename == "first.txt"
        directory = work_directories.create_flow_run_work_directory(
            db, flow_run_id, first_attempt_id, "节点一目录", (".",)
        )
        first_directories = work_directories.list_flow_run_work_directories(
            db, flow_run_id, first_attempt_id
        )
        second_directories = work_directories.list_flow_run_work_directories(
            db, flow_run_id, second_attempt.id
        )
        assert [item["id"] for item in first_directories["items"]] == [directory["id"]]
        assert second_directories["items"] == []
        with pytest.raises(DomainError) as caught:
            work_directories.get_flow_run_work_directory(
                db, flow_run_id, second_attempt.id, str(directory["id"])
            )
        assert caught.value.code == "AGENT_WORK_DIRECTORY_NOT_FOUND"
        with pytest.raises(DomainError) as caught:
            flow_node_workspace.details(
                db,
                flow_run_id=flow_run_id,
                attempt_id=second_attempt.id,
                work_directory_id=str(directory["id"]),
            )
        assert caught.value.code == "AGENT_WORK_DIRECTORY_NOT_FOUND"
        scoped = flow_node_workspace.details(
            db,
            flow_run_id=flow_run_id,
            attempt_id=first_attempt_id,
            work_directory_id=str(directory["id"]),
        )
        scoped_paths = {item["path"] for item in scoped["files"]}
        assert scoped["scope"] == {
            "kind": "WORK_DIRECTORY",
            "id": directory["id"],
            "display_name": "节点一目录",
        }
        assert first_runtime_path in scoped_paths
        assert second_runtime_path not in scoped_paths


def test_node_candidate_output_preview_resolves_only_a_declared_relative_file(
    settings, db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A candidate preview never trusts a path from the Conversation transcript."""

    from flowweave.modules.sandboxes.application.runtime_allocation import (
        allocate_flow_run_runtime,
        allocate_node_attempt_runtime,
        node_attempt_workspace_project_path,
    )

    with settings_context(settings), db_session_factory() as db:
        flow_run_id, _runtime_session_id, attempt_id = _node_session_context(db)
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        allocate_flow_run_runtime(db, flow_run_id)
        allocate_node_attempt_runtime(db, flow_run_id=flow_run_id, node_attempt_id=attempt_id)
        project_root = node_attempt_workspace_project_path(
            db, flow_run_id=flow_run_id, node_attempt_id=attempt_id
        )
        (project_root / "report.md").write_text("# Candidate report\n")
        attempt.workspace_ref = str(project_root)
        attempt.output_targets_json = {
            "report": {"artifact_type": "FILE"},
            "link": {"artifact_type": "URL"},
        }
        db.flush()
        monkeypatch.setattr(
            flow_node_workspace,
            "resolve_flow_node_session_host",
            lambda _db, **_kwargs: SimpleNamespace(
                working_directory=str(project_root),
                node={"asset": {"id": "asset-1"}},
            ),
        )

        content, content_type, filename = flow_node_workspace.read_candidate_output_file(
            db,
            flow_run_id=flow_run_id,
            attempt_id=attempt_id,
            field_key="report",
            path="report.md",
        )

        assert content == b"# Candidate report\n"
        assert content_type == "text/markdown"
        assert filename == "report.md"
        with pytest.raises(DomainError) as invalid_path:
            flow_node_workspace.read_candidate_output_file(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                field_key="report",
                path="../other.txt",
            )
        assert invalid_path.value.code == "RUNTIME_OUTPUT_INVALID"
        with pytest.raises(DomainError) as invalid_slot:
            flow_node_workspace.read_candidate_output_file(
                db,
                flow_run_id=flow_run_id,
                attempt_id=attempt_id,
                field_key="link",
                path="report.md",
            )
        assert invalid_slot.value.code == "RUNTIME_OUTPUT_INVALID"


def test_flow_run_creation_resolves_the_node_host_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = SimpleNamespace(attempt_id="attempt-1", flow_run_id="run-1")
    attempt = SimpleNamespace(id="attempt-1", state_version=7)
    observed: dict[str, object] = {}
    monkeypatch.setattr(
        conversation_service.agent_sessions,
        "resolve_flow_node_session_host",
        lambda _db, *, flow_run_id, attempt_id, require_start_permission: observed.update(
            {
                "flow_run_id": flow_run_id,
                "attempt_id": attempt_id,
                "require_start_permission": require_start_permission,
            }
        )
        or host,
    )
    monkeypatch.setattr(conversation_service, "_attempt", lambda _db, _attempt_id: attempt)
    monkeypatch.setattr(
        conversation_service,
        "create_conversation",
        lambda _db, attempt_id, payload, idempotency_key, *, host: observed.update(
            {
                "resolved_attempt_id": attempt_id,
                "state_version": payload.expected_attempt_state_version,
                "idempotency_key": idempotency_key,
                "host": host,
            }
        )
        or {"id": "binding-1"},
    )

    result = conversation_service.create_flow_run_conversation(
        SimpleNamespace(scalar=lambda _query: None),
        "run-1",
        FlowRunConversationCreateWrite(
            node_attempt_id="attempt-1",
            title="Node session",
        ),
        "create-1",
    )

    assert result == {"id": "binding-1"}
    assert observed == {
        "flow_run_id": "run-1",
        "attempt_id": "attempt-1",
        "require_start_permission": True,
        "resolved_attempt_id": "attempt-1",
        "state_version": 7,
        "idempotency_key": "create-1",
        "host": host,
    }

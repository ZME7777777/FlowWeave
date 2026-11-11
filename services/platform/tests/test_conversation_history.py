from dataclasses import replace
from types import SimpleNamespace

import pytest

from flowweave.modules.agent_sessions.application import (
    conversations,
    flow_node_conversations,
    history,
)
from flowweave.modules.agent_sessions.presentation import router as node_router
from flowweave.modules.agent_workspaces.presentation import router
from flowweave.runtime.base import RuntimeEvent, RuntimeEventBatch, RuntimeHandle
from flowweave.shared.errors import DomainError


@pytest.fixture(autouse=True)
def database():
    """Controlled native pages and authorization callbacks need no database."""


def event(identity, source, content, event_type="MESSAGE"):
    return RuntimeEvent(
        cursor=identity, event_type=event_type, payload={"source": source, "content": content}
    )


def test_history_returns_visible_messages_with_formal_pagination():
    prompt, _ = conversations.message_payload(
        "可见提问", (), ({"event_id": "ref", "content": "隐藏引用正文"},)
    )
    batch = RuntimeEventBatch(
        events=(
            event("user", "user", prompt),
            event("tool", "agent", "敏感工具结果", "TOOL_RESULT"),
            event("system", "system", "系统内容"),
            event("reply", "assistant", "正式回复"),
        ),
        cursor="native-head",
        history_cursor="native-older-page",
    )
    page = history.message_page(batch)
    assert [(item["event_id"], item["content"]) for item in page["messages"]] == [
        ("user", "可见提问"),
        ("reply", "正式回复"),
    ]
    assert page["next_cursor"] == "native-head"
    assert page["history_cursor"] == "native-older-page"
    assert "隐藏引用正文" not in str(page)
    assert "敏感工具结果" not in str(page)
    filtered = history.message_page(batch, query="回复", max_content_chars=2)
    assert filtered["query_scope"] == "current_page"
    assert filtered["messages"] == [
        {
            "event_id": "reply",
            "source": "assistant",
            "content": "正式",
            "content_chars": 4,
            "truncated": True,
        }
    ]
    empty = history.message_page(batch, query="没有匹配")
    assert empty["messages"] == []
    assert empty["history_cursor"] == "native-older-page"
    assert history.message_page(replace(batch, history_cursor=None))["history_cursor"] is None


def test_message_index_walks_anchored_pages_and_returns_only_visible_user_previews(monkeypatch):
    handle = RuntimeHandle(job_id="job", conversation_id="conversation")
    prompt, _ = conversations.message_payload(
        "带引用的提问", (), ({"event_id": "ref", "content": "隐藏引用正文"},)
    )
    overlap = event("overlap", "user", prompt)
    goal_followup = event("goal", "user", "目标循环自动消息")
    pages = {
        "anchor": RuntimeEventBatch(
            events=(
                overlap,
                event("tool", "agent", "工具输出", "TOOL_RESULT"),
                event("long", "user", "长" * 1000),
                event("reply", "agent", "回复"),
            ),
            history_cursor="older",
        ),
        "older": RuntimeEventBatch(
            events=(
                event("oldest", "human", "最早提问"),
                event("empty", "user", ""),
                event("protocol", "user", "[FLOWWEAVE_INTERNAL]\n内部指令"),
                replace(goal_followup, payload={**goal_followup.payload, "goal_followup": True}),
                overlap,
            ),
        ),
    }
    cursors = []

    def read(request):
        assert request.conversation_id == handle.conversation_id
        assert request.active_branch_leaf_event_id == "anchor"
        cursors.append(request.history_cursor)
        return pages[request.history_cursor]

    monkeypatch.setattr(history, "get_runtime", lambda: SimpleNamespace(read_active_events=read))
    assert history.user_message_index(handle, "anchor") == {
        "history_cursor": "anchor",
        "messages": [
            {"id": "oldest", "content": "最早提问"},
            {"id": "empty", "content": ""},
            {"id": "overlap", "content": "带引用的提问"},
            {"id": "long", "content": "长" * 512 + "…"},
        ],
    }
    assert cursors == ["anchor", "older"]


@pytest.mark.parametrize("limit", [0, -1, 12_001])
def test_history_rejects_invalid_content_limits(limit):
    with pytest.raises(DomainError, match="正文长度"):
        history.message_page(RuntimeEventBatch(events=()), max_content_chars=limit)


@pytest.mark.asyncio
@pytest.mark.parametrize("node", [False, True])
async def test_message_index_rechecks_the_route_binding_before_returning(monkeypatch, node):
    handle = RuntimeHandle(job_id="job", conversation_id="conversation")
    calls = []
    prepared = SimpleNamespace(handle=handle, locator=SimpleNamespace(handle=handle))

    def prepare(_session, *args, **kwargs):
        if node:
            assert kwargs == {
                "flow_run_id": "run",
                "attempt_id": "attempt",
                "binding_id": "binding",
            }
        else:
            assert args == ("workspace", "binding", None)
        calls.append("prepare")
        return prepared

    def read(actual_handle, anchor, *, reload=False):
        assert actual_handle is handle
        assert anchor == "older" and reload is not node
        calls.append("read")
        return {"history_cursor": anchor, "messages": [{"id": "message", "content": "预览"}]}

    def reject(_session, actual):
        assert actual is prepared
        calls.append("reauthorize")
        raise DomainError("AGENT_RUNTIME_REPLACEMENT_FENCED", "身份已变化", 409)

    async def run(_container, prepare_fn, read_fn, project_fn, *, history):
        assert history is True
        value = prepare_fn(None)
        return project_fn(None, value, read_fn(value))

    monkeypatch.setattr(history, "user_message_index", read)
    if node:
        monkeypatch.setattr(
            flow_node_conversations, "prepare_flow_run_conversation_events", prepare
        )
        monkeypatch.setattr(
            flow_node_conversations, "assert_prepared_flow_run_conversation_events_current", reject
        )
        monkeypatch.setattr(node_router, "run_formal_events", run)
        endpoint = node_router.node_session_message_index(
            "run", "attempt", "binding", None, "older"
        )
    else:
        monkeypatch.setattr(conversations, "prepare_conversation_events", prepare)
        monkeypatch.setattr(conversations, "assert_prepared_conversation_events_current", reject)
        monkeypatch.setattr(router, "run_formal_events", run)
        endpoint = router.agent_conversation_message_index("workspace", "binding", None, "older")
    with pytest.raises(DomainError) as caught:
        await endpoint
    assert caught.value.code == "AGENT_RUNTIME_REPLACEMENT_FENCED"
    assert calls == ["prepare", "read", "reauthorize"]


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["success", "prepare_denied", "project_denied"])
async def test_history_route_uses_phased_authorization_and_history_lane(monkeypatch, phase):
    calls = []
    prepared = object()
    batch = RuntimeEventBatch(events=(event("formal", "agent", "回复"),), cursor="head")

    def prepare(db, workspace, binding, cursor, history_cursor):
        calls.append("prepare")
        assert (workspace, binding, cursor, history_cursor) == (
            "workspace",
            "binding",
            None,
            "older",
        )
        if phase == "prepare_denied":
            raise DomainError("AGENT_CONVERSATION_NOT_FOUND", "会话不可访问", 404)
        return prepared

    def read(actual):
        calls.append("read")
        assert actual is prepared
        return batch

    def authorize(db, actual):
        calls.append("reauthorize")
        assert actual is prepared
        if phase == "project_denied":
            raise DomainError("AGENT_RUNTIME_REPLACEMENT_FENCED", "身份已变化", 409)

    async def run(container, prepare_fn, read_fn, project_fn, *, history):
        assert history is True
        value = prepare_fn(None)
        return project_fn(None, value, read_fn(value))

    monkeypatch.setattr(conversations, "prepare_conversation_events", prepare)
    monkeypatch.setattr(conversations, "read_prepared_conversation_events", read)
    monkeypatch.setattr(conversations, "assert_prepared_conversation_events_current", authorize)
    monkeypatch.setattr(router, "run_formal_events", run)
    kwargs = dict(history_cursor="older", query=None, max_content_chars=2_000)
    if phase == "success":
        page = await router.agent_conversation_history("workspace", "binding", None, **kwargs)
        assert page["messages"][0]["event_id"] == "formal"
        assert calls == ["prepare", "read", "reauthorize"]
    else:
        with pytest.raises(DomainError):
            await router.agent_conversation_history("workspace", "binding", None, **kwargs)
        assert calls == (
            ["prepare"] if phase == "prepare_denied" else ["prepare", "read", "reauthorize"]
        )


@pytest.mark.parametrize("change", ["host", "root"])
def test_history_projection_fences_host_and_workspace_drift(monkeypatch, change):
    workspace = SimpleNamespace(id="workspace")
    binding = SimpleNamespace(host_kind="FLOW_NODE" if change == "host" else "AGENT_WORKSPACE")
    prepared = SimpleNamespace(
        locator=SimpleNamespace(
            key=SimpleNamespace(host_kind="AGENT_WORKSPACE"),
            handle=SimpleNamespace(workspace_root="/authorized"),
        )
    )
    monkeypatch.setattr(
        conversations,
        "_assert_prepared_conversation_hydration_current",
        lambda *_args: (workspace, binding),
    )
    monkeypatch.setattr(
        conversations, "_handle", lambda *_args: SimpleNamespace(workspace_root="/other")
    )
    with pytest.raises(DomainError) as caught:
        conversations.assert_prepared_conversation_events_current(None, prepared)
    assert caught.value.code == "AGENT_RUNTIME_REPLACEMENT_FENCED"

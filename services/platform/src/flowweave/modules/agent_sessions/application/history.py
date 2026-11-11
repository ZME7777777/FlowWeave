"""Read-only message projections for authenticated history consumers."""

import json
import re
from dataclasses import replace
from typing import Any

from flowweave.modules.agent_sessions.application import conversations
from flowweave.runtime.base import RuntimeEvent, RuntimeEventBatch, RuntimeHandle
from flowweave.runtime.dependencies import get_runtime
from flowweave.runtime.read_budget import hydration_time_left
from flowweave.shared.errors import DomainError

_INDEX_PREVIEW_CHARS = 512
_INTERNAL_MESSAGE = re.compile(r"^\[FLOWWEAVE_[A-Z0-9_]+\](?:\r?\n|$)")
_APPENDED_PROTOCOL = re.compile(r"\n\s*\[FLOWWEAVE_[A-Z0-9_]+\](?:\r?\n|$)")
_MESSAGE_CONTEXT = re.compile(r"(?:^|\n)---FLOWWEAVE_MESSAGE_CONTEXT_V([2-6])---\n")
_LEGACY_CASE_PROMPT = re.compile(
    r"^你是场景“(.+?)”的协调 Agent。本协调轮次：([^。\s]+)。\n"
    r"以下是本轮启动时冻结的[^\n]*\n.+?\n工作目录：[^\n]+?。\n",
    re.DOTALL,
)


def _index_preview(event: RuntimeEvent) -> str | None:
    payload = event.payload
    if (
        event.event_type != "MESSAGE"
        or str(payload.get("source") or "").lower() not in {"user", "human"}
        or payload.get("goal_followup")
    ):
        return None
    raw = payload.get("content")
    raw = raw if isinstance(raw, str) else ""
    if _INTERNAL_MESSAGE.match(raw.lstrip()):
        return None
    display = payload.get("display_content")
    marker = _MESSAGE_CONTEXT.search(raw)
    if marker and (not isinstance(display, str) or _MESSAGE_CONTEXT.search(display)):
        try:
            context = json.loads(raw[marker.end() :])
        except ValueError:
            context = None
        version = marker[1]
        request = (
            context.get("current_user_request" if version in {"4", "5", "6"} else "current_message")
            if isinstance(context, dict)
            else None
        )
        display = request.get("content") if isinstance(request, dict) else None
        if not isinstance(display, str) and version == "3" and isinstance(context, dict):
            facts = context.get("facts")
            if isinstance(facts, list):
                nodes = dict.fromkeys(
                    fact["node_key"]
                    for fact in facts
                    if isinstance(fact, dict) and isinstance(fact.get("node_key"), str)
                )
                node_summary = f"节点 {'、'.join(nodes)} " if nodes else ""
                display = f"【平台事件】{node_summary}{len(facts)} 条"
        # Never return a raw transport envelope as a preview.
        display = display if isinstance(display, str) else ""
    if not isinstance(display, str):
        display = conversations.project_conversation_references(raw)[0]
        display = conversations.project_legacy_message_attachments(display)[0]
        if match := _LEGACY_CASE_PROMPT.match(display):
            display = f"你是场景“{match[1]}”的协调 Agent，本协调轮次：{match[2]}。"
        if protocol := _APPENDED_PROTOCOL.search(display):
            display = display[: protocol.start()]
        if display.startswith("FlowWeave message context (JSON):"):
            display = ""
    display = display.strip()
    return display if len(display) <= _INDEX_PREVIEW_CHARS else display[:_INDEX_PREVIEW_CHARS] + "…"


def user_message_index(
    handle: RuntimeHandle, anchor: str, *, reload: bool = False
) -> dict[str, Any]:
    """Index the immutable ancestry of the latest window's formal history cursor.

    Keep only previews between Runtime reads. The caller uses the history lane
    and authorizes the same binding both before and after Runtime I/O.
    """
    runtime = get_runtime()
    if reload:
        runtime.reload_conversation(handle)
    pages: list[list[dict[str, str]]] = []
    seen_cursors: set[str] = set()
    cursor: str | None = anchor
    while cursor:
        hydration_time_left()
        if cursor in seen_cursors:
            raise DomainError("RUNTIME_EVENT_IDENTITY_INVALID", "会话历史分页游标没有推进", 502)
        seen_cursors.add(cursor)
        batch = runtime.read_active_events(
            replace(handle, cursor=None, history_cursor=cursor, active_branch_leaf_event_id=anchor)
        )
        pages.append(
            [
                {"id": event.cursor, "content": preview}
                for event in batch.events
                if (preview := _index_preview(event)) is not None
            ]
        )
        cursor = batch.history_cursor
    messages = {message["id"]: message for page in reversed(pages) for message in page}
    return {"history_cursor": anchor, "messages": list(messages.values())}


def visible_message(event: RuntimeEvent) -> tuple[str, str] | None:
    source = event.payload.get("source")
    if (
        event.event_type != "MESSAGE"
        or not isinstance(source, str)
        or source not in {"user", "human", "agent", "assistant"}
    ):
        return None
    raw = event.payload.get("content")
    if not isinstance(raw, str):
        return None
    content = conversations.project_conversation_references(raw)[0].strip()
    return (source, content) if content else None


def message_content(
    event: RuntimeEvent, *, content_offset: int = 0, max_content_chars: int = 2_000
) -> dict[str, Any]:
    """Slice the visible text of one authorized, immutable native event by code point."""

    visible = visible_message(event)
    if visible is None:
        raise DomainError("AGENT_HISTORY_EVENT_UNAVAILABLE", "该事件没有可读取的消息正文", 404)
    if not 1 <= max_content_chars <= 12_000:
        raise DomainError("AGENT_HISTORY_LIMIT_INVALID", "正文长度必须在 1 到 12000 之间", 422)
    source, content = visible
    if not 0 <= content_offset <= len(content):
        raise DomainError("AGENT_HISTORY_RANGE_INVALID", "正文读取位置无效", 422)
    end = min(len(content), content_offset + max_content_chars)
    return {
        "event_id": event.cursor,
        "source": source,
        "content": content[content_offset:end],
        "content_chars": len(content),
        "content_offset": content_offset,
        "next_content_offset": end if end < len(content) else None,
        "truncated": end < len(content),
    }


def message_page(
    batch: RuntimeEventBatch, *, query: str | None = None, max_content_chars: int = 2_000
) -> dict[str, Any]:
    """Filter one native window; never walk history or invent pagination cursors."""

    if not 1 <= max_content_chars <= 12_000:
        raise DomainError("AGENT_HISTORY_LIMIT_INVALID", "正文长度必须在 1 到 12000 之间", 422)
    needle = (query or "").strip().casefold()
    messages: list[dict[str, str | int | bool]] = []
    for event in batch.events:
        visible = visible_message(event)
        if visible is None:
            continue
        source, content = visible
        if not content or needle and needle not in content.casefold():
            continue
        messages.append(
            {
                "event_id": event.cursor,
                "source": source,
                "content": content[:max_content_chars],
                "content_chars": len(content),
                "truncated": len(content) > max_content_chars,
            }
        )
    return {
        "messages": messages,
        "next_cursor": batch.cursor,
        "history_cursor": batch.history_cursor,
        "query_scope": "current_page",
        "max_content_chars": max_content_chars,
    }

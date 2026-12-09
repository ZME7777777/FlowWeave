"""Durable, authorized search over native OpenHands Agent conversations."""

from __future__ import annotations

import base64
import binascii
import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_sessions.application.child_relations import (
    ordinary_conversation_clause,
)
from flowweave.modules.agent_sessions.infrastructure.models import (
    AgentChildConversation,
    AgentConversationBinding,
    AgentConversationSearch,
    AgentConversationSearchHit,
)
from flowweave.modules.agent_workspaces.infrastructure.models import (
    AgentWorkDirectory,
    AgentWorkDirectoryVersion,
    AgentWorkspace,
)
from flowweave.modules.tasks.public import enqueue
from flowweave.runtime.dependencies import get_runtime
from flowweave.shared.errors import DomainError, not_found

_logger = logging.getLogger(__name__)


def _search(
    db: Session, workspace_id: str, search_id: str, *, lock: bool = False
) -> AgentConversationSearch:
    statement = select(AgentConversationSearch).where(
        AgentConversationSearch.id == search_id,
        AgentConversationSearch.workspace_id == workspace_id,
    )
    if lock:
        statement = statement.with_for_update()
    search = db.scalar(statement)
    if search is None:
        raise not_found("agent_conversation_search", search_id)
    return search


def _selected_work_directory_ids(
    db: Session,
    workspace_id: str,
    work_directory_ids: list[str] | None,
    *,
    include_root: bool,
) -> list[str] | None:
    """Validate a durable search scope against the caller's workspace."""

    if work_directory_ids is None:
        return None
    selected = list(dict.fromkeys(work_directory_ids))
    if not selected and not include_root:
        raise DomainError("AGENT_CONVERSATION_SEARCH_SCOPE_INVALID", "请至少选择一个工作区", 422)
    known_ids = set(
        db.scalars(
            select(AgentWorkDirectory.id).where(
                AgentWorkDirectory.workspace_id == workspace_id,
                AgentWorkDirectory.id.in_(selected),
            )
        )
    )
    if set(selected) != known_ids:
        raise DomainError(
            "AGENT_CONVERSATION_SEARCH_SCOPE_INVALID", "所选工作区不存在或已不可用", 422
        )
    return selected


def start(
    db: Session,
    workspace_id: str,
    query: str,
    *,
    work_directory_ids: list[str] | None = None,
    include_root: bool = True,
) -> dict[str, Any]:
    # Serialize starts for one Agent Workspace. A native full-text scan is
    # deliberately low priority, so launching several scans against the same
    # Runtime must never multiply pressure on a simultaneous hydration.
    workspace = db.scalar(
        select(AgentWorkspace).where(AgentWorkspace.id == workspace_id).with_for_update()
    )
    if workspace is None:
        raise not_found("agent_workspace", workspace_id)
    normalized = query.strip()
    if not normalized:
        raise DomainError("AGENT_CONVERSATION_SEARCH_QUERY_INVALID", "请输入要搜索的内容", 422)
    existing = db.scalar(
        select(AgentConversationSearch.id).where(
            AgentConversationSearch.workspace_id == workspace_id,
            AgentConversationSearch.state.in_(("PENDING", "RUNNING")),
        )
    )
    if existing is not None:
        raise DomainError(
            "AGENT_CONVERSATION_SEARCH_IN_PROGRESS",
            "当前工作区已有搜索任务正在运行，请等待它完成后再搜索",
            409,
        )
    selected_ids = _selected_work_directory_ids(
        db, workspace_id, work_directory_ids, include_root=include_root
    )
    search = AgentConversationSearch(
        workspace_id=workspace_id,
        query=normalized,
        work_directory_ids=selected_ids,
        include_root=True if selected_ids is None else include_root,
    )
    db.add(search)
    db.flush()
    enqueue(
        db,
        task_type="SEARCH_AGENT_CONVERSATIONS",
        aggregate_type="AGENT_CONVERSATION_SEARCH",
        aggregate_id=search.id,
        idempotency_key=f"search-agent-conversations:{search.id}",
    )
    return _status(db, search, include_hits=False)


def _hit_cursor(hit: AgentConversationSearchHit) -> str:
    payload = json.dumps(
        [
            "v2",
            hit.occurred_at.isoformat() if hit.occurred_at else None,
            hit.created_at.isoformat(),
            hit.id,
        ],
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_hit_cursor(cursor: str) -> tuple[datetime | None, datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        version, occurred_at, created_at, hit_id = json.loads(
            base64.urlsafe_b64decode(padded.encode("ascii"))
        )
        if (
            version != "v2"
            or occurred_at is not None
            and not isinstance(occurred_at, str)
            or not isinstance(created_at, str)
            or not isinstance(hit_id, str)
        ):
            raise ValueError("invalid cursor values")
        parsed_created_at = datetime.fromisoformat(created_at)
        parsed_occurred_at = datetime.fromisoformat(occurred_at) if occurred_at else None
        if parsed_created_at.tzinfo is None or (
            parsed_occurred_at is not None and parsed_occurred_at.tzinfo is None
        ):
            raise ValueError("missing timezone")
        return parsed_occurred_at, parsed_created_at, hit_id
    except (TypeError, ValueError, binascii.Error, json.JSONDecodeError) as exc:
        raise DomainError(
            "AGENT_CONVERSATION_SEARCH_CURSOR_INVALID", "搜索结果游标无效", 422
        ) from exc


def _status(
    db: Session,
    search: AgentConversationSearch,
    *,
    include_hits: bool,
    cursor: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": search.id,
        "query": search.query,
        "work_directory_ids": search.work_directory_ids,
        "include_root": search.include_root,
        "state": search.state,
        "is_partial": search.is_partial,
        "partial_summary": search.partial_summary,
        "failure_summary": search.failure_summary,
        "created_at": search.created_at.isoformat(),
        "completed_at": search.completed_at.isoformat() if search.completed_at else None,
    }
    if include_hits:
        hits, next_cursor = _hits(db, search, cursor=cursor, limit=limit)
        value["hits"] = hits
        value["next_cursor"] = next_cursor
    return value


def status(
    db: Session,
    workspace_id: str,
    search_id: str,
    *,
    cursor: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    search = _search(db, workspace_id, search_id)
    # While the Worker scan runs, status polling must stay purely database-bound.
    # Native hit verification begins only after the durable search reaches a
    # terminal state and only for the caller's bounded results page.
    return _status(
        db,
        search,
        include_hits=search.state in {"SUCCEEDED", "FAILED"},
        cursor=cursor,
        limit=limit,
    )


def _hits(
    db: Session, search: AgentConversationSearch, *, cursor: str | None, limit: int
) -> tuple[list[dict[str, Any]], str | None]:
    """Fill visible pages after transport envelopes/obsolete events are removed.

    Each batch consumes only the remaining output capacity, so its continuation
    never skips a visible match. Bound legacy candidate cleanup to ten batches;
    a remaining cursor means more candidates, not 'no matches'.
    """
    results: list[dict[str, Any]] = []
    for _ in range(10):
        page, next_cursor = _hit_batch(db, search, cursor=cursor, limit=limit - len(results))
        results.extend(page)
        if len(results) >= limit or next_cursor is None:
            return results, next_cursor
        cursor = next_cursor
    return results, cursor


def _hit_batch(
    db: Session, search: AgentConversationSearch, *, cursor: str | None, limit: int
) -> tuple[list[dict[str, Any]], str | None]:
    statement = select(AgentConversationSearchHit).where(
        AgentConversationSearchHit.search_id == search.id,
        ~AgentConversationSearchHit.binding_id.in_(select(AgentChildConversation.child_binding_id)),
    )
    if cursor:
        occurred_at, created_at, hit_id = _decode_hit_cursor(cursor)
        if occurred_at is None:
            statement = statement.where(
                AgentConversationSearchHit.occurred_at.is_(None),
                or_(
                    AgentConversationSearchHit.created_at < created_at,
                    and_(
                        AgentConversationSearchHit.created_at == created_at,
                        AgentConversationSearchHit.id < hit_id,
                    ),
                ),
            )
        else:
            statement = statement.where(
                or_(
                    AgentConversationSearchHit.occurred_at < occurred_at,
                    AgentConversationSearchHit.occurred_at.is_(None),
                    and_(
                        AgentConversationSearchHit.occurred_at == occurred_at,
                        or_(
                            AgentConversationSearchHit.created_at < created_at,
                            and_(
                                AgentConversationSearchHit.created_at == created_at,
                                AgentConversationSearchHit.id < hit_id,
                            ),
                        ),
                    ),
                )
            )
    rows = list(
        db.scalars(
            statement.order_by(
                AgentConversationSearchHit.occurred_at.desc().nulls_last(),
                AgentConversationSearchHit.created_at.desc(),
                AgentConversationSearchHit.id.desc(),
            ).limit(limit + 1)
        )
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    results: list[dict[str, Any]] = []
    page_events: dict[str, dict[str, Any]] = {}
    prepared: dict[str, tuple[Any, tuple[str, ...]]] = {}
    row_keys = [(row.binding_id, row.event_id) for row in rows]
    next_cursor = _hit_cursor(rows[-1]) if has_more and rows else None
    workspace_id = search.workspace_id
    needle = search.query
    for bound_id, _ in row_keys:
        if bound_id in prepared:
            continue
        binding = db.scalar(
            select(AgentConversationBinding).where(
                AgentConversationBinding.id == bound_id,
                AgentConversationBinding.workspace_id == workspace_id,
                AgentConversationBinding.lifecycle == "ACTIVE",
                ordinary_conversation_clause(),
            )
        )
        if binding is not None:
            prepared[bound_id] = (
                conversations._handle(db, conversations._workspace(db, workspace_id), binding),
                tuple(event_id for candidate_id, event_id in row_keys if candidate_id == bound_id),
            )
    # Release the checked-out connection before external batch reads. The lane
    # still owns this worker until all reads and the final authorization finish.
    db.commit()
    for bound_id, (handle, event_ids) in prepared.items():
        try:
            page_events[bound_id] = get_runtime().read_search_events(handle, event_ids)
        except Exception:
            page_events[bound_id] = {}
    for bound_id, event_id in row_keys:
        binding = db.scalar(
            select(AgentConversationBinding).where(
                AgentConversationBinding.id == bound_id,
                AgentConversationBinding.workspace_id == workspace_id,
                AgentConversationBinding.lifecycle == "ACTIVE",
                ordinary_conversation_clause(),
            )
        )
        if binding is None:
            continue
        frozen = prepared.get(bound_id)
        if (
            frozen is None
            or conversations._handle(db, conversations._workspace(db, workspace_id), binding)
            != frozen[0]
        ):
            continue
        event = page_events.get(bound_id, {}).get(event_id)
        if event is None:
            continue
        raw_content = event.payload.get("content")
        content = (
            conversations._project_conversation_references(raw_content)[0]
            if isinstance(raw_content, str)
            else raw_content
        )
        if not isinstance(content, str) or not content.strip():
            continue
        if needle.casefold() not in content.casefold():
            continue
        results.append(
            {
                "binding_id": binding.id,
                "event_id": event_id,
                "title": binding.display_title or "未命名会话",
                "archived_at": binding.archived_at.isoformat() if binding.archived_at else None,
                "content": content,
                "timestamp": event.payload.get("timestamp"),
                "source": event.payload.get("source"),
            }
        )
    return results, next_cursor


def _event_occurred_at(event_timestamp: object) -> datetime | None:
    if not isinstance(event_timestamp, str) or not event_timestamp:
        return None
    try:
        value = datetime.fromisoformat(event_timestamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo is not None else None


def _log_search_failure(
    search_id: str,
    workspace_id: str,
    binding_id: str | None,
    error: Exception,
) -> None:
    """Log safe identifiers and a stable error category, never search content."""

    if isinstance(error, DomainError):
        _logger.warning(
            "agent_conversation_search_failed search_id=%s workspace_id=%s "
            "binding_id=%s error_code=%s status=%s",
            search_id,
            workspace_id,
            binding_id,
            error.code,
            error.status,
        )
        return
    _logger.warning(
        "agent_conversation_search_failed search_id=%s workspace_id=%s binding_id=%s error_type=%s",
        search_id,
        workspace_id,
        binding_id,
        type(error).__name__,
    )


def process(db: Session, search_id: str) -> None:
    search = db.scalar(
        select(AgentConversationSearch)
        .where(AgentConversationSearch.id == search_id)
        .with_for_update()
    )
    if search is None or search.state == "SUCCEEDED":
        return
    if search.state == "FAILED":
        return
    workspace_id = search.workspace_id
    query = search.query
    work_directory_ids = search.work_directory_ids
    include_root = search.include_root
    search.state = "RUNNING"
    db.commit()
    # Never retain a database transaction or row lock across unbounded native
    # EventLog scans. The delivery lease keeps this Worker task authoritative.
    binding_id: str | None = None
    try:
        workspace = conversations._workspace(db, workspace_id)
        statement = select(AgentConversationBinding).where(
            AgentConversationBinding.workspace_id == workspace_id,
            AgentConversationBinding.lifecycle == "ACTIVE",
            ordinary_conversation_clause(),
        )
        if work_directory_ids is not None:
            scopes = []
            if include_root:
                scopes.append(AgentConversationBinding.work_directory_version_id.is_(None))
            if work_directory_ids:
                selected_versions = (
                    select(AgentWorkDirectoryVersion.id)
                    .join(
                        AgentWorkDirectory,
                        AgentWorkDirectory.id == AgentWorkDirectoryVersion.work_directory_id,
                    )
                    .where(
                        AgentWorkDirectory.workspace_id == workspace_id,
                        AgentWorkDirectory.id.in_(work_directory_ids),
                    )
                )
                scopes.append(
                    AgentConversationBinding.work_directory_version_id.in_(selected_versions)
                )
            statement = statement.where(or_(*scopes))
        bindings = list(
            db.scalars(
                statement.order_by(
                    AgentConversationBinding.updated_at.desc(),
                    AgentConversationBinding.id.desc(),
                )
            )
        )
        hit_keys: list[tuple[str, str, datetime | None]] = []
        grouped: dict[str, list[tuple[str, Any]]] = {}
        for binding in bindings:
            binding_id = binding.id
            handle = conversations._handle(db, workspace, binding)
            grouped.setdefault(binding.runtime_session_id, []).append((binding.id, handle))
        # Freeze plain locators, then release the DB transaction before HTTP.
        db.commit()
        partial = False
        failed_groups = 0
        unsupported_groups = 0
        verification_attempts = 0
        verification_failures = 0
        for group in grouped.values():
            identities = {handle.conversation_id: bound_id for bound_id, handle in group}
            try:
                result = get_runtime().search_conversations(
                    tuple(handle for _, handle in group), query
                )
                partial = partial or result["is_partial"]
                visible_ids: set[tuple[str, str]] = set()
                # Native result pages have already re-read and hashed formal
                # events. Persist identities only; visible正文 validation belongs
                # to bounded display pages, never an exhaustive second scan.
                visible_ids.update(
                    (hit["conversation_id"], hit["event_id"])
                    for hit in result["hits"]
                    if isinstance(hit.get("snippet"), str)
                )
                for _, handle in group:
                    event_ids = [
                        hit["event_id"]
                        for hit in result["hits"]
                        if hit["conversation_id"] == handle.conversation_id
                        and not isinstance(hit.get("snippet"), str)
                    ]
                    for offset in range(0, len(event_ids), 100):
                        verification_attempts += 1
                        try:
                            events = get_runtime().read_search_events(
                                handle, tuple(event_ids[offset : offset + 100])
                            )
                        except Exception as exc:
                            verification_failures += 1
                            partial = True
                            _log_search_failure(
                                search_id, workspace_id, identities[handle.conversation_id], exc
                            )
                            continue
                        for event_id, event in events.items():
                            raw = event.payload.get("content")
                            if not isinstance(raw, str):
                                continue
                            content = conversations._project_conversation_references(raw)[0]
                            if query.casefold() in content.casefold():
                                visible_ids.add((handle.conversation_id, event_id))
                for hit in result["hits"]:
                    bound_id = identities.get(hit["conversation_id"])
                    if bound_id is None:
                        raise DomainError(
                            "RUNTIME_SEARCH_PROTOCOL_DRIFT", "搜索结果范围不匹配", 502
                        )
                    if (hit["conversation_id"], hit["event_id"]) not in visible_ids:
                        continue
                    hit_keys.append(
                        (bound_id, hit["event_id"], _event_occurred_at(hit.get("timestamp")))
                    )
            except Exception as exc:
                if (
                    isinstance(exc, DomainError)
                    and exc.code == "RUNTIME_CONVERSATION_SEARCH_UNSUPPORTED"
                ):
                    unsupported_groups += 1
                failed_groups += 1
                partial = True
                _log_search_failure(search_id, workspace_id, None, exc)
        if grouped and failed_groups == len(grouped):
            if unsupported_groups == len(grouped):
                raise DomainError(
                    "RUNTIME_CONVERSATION_SEARCH_UNSUPPORTED",
                    "当前运行环境尚未支持新版会话搜索，请升级运行环境",
                    409,
                )
            raise DomainError("AGENT_SEARCH_ALL_RUNTIMES_FAILED", "所选运行环境暂不可搜索", 503)
        if verification_attempts and verification_attempts == verification_failures:
            raise DomainError(
                "AGENT_SEARCH_VERIFICATION_UNAVAILABLE",
                "搜索匹配消息暂时无法读取，请稍后重试",
                503,
            )
    except DomainError as exc:
        _log_search_failure(search_id, workspace_id, binding_id, exc)
        search = db.scalar(
            select(AgentConversationSearch)
            .where(AgentConversationSearch.id == search_id)
            .with_for_update()
        )
        if search is not None:
            search.state = "FAILED"
            search.failure_summary = (
                "当前运行环境尚未支持新版会话搜索，请升级运行环境"
                if exc.code == "RUNTIME_CONVERSATION_SEARCH_UNSUPPORTED"
                else "搜索匹配消息暂时无法读取，请稍后重试"
                if exc.code == "AGENT_SEARCH_VERIFICATION_UNAVAILABLE"
                else "搜索暂时无法完成，请稍后重新搜索"
            )
            search.completed_at = datetime.now(UTC)
        return
    except Exception as exc:
        _log_search_failure(search_id, workspace_id, binding_id, exc)
        search = db.scalar(
            select(AgentConversationSearch)
            .where(AgentConversationSearch.id == search_id)
            .with_for_update()
        )
        if search is not None:
            search.state = "FAILED"
            search.failure_summary = "搜索暂时无法完成，请稍后重新搜索"
            search.completed_at = datetime.now(UTC)
        return
    search = db.scalar(
        select(AgentConversationSearch)
        .where(AgentConversationSearch.id == search_id)
        .with_for_update()
    )
    if search is None or search.state == "SUCCEEDED":
        return
    existing = {
        (item.binding_id, item.event_id)
        for item in db.scalars(
            select(AgentConversationSearchHit).where(
                AgentConversationSearchHit.search_id == search.id
            )
        )
    }
    for binding_id, event_id, occurred_at in hit_keys:
        if (binding_id, event_id) not in existing:
            db.add(
                AgentConversationSearchHit(
                    search_id=search.id,
                    binding_id=binding_id,
                    event_id=event_id,
                    occurred_at=occurred_at,
                )
            )
    search.state = "SUCCEEDED"
    search.completed_at = datetime.now(UTC)
    search.is_partial = partial
    search.partial_summary = "部分会话尚未索引或暂不可读取，请稍后重新搜索" if partial else None
    search.failure_summary = None

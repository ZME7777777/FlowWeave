"""Explicit, additive credential synchronization for native Conversations."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.infrastructure.models import (
    AgentConversationBinding,
    AgentConversationCredentialSync,
)
from flowweave.modules.agent_workspaces.application import git_settings
from flowweave.modules.credentials.application.service import (
    credential_secret_descriptions,
    list_credentials,
    resolve_credentials_for_agent,
)
from flowweave.runtime.base import RuntimeHandle, RuntimePort
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

_SCHEMA_OUTDATED_CODE = "AGENT_CREDENTIAL_SYNC_SCHEMA_OUTDATED"
_SCHEMA_OUTDATED_MESSAGE = "认证同步功能尚未完成升级，请联系管理员完成数据库迁移后重试"
_POSTGRES_MISSING_SCHEMA_CODES = frozenset({"42703", "42P01"})


def _is_missing_credential_sync_schema(error: DBAPIError) -> bool:
    """Recognize only the additive schema objects missing from a DBAPI error."""

    original = error.orig
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    if sqlstate in _POSTGRES_MISSING_SCHEMA_CODES:
        return True
    message = str(original).lower()
    return any(
        marker in message
        for marker in (
            "no such column",
            "no such table",
            "undefined column",
            "undefined table",
            "column does not exist",
            "relation does not exist",
        )
    )


def ensure_credential_sync_schema(db: Session) -> None:
    """Return a stable remediation error when the additive schema is not deployed."""

    try:
        db.execute(
            text("SELECT credential_sync_initialized_at FROM agent_conversation_bindings LIMIT 1")
        )
        db.execute(text("SELECT binding_id FROM agent_conversation_credential_syncs LIMIT 1"))
        db.execute(text("SELECT owner_user_id FROM agent_conversation_credential_syncs LIMIT 1"))
        db.execute(text("SELECT context_version FROM agent_conversation_credential_syncs LIMIT 1"))
    except DBAPIError as error:
        if not _is_missing_credential_sync_schema(error):
            raise
        db.rollback()
        raise DomainError(_SCHEMA_OUTDATED_CODE, _SCHEMA_OUTDATED_MESSAGE, 503) from error


def _normalized_ids(credential_ids: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(credential_ids))


def _sync_rows(db: Session, binding_id: str) -> dict[str, AgentConversationCredentialSync]:
    return {
        item.credential_id: item
        for item in db.scalars(
            select(AgentConversationCredentialSync).where(
                AgentConversationCredentialSync.binding_id == binding_id
            )
        )
    }


def list_credential_sync_state(
    db: Session,
    binding: AgentConversationBinding,
    *,
    native_names: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Keep native registration separate from the audited sync version."""

    credentials = list_credentials(db)
    synced = _sync_rows(db, binding.id)
    initialized = binding.credential_sync_initialized_at is not None
    state = {
        "initialized_at": (
            binding.credential_sync_initialized_at.isoformat()
            if binding.credential_sync_initialized_at
            else None
        ),
        "credentials": [
            {
                **credential,
                "sync_state": (
                    "UNRECORDED"
                    if not initialized
                    else (
                        "CURRENT"
                        if (record := synced.get(str(credential["id"])))
                        and record.credential_row_version == credential["row_version"]
                        and record.context_version >= 1
                        else "MODIFIED"
                        if record
                        else "NEW"
                    )
                ),
            }
            for credential in credentials
        ],
    }
    for entry in state["credentials"]:
        names = set(entry["environment_names"].values())
        if entry["sync_state"] in {"UNRECORDED", "NEW"} and names and names <= native_names:
            entry["registered_in_runtime"] = True
    return state


def _record_versions(
    db: Session,
    binding: AgentConversationBinding,
    summaries: Iterable[dict[str, Any]],
) -> None:
    existing = _sync_rows(db, binding.id)
    timestamp = now()
    for credential in summaries:
        credential_id = str(credential["id"])
        record = existing.get(credential_id)
        if record is None:
            db.add(
                AgentConversationCredentialSync(
                    binding_id=binding.id,
                    credential_id=credential_id,
                    credential_row_version=int(credential["row_version"]),
                    context_version=1,
                    synced_at=timestamp,
                )
            )
        else:
            record.credential_row_version = int(credential["row_version"])
            record.context_version = 1
            record.synced_at = timestamp
    binding.credential_sync_initialized_at = timestamp
    db.flush()


def record_initial_credential_sync(
    db: Session, binding: AgentConversationBinding, credential_ids: Iterable[str] | None = None
) -> None:
    """Record the selected credential set only after native creation has succeeded."""

    _values, _instructions, summaries = resolve_credentials_for_agent(db, credential_ids)
    _record_versions(db, binding, summaries)


def synchronize_credentials(
    db: Session,
    binding: AgentConversationBinding,
    handle: RuntimeHandle,
    runtime: RuntimePort,
    credential_ids: Iterable[str],
) -> dict[str, Any]:
    """Send selected values first, then persist their versions on success only."""

    values, _prompt, summaries = resolve_credentials_for_agent(db, _normalized_ids(credential_ids))
    git_settings.synchronize_git_credentials(db, binding.workspace_id, handle)
    runtime.update_conversation_secrets(
        handle, values, descriptions=credential_secret_descriptions(summaries)
    )
    _record_versions(db, binding, summaries)
    return list_credential_sync_state(db, binding)


__all__ = (
    "ensure_credential_sync_schema",
    "list_credential_sync_state",
    "record_initial_credential_sync",
    "synchronize_credentials",
)

record_credential_versions = _record_versions

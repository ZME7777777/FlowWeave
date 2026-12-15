"""Resumable synchronization of formal OpenHands messages into Hindsight.

Hindsight never pulls from OpenHands.  FlowWeave first authorizes and reads a
conversation through the established Runtime adapter, then sends a derived
document through its private Hindsight gateway.  This keeps both Runtime
credentials and tenant authorization inside FlowWeave.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import timedelta

from sqlalchemy import case, delete, or_, select, update
from sqlalchemy.orm import Session

from flowweave.bootstrap.settings import Settings
from flowweave.modules.agent_sessions.application.event_branch import complete_active_branch
from flowweave.modules.agent_sessions.application.usage_reconciliation import resolve_handle
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.personal_assistant.application import hindsight
from flowweave.modules.personal_assistant.infrastructure.models import (
    PersonalAssistantConversation,
    PersonalAssistantSignal,
    PersonalMemorySyncState,
)
from flowweave.modules.users.application.security import tenant_user
from flowweave.runtime.base import RuntimeEvent
from flowweave.runtime.dependencies import get_runtime
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

_MEMORY_MESSAGE_SOURCES = frozenset({"user", "human", "agent", "assistant"})
_PERSONAL_MEMORY_HOST_KIND = "AGENT_WORKSPACE"
_INTERNAL_MESSAGE = re.compile(r"^\s*\[FLOWWEAVE_[A-Z0-9_]+\](?:\r?\n|$)")
_APPENDED_PROTOCOL = re.compile(r"\n\s*---FLOWWEAVE_MESSAGE_CONTEXT_V\d+---\n", re.DOTALL)


@dataclass(frozen=True, slots=True)
class MemorySyncClaim:
    binding_id: str
    owner_user_id: str


@dataclass(frozen=True, slots=True)
class MemoryTranscript:
    content: str
    head_event_id: str | None
    occurred_at: str | None
    # A rewind/fork can invalidate the prior checkpoint. Hindsight must then
    # replace the whole document so stale branch memories cannot survive.
    replace_document: bool = True


def claim_due_bindings(
    db: Session, *, interval_seconds: int, limit: int
) -> tuple[MemorySyncClaim, ...]:
    """Claim a bounded, Runtime-distinct page before external reads.

    Personal memory is restricted to the current user's Agent Workspace
    conversations. FlowRun node conversations are shared execution records,
    not personal-assistant input. Formal history reads are protected by a
    per-Runtime bulkhead, so inspect a small priority-ordered candidate window
    and claim at most one binding per Runtime. The short claim transaction is
    committed before any Runtime or Hindsight call.
    """

    current = now()
    # The window is deliberately wider than the requested page: the first
    # several retry rows can belong to the same FlowRun Runtime.  It remains
    # bounded so claim locking never grows with the complete history backlog.
    candidate_limit = max(limit, limit * 8)
    rows = list(
        db.execute(
            select(AgentConversationBinding, PersonalMemorySyncState)
            .outerjoin(
                PersonalMemorySyncState,
                (PersonalMemorySyncState.binding_id == AgentConversationBinding.id)
                & (PersonalMemorySyncState.owner_user_id == AgentConversationBinding.owner_user_id),
            )
            .outerjoin(
                PersonalAssistantConversation,
                (PersonalAssistantConversation.binding_id == AgentConversationBinding.id)
                & (PersonalAssistantConversation.owner_user_id == AgentConversationBinding.owner_user_id),
            )
            .where(
                # Archival is a presentation state (`archived_at`), not a
                # retention decision. Every persisted *personal* conversation
                # remains a memory candidate until its binding is deleted.
                # Provisioning bindings receive an empty checkpoint until
                # their first formal message arrives, so they do not fall
                # outside an initial full-history backfill.
                AgentConversationBinding.host_kind == _PERSONAL_MEMORY_HOST_KIND,
                # Assistant chats consume memory but are not source material.
                # Otherwise summaries and proactive replies can recursively
                # become Hindsight facts and contaminate future recall.
                PersonalAssistantConversation.id.is_(None),
                AgentConversationBinding.lifecycle.in_(("ACTIVE", "PROVISIONING")),
                or_(
                    PersonalMemorySyncState.id.is_(None),
                    PersonalMemorySyncState.sync_after.is_(None),
                    PersonalMemorySyncState.sync_after <= current,
                ),
            )
            .order_by(
                # A failed initial backfill must not be starved by the much
                # larger set of already-synchronized conversations due for a
                # routine re-read.  Retried and never-synced records always
                # reclaim capacity first; ordinary SYNCED maintenance follows.
                case(
                    (PersonalMemorySyncState.id.is_(None), 0),
                    (PersonalMemorySyncState.state.in_(("PENDING", "RETRY")), 0),
                    else_=1,
                ),
                # A full-history backfill starts with no ledger rows.  On
                # PostgreSQL, ordinary ascending order puts NULL last, which
                # lets recently-synced rows continually reclaim the batch and
                # starve every never-synced conversation.  Complete the
                # initial backlog first, then maintain due checkpoints.
                PersonalMemorySyncState.sync_after.nullsfirst(),
                AgentConversationBinding.created_at,
                AgentConversationBinding.id,
            )
            .limit(candidate_limit)
            .with_for_update(of=AgentConversationBinding, skip_locked=True)
        )
    )
    claimed: list[MemorySyncClaim] = []
    claimed_runtime_ids: set[str] = set()
    for binding, state in rows:
        # A binding without a Runtime identity is still safe to process on its
        # own.  A non-empty Runtime identity is the formal-read contention
        # boundary, including preserved terminal FlowRun Runtimes.
        runtime_session_id = binding.runtime_session_id
        if runtime_session_id and runtime_session_id in claimed_runtime_ids:
            continue
        if state is None:
            state = PersonalMemorySyncState(
                owner_user_id=binding.owner_user_id,
                binding_id=binding.id,
                document_id=f"flowweave-conversation-{binding.id}",
            )
            db.add(state)
        state.sync_after = current + timedelta(seconds=interval_seconds)
        claimed.append(MemorySyncClaim(binding.id, binding.owner_user_id))
        if runtime_session_id:
            claimed_runtime_ids.add(runtime_session_id)
        if len(claimed) == limit:
            break
    db.flush()
    return tuple(claimed)


def _clean_content(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value or _INTERNAL_MESSAGE.match(value):
        return None
    # Product transport context may be appended to a user's visible text. It
    # is neither a user memory nor content that should reach a third party.
    value = _APPENDED_PROTOCOL.split(value, maxsplit=1)[0].strip()
    return value or None


def _message_lines(events: Iterable[RuntimeEvent]) -> tuple[list[str], str | None]:
    lines: list[str] = []
    occurred_at: str | None = None
    for event in events:
        if event.event_type != "MESSAGE":
            continue
        payload = event.payload
        source = str(payload.get("source") or "").lower()
        if source not in _MEMORY_MESSAGE_SOURCES or payload.get("goal_followup") is True:
            continue
        content = _clean_content(payload.get("content"))
        if content is None:
            continue
        label = "User" if source in {"user", "human"} else "Assistant"
        event_id = event.cursor
        timestamp = next(
            (
                value
                for key in ("timestamp", "created_at", "occurred_at")
                if isinstance((value := payload.get(key)), str) and value
            ),
            None,
        )
        if timestamp:
            occurred_at = timestamp
            lines.append(f"{label} ({timestamp}, event_id={event_id}): {content}")
        else:
            lines.append(f"{label} (event_id={event_id}): {content}")
    return lines, occurred_at


def read_transcript(db: Session, claim: MemorySyncClaim) -> MemoryTranscript:
    """Read only newly appended formal messages, with a branch-safe fallback.

    ``synced_head_event_id`` is an OpenHands event identity, never a guessed
    chronological marker.  The Runtime accepts it only when it remains an
    ancestor of the current native HEAD.  A rejected cursor means that a fork,
    rewrite, or navigation changed the active branch, so retain must replace
    the document from the authoritative complete branch.
    """

    binding = db.get(AgentConversationBinding, claim.binding_id)
    if (
        binding is None
        or binding.owner_user_id != claim.owner_user_id
        or binding.host_kind != _PERSONAL_MEMORY_HOST_KIND
        or binding.lifecycle != "ACTIVE"
    ):
        return MemoryTranscript(content="", head_event_id=None, occurred_at=None)
    with tenant_user(claim.owner_user_id):
        handle = resolve_handle(db, binding.id)
    # The locator query must not keep a transaction open while the Runtime
    # hydrates historical pages.
    db.rollback()
    runtime = get_runtime()
    runtime.reload_conversation(handle)
    state = _state(db, claim)
    checkpoint = state.synced_head_event_id if state is not None else None
    replace_document = checkpoint is None
    if checkpoint:
        try:
            batch = runtime.read_active_events(replace(handle, cursor=checkpoint))
        except DomainError as exc:
            if exc.code != "RUNTIME_EVENT_IDENTITY_MISMATCH":
                raise
            batch = complete_active_branch(runtime.read_active_events, handle)
            replace_document = True
    else:
        batch = complete_active_branch(runtime.read_active_events, handle)
    lines, occurred_at = _message_lines(batch.events)
    return MemoryTranscript(
        "\n\n".join(lines),
        batch.cursor,
        occurred_at,
        replace_document=replace_document,
    )


def _state(db: Session, claim: MemorySyncClaim) -> PersonalMemorySyncState | None:
    return db.scalar(
        select(PersonalMemorySyncState).where(
            PersonalMemorySyncState.binding_id == claim.binding_id,
            PersonalMemorySyncState.owner_user_id == claim.owner_user_id,
        )
    )


def sync_transcript(
    db: Session, claim: MemorySyncClaim, transcript: MemoryTranscript, settings: Settings
) -> bool:
    """Upsert changed content and record success only after Hindsight accepts it."""

    state = _state(db, claim)
    if state is None:
        return False
    digest = hashlib.sha256(transcript.content.encode("utf-8")).hexdigest()
    if state.synced_head_event_id == transcript.head_event_id and (
        state.content_digest == digest or not transcript.replace_document
    ):
        state.state = "SYNCED"
        state.last_error_code = None
        state.synced_at = now()
        db.flush()
        return False
    # Hindsight correctly rejects an empty retain item. An empty native
    # conversation still gets a checkpoint so it is not selected forever; its
    # first real MESSAGE changes the head/digest and is then retained.
    if not transcript.content:
        state.content_digest = digest
        state.synced_head_event_id = transcript.head_event_id
        state.synced_at = now()
        state.state = "SYNCED"
        state.last_error_code = None
        db.flush()
        return False
    binding = db.get(AgentConversationBinding, claim.binding_id)
    if binding is None or binding.owner_user_id != claim.owner_user_id:
        return False
    document = hindsight.HindsightDocument(
        bank_id=f"flowweave-user-{claim.owner_user_id}",
        document_id=state.document_id,
        content=transcript.content,
        timestamp=transcript.occurred_at
        or (binding.last_message_at.isoformat() if binding.last_message_at else None),
        metadata={
            "flowweave_user_id": claim.owner_user_id,
            "binding_id": binding.id,
            "host_kind": binding.host_kind,
            "head_event_id": transcript.head_event_id or "",
        },
        tags=(f"flowweave-user:{claim.owner_user_id}", f"binding:{binding.id}"),
        update_mode="replace" if transcript.replace_document else "append",
    )
    # Caller owns a short persistence transaction. Release it before the
    # bounded remote operation, then re-open for the durable success marker.
    db.rollback()
    hindsight.retain(settings, document)
    state = _state(db, claim)
    if state is None:
        return False
    state.content_digest = digest
    state.synced_head_event_id = transcript.head_event_id
    state.synced_at = now()
    state.state = "SYNCED"
    state.last_error_code = None
    _record_memory_signal(db, binding, transcript)
    db.flush()
    return True


def _record_memory_signal(
    db: Session, binding: AgentConversationBinding, transcript: MemoryTranscript
) -> None:
    """Create a durable outreach-evaluation input without retaining transcript text.

    A signal is deliberately not a notification. The later proposal policy owns
    quiet hours, quotas, deduplication and whether an assistant is allowed to
    contact the user at all.
    """

    if not transcript.head_event_id:
        return
    dedupe_key = f"memory-sync:{binding.id}:{transcript.head_event_id}"
    existing = db.scalar(
        select(PersonalAssistantSignal.id).where(
            PersonalAssistantSignal.owner_user_id == binding.owner_user_id,
            PersonalAssistantSignal.dedupe_key == dedupe_key,
        )
    )
    if existing is None:
        db.add(
            PersonalAssistantSignal(
                owner_user_id=binding.owner_user_id,
                source_binding_id=binding.id,
                source_event_id=transcript.head_event_id,
                signal_type="MEMORY_UPDATED",
                dedupe_key=dedupe_key,
                payload_json={"host_kind": binding.host_kind},
            )
        )


def queue_historical_event_backfill(db: Session, *, owner_user_id: str, limit: int = 1_000) -> int:
    """Queue model evaluation of already-synced formal conversations once.

    This does not read conversation content, call Hindsight, or emit a user
    message.  It only derives idempotent evaluation inputs from the durable
    sync ledger.  The Worker later fetches the same bounded formal context it
    uses for ordinary incremental signals.
    """

    rows = list(
        db.execute(
            select(PersonalMemorySyncState, AgentConversationBinding)
            .join(
                AgentConversationBinding,
                AgentConversationBinding.id == PersonalMemorySyncState.binding_id,
            )
            .where(
                PersonalMemorySyncState.owner_user_id == owner_user_id,
                PersonalMemorySyncState.state == "SYNCED",
                PersonalMemorySyncState.synced_head_event_id.is_not(None),
                AgentConversationBinding.owner_user_id == owner_user_id,
                AgentConversationBinding.host_kind == _PERSONAL_MEMORY_HOST_KIND,
            )
            .order_by(PersonalMemorySyncState.synced_at.desc().nullslast())
            .limit(limit)
        )
    )
    queued = 0
    for state, binding in rows:
        head_event_id = state.synced_head_event_id
        if head_event_id is None:
            continue
        dedupe_key = f"event-backfill:v1:{binding.id}:{head_event_id}"
        exists = db.scalar(
            select(PersonalAssistantSignal.id).where(
                PersonalAssistantSignal.owner_user_id == owner_user_id,
                PersonalAssistantSignal.dedupe_key == dedupe_key,
            )
        )
        if exists is not None:
            continue
        db.add(
            PersonalAssistantSignal(
                owner_user_id=owner_user_id,
                source_binding_id=binding.id,
                source_event_id=head_event_id,
                signal_type="HISTORICAL_MEMORY_BACKFILL",
                dedupe_key=dedupe_key,
                payload_json={"host_kind": binding.host_kind, "backfill": True},
            )
        )
        queued += 1
    db.flush()
    return queued


def purge_shared_flow_node_memory(db: Session, settings: Settings, *, limit: int = 20) -> int:
    """Remove previously imported FlowRun-node projections from personal memory.

    FlowRun nodes are shared execution records, not a user's Agent Workspace
    history.  The remote source document is revoked first.  Only after that
    succeeds (or Hindsight confirms it is already absent) do we remove the
    local ledger and suppress still-pending outreach derived from the same
    binding.  A failed deletion leaves the ledger intact for a later retry.
    """

    rows = list(
        db.execute(
            select(PersonalMemorySyncState, AgentConversationBinding)
            .join(
                AgentConversationBinding,
                (AgentConversationBinding.id == PersonalMemorySyncState.binding_id)
                & (AgentConversationBinding.owner_user_id == PersonalMemorySyncState.owner_user_id),
            )
            .where(AgentConversationBinding.host_kind == "FLOW_NODE")
            .order_by(PersonalMemorySyncState.created_at, PersonalMemorySyncState.id)
            .limit(limit)
        )
    )
    # Release the read transaction before making any remote request. Each
    # successful cleanup is committed before the next document so a later
    # failed deletion cannot roll back an earlier completed revocation.
    db.commit()
    purged = 0
    for state, binding in rows:
        # The ledger remains the durable retry marker until this remote
        # deletion succeeds. No conversation body is read or reconstructed.
        hindsight.delete_document(
            settings,
            f"flowweave-user-{state.owner_user_id}",
            state.document_id,
        )
        current_state = db.get(PersonalMemorySyncState, state.id)
        current_binding = db.get(AgentConversationBinding, binding.id)
        if (
            current_state is None
            or current_binding is None
            or current_binding.host_kind != "FLOW_NODE"
        ):
            continue
        signal_ids = list(
            db.scalars(
                select(PersonalAssistantSignal.id).where(
                    PersonalAssistantSignal.owner_user_id == current_state.owner_user_id,
                    PersonalAssistantSignal.source_binding_id == current_binding.id,
                )
            )
        )
        if signal_ids:
            # A queued delivery must never contact the user about a shared
            # FlowRun record after its memory source has been revoked.
            from flowweave.modules.personal_assistant.infrastructure.models import (
                PersonalAssistantProposal,
            )

            db.execute(
                update(PersonalAssistantProposal)
                .where(
                    PersonalAssistantProposal.signal_id.in_(signal_ids),
                    PersonalAssistantProposal.state == "PENDING",
                )
                .values(state="SUPPRESSED", policy_reason="shared FlowRun source excluded")
            )
            db.execute(
                delete(PersonalAssistantSignal).where(PersonalAssistantSignal.id.in_(signal_ids))
            )
        db.delete(current_state)
        db.flush()
        db.commit()
        purged += 1
    return purged


def record_failure(db: Session, claim: MemorySyncClaim, *, retry_seconds: int, code: str) -> None:
    state = _state(db, claim)
    if state is None:
        return
    # A maintenance re-read can fail after Hindsight has already accepted the
    # current document. Keep that durable success visible instead of making
    # backfill progress regress. The next due checkpoint still retries and a
    # future changed transcript will replace the document normally.
    state.state = "SYNCED" if state.content_digest is not None else "RETRY"
    state.last_error_code = code[:100]
    state.sync_after = now() + timedelta(seconds=retry_seconds)
    db.flush()


__all__ = (
    "MemorySyncClaim",
    "MemoryTranscript",
    "claim_due_bindings",
    "purge_shared_flow_node_memory",
    "read_transcript",
    "record_failure",
    "queue_historical_event_backfill",
    "sync_transcript",
)

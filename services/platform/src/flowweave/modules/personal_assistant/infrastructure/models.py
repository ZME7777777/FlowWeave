"""Durable, user-isolated Hindsight synchronization state.

The state records only formal OpenHands identities and a content digest.  It
never copies a conversation body into FlowWeave's database.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from flowweave.shared.database import Base, now, uid


class PersonalMemorySyncState(Base):
    """One Hindsight document projection for one owned conversation binding."""

    __tablename__ = "personal_memory_sync_states"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "binding_id", name="uq_personal_memory_sync_owner_binding"
        ),
        CheckConstraint(
            "state IN ('PENDING', 'SYNCED', 'RETRY')", name="ck_personal_memory_sync_state"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    # The stable Hindsight document identity. It is deterministic from the
    # binding id, so an interrupted first sync remains idempotent.
    document_id: Mapped[str] = mapped_column(String(160), unique=True)
    state: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    synced_head_event_id: Mapped[str | None] = mapped_column(String(200))
    content_digest: Mapped[str | None] = mapped_column(String(64))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


__all__ = ("PersonalMemorySyncState",)

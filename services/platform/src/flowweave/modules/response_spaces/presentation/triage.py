"""User-authorized triage history; native Agent grants are added separately."""

from fastapi import APIRouter, Query

from flowweave.modules.response_spaces.application import triage_queries
from flowweave.shared.http import Db, run_sync

router = APIRouter()


@router.get("/response-spaces/{space_id}/triage-sessions")
async def triage_sessions(
    space_id: str,
    db: Db,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    return await run_sync(
        db, lambda session: triage_queries.sessions(session, space_id, offset, limit)
    )


@router.get("/response-spaces/{space_id}/triage-batches/{batch_id}/events")
async def batch_events(
    space_id: str,
    batch_id: str,
    db: Db,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    return await run_sync(
        db, lambda session: triage_queries.batch_events(session, space_id, batch_id, offset, limit)
    )

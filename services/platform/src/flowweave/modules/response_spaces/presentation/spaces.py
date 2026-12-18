"""Response-space management routes."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from flowweave.modules.response_spaces.application import spaces
from flowweave.shared.http import Db, run_sync

router = APIRouter()


class SpaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)


@router.get("/response-spaces")
async def list_spaces(db: Db) -> list[dict[str, object]]:
    return await run_sync(db, spaces.list_spaces)


@router.post("/response-spaces", status_code=201)
async def create_space(payload: SpaceCreate, db: Db) -> dict[str, object]:
    return await run_sync(db, lambda session: spaces.create_space(session, payload.name))

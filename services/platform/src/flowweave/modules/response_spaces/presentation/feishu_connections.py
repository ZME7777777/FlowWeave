"""Space-authenticated Feishu connection configuration."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from flowweave.modules.response_spaces.application import feishu_connections as service
from flowweave.shared.http import Db, run_sync

router = APIRouter()


class ConnectionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_id: str = Field(min_length=1, max_length=120)
    verification_token: SecretStr | None = Field(default=None, max_length=500)
    encrypt_key: SecretStr | None = Field(default=None, max_length=500)
    enabled: bool = True
    expected_row_version: int = Field(ge=0)


@router.get("/response-spaces/{space_id}/feishu-connection")
async def get_connection(space_id: str, db: Db) -> dict[str, object]:
    return await run_sync(
        db, lambda session: service.project(service.connection(session, space_id))
    )


@router.put("/response-spaces/{space_id}/feishu-connection")
async def save_connection(space_id: str, payload: ConnectionWrite, db: Db) -> dict[str, object]:
    return await run_sync(
        db,
        lambda session: service.save(
            session,
            space_id,
            app_id=payload.app_id,
            verification_token=(
                payload.verification_token.get_secret_value()
                if payload.verification_token
                else None
            ),
            encrypt_key=(payload.encrypt_key.get_secret_value() if payload.encrypt_key else None),
            enabled=payload.enabled,
            expected_row_version=payload.expected_row_version,
        ),
    )

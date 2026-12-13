"""FlowWeave's private gateway to the Hindsight retain API."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

import httpx

from flowweave.bootstrap.settings import Settings
from flowweave.shared.errors import DomainError


@dataclass(frozen=True, slots=True)
class HindsightDocument:
    bank_id: str
    document_id: str
    content: str
    timestamp: str | None
    metadata: dict[str, str]
    tags: tuple[str, ...]


def configured(settings: Settings) -> bool:
    return bool(settings.hindsight_api_url.strip())


def retain(settings: Settings, document: HindsightDocument) -> None:
    """Synchronously upsert one document without logging its content or URL."""

    base_url = settings.hindsight_api_url.rstrip("/")
    if not base_url:
        raise DomainError(
            "HINDSIGHT_NOT_CONFIGURED", "Hindsight memory service is not configured", 503
        )
    headers = {"Accept": "application/json"}
    if settings.hindsight_api_key:
        headers["Authorization"] = f"Bearer {settings.hindsight_api_key}"
    item: dict[str, object] = {
        "content": document.content,
        "context": "FlowWeave user conversation. Speaker labels identify the user and assistant.",
        "document_id": document.document_id,
        "metadata": document.metadata,
        "tags": list(document.tags),
        "observation_scopes": "shared",
        "update_mode": "replace",
    }
    if document.timestamp:
        item["timestamp"] = document.timestamp
    try:
        with httpx.Client(timeout=httpx.Timeout(connect=5, read=300, write=30, pool=5)) as client:
            response = client.post(
                f"{base_url}/v1/default/banks/{quote(document.bank_id, safe='')}/memories",
                json={"items": [item], "async": False},
                headers=headers,
            )
            response.raise_for_status()
    except httpx.TimeoutException as exc:
        raise DomainError("HINDSIGHT_TIMEOUT", "Hindsight retain timed out", 503) from exc
    except httpx.HTTPStatusError as exc:
        raise DomainError(
            "HINDSIGHT_RETAIN_REJECTED",
            "Hindsight rejected the memory document",
            502,
            {"status_code": exc.response.status_code},
        ) from exc
    except httpx.HTTPError as exc:
        raise DomainError("HINDSIGHT_UNAVAILABLE", "Hindsight is unavailable", 503) from exc


__all__ = ("HindsightDocument", "configured", "retain")

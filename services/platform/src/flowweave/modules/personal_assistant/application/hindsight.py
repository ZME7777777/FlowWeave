"""FlowWeave's private gateway to the Hindsight retain API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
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
    update_mode: str = "replace"


def configured(settings: Settings) -> bool:
    return bool(settings.hindsight_api_url.strip())


def _headers(settings: Settings) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if settings.hindsight_api_key:
        headers["Authorization"] = f"Bearer {settings.hindsight_api_key}"
    return headers


def _bank_url(settings: Settings, bank_id: str, suffix: str) -> str:
    base_url = settings.hindsight_api_url.rstrip("/")
    if not base_url:
        raise DomainError(
            "HINDSIGHT_NOT_CONFIGURED", "Hindsight memory service is not configured", 503
        )
    return f"{base_url}/v1/default/banks/{quote(bank_id, safe='')}{suffix}"


def _request_error(operation: str, exc: httpx.HTTPError) -> DomainError:
    if isinstance(exc, httpx.TimeoutException):
        return DomainError("HINDSIGHT_TIMEOUT", f"Hindsight {operation} timed out", 503)
    if isinstance(exc, httpx.HTTPStatusError):
        return DomainError(
            f"HINDSIGHT_{operation.upper()}_REJECTED",
            f"Hindsight rejected the memory {operation}",
            502,
            {"status_code": exc.response.status_code},
        )
    return DomainError("HINDSIGHT_UNAVAILABLE", "Hindsight is unavailable", 503)


def retain(settings: Settings, document: HindsightDocument) -> None:
    """Synchronously upsert one document without logging its content or URL."""

    item: dict[str, object] = {
        "content": document.content,
        "context": "FlowWeave user conversation. Speaker labels identify the user and assistant.",
        "document_id": document.document_id,
        "metadata": document.metadata,
        "tags": list(document.tags),
        "observation_scopes": "shared",
        "update_mode": document.update_mode,
    }
    if document.timestamp:
        item["timestamp"] = document.timestamp
    try:
        with httpx.Client(timeout=httpx.Timeout(connect=5, read=300, write=30, pool=5)) as client:
            response = client.post(
                _bank_url(settings, document.bank_id, "/memories"),
                json={"items": [item], "async": False},
                headers=_headers(settings),
            )
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise _request_error("retain", exc) from exc


def delete_document(settings: Settings, bank_id: str, document_id: str) -> None:
    """Delete one derived source document.

    Hindsight derives memories from documents asynchronously.  Removing the
    source document is therefore the only safe way to revoke a conversation
    from a user's memory bank.  A missing document is already the desired,
    idempotent state and is treated as success.
    """

    try:
        with httpx.Client(timeout=httpx.Timeout(connect=5, read=30, write=10, pool=5)) as client:
            response = client.delete(
                _bank_url(settings, bank_id, f"/documents/{quote(document_id, safe='')}"),
                headers=_headers(settings),
            )
            if response.status_code != 404:
                response.raise_for_status()
    except httpx.HTTPError as exc:
        raise _request_error("delete", exc) from exc


def list_memories(
    settings: Settings,
    bank_id: str,
    *,
    query: str | None = None,
    state: str | None = None,
    fact_type: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Read a bounded inspection page. The caller must project its contents."""

    params: dict[str, str | int] = {"limit": limit}
    if query:
        params["q"] = query
    if state:
        params["state"] = state
    if fact_type:
        params["type"] = fact_type
    try:
        with httpx.Client(timeout=httpx.Timeout(connect=5, read=30, write=10, pool=5)) as client:
            response = client.get(
                _bank_url(settings, bank_id, "/memories/list"),
                params=params,
                headers=_headers(settings),
            )
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPError as exc:
        raise _request_error("list", exc) from exc
    return payload if isinstance(payload, dict) else {"items": []}


def recall(
    settings: Settings, bank_id: str, query: str, *, fact_type: str | None = None
) -> dict[str, Any]:
    """Run Hindsight's semantic recall; query text is never logged or persisted."""

    payload: dict[str, object] = {
        "query": query,
        "budget": "mid",
        "max_tokens": 1_500,
        "prefer_observations": True,
    }
    if fact_type:
        payload["types"] = [fact_type]
    try:
        with httpx.Client(timeout=httpx.Timeout(connect=5, read=45, write=10, pool=5)) as client:
            response = client.post(
                _bank_url(settings, bank_id, "/memories/recall"),
                json=payload,
                headers=_headers(settings),
            )
            response.raise_for_status()
            result = response.json()
    except httpx.HTTPError as exc:
        raise _request_error("recall", exc) from exc
    return result if isinstance(result, dict) else {"results": []}


__all__ = (
    "HindsightDocument",
    "configured",
    "delete_document",
    "list_memories",
    "recall",
    "retain",
)

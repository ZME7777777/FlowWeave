"""Fixed-destination CLI intake transport using a caller-owned authenticated client."""

from typing import Any
from uuid import UUID

import httpx


class CliHttpDelivery:
    """Never follows redirects or accepts a destination supplied by an event."""

    def __init__(self, client: httpx.Client, space_id: str) -> None:
        if str(UUID(space_id)) != space_id:
            raise ValueError("Invalid response space identity")
        if not client.base_url.host or client.base_url.scheme not in {"http", "https"}:
            raise ValueError("A platform base URL is required")
        self.client = client
        self.path = f"response-spaces/{space_id}/events/cli-intake"
        self.space_id = space_id

    def __call__(self, event: dict[str, Any]) -> dict[str, Any]:
        response = self.client.post(
            self.path,
            json={"event": event},
            follow_redirects=False,
            timeout=15,
        )
        response.raise_for_status()
        value = response.json()
        if not isinstance(value, dict):
            raise ValueError("Platform intake returned an invalid acknowledgement")
        if value.get("accepted") is True:
            if (
                value.get("space_id") != self.space_id
                or not isinstance(value.get("event_id"), str)
                or not value["event_id"].strip()
            ):
                raise ValueError("Platform acknowledgement does not identify the committed event")
        return value

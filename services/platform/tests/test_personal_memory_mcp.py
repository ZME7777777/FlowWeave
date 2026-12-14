import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from flowweave.modules.personal_assistant.application import memory_access
from flowweave.modules.personal_assistant.presentation import memory_mcp as mcp
from flowweave.shared.errors import DomainError


def test_short_lived_access_token_rejects_tampering_and_expiry(monkeypatch):
    owner, binding = str(uuid4()), str(uuid4())
    monkeypatch.setattr(
        memory_access, "get_settings", lambda: SimpleNamespace(credentials_master_key="test-key")
    )
    token = memory_access.issue(owner, binding, ttl_seconds=60)
    parsed = memory_access.parse(token)
    assert (parsed.owner_user_id, parsed.binding_id) == (owner, binding)
    with pytest.raises(DomainError):
        memory_access.parse(token[:-1] + ("x" if token[-1] != "x" else "y"))
    monkeypatch.setattr(memory_access.time, "time", lambda: parsed.expires_at + 1)
    with pytest.raises(DomainError):
        memory_access.parse(token)


@pytest.fixture
def client(monkeypatch):
    token = "test-personal-memory-token"
    owner, binding = str(uuid4()), str(uuid4())
    state = SimpleNamespace(authorized=True, recalled=[], rate_allowed=True)

    def authorize(_db, actual):
        if not state.authorized or actual != token:
            raise memory_access.denied()
        return SimpleNamespace(owner_user_id=owner, binding_id=binding)

    def hindsight_recall(_settings, bank_id, query, *, fact_type=None):
        state.recalled.append((bank_id, query, fact_type))
        return {
            "results": [
                {
                    "id": "memory-1",
                    "text": "用户偏好中文回答",
                    "metadata": {"binding_id": binding},
                    "document_id": "conversation-1",
                }
            ]
        }

    async def control(_container, fn):
        return fn(None)

    async def allow(*_args, **_kwargs):
        return SimpleNamespace(allowed=state.rate_allowed)

    monkeypatch.setattr(memory_access, "authorize", authorize)
    monkeypatch.setattr(mcp, "run_blocking_history", control)
    monkeypatch.setattr(mcp.hindsight, "configured", lambda _settings: True)
    monkeypatch.setattr(mcp.hindsight, "recall", hindsight_recall)
    app = FastAPI()
    app.state.container = SimpleNamespace(
        settings=SimpleNamespace(hindsight_api_url="http://internal-memory"),
        rate_limiter=SimpleNamespace(allow=allow),
    )
    app.include_router(mcp.router)

    @app.exception_handler(DomainError)
    async def domain_error(_request, exc):
        return JSONResponse({"error": exc.code}, status_code=exc.status)

    with TestClient(app) as value:
        yield value, token, state, owner, binding


def test_mcp_recall_returns_only_scoped_candidates(client):
    value, token, state, owner, binding = client

    def rpc(method, params=None):
        return value.post(
            mcp.MCP_PATH,
            headers={"Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        )

    initialized = rpc("initialize", {"protocolVersion": "2025-03-26"})
    assert initialized.json()["result"]["serverInfo"]["name"] == mcp.SERVER_NAME
    tool = rpc("tools/list").json()["result"]["tools"][0]
    assert tool["annotations"]["readOnlyHint"] is True
    result = rpc(
        "tools/call",
        {"name": tool["name"], "arguments": {"query": "我的偏好", "limit": 1}},
    )
    payload = json.loads(result.json()["result"]["content"][0]["text"])
    assert state.recalled == [(f"flowweave-user-{owner}", "我的偏好", None)]
    assert payload["memories"][0]["provenance"] == {
        "binding_id": binding,
        "document_id": "conversation-1",
    }
    assert "internal-memory" not in result.text


def test_mcp_rejects_invalid_calls_and_hides_gateway_failure(client, monkeypatch):
    value, token, state, _owner, _binding = client
    headers = {"Authorization": f"Bearer {token}"}
    invalid = value.post(
        mcp.MCP_PATH,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": mcp.TOOL["name"], "arguments": {"query": "x", "limit": 11}},
        },
    )
    assert invalid.json()["result"]["isError"] is True
    assert (
        json.loads(invalid.json()["result"]["content"][0]["text"])["error"] == "invalid_arguments"
    )
    monkeypatch.setattr(
        mcp.hindsight,
        "recall",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            DomainError("HINDSIGHT_TIMEOUT", "private endpoint failed", 503)
        ),
    )
    unavailable = value.post(
        mcp.MCP_PATH,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": mcp.TOOL["name"], "arguments": {"query": "x"}},
        },
    )
    detail = json.loads(unavailable.json()["result"]["content"][0]["text"])
    assert detail["error"] == "memory_unavailable"
    assert "endpoint" not in unavailable.text
    state.authorized = False
    assert value.post(mcp.MCP_PATH, headers=headers, json={}).status_code == 401

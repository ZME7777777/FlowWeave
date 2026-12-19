"""Stateless native MCP reads authorized by the current triage batch grant."""

import json
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application import (
    issues,
    tool_authorization,
    triage_decisions,
    triage_queries,
)
from flowweave.modules.users.application.security import tenant_user
from flowweave.shared.http import get_container, run_blocking_history, run_blocking_mutation

router = APIRouter()
MCP_PATH = tool_authorization.MCP_PATH


class ReadArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource: str = Field(pattern=r"^(assignment|batch|issues|issue|evidence|original_event)$")
    issue_id: str | None = Field(default=None, max_length=36)
    event_id: str | None = Field(default=None, max_length=36)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=50)


TOOL = {
    "name": "read_response_context",
    "description": (
        "Read assignment, batch, and same-space issues/evidence by ID. Before CREATE_ISSUE, "
        "page through resource=issues and inspect candidate evidence. Repeated symptoms, "
        "expanded impact, and recurrence of an existing fault use LINK_ISSUE; "
        "only an independent cause warrants CREATE_ISSUE. issues pagination uses the last "
        "issue_number (next_after_number) as offset; evidence uses next_after_version."
    ),
    "inputSchema": ReadArguments.model_json_schema(),
}


class DecisionArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1, max_length=36)
    action: Literal["IGNORE", "CREATE_ISSUE", "LINK_ISSUE"]
    reason: str = Field(min_length=1, max_length=2000)
    issue_id: str | None = Field(default=None, max_length=36)
    title: str | None = Field(default=None, max_length=300)
    requires_attention: bool = Field(
        default=True,
        description=(
            "False for repeated evidence without a meaningful change; "
            "new issues always require attention."
        ),
    )


DECIDE_TOOL = {
    "name": "decide_response_event",
    "description": "Commit a decision for an assigned event.",
    "inputSchema": DecisionArguments.model_json_schema(),
}
COMPLETE_TOOL = {
    "name": "complete_response_batch",
    "description": "Complete only after every event has a decision.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
}


def read(db: Session, token: str, args: ReadArguments) -> dict:
    grant = tool_authorization.authenticate(db, token)
    space_id = grant.space_id
    if args.resource == "assignment":
        return {"space_id": space_id, "batch_id": grant.batch_id, "binding_id": grant.binding_id}
    if args.resource == "batch":
        return triage_queries.batch_events(db, space_id, grant.batch_id, args.offset, args.limit)
    if args.resource == "issues":
        return issues.list_issues(db, space_id, args.offset, args.limit)
    if args.resource == "issue" and args.issue_id:
        return issues.project(issues.issue(db, space_id, args.issue_id))
    if args.resource == "evidence" and args.issue_id:
        return issues.evidence(db, space_id, args.issue_id, args.offset, args.limit)
    if args.resource == "original_event" and args.event_id:
        return issues.original_event(db, space_id, args.event_id)
    raise ValueError("Required resource ID missing")


def reply(identity: Any, value: dict, *, error: bool = False) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder({"jsonrpc": "2.0", "id": identity, "error" if error else "result": value}),
        headers={"Cache-Control": "no-store"},
    )


@router.post(MCP_PATH)
async def handle(request: Request) -> Response:
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        raise tool_authorization.denied()
    token = header[7:]
    owner, _ = tool_authorization.identity(token)
    container = get_container(request)
    with tenant_user(owner):
        await run_blocking_history(
            container, lambda db: bool(tool_authorization.authenticate(db, token))
        )
    decision = await container.rate_limiter.allow(
        "response-mcp", owner, limit=120, window_seconds=60
    )
    if not decision.allowed:
        return Response(status_code=429)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 16_384:
            return Response(status_code=413)
    try:
        message = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return reply(None, {"code": -32700, "message": "Invalid JSON"}, error=True)
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return reply(None, {"code": -32600, "message": "Invalid request"}, error=True)
    identity = message.get("id")
    method = message.get("method")
    if "id" not in message and method == "notifications/initialized":
        return Response(status_code=202)
    if not isinstance(identity, str | int) or isinstance(identity, bool):
        return reply(None, {"code": -32600, "message": "Invalid ID"}, error=True)
    if method == "initialize":
        return reply(
            identity,
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": tool_authorization.SERVER_NAME, "version": "1.0.0"},
            },
        )
    if method == "ping":
        return reply(identity, {})
    if method == "tools/list":
        return reply(identity, {"tools": [TOOL, DECIDE_TOOL, COMPLETE_TOOL]})
    params = message.get("params", {})
    if (
        method != "tools/call"
        or not isinstance(params, dict)
        or params.get("name") not in {TOOL["name"], DECIDE_TOOL["name"], COMPLETE_TOOL["name"]}
    ):
        return reply(
            identity, {"code": -32601, "message": "Method or tool unavailable"}, error=True
        )
    try:
        with tenant_user(owner):
            if params["name"] == DECIDE_TOOL["name"]:
                args = DecisionArguments.model_validate(params.get("arguments", {}))
                result = await run_blocking_mutation(
                    container, lambda db: triage_decisions.decide(db, token, **args.model_dump())
                )
            elif params["name"] == COMPLETE_TOOL["name"]:
                if params.get("arguments", {}) != {}:
                    raise ValueError()
                result = await run_blocking_mutation(
                    container, lambda db: triage_decisions.complete(db, token)
                )
            else:
                read_args = ReadArguments.model_validate(params.get("arguments", {}))
                result = await run_blocking_history(
                    container, lambda db: read(db, token, read_args)
                )
    except (ValueError, ValidationError):
        return reply(identity, {"code": -32602, "message": "Invalid tool arguments"}, error=True)
    return reply(
        identity,
        {
            "content": [
                {"type": "text", "text": json.dumps(jsonable_encoder(result), ensure_ascii=False)}
            ],
            "isError": False,
        },
    )

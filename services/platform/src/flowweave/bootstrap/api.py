from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy.exc import DataError, IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from flowweave.bootstrap.container import Container, build_container
from flowweave.bootstrap.settings import Settings
from flowweave.modules.admin_control.router import router as admin_control_router
from flowweave.modules.agent_sessions.presentation.child_launcher import (
    native_launcher_path,
)
from flowweave.modules.agent_sessions.presentation.child_launcher import (
    router as child_launcher_router,
)
from flowweave.modules.agent_sessions.presentation.child_sessions import (
    router as child_sessions_router,
)
from flowweave.modules.agent_sessions.presentation.history_mcp import (
    MCP_PATH,
)
from flowweave.modules.agent_sessions.presentation.history_mcp import (
    router as history_mcp_router,
)
from flowweave.modules.agent_sessions.presentation.router import router as agent_sessions_router
from flowweave.modules.agent_workspaces.presentation.router import router as agent_workspaces_router
from flowweave.modules.cases.application import native_tools
from flowweave.modules.cases.application.materials import is_native_artifact_request
from flowweave.modules.cases.application.native_tools import FLOWS as CASE_FLOW_TOOL_CONTRACT
from flowweave.modules.cases.application.native_tools import (
    MATERIALS as CASE_MATERIAL_TOOL_CONTRACT,
)
from flowweave.modules.cases.presentation.router import router as cases_router
from flowweave.modules.cases.presentation.tools_mcp import MCP_PATH as CASE_MCP_PATH
from flowweave.modules.cases.presentation.tools_mcp import router as case_tools_mcp_router
from flowweave.modules.catalog.presentation.router import router as catalog_router
from flowweave.modules.conversations.presentation.router import router as conversations_router
from flowweave.modules.credentials.presentation.router import router as credentials_router
from flowweave.modules.environments.presentation.router import router as environments_router
from flowweave.modules.event_automations.presentation.router import (
    router as event_automations_router,
)
from flowweave.modules.flows.presentation.router import router as flows_router
from flowweave.modules.model_providers.presentation.router import router as providers_router
from flowweave.modules.personal_assistant.application import memory_integration
from flowweave.modules.personal_assistant.presentation.memory_mcp import (
    router as personal_memory_mcp_router,
)
from flowweave.modules.personal_assistant.presentation.router import (
    router as personal_assistant_router,
)
from flowweave.modules.response_spaces.presentation.feishu_callback import (
    callback_path as response_callback_path,
)
from flowweave.modules.response_spaces.presentation.feishu_callback import (
    router as response_callback_router,
)
from flowweave.modules.response_spaces.presentation.feishu_connections import (
    router as response_feishu_connections_router,
)
from flowweave.modules.response_spaces.presentation.handler_mcp import (
    MCP_PATH as RESPONSE_HANDLER_MCP_PATH,
)
from flowweave.modules.response_spaces.presentation.handler_mcp import (
    router as response_handler_tools_router,
)
from flowweave.modules.response_spaces.presentation.ingest import (
    router as response_space_ingest_router,
)
from flowweave.modules.response_spaces.presentation.issues import router as response_issues_router
from flowweave.modules.response_spaces.presentation.spaces import router as response_spaces_router
from flowweave.modules.response_spaces.presentation.tools_mcp import (
    MCP_PATH as RESPONSE_MCP_PATH,
)
from flowweave.modules.response_spaces.presentation.tools_mcp import (
    router as response_tools_router,
)
from flowweave.modules.response_spaces.presentation.triage import router as response_triage_router
from flowweave.modules.response_spaces.presentation.triggers import (
    router as response_space_triggers_router,
)
from flowweave.modules.runs.presentation.router import artifact_content_router
from flowweave.modules.runs.presentation.router import router as runs_router
from flowweave.modules.users.application import service as users
from flowweave.modules.users.application.audit import AuditRecord
from flowweave.modules.users.application.security import (
    FLOWWEAVE_USER_ID,
    bind_principal,
    reset_principal,
    tenant_user,
)
from flowweave.modules.users.presentation.router import router as users_router
from flowweave.runtime.dependencies import bind_runtime, reset_runtime
from flowweave.shared.artifact_store import bind_artifact_store, reset_artifact_store
from flowweave.shared.browser_preview import PREVIEW_PATH, PREVIEW_RESPONSE_HEADERS, read_preview
from flowweave.shared.errors import DomainError
from flowweave.shared.http import require_agent_session_access, require_authenticated_connection
from flowweave.shared.observability import bind_metrics, reset_metrics
from flowweave.shared.plugin_resolver import bind_plugin_resolver, reset_plugin_resolver
from flowweave.shared.read_diagnostics import (
    bind_read_request_id,
    canonical_request_id,
    failure_code,
    reset_read_request_id,
)
from flowweave.shared.sandbox import bind_sandbox, reset_sandbox
from flowweave.shared.secret_redaction import SecretRedactionFilter, redact_secret_text
from flowweave.shared.settings import bind_settings, reset_settings

logger = logging.getLogger(__name__)
_SLOW_REQUEST_SECONDS = 1.0
_MESSAGE_BINDING_PATH = re.compile(
    r"^/api/v1/(?:agent-workspaces/[^/]+/conversations|flow-runs/[^/]+/node-attempts/[^/]+/agent-sessions)/(?P<binding_id>[^/]+)/messages(?:/|$)"
)
_CONVERSATION_MUTATION_PATH = re.compile(
    r"^/api/v1/(?:agent-workspaces/[^/]+/conversations|flow-runs/[^/]+/node-attempts/[^/]+/agent-sessions)/(?P<binding_id>[^/]+)/(?P<action>messages(?:/[^/]+/rerun)?|pending-confirmation/decision|model|condense|interrupt|resume)/?$"
)
_CONVERSATION_PATH = re.compile(
    r"^/api/v1/(?:agent-workspaces/[^/]+/conversations|flow-runs/[^/]+/node-attempts/[^/]+/agent-sessions)/(?P<binding_id>[^/]+)/?$"
)
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _conversation_mutation_binding_id(method: str, path: str) -> str | None:
    if method in _READ_METHODS:
        return None
    match = _CONVERSATION_MUTATION_PATH.match(path)
    if match is not None:
        return match.group("binding_id")
    if method == "DELETE":
        match = _CONVERSATION_PATH.match(path)
        return match.group("binding_id") if match is not None else None
    return None


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    scope: str
    subject: str
    limit: int
    error_code: str
    error_message: str


def _rate_limit_policy(method: str, path: str, user_id: str, settings: Settings) -> RateLimitPolicy:
    message_match = _MESSAGE_BINDING_PATH.match(path)
    # Submission status reads are read-budgeted; they must not consume sends.
    if message_match is not None and method not in _READ_METHODS:
        return RateLimitPolicy(
            scope="conversation",
            subject=f"{user_id}:{message_match.group('binding_id')}",
            limit=settings.rate_limit_conversation_messages_per_minute,
            error_code="CONVERSATION_RATE_LIMITED",
            error_message="该会话发送过于频繁，请稍后重试",
        )
    if method in _READ_METHODS:
        return RateLimitPolicy(
            scope="read",
            subject=user_id,
            limit=settings.rate_limit_read_requests_per_minute,
            error_code="READ_RATE_LIMITED",
            error_message="页面刷新请求过于频繁，请稍后重试",
        )
    return RateLimitPolicy(
        scope="user",
        subject=user_id,
        limit=settings.rate_limit_user_requests_per_minute,
        error_code="RATE_LIMITED",
        error_message="操作过于频繁，请稍后重试",
    )


def error_body(code: str, message: str, request_id: str, details: object = None) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
            "request_id": request_id,
        }
    }


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "") or uuid4())


def _metric_route(request: Request) -> str:
    route = request.scope.get("route")
    return str(getattr(route, "path", "") or "unmatched")


def create_app(settings: Settings | None = None) -> FastAPI:
    configured = settings or Settings()
    container = build_container(configured, role="api")
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, SecretRedactionFilter) for item in access_logger.filters):
        access_logger.addFilter(SecretRedactionFilter())

    async def _install_platform_mcps(container: Container, configured: Settings) -> None:
        """Publish the platform-managed Case MCP versions; never block startup on failure."""

        if not configured.platform_mcp_base_url:
            return
        settings_token = bind_settings(container.settings)
        store_token = bind_artifact_store(container.artifact_store)
        try:
            with tenant_user(FLOWWEAVE_USER_ID):
                async with container.database.session() as session:
                    await session.run_sync(native_tools.ensure_installed)
                    await session.run_sync(memory_integration.ensure_installed)
                    await session.commit()
        except Exception:  # noqa: BLE001 - a bad base URL must not take the API down
            logging.getLogger(__name__).exception("Platform MCP installation failed")
        finally:
            reset_artifact_store(store_token)
            reset_settings(settings_token)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.container = container
        await container.rate_limiter.start()
        async with container.database.session() as session:
            await session.run_sync(
                lambda db: users.ensure_builtin_users(
                    db,
                    admin_password=configured.flowweave_admin_password,
                    user_password=configured.flowweave_user_password,
                )
            )
            await session.commit()
        await _install_platform_mcps(container, configured)
        container.audit_writer.start()
        try:
            yield
        finally:
            await container.close()

    app = FastAPI(title="FlowWeave Platform API", version="1.0.0", lifespan=lifespan)
    app.state.container = container

    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = _request_id(request)
        request.state.request_id = request_id
        started_at = monotonic()
        principal = None
        preview = None
        if PREVIEW_PATH.match(request.url.path):
            try:
                preview_settings_token = bind_settings(configured)
                try:
                    preview = read_preview(request.url.path)
                finally:
                    reset_settings(preview_settings_token)
                if request.method not in {"GET", "OPTIONS"}:
                    raise DomainError("AGENT_BROWSER_PREVIEW_READ_ONLY", "预览仅支持读取", 405)
            except DomainError as exc:
                return JSONResponse(
                    status_code=exc.status,
                    content=error_body(exc.code, exc.message, request_id),
                )
        case_artifact_request = is_native_artifact_request(
            request.url.path, request.method, request.headers.get("authorization", "")
        )
        if (
            not case_artifact_request
            and request.url.path.startswith("/api/v1/")
            and request.url.path
            not in {
                RESPONSE_HANDLER_MCP_PATH,
                RESPONSE_MCP_PATH,
                MCP_PATH,
                CASE_MCP_PATH,
                CASE_FLOW_TOOL_CONTRACT.path,
                CASE_MATERIAL_TOOL_CONTRACT.path,
            }
            and not native_launcher_path(request.url.path)
        ):
            async with container.database.session() as auth_session:
                principal = await auth_session.run_sync(
                    lambda db: (
                        users.authenticate_session_digest(db, preview.session_digest)
                        if preview is not None
                        else users.authenticate(db, request.cookies.get(users.SESSION_COOKIE))
                    )
                )
                if preview is not None and principal is not None:
                    if preview.user_id != principal.user_id:
                        principal = None
                if principal is not None:
                    await auth_session.commit()
                else:
                    await auth_session.rollback()
        request.state.browser_preview = preview
        is_public = (
            response_callback_path(request.url.path, request.method)
            or request.url.path.startswith("/health")
            or request.url.path.startswith("/internal/admin-control/")
            or case_artifact_request
            or request.url.path
            in {
                RESPONSE_HANDLER_MCP_PATH,
                RESPONSE_MCP_PATH,
                MCP_PATH,
                CASE_MCP_PATH,
                CASE_FLOW_TOOL_CONTRACT.path,
                CASE_MATERIAL_TOOL_CONTRACT.path,
            }
            or native_launcher_path(request.url.path)
            or request.url.path
            in {
                "/api/v1/auth/login",
                "/api/v1/auth/logout",
                "/api/v1/auth/me",
                "/metrics",
            }
        )
        if principal is None and not is_public:
            return JSONResponse(
                status_code=401,
                content=error_body("AUTHENTICATION_REQUIRED", "请先登录", request_id),
                headers={"X-Request-ID": request_id},
            )
        if principal is not None:
            policy = _rate_limit_policy(
                request.method, request.url.path, principal.user_id, container.settings
            )
            decision = await container.rate_limiter.allow(
                policy.scope,
                policy.subject,
                limit=policy.limit,
                window_seconds=60,
            )
            if not decision.allowed:
                return JSONResponse(
                    status_code=429,
                    content=error_body(policy.error_code, policy.error_message, request_id),
                    headers={"Retry-After": "60", "X-Request-ID": request_id},
                )
        principal_token = bind_principal(principal)
        metrics_token = bind_metrics(container.metrics)
        settings_token = bind_settings(container.settings)
        runtime_token = bind_runtime(container.runtime)
        store_token = bind_artifact_store(container.artifact_store)
        resolver_token = bind_plugin_resolver(container.plugin_resolver)
        sandbox_token = bind_sandbox(container.sandbox)
        try:
            mutation_binding_id = _conversation_mutation_binding_id(
                request.method, request.url.path
            )
            if mutation_binding_id is not None and principal is not None:
                await container.conversation_hydration_cache.invalidate_binding(
                    principal.user_id,
                    mutation_binding_id,
                )
            response = await call_next(request)
            if preview is not None:
                # Authorized opaque-origin previews must also be able to read
                # errors such as a bounded transport's 413 response.
                response.headers.update(PREVIEW_RESPONSE_HEADERS)
            response.headers["X-Request-ID"] = request_id
            audit_principal = principal or getattr(request.state, "audit_principal", None)
            if audit_principal is not None and request.url.path.startswith("/api/v1/"):
                matched_route = request.scope.get("route")
                container.audit_writer.submit(
                    AuditRecord(
                        user_id=audit_principal.user_id,
                        username=audit_principal.username,
                        request_id=request_id,
                        method=request.method,
                        route=(
                            matched_route.path
                            if matched_route is not None
                            else redact_secret_text(request.url.path)
                        ),
                        status_code=response.status_code,
                        duration_ms=max(0, int((monotonic() - started_at) * 1000)),
                        client_ip=request.client.host if request.client else None,
                    )
                )
            return response
        finally:
            reset_principal(principal_token)
            reset_metrics(metrics_token)
            reset_sandbox(sandbox_token)
            reset_plugin_resolver(resolver_token)
            reset_artifact_store(store_token)
            reset_runtime(runtime_token)
            reset_settings(settings_token)

    async def domain_error(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, DomainError):
            raise exc
        if exc.status >= 500:
            code, category = failure_code(exc)
            logger.warning(
                "API request failed request_id=%s route=%s status=%d error_code=%s category=%s",
                _request_id(request),
                _metric_route(request),
                exc.status,
                code,
                category,
            )
        return JSONResponse(
            status_code=exc.status,
            content=error_body(exc.code, exc.message, _request_id(request), exc.details),
        )

    async def validation_error(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, RequestValidationError):
            raise exc
        return JSONResponse(
            status_code=422,
            content=error_body(
                "INVALID_COMMAND",
                "Request validation failed",
                _request_id(request),
                {"errors": jsonable_encoder(exc.errors())},
            ),
        )

    async def integrity_error(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, IntegrityError):
            raise exc
        diagnostic = getattr(getattr(exc, "orig", None), "diag", None)
        constraint = getattr(diagnostic, "constraint_name", None)
        if constraint in {"flow_definitions_name_key", "uq_flow_definition_owner_name"}:
            code = "FLOW_NAME_CONFLICT"
            message = "流程名称已存在，请使用其他名称。"
        elif constraint in {
            "uq_asset_active_directory_name",
            "uq_asset_owner_directory_name",
        }:
            code = "NODE_ASSET_NAME_CONFLICT"
            message = "当前目录已存在同名节点资产，请使用其他名称。"
        else:
            code = "DATA_CONFLICT"
            message = "提交的数据与现有记录冲突，请检查是否存在重名或重复关联。"
        return JSONResponse(
            status_code=409,
            content=error_body(code, message, _request_id(request)),
        )

    async def data_error(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, DataError):
            raise exc
        request_id = _request_id(request)
        logger.warning(
            "database data error method=%s path=%s request_id=%s",
            request.method,
            redact_secret_text(request.url.path),
            request_id,
            exc_info=exc,
        )
        return JSONResponse(
            status_code=422,
            content=error_body(
                "DATA_INVALID",
                "提交的数据格式、长度或取值无效，请检查后重试。",
                request_id,
            ),
            headers={"X-Request-ID": request_id},
        )

    async def http_error(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, StarletteHTTPException):
            raise exc
        request_id = _request_id(request)
        if exc.status_code == 404:
            code = "ROUTE_NOT_FOUND"
            message = "请求的接口不存在。"
        elif exc.status_code == 405:
            code = "METHOD_NOT_ALLOWED"
            message = "当前接口不支持该请求方法。"
        else:
            code = "HTTP_ERROR"
            message = "请求无法处理。"
        headers = dict(exc.headers or {})
        headers["X-Request-ID"] = request_id
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(code, message, request_id, {"status": exc.status_code}),
            headers=headers,
        )

    async def unhandled_error(request: Request, exc: Exception) -> Response:
        request_id = _request_id(request)
        code, category = failure_code(exc)
        logger.error(
            "unhandled API exception method=%s route=%s request_id=%s error_code=%s category=%s",
            request.method,
            _metric_route(request),
            request_id,
            code,
            category,
            # Exception strings/tracebacks can include private URLs, SQL or parameters.
            # Correlate the safe code with the read lane instead of formatting them.
        )
        return JSONResponse(
            status_code=500,
            content=error_body(
                "INTERNAL_SERVER_ERROR",
                "服务器处理请求时发生异常，请使用请求标识联系管理员。",
                request_id,
            ),
            headers={"X-Request-ID": request_id},
        )

    async def liveness() -> dict[str, str]:
        return {"status": "ok"}

    async def readiness(request: Request) -> dict[str, str]:
        active: Container = request.app.state.container
        await active.database.ping()
        return {"status": "ready"}

    async def health() -> dict[str, str]:
        return {"status": "ok"}

    async def metrics(request: Request) -> PlainTextResponse:
        active: Container = request.app.state.container
        for pool_name, values in active.database.pool_metrics().items():
            for metric_name, value in values.items():
                active.metrics.gauge(
                    "flowweave_database_pool_connections",
                    value,
                    pool=pool_name,
                    state=metric_name,
                )
        return PlainTextResponse(active.metrics.render(), media_type="text/plain; version=0.0.4")

    async def slow_request_logging(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.request_id = canonical_request_id(request.headers.get("X-Request-ID"))
        diagnostic_token = bind_read_request_id(request.state.request_id)
        started_at = monotonic()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration = monotonic() - started_at
            container.metrics.increment(
                "flowweave_http_requests_total",
                method=request.method,
                route=_metric_route(request),
                status=status_code,
            )
            container.metrics.observe_request(
                request.method,
                _metric_route(request),
                status_code,
                duration,
            )
            if duration >= _SLOW_REQUEST_SECONDS:
                route_path = _metric_route(request)
                logger.warning(
                    "slow API request method=%s route=%s status=%d duration_ms=%d request_id=%s",
                    request.method,
                    route_path,
                    status_code,
                    int(duration * 1000),
                    _request_id(request),
                )
            reset_read_request_id(diagnostic_token)

    app.middleware("http")(request_context)
    app.middleware("http")(slow_request_logging)
    app.add_exception_handler(DomainError, domain_error)
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(IntegrityError, integrity_error)
    app.add_exception_handler(DataError, data_error)
    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(Exception, unhandled_error)
    app.add_api_route("/health/live", liveness, methods=["GET"])
    app.add_api_route("/health/ready", readiness, methods=["GET"])
    app.add_api_route("/health", health, methods=["GET"])
    app.add_api_route("/metrics", metrics, methods=["GET"])
    app.include_router(response_handler_tools_router)
    app.include_router(response_tools_router)
    app.include_router(response_callback_router, prefix="/api/v1")
    app.include_router(users_router, prefix="/api/v1")
    app.include_router(admin_control_router)
    app.include_router(history_mcp_router)
    app.include_router(personal_memory_mcp_router)
    app.include_router(child_launcher_router)
    app.include_router(case_tools_mcp_router)
    app.include_router(artifact_content_router, prefix="/api/v1")

    app.include_router(
        agent_workspaces_router,
        prefix="/api/v1",
        dependencies=[
            Depends(require_authenticated_connection),
            Depends(require_agent_session_access),
        ],
    )

    for router in (
        agent_sessions_router,
        child_sessions_router,
        catalog_router,
        cases_router,
        environments_router,
        event_automations_router,
        providers_router,
        personal_assistant_router,
        response_feishu_connections_router,
        response_issues_router,
        response_triage_router,
        response_spaces_router,
        response_space_triggers_router,
        response_space_ingest_router,
        flows_router,
        runs_router,
        conversations_router,
        credentials_router,
    ):
        app.include_router(
            router,
            prefix="/api/v1",
            dependencies=[Depends(require_authenticated_connection)],
        )
    return app

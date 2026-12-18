"""Validate response HTTP registration without database or Runtime fixtures."""

from fastapi import FastAPI

from flowweave.modules.response_spaces.presentation.triggers import router


def test_trigger_deletion_routes_register_without_response_bodies():
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    schema = app.openapi()
    for path in (
        "/api/v1/response-spaces/{space_id}/triggers/{trigger_id}",
        "/api/v1/response-spaces/{space_id}/webhook-secrets/{secret_id}",
    ):
        response = schema["paths"][path]["delete"]["responses"]["204"]
        assert "content" not in response

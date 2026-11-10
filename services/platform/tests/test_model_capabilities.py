from __future__ import annotations

from flowweave.modules.model_providers.application import service
from flowweave.modules.users.application.security import (
    FLOWWEAVE_USER_ID,
    USER_USER_ID,
    tenant_user,
)
from flowweave.runtime.request import runtime_provider
from flowweave.shared.settings import settings_context


def test_global_vision_is_deduplicated_and_used_by_each_provider(
    client, user_client, settings, db_session_factory
):
    providers = []
    for owner, api_client, extra_model in (
        (FLOWWEAVE_USER_ID, client, "gpt-5.6-terra"),
        (USER_USER_ID, user_client, "vendor/DeepSeek-R1"),
    ):
        result = api_client.post(
            "/api/v1/model-providers",
            json={
                "name": "My provider",
                "base_url": "https://models.example.test/v1",
                "api_key": "test-key",
                "models": [
                    {"model_name": "vendor/shared-model", "is_default": True},
                    {"model_name": extra_model},
                ],
            },
        )
        assert result.status_code == 201, result.text
        provider_id = result.json()["id"]
        providers.append((owner, provider_id))
        with settings_context(settings), tenant_user(owner), db_session_factory() as db:
            service.mark_provider_connection_state(db, provider_id, "CONNECTED")

    catalog = "/api/v1/model-capabilities"
    settings_path = f"{catalog}/vision"
    assert user_client.get(catalog).status_code == 403
    assert (
        user_client.put(
            settings_path,
            json={
                "model_name": "vendor/shared-model",
                "supports_vision": False,
            },
        ).status_code
        == 403
    )
    assert [p["id"] for p in user_client.get("/api/v1/model-providers").json()] == [providers[1][1]]

    catalog_response = client.get(catalog)
    assert catalog_response.status_code == 200, catalog_response.text
    models = catalog_response.json()
    assert [(m["model_name"], m["supports_vision"], m["customized"]) for m in models] == [
        ("gpt-5.6-terra", True, False),
        ("vendor/DeepSeek-R1", False, False),
        ("vendor/shared-model", True, False),
    ]

    for override, effective in [(False, False), (True, True), (None, True)]:
        payload = {"model_name": "vendor/shared-model", "supports_vision": override}
        updated = client.put(settings_path, json=payload)
        assert updated.status_code == 200, updated.text
        expected = {
            "model_name": "vendor/shared-model",
            "supports_vision": effective,
            "default_supports_vision": True,
            "customized": override is not None,
        }
        assert updated.json() == expected
        assert expected in client.get(catalog).json()
        for owner, provider_id in providers:
            node = {"asset": {"executor": {"model_provider_id": provider_id}}}
            with settings_context(settings), tenant_user(owner), db_session_factory() as db:
                assert runtime_provider(db, node).supports_vision is effective

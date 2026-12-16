from types import SimpleNamespace

from flowweave_admin_metrics import alerts


def _settings(**overrides):
    base = {
        "admin_alert_feishu_webhook": "https://example.invalid/hook",
        "admin_alert_cpu_percent_threshold": 90.0,
        "admin_alert_memory_percent_threshold": 90.0,
        "admin_alert_consecutive_samples": 2,
        "admin_metrics_request_timeout_seconds": 5.0,
        "agent_workspace_runtime_memory": "4g",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _observations(*, memory: int, limit: str = "4 GB") -> dict:
    return {
        "managed_resources": [
            {
                "kind": "agent-runtime",
                "resource_name": "fw-sbx-agent-demo",
                "usage": {"memory_usage_bytes": memory, "memory_limit": limit},
            }
        ]
    }


def test_memory_alert_requires_consecutive_samples_and_deduplicates(monkeypatch):
    sent = []
    monkeypatch.setattr(
        alerts.RuntimeUsageAlertNotifier,
        "_notify",
        lambda self, title, detail: sent.append(title) or True,
    )
    notifier = alerts.RuntimeUsageAlertNotifier(_settings())
    saturated = _observations(memory=3_900_000_000)
    assert notifier.evaluate(saturated) == []
    assert notifier.evaluate(saturated) == ["RUNTIME:fw-sbx-agent-demo:memory"]
    assert notifier.evaluate(saturated) == []
    assert len(sent) == 1


def test_alert_rearms_after_usage_recovers(monkeypatch):
    sent = []
    monkeypatch.setattr(
        alerts.RuntimeUsageAlertNotifier,
        "_notify",
        lambda self, title, detail: sent.append(title) or True,
    )
    notifier = alerts.RuntimeUsageAlertNotifier(_settings(admin_alert_consecutive_samples=1))
    saturated = _observations(memory=3_900_000_000)
    assert notifier.evaluate(saturated) == ["RUNTIME:fw-sbx-agent-demo:memory"]
    assert notifier.evaluate(_observations(memory=500_000_000)) == []
    assert notifier.evaluate(saturated) == ["RUNTIME:fw-sbx-agent-demo:memory"]
    assert len(sent) == 2


def test_no_webhook_means_no_delivery(monkeypatch):
    posted = []
    monkeypatch.setattr(
        alerts.httpx, "Client", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError())
    )
    notifier = alerts.RuntimeUsageAlertNotifier(
        _settings(admin_alert_feishu_webhook="", admin_alert_consecutive_samples=1)
    )
    assert notifier.evaluate(_observations(memory=3_900_000_000)) == []
    assert posted == []


def test_memory_limit_units_parse():
    assert alerts._memory_limit_bytes("4 GB") == 4_000_000_000
    assert alerts._memory_limit_bytes("512MB") == 512_000_000
    assert alerts._memory_limit_bytes("4g") == 4 * 1024**3
    assert alerts._memory_limit_bytes("garbage") is None
    assert alerts._memory_limit_bytes(4096) is None

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from flowweave_admin_metrics.settings import Settings

logger = logging.getLogger(__name__)

_MEMORY_LIMIT_SCALE = {"B": 1, "KB": 1_000, "MB": 1_000_000, "GB": 1_000_000_000}
_BINARY_MEMORY_LIMIT_SCALE = {
    "K": 1024,
    "KI": 1024,
    "M": 1024**2,
    "MI": 1024**2,
    "G": 1024**3,
    "GI": 1024**3,
    "T": 1024**4,
    "TI": 1024**4,
}


@dataclass
class _Streak:
    consecutive: int = 0
    notified: bool = False


class RuntimeUsageAlertNotifier:
    """Notify Feishu once per sustained high-usage episode.

    A subject must exceed the threshold for ``admin_alert_consecutive_samples``
    consecutive samples before a message is sent, and the same alert key is not
    repeated until usage falls back below the threshold.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._streaks: dict[str, _Streak] = {}

    def evaluate(self, observations: dict[str, Any]) -> list[str]:
        triggered: list[str] = []
        seen: set[str] = set()
        for scope, subject, usage in _usages(observations):
            for key, title, detail in self._breaches(scope, subject, usage):
                seen.add(key)
                streak = self._streaks.setdefault(key, _Streak())
                streak.consecutive += 1
                if (
                    not streak.notified
                    and streak.consecutive >= self._settings.admin_alert_consecutive_samples
                ):
                    streak.notified = True
                    if self._notify(title, detail):
                        triggered.append(key)
        for key, streak in self._streaks.items():
            if key not in seen:
                streak.consecutive = 0
                streak.notified = False
        return triggered

    def _breaches(
        self, scope: str, subject: str, usage: dict[str, Any]
    ) -> list[tuple[str, str, str]]:
        result: list[tuple[str, str, str]] = []
        settings = self._settings
        cpu = _number(usage.get("cpu_usage_percent"))
        if cpu is not None and cpu >= settings.admin_alert_cpu_percent_threshold:
            result.append(
                (
                    f"{scope}:{subject}:cpu",
                    f"FlowWeave {scope} {subject} CPU 使用率偏高",
                    f"当前 {cpu:.1f}%，阈值 {settings.admin_alert_cpu_percent_threshold:.1f}%",
                )
            )
        memory = _number(usage.get("memory_usage_bytes"))
        limit = _memory_limit_bytes(
            usage.get("memory_limit") or self._settings.agent_workspace_runtime_memory
        )
        if memory is not None and limit:
            percent = memory / limit * 100
            if percent >= settings.admin_alert_memory_percent_threshold:
                result.append(
                    (
                        f"{scope}:{subject}:memory",
                        f"FlowWeave {scope} {subject} 内存使用率偏高",
                        (
                            f"当前 {percent:.1f}%（{_gib(memory)} / {_gib(limit)} GiB），阈值 "
                            f"{settings.admin_alert_memory_percent_threshold:.1f}%"
                        ),
                    )
                )
        return result

    def _notify(self, title: str, detail: str) -> bool:
        webhook = self._settings.admin_alert_feishu_webhook
        if not webhook:
            return False
        text = f"【FlowWeave 告警】{title}\n{detail}"
        timeout = self._settings.admin_metrics_request_timeout_seconds
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(
                    webhook,
                    json={"msg_type": "text", "content": {"text": text}},
                )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError):
            logger.exception("Feishu alert delivery failed")
            return False
        if not isinstance(body, dict) or body.get("code") not in (0, None):
            code = body.get("code") if isinstance(body, dict) else None
            logger.warning("Feishu alert rejected code=%s", code)
            return False
        return True


def _usages(observations: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    result: list[tuple[str, str, dict[str, Any]]] = []
    for item in observations.get("services", []):
        if isinstance(item, dict) and isinstance(item.get("usage"), dict):
            result.append(("SERVICE", str(item.get("service") or "unknown"), item["usage"]))
    for item in observations.get("managed_resources", []):
        if isinstance(item, dict) and isinstance(item.get("usage"), dict):
            subject = str(item.get("resource_name") or item.get("resource_id") or "unknown")
            result.append(("RUNTIME", subject, item["usage"]))
    return result


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _memory_limit_bytes(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    if " " in normalized:
        numeric, _, unit = normalized.partition(" ")
    else:
        index = next(
            (position for position, char in enumerate(normalized) if not char.isdigit()),
            len(normalized),
        )
        numeric, unit = normalized[:index], normalized[index:]
        if not numeric or not unit:
            return None
    normalized_unit = unit.upper()
    try:
        scale = _MEMORY_LIMIT_SCALE.get(normalized_unit) or _BINARY_MEMORY_LIMIT_SCALE[
            normalized_unit.removesuffix("B")
        ]
        return float(numeric) * scale
    except (KeyError, ValueError):
        return None


def _gib(value: float) -> str:
    return f"{value / (1024**3):.2f}"

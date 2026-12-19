"""Worker-only, durable and bounded Provider collection operations."""

import fcntl
import hashlib
import os
import threading
from dataclasses import asdict
from pathlib import Path

from flowweave.modules.response_spaces.infrastructure.cli_collector import (
    canonical_event,
    source_identity,
)
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool
from flowweave.modules.response_spaces.infrastructure.collector_target import (
    consume_collector_source,
)
from flowweave.shared.errors import DomainError


def collect_cycle(provider, resource, *, app_id: str, timeout_seconds: int = 60):
    """Persist source events before returning; reads never acknowledge records.

    Application identity is an operator-pinned source binding. This operation
    does not discover credentials, change CLI configuration, or stop another
    application's subscription. Worker must independently validate destinations.
    """
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 60:
        raise ValueError("Invalid Provider collection duration")
    root, key = _queue_location(provider.settings, app_id)
    # O_NOFOLLOW prevents a replaced lock file from redirecting Provider writes.
    descriptor = os.open(root / (key + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DomainError("RESPONSE_COLLECTOR_BUSY", "采集应用正在处理上一批", 409) from None
        with_spool = CliSpool(root / (key + ".sqlite3"))
        try:
            pending = with_spool.pending(100)
            if pending:
                return {"listener": None, "events": pending}

            def persist(event):
                payload = canonical_event(event)
                with_spool.append(source_identity(payload), payload)

            verify_cli_application(provider, resource, app_id=app_id)
            marker = root / (key + ".active")
            try:
                marker_fd = os.open(
                    marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
                )
            except FileExistsError:
                raise DomainError(
                    "RESPONSE_COLLECTOR_FENCE_REQUIRED", "上次采集进程停止状态尚未确认", 409
                ) from None
            try:
                os.fsync(marker_fd)
            finally:
                os.close(marker_fd)
            _sync_directory(root)
            # Any ambiguous failure leaves the marker intact, including a
            # Provider crash. Never infer remote termination from lock release.
            result = consume_collector_source(
                provider,
                resource,
                persist,
                threading.Event(),
                environment_version_id=provider.settings.response_workspace_environment_version_id,
                timeout_seconds=timeout_seconds,
            )
            # consume() returns only after the exact supervised Docker exec has
            # exited and been reaped. Its nonzero startup result is safe to clear;
            # ambiguous exceptions and unconfirmed remote child termination raise
            # before this point and deliberately retain the marker.
            marker.unlink()
            _sync_directory(root)
            return {"listener": asdict(result), "events": with_spool.pending(100)}
        finally:
            with_spool.close()


def _queue_location(settings, app_id):
    if not settings.response_collector_app_id or app_id != settings.response_collector_app_id:
        raise DomainError("RESPONSE_COLLECTOR_APP_MISMATCH", "采集应用未绑定", 409)
    root = Path(settings.response_collector_spool_root)
    if (
        not str(settings.response_collector_spool_root)
        or not root.is_absolute()
        or root.is_symlink()
        or not root.is_dir()
        or root.stat().st_mode & 0o077
    ):
        raise DomainError("RESPONSE_COLLECTOR_STORAGE_REQUIRED", "采集持久目录不可用", 409)
    key = hashlib.sha256((settings.sandbox_manager_scope + ":" + app_id).encode()).hexdigest()
    return root, key


def acknowledge_events(provider, *, app_id: str, sequences: list[int]):
    """Explicit Worker ACK, serialized with collection; no source process starts."""
    if (
        not isinstance(sequences, list)
        or len(sequences) > 100
        or any(type(value) is not int or value < 1 for value in sequences)
    ):
        raise ValueError("Invalid source acknowledgement")
    root, key = _queue_location(provider.settings, app_id)
    descriptor = os.open(root / (key + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DomainError("RESPONSE_COLLECTOR_BUSY", "采集应用正在处理上一批", 409) from None
        spool = CliSpool(root / (key + ".sqlite3"))
        try:
            spool.acknowledge(sequences)
        finally:
            spool.close()
    return {"acknowledged": True}


def _sync_directory(root: Path) -> None:
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def verify_cli_application(provider, resource, *, app_id: str) -> None:
    """Read only CLI status; never collect from an implicitly selected app."""
    import json
    import subprocess

    from flowweave.modules.response_spaces.infrastructure.collector_target import (
        collector_execution_prefix,
    )

    prefix = collector_execution_prefix(
        provider,
        resource,
        environment_version_id=provider.settings.response_workspace_environment_version_id,
    )
    profile = getattr(provider.settings, "response_collector_cli_profile", "")
    profile_args = ["--profile", profile] if isinstance(profile, str) and profile else []
    try:
        result = subprocess.run(
            [*prefix, "lark-cli", *profile_args, "event", "status", "--current", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        value = json.loads(result.stdout)
        apps = value.get("apps") if isinstance(value, dict) else None
        valid = (
            result.returncode == 0
            and isinstance(apps, list)
            and len(apps) == 1
            and isinstance(apps[0], dict)
            and apps[0].get("app_id") == app_id
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        valid = False
    if not valid:
        raise DomainError(
            "RESPONSE_COLLECTOR_APP_IDENTITY_MISMATCH",
            "终端 CLI 应用与响应空间采集绑定不一致，无法启动订阅",
            409,
        )

"""Bounded lark-cli event subprocess with an explicit readiness contract.

The caller supplies an already-authorized container execution argv. Credentials
remain in the selected container's CLI HOME; this module never reads them.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any

from flowweave.modules.response_spaces.infrastructure.cli_events import parse_cli_message

READY = "[event] ready event_key=im.message.receive_v1"


class ConsumerShutdownUnconfirmed(Exception):
    """The consumer may still be alive; automatic restart would duplicate it."""


@dataclass(frozen=True)
class ListenerResult:
    ready: bool
    received: int
    exit_code: int
    reason: str


def consume(
    execution_prefix: Sequence[str],
    deliver: Callable[[dict[str, Any]], None],
    stop: threading.Event,
    *,
    timeout_seconds: int = 60,
    startup_seconds: float = 30,
    supervised: bool = False,
    cli_profile: str = "",
) -> ListenerResult:
    if not execution_prefix or not 1 <= timeout_seconds <= 300:
        raise ValueError("Invalid listener execution bounds")
    # Cancellation may race with a supervisor retry or backlog replay. Do not
    # start a new remote subscription after its owning Worker has stopped.
    if stop.is_set():
        return ListenerResult(False, 0, 0, "STOPPED")
    import re

    if (
        not isinstance(cli_profile, str)
        or re.fullmatch(r"[A-Za-z0-9_.-]{0,100}", cli_profile) is None
    ):
        raise ValueError("Invalid collector CLI profile")
    profile_args = ["--profile", cli_profile] if cli_profile else []
    argv = [
        *execution_prefix,
        "lark-cli",
        *profile_args,
        "event",
        "consume",
        "im.message.receive_v1",
        "--as",
        "bot",
        "--timeout",
        f"{timeout_seconds}s",
    ]
    if supervised:
        from flowweave.modules.response_spaces.infrastructure.collector_process import (
            REMOTE_COLLECTOR_SUPERVISOR,
        )

        argv = [
            *execution_prefix,
            "/runtime/.venv/bin/python",
            "-u",
            "-c",
            REMOTE_COLLECTOR_SUPERVISOR,
            str(timeout_seconds),
            cli_profile,
        ]
    # No shell interpolation, app secrets or raw event logging.
    process = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="strict",
        bufsize=1,
    )
    messages: queue.Queue[tuple[str, str | None]] = queue.Queue(maxsize=200)
    closing = threading.Event()
    ready_signal = threading.Event()

    def pump(name: str, stream: Any) -> None:
        try:
            while not closing.is_set():
                line = stream.readline(262_145)
                if not line:
                    break
                if name == "stderr" and line.strip() == READY:
                    ready_signal.set()
                # Never silently drop an event when the parent falls behind.
                if len(line) > 262_144:
                    line = "__oversized__"
                while not closing.is_set():
                    try:
                        messages.put((name, line), timeout=0.1)
                        break
                    except queue.Full:
                        continue
        except (UnicodeError, OSError):
            while not closing.is_set():
                try:
                    messages.put(("reader_error", None), timeout=0.1)
                    break
                except queue.Full:
                    continue
        finally:
            stream.close()

    threads = [
        threading.Thread(target=pump, args=(name, stream), daemon=True)
        for name, stream in [("stdout", process.stdout), ("stderr", process.stderr)]
    ]
    for thread in threads:
        thread.start()
    started, ready, received = monotonic(), False, 0
    reason = "EXITED"
    try:
        while True:
            if stop.is_set():
                reason = "STOPPED"
                break
            if not ready and monotonic() - started > startup_seconds:
                reason = "STARTUP_TIMEOUT"
                break
            if monotonic() - started > timeout_seconds + startup_seconds + 10:
                reason = "PROCESS_TIMEOUT"
                break
            try:
                source, line = messages.get(timeout=0.1)
            except queue.Empty:
                if (
                    process.poll() is not None
                    and not any(t.is_alive() for t in threads)
                    and messages.empty()
                ):
                    break
                continue
            if source == "reader_error":
                raise RuntimeError("CLI output could not be decoded or read")
            if source == "stderr":
                if line and line.strip() == READY:
                    ready = True
                # stderr may contain account information; never persist it.
                continue
            if not ready:
                # stdout/stderr reader threads may enqueue in opposite order.
                # Require the real marker, but allow its reader to catch up.
                while not ready_signal.is_set() and not stop.is_set():
                    remaining = max(0, startup_seconds - (monotonic() - started))
                    if remaining == 0:
                        break
                    ready_signal.wait(timeout=min(0.1, remaining))
                if stop.is_set():
                    reason = "STOPPED"
                    break
                if not ready_signal.is_set():
                    raise RuntimeError("CLI event arrived without readiness")
                ready = True
            if line == "__oversized__":
                raise RuntimeError("CLI event exceeds permitted size")
            try:
                payload = json.loads(line or "")
            except ValueError:
                raise RuntimeError("CLI emitted invalid event JSON") from None
            if not isinstance(payload, dict):
                raise RuntimeError("CLI emitted invalid event envelope")
            if parse_cli_message(payload) is not None:
                deliver(payload)
                received += 1
    finally:
        closing.set()
        # Bounded consumers ignore EOF, so use graceful SIGTERM as well.
        if process.stdin:
            process.stdin.close()
        if process.poll() is None and not supervised:
            process.terminate()
        try:
            process.wait(timeout=15 if supervised else 10)
        except subprocess.TimeoutExpired:
            # Do not SIGKILL subscription consumers: cleanup must run.
            raise ConsumerShutdownUnconfirmed("CLI listener did not stop gracefully") from None
        for thread in threads:
            thread.join(timeout=1)
        if supervised and process.returncode == 75:
            raise ConsumerShutdownUnconfirmed("Remote CLI child termination was not confirmed")
    if reason == "EXITED":
        if not ready:
            reason = "STARTUP_FAILED"
        elif process.returncode != 0:
            reason = "PROCESS_FAILED"
    return ListenerResult(ready, received, process.returncode, reason)

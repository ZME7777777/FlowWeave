"""Own the official SDK subprocess without exposing application credentials."""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path


def run_sdk_process(
    *,
    app_id: str,
    app_secret: str,
    spool_path: Path,
    stop: threading.Event,
    tick: Callable[[], None] | None = None,
) -> int:
    """A stopped owner starts no receiver; shutdown reaps the owned child.

    The receiver is stateless apart from its durable queue. Killing a stuck
    receiver is safe: SDK acknowledgement follows the queue transaction, and
    an unacknowledged event remains eligible for source redelivery.
    """
    if stop.is_set():
        return 0
    if not app_id.startswith("cli_") or not app_secret or not spool_path.is_absolute():
        raise ValueError("Invalid SDK receiver configuration")
    process = subprocess.Popen(
        [sys.executable, "-m", "flowweave.modules.response_spaces.infrastructure.sdk_receiver"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
        env={
            key: value
            for key, value in os.environ.items()
            if key in {"PATH", "PYTHONPATH", "LANG", "SSL_CERT_FILE", "SSL_CERT_DIR"}
        },
    )
    try:
        assert process.stdin is not None
        process.stdin.write(
            json.dumps(
                {
                    "app_id": app_id,
                    "app_secret": app_secret,
                    "spool_path": str(spool_path),
                }
            )
            + "\n"
        )
        process.stdin.flush()
        # Keep the pipe open for the lifetime of the owning Worker. EOF
        # tells the receiver that its owner died, including abrupt crashes.
        while process.poll() is None:
            if tick is not None:
                tick()
            if stop.wait(0.25):
                break
    finally:
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    return process.returncode

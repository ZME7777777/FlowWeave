import os
import subprocess
import sys
from pathlib import Path

from flowweave.modules.response_spaces.infrastructure.collector_process import (
    REMOTE_COLLECTOR_SUPERVISOR,
)


def test_owner_pipe_eof_gracefully_stops_exact_cli_child(tmp_path: Path):
    executable = tmp_path / "lark-cli"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import signal,sys,time\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "print('started', flush=True)\n"
        "while True: time.sleep(0.1)\n"
    )
    executable.chmod(0o700)
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", REMOTE_COLLECTOR_SUPERVISOR, "60"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PATH": str(tmp_path) + os.pathsep + os.defpath},
    )
    try:
        assert process.stdout.readline().strip() == "started"
        process.stdin.close()
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=15)
        process.stdout.close()
        process.stderr.close()


def test_invalid_subscription_duration_never_launches_cli():
    result = subprocess.run(
        [sys.executable, "-c", REMOTE_COLLECTOR_SUPERVISOR, "301"],
        capture_output=True,
        timeout=5,
    )
    assert result.returncode == 2


def test_supervisor_passes_explicit_profile_without_changing_default(tmp_path):
    executable = tmp_path / "lark-cli"
    executable.write_text(
        f"#!{sys.executable}\nimport json,sys\nprint(json.dumps(sys.argv[1:]), flush=True)\n"
    )
    executable.chmod(0o700)
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", REMOTE_COLLECTOR_SUPERVISOR, "5", "response-space"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PATH": str(tmp_path) + os.pathsep + os.defpath},
    )
    try:
        import json

        argv = json.loads(process.stdout.readline())
        assert argv == [
            "--profile",
            "response-space",
            "event",
            "consume",
            "im.message.receive_v1",
            "--as",
            "bot",
            "--timeout",
            "5s",
        ]
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=15)
        process.stdin.close()
        process.stdout.close()
        process.stderr.close()

"""Fixed in-container supervisor for a bounded Feishu subscription.

The Docker exec stdin is a lifetime pipe, never a command transport. Closing it
requests graceful termination of the exact child created by this supervisor.
"""

REMOTE_COLLECTOR_SUPERVISOR = r'''
import signal
import subprocess
import sys
import threading
import time

duration = int(sys.argv[1])
if not 1 <= duration <= 300:
    raise SystemExit(2)

stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
signal.signal(signal.SIGINT, lambda *_: stop.set())

def watch_owner():
    while sys.stdin.buffer.read(1):
        pass
    stop.set()

threading.Thread(target=watch_owner, daemon=True).start()
if stop.is_set():
    raise SystemExit(0)

child = subprocess.Popen([
    "lark-cli", "event", "consume", "im.message.receive_v1",
    "--as", "bot", "--timeout", str(duration) + "s",
], stdin=subprocess.DEVNULL)
deadline = time.monotonic() + duration + 40
try:
    while child.poll() is None:
        if stop.wait(0.1) or time.monotonic() >= deadline:
            child.terminate()
            break
    child.wait(timeout=10)
except subprocess.TimeoutExpired:
    # Do not silently release ownership or SIGKILL a subscription which has
    # not completed native cleanup. Provider fencing must handle this state.
    raise SystemExit(75)
raise SystemExit(child.returncode)
'''

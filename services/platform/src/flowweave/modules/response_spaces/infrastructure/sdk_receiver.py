"""Official Feishu SDK receiver; acknowledge only after durable local enqueue.

Run as a dedicated process: the SDK owns a module-global asyncio loop. Secrets
arrive through stdin, never process arguments, messages, or diagnostics.
"""

import json
import logging
import sys
from pathlib import Path

from flowweave.modules.response_spaces.infrastructure.cli_collector import source_identity
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool
from flowweave.modules.response_spaces.infrastructure.feishu_events import parse_message


def receive_with_diagnostics(envelope: dict, *, app_id: str, spool: CliSpool) -> None:
    """Persist bounded counters without retaining payloads or private exceptions."""
    connection = spool.connection
    connection.execute("""CREATE TABLE IF NOT EXISTS receiver_diagnostics (
        category TEXT PRIMARY KEY,
        count INTEGER NOT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.commit()

    def count(category):
        with connection:
            connection.execute(
                "INSERT INTO receiver_diagnostics(category,count) VALUES (?,1) "
                "ON CONFLICT(category) DO UPDATE SET count=count+1,updated_at=CURRENT_TIMESTAMP",
                (category,),
            )

    count("callback_entered")
    try:
        stored = persist_sdk_event(envelope, app_id=app_id, spool=spool)
    except Exception:
        # A diagnostic write must never replace or swallow the original failure;
        # propagating it is what causes the official SDK to negatively ACK.
        try:
            count("callback_failed")
        except Exception:
            pass
        raise
    count("callback_persisted" if stored else "callback_ignored")


def persist_sdk_event(envelope: dict, *, app_id: str, spool: CliSpool) -> bool:
    header = envelope.get("header")
    if not isinstance(header, dict) or header.get("app_id") != app_id:
        raise ValueError("SDK event application identity mismatch")
    message = parse_message(envelope)
    if message is None:
        return False
    # Callback authentication metadata is not business evidence. Never expose
    # it through the original-event tools available to processing Agents.
    envelope = {
        **envelope,
        "header": {
            key: value
            for key, value in header.items()
            if key not in {"token", "verification_token", "encrypt_key", "app_secret"}
        },
    }
    # Preserve the business envelope alongside the normalized intake view.
    payload = {
        "type": "im.message.receive_v1",
        "chat_type": "group",
        "message_type": "text",
        "chat_id": message.chat_id,
        "message_id": message.message_id,
        "content": message.content,
        "sender_type": message.sender_type,
        "create_time": str(int(message.occurred_at.timestamp() * 1000)),
        "original_event": envelope,
    }
    spool.append(source_identity(payload), payload)
    return True


def main() -> None:
    import lark_oapi as lark

    configuration = json.loads(sys.stdin.readline(16_385))
    # Do not leave a reconnecting SDK behind after its owning Worker dies.
    # os.read avoids the buffered-stdin lock during interpreter shutdown.
    import os
    import threading

    def watch_owner():
        while os.read(0, 1):
            pass
        os._exit(0)

    threading.Thread(target=watch_owner, daemon=True).start()
    app_id = configuration["app_id"]
    secret = configuration.pop("app_secret")
    if not isinstance(app_id, str) or not app_id.startswith("cli_"):
        raise ValueError("Invalid receiver application")
    if not isinstance(secret, str) or not secret:
        raise ValueError("Receiver application secret is required")
    path = Path(configuration["spool_path"])
    if not path.is_absolute():
        raise ValueError("Receiver requires an absolute persistent queue")
    spool = CliSpool(path)

    def receive(event) -> None:
        envelope = json.loads(lark.JSON.marshal(event))
        receive_with_diagnostics(envelope, app_id=app_id, spool=spool)

    handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(receive)
        .build()
    )
    # SDK diagnostics can include connection URLs and event payloads. Publish
    # process health separately rather than forwarding SDK logs to platform logs.
    logging.getLogger("Lark").disabled = True
    client = lark.ws.Client(app_id, secret, event_handler=handler, log_level=lark.LogLevel.ERROR)
    del secret
    try:
        client.start()
    finally:
        spool.close()


if __name__ == "__main__":
    main()

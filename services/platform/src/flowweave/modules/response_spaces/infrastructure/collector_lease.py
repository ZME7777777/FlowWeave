"""Session-owned PostgreSQL lease for one Feishu application subscription.

Use a dedicated connection rather than a delivery transaction. Closing that
connection releases the lease even after an abnormal Worker exit. The consumer
must stop before leaving the context; a lease is never source authorization.
"""

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text


def subscription_lock_id(manager_scope: str, app_id: str) -> int:
    if not manager_scope or not app_id.startswith("cli_") or len(app_id) > 120:
        raise ValueError("A managed Feishu application identity is required")
    identity = f"flowweave-response-subscription:{manager_scope}:{app_id}"
    return int.from_bytes(hashlib.sha256(identity.encode()).digest()[:8], "big", signed=True)


@contextmanager
def subscription_lease(engine: Engine, *, manager_scope: str, app_id: str) -> Iterator[bool]:
    identifier = subscription_lock_id(manager_scope, app_id)
    with engine.connect() as connection:
        try:
            acquired = connection.scalar(
                text("SELECT pg_try_advisory_lock(:identifier)"), {"identifier": identifier}
            ) is True
            connection.commit()
        except BaseException:
            # Session locks survive transaction rollback. If acquisition or
            # commit has an unknown outcome, discard the physical connection.
            connection.invalidate()
            raise
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    connection.scalar(
                        text("SELECT pg_advisory_unlock(:identifier)"), {"identifier": identifier}
                    )
                    connection.commit()
                except BaseException:
                    # A pooled connection must never retain an unconfirmed lock.
                    connection.invalidate()
                    raise

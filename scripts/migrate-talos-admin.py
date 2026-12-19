#!/usr/bin/env python3
"""Rename the fixed local administrator and rotate its password in one transaction.

Run from services/platform using its installed environment and a protected DATABASE_URL.
This does not rename PostgreSQL roles/databases or touch other user resources.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from talos.bootstrap.settings import Settings
from talos.modules.users.application.service import ensure_builtin_users
from talos.shared.database import create_sync_session_factory


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--password-stdin", action="store_true")
    args = parser.parse_args()
    password = (
        sys.stdin.readline().rstrip("\r\n")
        if args.password_stdin
        else getpass.getpass("Talos administrator password: ")
    )
    if not password:
        parser.error("A nonempty administrator password is required")
    settings = Settings()
    sessions = create_sync_session_factory(settings)
    try:
        with sessions() as db:
            ensure_builtin_users(db, admin_password=password, user_password="")
            db.commit()
    except Exception:
        # Driver errors can include connection strings; report no credentials or SQL parameters.
        raise SystemExit(
            "Administrator migration failed; transaction rolled back. "
            "Check identity conflicts and protected database configuration."
        ) from None
    finally:
        sessions.kw["bind"].dispose()
    print(
        "Talos administrator migrated; UUID retained and previous administrator "
        "sessions revoked when credentials changed."
    )


if __name__ == "__main__":
    main()

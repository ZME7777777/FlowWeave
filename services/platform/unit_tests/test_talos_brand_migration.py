from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from talos.bootstrap.settings import Settings
from talos.modules.users.application import service
from talos.modules.users.application.security import (
    TALOS_USER_ID,
    USER_USER_ID,
    hash_password,
    verify_password,
)
from talos.modules.users.infrastructure.models import User, UserSession


def test_settings_accept_old_keys_and_prefer_talos_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("FLOWWEAVE_ADMIN_PASSWORD", "old-fixture-password")
    monkeypatch.setenv("TALOS_ADMIN_PASSWORD", "new-fixture-password")
    settings = Settings(_env_file=None)
    assert settings.talos_admin_password == "new-fixture-password"
    monkeypatch.delenv("TALOS_ADMIN_PASSWORD")
    assert Settings(_env_file=None).talos_admin_password == "old-fixture-password"
    assert (
        Settings(_env_file=None, flowweave_runtime_network_prefix=27).talos_runtime_network_prefix
        == 27
    )
    config = tmp_path / "legacy.env"
    config.write_text("FLOWWEAVE_USER_PASSWORD=legacy-fixture-password\n")
    assert Settings(_env_file=config).talos_user_password == "legacy-fixture-password"


def test_admin_rename_retains_uuid_ownership_and_revokes_only_admin_sessions():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def bind_postgres_context_stub(connection, _record):
        connection.create_function("set_config", 3, lambda _key, value, _local: value)

    User.__table__.create(engine)
    UserSession.__table__.create(engine)
    with Session(engine) as db:
        db.add_all(
            [
                User(
                    id=TALOS_USER_ID,
                    username="flowweave",
                    role="SUPER_ADMIN",
                    auth_source="LOCAL",
                    password_hash=hash_password("old-fixture-password"),
                ),
                User(
                    id=USER_USER_ID,
                    username="user",
                    role="USER",
                    password_hash=hash_password("user-fixture-password"),
                ),
            ]
        )
        db.flush()
        for uid in [TALOS_USER_ID, USER_USER_ID]:
            db.add(
                UserSession(
                    user_id=uid, token_digest=uid, expires_at=datetime.now(UTC) + timedelta(days=1)
                )
            )
        db.commit()
        service.ensure_builtin_users(
            db, admin_password="new-fixture-password", user_password="user-fixture-password"
        )
        db.commit()
        admin = db.get(User, TALOS_USER_ID)
        assert admin.username == "talos"
        assert admin.role == "SUPER_ADMIN"
        assert verify_password("new-fixture-password", admin.password_hash)
        assert list(db.scalars(select(UserSession.user_id))) == [USER_USER_ID]
        original_hash = admin.password_hash
        service.ensure_builtin_users(
            db, admin_password="new-fixture-password", user_password="user-fixture-password"
        )
        db.commit()
        assert admin.password_hash == original_hash
        assert db.scalar(select(User.id).where(User.username == "talos")) == TALOS_USER_ID
    engine.dispose()


def test_admin_rename_rejects_name_collision_before_updating():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def bind_postgres_context_stub(connection, _record):
        connection.create_function("set_config", 3, lambda _key, value, _local: value)

    User.__table__.create(engine)
    UserSession.__table__.create(engine)
    with Session(engine) as db:
        db.add_all(
            [
                User(
                    id=TALOS_USER_ID,
                    username="flowweave",
                    role="SUPER_ADMIN",
                    auth_source="LOCAL",
                    password_hash=hash_password("old-fixture-password"),
                ),
                User(id=USER_USER_ID, username="talos", role="USER"),
            ]
        )
        db.commit()
        with pytest.raises(RuntimeError, match="already in use"):
            service.ensure_builtin_users(
                db, admin_password="new-fixture-password", user_password=""
            )
        db.rollback()
        assert db.get(User, TALOS_USER_ID).username == "flowweave"
    engine.dispose()

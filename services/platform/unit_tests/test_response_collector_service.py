import hashlib
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.application.collector_service import run_collector
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool

PREFIX = "flowweave.modules.response_spaces.application.collector_service."
OWNER = "00000000-0000-0000-0000-000000000001"
SPACE = "00000000-0000-0000-0000-000000000002"


def test_empty_destinations_do_not_start_or_create_queue(tmp_path):
    import threading

    tmp_path.chmod(0o700)
    db = Mock()
    with (
        patch(PREFIX + "bindings_for_application", return_value=()),
        patch(PREFIX + "supervise") as start,
    ):
        result = run_collector(
            lambda: nullcontext(db),
            Mock(),
            execution_prefix=["authorized-source"],
            app_id="cli_app",
            manager_scope="manager",
            spool_root=tmp_path,
            stop=threading.Event(),
            report=Mock(),
            confirm_source_stopped=lambda: True,
        )
    assert result is False
    start.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_service_builds_owned_queue_and_closes_it_after_supervisor(tmp_path):
    import sqlite3
    import threading

    import pytest

    tmp_path.chmod(0o700)
    db = Mock()
    binding = SimpleNamespace(owner_user_id=OWNER, space_id=SPACE, chat_ids=frozenset({"oc_test"}))
    captured = []

    def supervise(prefix, destinations, stop, **kwargs):
        assert prefix == ["authorized-source"]
        assert len(destinations) == 1
        target = destinations[0]
        assert target.space_id == SPACE
        assert target.deliver.owner_user_id == OWNER
        target.spool.append("message", {"message_id": "source"})
        captured.append(target.spool)
        return True

    with (
        patch(PREFIX + "bindings_for_application", return_value=(binding,)),
        patch(PREFIX + "supervise", side_effect=supervise),
        patch(PREFIX + "subscription_lease", return_value=nullcontext(True)),
    ):
        assert run_collector(
            lambda: nullcontext(db),
            Mock(),
            execution_prefix=["authorized-source"],
            app_id="cli_app",
            manager_scope="manager",
            spool_root=tmp_path,
            stop=threading.Event(),
            report=Mock(),
            confirm_source_stopped=lambda: True,
        )
    with pytest.raises(sqlite3.ProgrammingError):
        captured[0].pending()
    spool = CliSpool(
        tmp_path / OWNER / SPACE / hashlib.sha256(b"cli_app").hexdigest() / "events.sqlite3"
    )
    try:
        assert spool.pending()[0]["payload"]["message_id"] == "source"
    finally:
        spool.close()


def test_contended_subscription_never_opens_persistent_queues(tmp_path):
    import threading

    tmp_path.chmod(0o700)
    binding = SimpleNamespace(owner_user_id=OWNER, space_id=SPACE, chat_ids=frozenset({"oc_test"}))
    with (
        patch(PREFIX + "bindings_for_application", return_value=(binding,)),
        patch(PREFIX + "subscription_lease", return_value=nullcontext(False)),
        patch(PREFIX + "CliSpool") as spool,
        patch(PREFIX + "supervise") as consumer,
    ):
        assert not run_collector(
            lambda: nullcontext(Mock()),
            Mock(),
            execution_prefix=["authorized-source"],
            app_id="cli_app",
            manager_scope="manager",
            spool_root=tmp_path,
            stop=threading.Event(),
            report=Mock(),
            confirm_source_stopped=lambda: True,
        )
    spool.assert_not_called()
    consumer.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_invalid_source_configuration_does_not_query_or_acquire_lease(tmp_path):
    import threading

    import pytest

    tmp_path.chmod(0o700)
    for prefix in ([], "shell-command", [""], ["source", "bad\x00arg"]):
        sessions = Mock()
        with patch(PREFIX + "subscription_lease") as lease:
            with pytest.raises(ValueError, match="argument vector"):
                run_collector(
                    sessions,
                    Mock(),
                    execution_prefix=prefix,
                    app_id="cli_app",
                    manager_scope="manager",
                    spool_root=tmp_path,
                    stop=threading.Event(),
                    report=Mock(),
                    confirm_source_stopped=lambda: True,
                )
        sessions.assert_not_called()
        lease.assert_not_called()


def test_source_is_fenced_before_subscription_unlock_on_consumer_failure(tmp_path):
    import threading
    from contextlib import contextmanager

    import pytest

    from flowweave.modules.response_spaces.infrastructure.cli_listener import (
        ConsumerShutdownUnconfirmed,
    )

    tmp_path.chmod(0o700)
    order = []
    binding = SimpleNamespace(owner_user_id=OWNER, space_id=SPACE, chat_ids=frozenset({"oc_test"}))

    @contextmanager
    def lease(*args, **kwargs):
        order.append("lock")
        try:
            yield True
        finally:
            order.append("unlock")

    def fence():
        order.append("fenced")
        return True

    with (
        patch(PREFIX + "bindings_for_application", return_value=(binding,)),
        patch(PREFIX + "subscription_lease", lease),
        patch(PREFIX + "supervise", side_effect=ConsumerShutdownUnconfirmed("unconfirmed")),
    ):
        with pytest.raises(ConsumerShutdownUnconfirmed):
            run_collector(
                lambda: nullcontext(Mock()),
                Mock(),
                execution_prefix=["authorized-source"],
                app_id="cli_app",
                manager_scope="manager",
                spool_root=tmp_path,
                stop=threading.Event(),
                report=Mock(),
                confirm_source_stopped=fence,
            )
    assert order == ["lock", "fenced", "unlock"]


def test_report_failure_cannot_release_subscription_before_source_is_fenced(tmp_path):
    import threading
    from contextlib import contextmanager

    tmp_path.chmod(0o700)
    order = []
    binding = SimpleNamespace(owner_user_id=OWNER, space_id=SPACE, chat_ids=frozenset({"oc_test"}))
    confirmed = iter([False, True])

    @contextmanager
    def lease(*args, **kwargs):
        order.append("locked")
        try:
            yield True
        finally:
            order.append("unlocked")

    def fence():
        value = next(confirmed)
        order.append("confirmed" if value else "pending")
        return value

    report = Mock(side_effect=RuntimeError("diagnostic sink unavailable"))
    with (
        patch(PREFIX + "bindings_for_application", return_value=(binding,)),
        patch(PREFIX + "subscription_lease", lease),
        patch(PREFIX + "supervise"),
        patch("threading.Event.wait", return_value=False),
    ):
        assert run_collector(
            lambda: nullcontext(Mock()),
            Mock(),
            execution_prefix=["authorized-source"],
            app_id="cli_app",
            manager_scope="manager",
            spool_root=tmp_path,
            stop=threading.Event(),
            report=report,
            confirm_source_stopped=fence,
        )
    assert order == ["locked", "pending", "confirmed", "unlocked"]
    report.assert_called_once()


def test_rebound_app_never_opens_previous_application_queue(tmp_path):
    import threading

    tmp_path.chmod(0o700)
    binding = SimpleNamespace(owner_user_id=OWNER, space_id=SPACE, chat_ids=frozenset({"oc_test"}))
    previous = tmp_path / OWNER / SPACE / hashlib.sha256(b"cli_previous").hexdigest()
    previous.mkdir(parents=True, mode=0o700)
    for path in (tmp_path / OWNER, tmp_path / OWNER / SPACE):
        path.chmod(0o700)
    old = CliSpool(previous / "events.sqlite3")
    old.append("old-source", {"message_id": "old-message"})
    old.close()

    def inspect(prefix, destinations, stop, **kwargs):
        assert destinations[0].spool.pending() == []

    with (
        patch(PREFIX + "bindings_for_application", return_value=(binding,)),
        patch(PREFIX + "subscription_lease", return_value=nullcontext(True)),
        patch(PREFIX + "supervise", side_effect=inspect),
    ):
        assert run_collector(
            lambda: nullcontext(Mock()),
            Mock(),
            execution_prefix=["authorized-source"],
            app_id="cli_new",
            manager_scope="manager",
            spool_root=tmp_path,
            stop=threading.Event(),
            report=Mock(),
            confirm_source_stopped=lambda: True,
        )
    old = CliSpool(previous / "events.sqlite3")
    try:
        assert old.pending()[0]["payload"]["message_id"] == "old-message"
    finally:
        old.close()

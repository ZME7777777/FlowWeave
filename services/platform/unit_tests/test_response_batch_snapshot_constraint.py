"""Exercise SQL CHECK three-valued logic using the ORM's exact predicate."""

import sqlite3

import pytest
from sqlalchemy import CheckConstraint

from flowweave.modules.response_spaces.infrastructure.models import ResponseTriageBatch


@pytest.mark.parametrize(
    "snapshot,version,valid",
    [
        (None, None, True),
        ("{}", 1, True),
        ("{}", None, False),
        (None, 1, False),
        ("{}", 0, False),
        ("{}", -1, False),
    ],
)
def test_snapshot_and_version_are_a_pair(snapshot, version, valid):
    constraint = next(
        c
        for c in ResponseTriageBatch.__table__.constraints
        if isinstance(c, CheckConstraint) and c.name == "ck_response_batch_configuration_pair"
    )
    with sqlite3.connect(":memory:") as db:
        db.execute(
            "CREATE TABLE batch (configuration_snapshot_json TEXT, "
            f"configuration_version INTEGER, CHECK ({constraint.sqltext}))"
        )
        if valid:
            db.execute("INSERT INTO batch VALUES (?, ?)", (snapshot, version))
        else:
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("INSERT INTO batch VALUES (?, ?)", (snapshot, version))


def test_unknown_snapshot_binds_as_sql_null():
    from sqlalchemy.dialects import postgresql

    column = ResponseTriageBatch.__table__.c.configuration_snapshot_json
    processor = column.type.bind_processor(postgresql.dialect())
    assert processor(None) is None
    assert processor({}) == "{}"

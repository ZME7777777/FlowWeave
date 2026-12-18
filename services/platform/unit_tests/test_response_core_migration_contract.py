"""Execute the core migration definitions and compile their PostgreSQL DDL."""

import importlib.util
from pathlib import Path
from unittest.mock import patch

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from flowweave.modules.response_spaces.infrastructure import models  # noqa: F401
from flowweave.shared.database import Base


class SchemaRecorder:
    def __init__(self):
        self.metadata = sa.MetaData()
        self.policies = []

    def create_table(self, name, *elements, **kwargs):
        return sa.Table(name, self.metadata, *elements, **kwargs)

    def create_index(self, name, table, columns, **kwargs):
        return sa.Index(name, *(self.metadata.tables[table].c[c] for c in columns), **kwargs)

    def execute(self, statement):
        self.policies.append(str(statement))


def migration():
    path = Path(__file__).parents[1] / "migrations/versions/0220_response_space_core_tables.py"
    spec = importlib.util.spec_from_file_location("response_core_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_core_migration_compiles_with_exact_foreign_key_targets():
    module = migration()
    recorder = SchemaRecorder()
    with patch.object(module, "op", recorder):
        module.upgrade()
    assert set(recorder.metadata.tables) == set(module.TABLES)
    dialect = postgresql.dialect()
    for table in recorder.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert "CREATE TABLE" in ddl
        for foreign_key in table.foreign_key_constraints:
            target = foreign_key.referred_table
            referenced = tuple(element.column.name for element in foreign_key.elements)
            keys = [
                tuple(column.name for column in constraint.columns)
                for constraint in target.constraints
                if isinstance(constraint, sa.UniqueConstraint | sa.PrimaryKeyConstraint)
            ]
            assert referenced in keys, (table.name, foreign_key.name, referenced)
        for index in table.indexes:
            assert "CREATE" in str(CreateIndex(index).compile(dialect=dialect))
        assert f'ALTER TABLE "{table.name}" FORCE ROW LEVEL SECURITY' in recorder.policies
        assert any(
            f'ON "{table.name}"' in policy and "WITH CHECK" in policy
            for policy in recorder.policies
        )


def test_original_columns_and_indexes_match_current_orm():
    module = migration()
    recorder = SchemaRecorder()
    with patch.object(module, "op", recorder):
        module.upgrade()
    for name, table in recorder.metadata.tables.items():
        current = Base.metadata.tables[name]
        for column in table.c:
            assert column.name in current.c
            other = current.c[column.name]
            assert column.nullable == other.nullable, (name, column.name)
            assert str(column.type) == str(other.type), (name, column.name)
        assert {index.name for index in table.indexes} <= {
            index.name for index in current.indexes
        }, name

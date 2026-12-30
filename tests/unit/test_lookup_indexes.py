"""Looking up a person's characters or a join code uses an index, on a new database and on a migrated one."""

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app.models import db

LOOKUPS = [
    'SELECT * FROM characters WHERE owner = 1',
    "SELECT * FROM characters WHERE owner = 1 AND url_name = 'ada'",
    'SELECT * FROM characters WHERE party_id = 1',
    "SELECT * FROM parties WHERE owner = 1 AND party_url = 'x'",
    "SELECT * FROM parties WHERE join_code = 'x'",
    'SELECT * FROM map_nodes WHERE entry_id = 1',
    'SELECT * FROM map_nodes WHERE nested_map_id = 1',
]


@pytest.mark.parametrize('sql', LOOKUPS)
def test_common_lookups_use_an_index(app_context, sql):
    plan = db.session.execute(text('EXPLAIN QUERY PLAN ' + sql)).all()
    assert all('USING INDEX' in row[3] for row in plan), plan


def test_the_migration_makes_the_models_indexes():
    path = Path('migrations/versions/675a03_lookup_indexes.py')
    spec = importlib.util.spec_from_file_location('lookup_indexes', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    declared = {
        (index.name, table.name, tuple(column.name for column in index.columns))
        for table in db.metadata.sorted_tables
        for index in table.indexes
    }
    assert {(name, table, tuple(columns)) for name, table, columns in migration.INDEXES} <= declared

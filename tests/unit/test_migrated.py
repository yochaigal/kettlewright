"""A container whose database is up to date starts without loading the app to migrate it (migrated.py)."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory

import migrated

ROOT = Path(migrated.__file__).parent


@pytest.fixture
def database(tmp_path):
    """A database at this migration, left as a server leaves it, and its address."""

    def at(*revisions):
        path = tmp_path / 'a database.sqlite'
        path.unlink(missing_ok=True)
        connection = sqlite3.connect(path)
        connection.execute('PRAGMA journal_mode=WAL')
        connection.execute('CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)')
        connection.executemany('INSERT INTO alembic_version VALUES (?)', [(revision,) for revision in revisions])
        connection.commit()
        connection.close()
        return f'sqlite:///{path}'

    return at


def test_the_newest_migration_is_the_one_that_alembic_finds():
    assert migrated.newest() == set(ScriptDirectory(str(ROOT / 'migrations')).get_heads())


def test_only_a_database_at_the_newest_migration_needs_none(database, tmp_path):
    (newest,) = migrated.newest()
    assert migrated.migrated(database(newest))
    assert migrated.migrated(database(newest) + '?timeout=30')
    assert not migrated.migrated(database('512a01'))
    assert not migrated.migrated(database())
    (tmp_path / 'empty.sqlite').touch()
    assert not migrated.migrated(f'sqlite:///{tmp_path}/empty.sqlite')


def test_what_it_cannot_tell_is_left_to_the_migrations(tmp_path):
    assert not migrated.migrated('')
    assert not migrated.migrated('sqlite:///:memory:')
    assert not migrated.migrated('postgresql://user@host/kettlewright')
    assert not migrated.migrated(f'sqlite:///{tmp_path}/new.sqlite')
    assert not (tmp_path / 'new.sqlite').exists()  # The migrations create it, whole.


def test_the_entrypoint_migrates_only_when_it_has_to(database, tmp_path):
    """Run as the container does, with stand-ins that only say that they were called."""
    for name in ('flask', 'gunicorn'):
        (tmp_path / name).write_text(f'#!/bin/sh\necho {name} "$@"\n')
        (tmp_path / name).chmod(0o755)

    def start(address):
        path = f'{tmp_path}:{Path(sys.executable).parent}:{os.environ["PATH"]}'
        env = {**os.environ, 'PATH': path, 'SQLALCHEMY_DATABASE_URI': address}
        return subprocess.run(['sh', 'entrypoint.sh'], cwd=ROOT, env=env, capture_output=True, text=True).stdout

    (newest,) = migrated.newest()
    (server,) = start(database(newest)).splitlines()
    assert server.startswith('gunicorn -k gevent -w 1 ')
    assert start(database('512a01')).splitlines() == ['flask db upgrade', server]

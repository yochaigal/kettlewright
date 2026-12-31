"""How the app opens its SQLite database (app/sqlite.py)."""

import sqlite3

import pytest
from sqlalchemy import create_engine, text

from app.sqlite import use_wal


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f'sqlite:///{tmp_path}/db.sqlite')
    use_wal(engine)
    yield engine
    engine.dispose()


def test_connections_use_a_write_ahead_log(engine):
    with engine.connect() as connection:
        assert connection.execute(text('PRAGMA journal_mode')).scalar() == 'wal'
        assert connection.execute(text('PRAGMA synchronous')).scalar() == 1  # NORMAL
        assert connection.execute(text('PRAGMA mmap_size')).scalar() == 128 * 1024 * 1024


def test_people_read_while_a_save_is_written(engine):
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE notes (body TEXT)'))
    with engine.connect() as writer, engine.connect() as reader:
        writer.execute(text("INSERT INTO notes VALUES ('Mill')"))
        assert reader.execute(text('SELECT count(*) FROM notes')).scalar() == 0
        writer.commit()
    with engine.connect() as reader:
        assert reader.execute(text('SELECT count(*) FROM notes')).scalar() == 1


def test_an_existing_database_keeps_its_rows(tmp_path):
    path = tmp_path / 'old.sqlite'
    with sqlite3.connect(path) as old:
        old.execute('CREATE TABLE notes (body TEXT)')
        old.execute("INSERT INTO notes VALUES ('Weir')")
    old.close()
    engine = create_engine(f'sqlite:///{path}')
    use_wal(engine)
    with engine.connect() as connection:
        assert connection.execute(text('SELECT body FROM notes')).scalar() == 'Weir'
        assert connection.execute(text('PRAGMA journal_mode')).scalar() == 'wal'
    engine.dispose()


def test_a_database_in_use_still_opens(tmp_path):
    path = tmp_path / 'busy.sqlite'
    other = sqlite3.connect(path, isolation_level=None)
    other.execute('CREATE TABLE notes (body TEXT)')
    other.execute('BEGIN IMMEDIATE')
    engine = create_engine(f'sqlite:///{path}', connect_args={'timeout': 0})
    use_wal(engine)
    with engine.connect() as connection:
        assert connection.execute(text('SELECT count(*) FROM notes')).scalar() == 0
        assert connection.execute(text('PRAGMA synchronous')).scalar() == 2  # FULL, as without a log.
    other.execute('ROLLBACK')
    other.close()
    engine.dispose()


def test_the_app_uses_it(app):
    from sqlalchemy import event

    from app.models import db
    from app.sqlite import _use_wal

    with app.app_context():
        assert event.contains(db.engine, 'connect', _use_wal)

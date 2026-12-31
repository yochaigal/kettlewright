"""How the app opens its SQLite database: with a write-ahead log (WAL).

SQLite's default, a rollback journal, waits for the disk about four times for each save, and nobody reads while one is
written. The gevent worker serves everyone from one thread, so each of those waits is everyone's. With a WAL, saves are
added to a file beside the database (db.sqlite-wal), pages are read meanwhile, and the disk is waited for only when that
file is folded into the database (synchronous=NORMAL). An app that crashes or is stopped loses nothing. If the whole
machine loses power, the last few saves may be missing, but the database stays sound.

The newest saves are in db.sqlite-wal until then, so copying db.sqlite alone misses them: see "copy the database" in
README.md."""

from __future__ import annotations

import logging
import sqlite3
from typing import TYPE_CHECKING, Any

from sqlalchemy import event

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


# How much of the file is read straight from the system's own cache of it, without copying: about 5% more pages a
# second. It is memory the system takes back when it needs it.
MAPPED = 128 * 1024 * 1024


def use_wal(engine: Engine) -> None:
    """Every connection this engine opens uses the WAL. Other databases, and SQLite in memory, are left as they are."""
    if engine.dialect.name == 'sqlite':
        event.listen(engine, 'connect', _use_wal)


def _use_wal(connection: Any, _record: Any) -> None:
    cursor = connection.cursor()
    try:
        # Kept in the file: from the second connection on this only confirms it.
        mode = cursor.execute('PRAGMA journal_mode=WAL').fetchone()[0]
        if mode == 'wal':  # NORMAL is only safe with it.
            cursor.execute('PRAGMA synchronous=NORMAL')
        cursor.execute(f'PRAGMA mmap_size={MAPPED}')
    except sqlite3.OperationalError as error:  # Another program is using the file, or it can't be written.
        logging.warning('SQLite stays without a write-ahead log on this connection: %s', error)
    finally:
        cursor.close()

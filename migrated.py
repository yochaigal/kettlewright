"""Is the database at the newest migration? entrypoint.sh asks before `flask db upgrade`, which loads the whole app to
find out. Exits 0 when it is, and 1 when it isn't or can't be told from here: `flask db upgrade` then decides.

It uses the standard library alone, to be quick, and only knows SQLite."""

import os
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def newest() -> set[str]:
    """The migrations that no other one follows: one, unless two branches were never merged."""
    made, followed = set(), set()
    for file in (HERE / 'migrations/versions').glob('*.py'):
        text = file.read_text()
        made |= set(re.findall(r"^revision(?:: str)? = ['\"](\w+)['\"]", text, re.M))
        for line in re.findall(r'^down_revision[^=]*= (.+)$', text, re.M):
            followed |= set(re.findall(r"['\"](\w+)['\"]", line))
    return made - followed


def migrated(address: str) -> bool:
    if not address.startswith('sqlite:///'):
        return False
    # Flask-SQLAlchemy's rule for an address without a leading slash: the app's instance folder.
    file = HERE / 'instance' / address.removeprefix('sqlite:///').split('?')[0]
    try:
        database = sqlite3.connect(f'{file.as_uri()}?mode=ro', uri=True)  # ro: one that isn't there stays so.
        return {revision for (revision,) in database.execute('SELECT version_num FROM alembic_version')} == newest()
    except sqlite3.Error:
        return False


if __name__ == '__main__':
    sys.exit(0 if migrated(os.environ.get('SQLALCHEMY_DATABASE_URI', '')) else 1)

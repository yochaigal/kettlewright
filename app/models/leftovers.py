"""What a deleted party, character or account leaves behind.

SQLite follows the tables' ON DELETE rules only with foreign_keys on, which this database never had. A deleted party's
journal, calendar notes and Discord channel stayed, and could turn up in the next party created. These hooks apply the
rules the tables declare."""

from __future__ import annotations

from functools import cache
from typing import Any

from sqlalchemy import Column, Connection, Table, event

from .character import Character
from .globals import db
from .party import Party
from .user import User


@cache
def _pointing_at(table: Table) -> list[tuple[Column[Any], str]]:
    """The columns that point at a table's id, with their ON DELETE rule."""
    return [
        (key.parent, key.ondelete)
        for other in db.metadata.sorted_tables
        for key in other.foreign_keys
        if key.column is table.c.id and key.ondelete
    ]


def _follow_rules(mapper: Any, connection: Connection, target: Party | Character | User) -> None:
    for column, rule in _pointing_at(mapper.local_table):
        rows = column.table.delete() if rule == 'CASCADE' else column.table.update().values({column.name: None})
        connection.execute(rows.where(column == target.id))


for _model in (Party, Character, User):
    event.listen(_model, 'after_delete', _follow_rules)


@event.listens_for(Party, 'after_delete')
def _members_leave(mapper: Any, connection: Connection, target: Party) -> None:
    """characters.party_id has no foreign key: its characters are kept and leave it."""
    characters = Character.metadata.tables['characters']
    connection.execute(
        characters.update().where(characters.c.party_id == target.id).values(party_id=None, party_code=None)
    )

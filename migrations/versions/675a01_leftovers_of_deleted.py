"""Clears what deleted parties, characters and accounts left behind.

Before, a deleted party's journal, calendar notes, Discord channel, rolls and whiteboard could turn up in the next
one made.

Rows whose party, character or account no longer exists go (or lose the link, where the table says so). So do the
journal entries, calendar notes and rolls older than the party that has them: they were the deleted party's. A
character who is gone, or a player with no character left in a party, is no longer listed in it. Nothing to undo in
downgrade: the rows were unreachable or someone else's."""
import json

import sqlalchemy as sa
from alembic import op

revision = '675a01'
down_revision = '667a01'
branch_labels = None
depends_on = None

GONE = 'NOT EXISTS (SELECT 1 FROM {parent} WHERE {parent}.id = {table}.{column})'
# (table, column, parent): deleted with the parent.
DELETED = [
    ('calendar_notes', 'party_id', 'parties'),
    ('calendar_notes', 'user_id', 'users'),
    ('discord_channels', 'party_id', 'parties'),
    ('discord_channels', 'linked_by', 'users'),
    ('journal_entries', 'party_id', 'parties'),
    ('party_maps', 'party_id', 'parties'),
    ('party_rolls', 'party_id', 'parties'),
    ('party_rolls', 'private_user_id', 'users'),
    ('discord_selections', 'character_id', 'characters'),
    ('discord_selections', 'user_id', 'users'),
    ('campaign_imports', 'owner_id', 'users'),
]
# Kept without the link.
UNLINKED = [
    ('jobs', 'party_id', 'parties'),
    ('characters', 'party_id', 'parties'),
    ('journal_entries', 'character_id', 'characters'),
    ('journal_entries', 'user_id', 'users'),
    ('adventure_submissions', 'user_id', 'users'),
]
OLDER = '(SELECT created_at FROM {parent} WHERE {parent}.id = {table}.{column}) > {table}.created_at'


def upgrade():
    connection = op.get_bind()
    for table, column, parent in DELETED:
        gone = GONE.format(table=table, column=column, parent=parent)
        op.execute(f'DELETE FROM {table} WHERE {column} IS NOT NULL AND {gone}')
    for table in ('calendar_notes', 'journal_entries', 'party_rolls'):
        op.execute(f'DELETE FROM {table} WHERE ' + OLDER.format(table=table, column='party_id', parent='parties'))
    for table, column, parent in UNLINKED:
        gone = GONE.format(table=table, column=column, parent=parent)
        op.execute(f'UPDATE {table} SET {column} = NULL WHERE {column} IS NOT NULL AND {gone}')
    for column, parent in (('character_id', 'characters'), ('user_id', 'users')):
        older = OLDER.format(table='journal_entries', column=column, parent=parent)
        op.execute(f'UPDATE journal_entries SET {column} = NULL WHERE {older}')

    in_party = {}
    for character_id, owner, party_id in connection.execute(
        sa.text('SELECT id, owner, party_id FROM characters WHERE party_id IS NOT NULL')
    ):
        characters, players = in_party.setdefault(party_id, (set(), set()))
        characters.add(character_id)
        players.add(owner)
    for party_id, members, subowners in connection.execute(
        sa.text('SELECT id, members, subowners FROM parties')
    ).all():
        characters, players = in_party.get(party_id, (set(), set()))
        for column, value, current in (('members', members, characters), ('subowners', subowners, players)):
            try:
                listed = json.loads(value) if value and value.strip() else None
            except ValueError:
                continue  # Unreadable: left as it is.
            if not isinstance(listed, list):
                continue
            kept = [each for each in listed if each in current]
            if kept != listed:
                connection.execute(
                    sa.text(f'UPDATE parties SET {column} = :value WHERE id = :id'),
                    {'value': json.dumps(kept), 'id': party_id},
                )


def downgrade():
    pass

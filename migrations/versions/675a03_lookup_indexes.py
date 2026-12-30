"""Indexes for what every page looks up: a person's characters and parties, a party's characters, a join code, and
an article's points on maps. Each of these read its whole table."""
from alembic import op

revision = '675a03'
down_revision = '675a02'
branch_labels = None
depends_on = None

INDEXES = [
    ('ix_characters_owner_url_name', 'characters', ['owner', 'url_name']),
    ('ix_characters_party_id', 'characters', ['party_id']),
    ('ix_parties_owner_party_url', 'parties', ['owner', 'party_url']),
    ('ix_parties_join_code', 'parties', ['join_code']),
    ('ix_map_nodes_entry_id', 'map_nodes', ['entry_id']),
    ('ix_map_nodes_nested_map_id', 'map_nodes', ['nested_map_id']),
]


def upgrade():
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)


def downgrade():
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)

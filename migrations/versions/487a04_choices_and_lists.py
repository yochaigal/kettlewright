"""A character's creation choices and the sheet's lists, for any game system (kettlewright, #487).

system_choices: what was chosen at creation, by the system's choices ({"class": "fighter", "ancestry": "dwarf"}).
sheet_lists: the entries of the system's lists ({"spells": [{"id", "name", "note", "uses", "uses_max", "lost"}]}).
Both empty for characters so far.
"""
from alembic import op
import sqlalchemy as sa

revision = '487a04'
down_revision = '553a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('characters') as batch:
        batch.add_column(sa.Column('system_choices', sa.Text(), nullable=False, server_default='{}'))
        batch.add_column(sa.Column('sheet_lists', sa.Text(), nullable=False, server_default='{}'))


def downgrade():
    with op.batch_alter_table('characters') as batch:
        batch.drop_column('sheet_lists')
        batch.drop_column('system_choices')

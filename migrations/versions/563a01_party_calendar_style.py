"""Which calendar the party page shows (#147, #563): '' the game system's (the default), 'days' a plain day count, or
'off'.

The column was first added by editing 147a01 after that migration had already run on some databases, so those never
got it. This adds it where it's missing and leaves alone a database that already has it. Existing parties get '' (the
game system's calendar).
"""
from alembic import op
import sqlalchemy as sa

revision = '563a01'
down_revision = '147a01'
branch_labels = None
depends_on = None


def has_column():
    return 'calendar_style' in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('parties')}


def upgrade():
    if not has_column():
        with op.batch_alter_table('parties') as batch:
            batch.add_column(sa.Column('calendar_style', sa.String(8), nullable=False, server_default=''))


def downgrade():
    if has_column():
        with op.batch_alter_table('parties') as batch:
            batch.drop_column('calendar_style')

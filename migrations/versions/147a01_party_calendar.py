"""A party's day in the game system's calendar (#147): days since the calendar's first day, and nights camped.

Both start at 0 (Vald: 1 Mourning 7728, no nights yet) for existing parties.
"""
from alembic import op
import sqlalchemy as sa

revision = '147a01'
down_revision = '487a04'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('parties') as batch:
        batch.add_column(sa.Column('calendar_day', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('calendar_nights', sa.Integer(), nullable=False, server_default='0'))


def downgrade():
    with op.batch_alter_table('parties') as batch:
        batch.drop_column('calendar_nights')
        batch.drop_column('calendar_day')

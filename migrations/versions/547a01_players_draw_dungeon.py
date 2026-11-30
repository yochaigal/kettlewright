"""Players may draw the dungeon on the whiteboard (#547), unless the Warden turns it off: on for every party.
"""
from alembic import op
import sqlalchemy as sa

revision = '547a01'
down_revision = '564a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('parties') as batch:
        batch.add_column(sa.Column('players_draw_dungeon', sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    with op.batch_alter_table('parties') as batch:
        batch.drop_column('players_draw_dungeon')

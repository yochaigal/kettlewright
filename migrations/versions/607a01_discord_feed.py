"""A Discord channel can post its party's website rolls and procedures (#607): `/warden feed`. Off for every
channel bound before, so none starts receiving posts it didn't ask for."""
from alembic import op
import sqlalchemy as sa

revision = '607a01'
down_revision = '604a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('discord_channels') as batch:
        batch.add_column(sa.Column('feed', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    with op.batch_alter_table('discord_channels') as batch:
        batch.drop_column('feed')

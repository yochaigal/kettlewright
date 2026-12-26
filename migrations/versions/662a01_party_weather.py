"""The weather of a party's day, on the party page: {'day', 'season', 'kind'} (app/lib/weather.py), a new column.
Existing parties have none until their next day, or until the Warden rolls it."""
from alembic import op
import sqlalchemy as sa

revision = '662a01'
down_revision = '655a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('parties') as batch:
        batch.add_column(sa.Column('weather', sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table('parties') as batch:
        batch.drop_column('weather')

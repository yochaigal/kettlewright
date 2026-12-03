"""Hex maps (#520): a map's hex grid, and each party's place and travel log on it."""
from alembic import op
import sqlalchemy as sa

revision = '520a01'
down_revision = '581a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('pointcrawl_maps') as batch:
        batch.add_column(sa.Column('hex_grid', sa.JSON(), nullable=True))
    with op.batch_alter_table('party_presentations') as batch:
        batch.add_column(sa.Column('travel', sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table('party_presentations') as batch:
        batch.drop_column('travel')
    with op.batch_alter_table('pointcrawl_maps') as batch:
        batch.drop_column('hex_grid')

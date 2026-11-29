"""Scars whose effect the player applies when ready (#553): a JSON list on each character.

Each scar picked from the table is pending until the player presses Apply effect; then it keeps what was rolled and
changed. Characters so far have none.
"""
from alembic import op
import sqlalchemy as sa

revision = '553a01'
down_revision = '487a03'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('characters') as batch:
        batch.add_column(sa.Column('scar_effects', sa.Text(), nullable=False, server_default='[]'))


def downgrade():
    with op.batch_alter_table('characters') as batch:
        batch.drop_column('scar_effects')

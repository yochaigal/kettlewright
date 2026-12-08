"""The party's watch of the day (#604): 0 morning, 1 afternoon, 2 night. Travel spends a watch; Make Camp and Next day
start the next morning. Existing parties start in the morning."""
from alembic import op
import sqlalchemy as sa

revision = '604a01'
down_revision = '520a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('parties') as batch:
        batch.add_column(sa.Column('calendar_watch', sa.Integer(), nullable=False, server_default='0'))


def downgrade():
    with op.batch_alter_table('parties') as batch:
        batch.drop_column('calendar_watch')

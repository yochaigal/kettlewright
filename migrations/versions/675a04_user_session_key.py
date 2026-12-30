"""users.session_key: what an account's sessions carry beside its id, so a new password ends the others.

NULL for the accounts there are, whose sessions carry only the id: nobody is logged out by the upgrade."""
import sqlalchemy as sa
from alembic import op

revision = '675a04'
down_revision = '675a03'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('session_key', sa.String(32), nullable=True))


def downgrade():
    with op.batch_alter_table('users') as batch:
        batch.drop_column('session_key')

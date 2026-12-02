"""Sign in with Google: the Google account a user linked (its id, and its email to show). Nobody has one yet."""
from alembic import op
import sqlalchemy as sa

revision = '600a01'
down_revision = '583a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('google_sub', sa.String(255), nullable=True))
        batch.add_column(sa.Column('google_email', sa.String(255), nullable=True))
        batch.create_unique_constraint('uq_users_google_sub', ['google_sub'])


def downgrade():
    with op.batch_alter_table('users') as batch:
        batch.drop_constraint('uq_users_google_sub', type_='unique')
        batch.drop_column('google_email')
        batch.drop_column('google_sub')

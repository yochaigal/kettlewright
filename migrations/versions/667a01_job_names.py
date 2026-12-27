"""A job's quest-giver and destination as names (#667): they no longer have to be articles.

giver_name and destination_name hold what the Warden wrote; the links to articles stay beside them. Jobs from before
get the titles of the articles they link to, so a job keeps the name if its article is deleted later.
"""
from alembic import op
import sqlalchemy as sa

revision = '667a01'
down_revision = '662a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('jobs') as batch:
        batch.add_column(sa.Column('giver_name', sa.String(200), nullable=False, server_default=''))
        batch.add_column(sa.Column('destination_name', sa.String(200), nullable=False, server_default=''))
    for field in ('giver', 'destination'):
        op.execute(
            f'UPDATE jobs SET {field}_name = COALESCE('
            f'(SELECT title FROM content_entries WHERE content_entries.id = jobs.{field}_id), \'\')'
        )


def downgrade():
    with op.batch_alter_table('jobs') as batch:
        batch.drop_column('destination_name')
        batch.drop_column('giver_name')

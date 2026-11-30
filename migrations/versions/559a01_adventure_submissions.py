"""Adventures offered to the adventure database (#559): one row per submission, for the team to read.

A new table; nothing else changes.
"""
from alembic import op
import sqlalchemy as sa

revision = '559a01'
down_revision = '487a04'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'adventure_submissions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('author', sa.String(200), nullable=False),
        sa.Column('contact', sa.String(200), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('license', sa.String(20), nullable=False),
        sa.Column('pricing', sa.String(10), nullable=False),
        sa.Column('link', sa.String(500), nullable=False),
        sa.Column('notes', sa.Text(), nullable=False),
        sa.Column('status', sa.String(10), nullable=False, server_default='new'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_adventure_submissions_user_id', 'adventure_submissions', ['user_id'])


def downgrade():
    op.drop_index('ix_adventure_submissions_user_id', table_name='adventure_submissions')
    op.drop_table('adventure_submissions')

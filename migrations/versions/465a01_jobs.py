"""A campaign's jobs (#465): West Marches missions the Warden posts and a party takes. A new table."""
from alembic import op
import sqlalchemy as sa

revision = '465a01'
down_revision = '567a01'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'jobs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('campaign_id', sa.Integer(), sa.ForeignKey('campaigns.id', ondelete='CASCADE'), nullable=False),
        sa.Column('module_id', sa.Integer(), sa.ForeignKey('modules.id', ondelete='CASCADE'), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('pay', sa.String(200), nullable=False, server_default=''),
        sa.Column('details', sa.Text(), nullable=False, server_default=''),
        sa.Column('travel', sa.String(500), nullable=False, server_default=''),
        sa.Column('giver_id', sa.Integer(), sa.ForeignKey('content_entries.id', ondelete='SET NULL'), nullable=True),
        sa.Column('destination_id', sa.Integer(), sa.ForeignKey('content_entries.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(10), nullable=False, server_default='draft'),
        sa.Column('party_id', sa.Integer(), sa.ForeignKey('parties.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index('ix_jobs_campaign_id', 'jobs', ['campaign_id'])
    op.create_index('ix_jobs_module_id', 'jobs', ['module_id'])
    op.create_index('ix_jobs_party_id', 'jobs', ['party_id'])


def downgrade():
    op.drop_index('ix_jobs_party_id', 'jobs')
    op.drop_index('ix_jobs_module_id', 'jobs')
    op.drop_index('ix_jobs_campaign_id', 'jobs')
    op.drop_table('jobs')

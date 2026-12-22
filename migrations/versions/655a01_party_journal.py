"""The party journal (#655): entries the party's players and Warden write about its days, a new table. Each keeps the
party's day it tells of, its writer and the character it was written as (by name too, so a renamed or deleted
character's entries still say who wrote them). Nothing that exists changes."""
from alembic import op
import sqlalchemy as sa

revision = '655a01'
down_revision = '651a01'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'journal_entries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('party_id', sa.Integer(), sa.ForeignKey('parties.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('character_id', sa.Integer(), sa.ForeignKey('characters.id', ondelete='SET NULL'), nullable=True),
        sa.Column('character_name', sa.String(100), nullable=False, server_default=''),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('edited_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_journal_entries_party_id', 'journal_entries', ['party_id'])


def downgrade():
    op.drop_index('ix_journal_entries_party_id', 'journal_entries')
    op.drop_table('journal_entries')

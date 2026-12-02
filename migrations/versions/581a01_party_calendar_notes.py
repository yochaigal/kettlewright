"""The calendar page (#581): notes on a day of a party's calendar, by its Warden or a player (a new table), and the
party's day on each roll history entry (party_rolls.calendar_day), so the page shows what happened on each day.
Entries from before have no day (NULL) and stay only in the roll history."""
from alembic import op
import sqlalchemy as sa

revision = '581a01'
down_revision = '600a01'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'calendar_notes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('party_id', sa.Integer(), sa.ForeignKey('parties.id', ondelete='CASCADE'), nullable=False),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('text', sa.String(500), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index('ix_calendar_notes_party_id', 'calendar_notes', ['party_id'])
    with op.batch_alter_table('party_rolls') as batch:
        batch.add_column(sa.Column('calendar_day', sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table('party_rolls') as batch:
        batch.drop_column('calendar_day')
    op.drop_index('ix_calendar_notes_party_id', 'calendar_notes')
    op.drop_table('calendar_notes')

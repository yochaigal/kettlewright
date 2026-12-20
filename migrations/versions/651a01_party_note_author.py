"""Party notes written by players (#651): who wrote a party note. Every member of a party can add one now, so its
wiki marks the players' notes apart from the Warden's. NULL is a note from before, which only the Warden could add,
or one the Warden wrote; the note still belongs to the party's Warden, like a pin's note."""
from alembic import op
import sqlalchemy as sa

revision = '651a01'
down_revision = '607a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('content_entries') as batch:
        batch.add_column(sa.Column('created_by', sa.Integer(), nullable=True))
        batch.create_foreign_key('fk_content_entries_created_by', 'users', ['created_by'], ['id'], ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('content_entries') as batch:
        batch.drop_constraint('fk_content_entries_created_by', type_='foreignkey')
        batch.drop_column('created_by')

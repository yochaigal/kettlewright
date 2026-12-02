"""Trusted computers and authenticator apps (#583): a new table, and two columns on users. Nobody's sign-in changes."""
from alembic import op
import sqlalchemy as sa

revision = '583a01'
down_revision = '465a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('totp_secret', sa.String(200), nullable=True))
        batch.add_column(sa.Column('totp_last_step', sa.Integer(), nullable=True))
    op.create_table(
        'trusted_devices',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('binding', sa.String(64), nullable=False),
        sa.Column('created', sa.Integer(), nullable=False),
        sa.Column('expires', sa.Integer(), nullable=False),
    )
    op.create_index('ix_trusted_devices_user_id', 'trusted_devices', ['user_id'])


def downgrade():
    op.drop_index('ix_trusted_devices_user_id', 'trusted_devices')
    op.drop_table('trusted_devices')
    with op.batch_alter_table('users') as batch:
        batch.drop_column('totp_last_step')
        batch.drop_column('totp_secret')

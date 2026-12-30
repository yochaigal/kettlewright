"""Emails in lower case, as login and Forgot password look them up.

Change email kept the capitals typed, and whoever used any could not log in again. An address that another account
already has in lower case stays as it is."""
import sqlalchemy as sa
from alembic import op

revision = '675a02'
down_revision = '675a01'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    emails = dict(connection.execute(sa.text('SELECT id, email FROM users WHERE email IS NOT NULL')).tuples().all())
    taken = set(emails.values())
    for user_id, email in emails.items():
        lower = email.lower()
        if lower not in taken:
            taken.add(lower)
            connection.execute(
                sa.text('UPDATE users SET email = :email WHERE id = :id'), {'email': lower, 'id': user_id}
            )


def downgrade():
    pass

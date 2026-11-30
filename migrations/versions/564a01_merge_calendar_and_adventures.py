"""Join the two migrations that both followed 147a01 (#559's 559a01 and #563's 563a01), so there is one head again.

Nothing changes in the database here. Wherever a database is (at 147a01, 559a01 or 563a01), flask db upgrade runs
whichever of the two it hasn't, then this.
"""
revision = '564a01'
down_revision = ('559a01', '563a01')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass

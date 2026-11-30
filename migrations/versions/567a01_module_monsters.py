"""A module's monsters (#567), like its items: name -> monster, to add to a party as it meets them.

Modules already in campaigns get the monsters in their articles' stat blocks (as importing one does now), so the
CAS adventures have theirs. A module whose articles can't be read that way just starts with none.
"""
import json

from alembic import op
import sqlalchemy as sa

revision = '567a01'
down_revision = '547a01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('modules') as batch:
        batch.add_column(sa.Column('monsters', sa.JSON(), nullable=True))
    bind = op.get_bind()
    try:
        from app.lib.module_monsters import article_monsters
        modules = bind.execute(sa.text('SELECT id FROM modules')).fetchall()
        for (module_id,) in modules:
            articles = bind.execute(sa.text('SELECT title, body FROM content_entries WHERE module_id = :id ORDER BY id'),
                                    {'id': module_id}).fetchall()
            monsters = article_monsters((title, body) for title, body in articles)
            if monsters:
                bind.execute(sa.text('UPDATE modules SET monsters = :monsters WHERE id = :id'),
                             {'monsters': json.dumps(monsters), 'id': module_id})
    except RuntimeError:
        pass  # No application to read stat blocks with (outside flask db upgrade): modules start without monsters.


def downgrade():
    with op.batch_alter_table('modules') as batch:
        batch.drop_column('monsters')

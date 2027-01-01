"""The pictures of maps, whiteboards and party notes' drawings become files: the drawing keeps each one's address.

They were written in the drawings (data URLs in their JSON). Each goes to a file named after its contents in
instance/drawing-images, beside the portraits (app/lib/drawing_files.py), so equal ones become one. A picture that can't
be read stays where it is. SQLite keeps the room this frees, for what is saved next; VACUUM gives it back to the disk."""
import base64
import binascii
import hashlib
import os
import re
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from flask import current_app

revision = '675a05'
down_revision = '675a04'
branch_labels = None
depends_on = None

PLACES = (
    ('pointcrawl_maps', 'id', 'drawing'),
    ('party_maps', 'party_id', 'drawing'),
    ('content_entries', 'id', 'drawing'),
    ('campaign_imports', 'id', 'payload'),  # An archive that waits for its "Import" to be pressed.
)


def _folder():
    config = current_app.config
    portraits = Path(config.get('PORTRAIT_UPLOAD_FOLDER', Path(current_app.instance_path) / 'portraits'))
    return Path(config.get('DRAWING_IMAGE_FOLDER', portraits.parent / 'drawing-images'))


def _files(value):
    """The pictures of a drawing, or of an archive's maps."""
    if 'rows' in value:
        return [file for row in value['rows'] if row.get('map') for file in _files(row['map'].get('drawing') or {})]
    return [file for file in (value.get('files') or {}).values() if isinstance(file, dict)]


def _change(holding, change):
    """Every drawing with this text in it, one at a time (some hold several MB), with its pictures changed."""
    bind = op.get_bind()
    for name, key, column in PLACES:
        table = sa.table(name, sa.column(key), sa.column(column, sa.JSON))
        found = sa.select(table.c[key]).where(sa.cast(table.c[column], sa.Text).contains(holding))
        for (row,) in bind.execute(found).fetchall():
            value = bind.execute(sa.select(table.c[column]).where(table.c[key] == row)).scalar_one()
            for file in _files(value):
                change(file)
            bind.execute(sa.update(table).where(table.c[key] == row).values({column: value}))


def upgrade():
    folder = _folder()

    def apart(file):
        written = re.fullmatch(r'data:image/(png|jpeg|webp|gif);base64,(.+)', str(file.get('dataURL')))
        if written is None:
            return
        try:
            content = base64.b64decode(written[2], validate=True)
        except binascii.Error:
            return
        name = f'{hashlib.sha256(content).hexdigest()}.{written[1]}'
        if not (folder / name).exists():
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / f'.{name}', 'wb') as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())  # Its only copy, from here on.
            os.replace(folder / f'.{name}', folder / name)
        file.update(dataURL=f'/drawing-images/{name}', size=len(content))

    _change('"data:image/', apart)


def downgrade():
    folder = _folder()

    def written_in(file):
        kept = re.fullmatch(r'/drawing-images/([0-9a-f]{64}\.(png|jpeg|webp|gif))', str(file.get('dataURL')))
        if kept is None or not (folder / kept[1]).exists():
            return
        content = base64.b64encode((folder / kept[1]).read_bytes()).decode()
        file['dataURL'] = f'data:image/{kept[2]};base64,{content}'
        file.pop('size', None)

    _change('"/drawing-images/', written_in)
